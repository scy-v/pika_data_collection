"""Relay only the newest ROS samples to the separate Rerun interpreter."""
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import time
from contextlib import contextmanager, suppress
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread

from ..common import tools_env
from ..common.ui import console

LOG = tools_env.ROOT / ".ros/rerun.log"


def packet(key, msg):
    side, kind = key
    header = dict(side=side, kind=kind, time=msg.header.stamp.to_nsec())
    data = b""
    if kind == "pose":
        p, q = msg.pose.position, msg.pose.orientation
        header["values"] = dict(x=p.x, y=p.y, z=p.z, qx=q.x, qy=q.y, qz=q.z, qw=q.w)
    elif kind == "gripper":
        header["values"] = dict(distance=msg.distance, angle=msg.angle, effort=msg.effort, velocity=msg.velocity)
    else:
        data = msg.data
        header.update(height=msg.height, width=msg.width, step=msg.step, encoding=msg.encoding,
                      bigendian=msg.is_bigendian, size=len(data))
    return json.dumps(header).encode() + b"\n", data


def topics(multi):
    from sensor_msgs.msg import Image
    from geometry_msgs.msg import PoseStamped
    from data_msgs.msg import Gripper

    for side, suffix in ([("left", "_l"), ("right", "_r")] if multi else [("single", "")]):
        yield f"/camera{suffix}/color/image_raw", Image, (side, "color")
        yield f"/camera_fisheye{suffix}/color/image_raw", Image, (side, "fisheye")
        yield f"/camera{suffix}/aligned_depth_to_color/image_raw", Image, (side, "depth")
        yield f"/pika_pose{suffix}", PoseStamped, (side, "pose")
        yield f"/gripper{suffix}/data", Gripper, (side, "gripper")


def stop(proc):
    if proc is not None and proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=3)
        except ProcessLookupError:
            pass
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()


def serve_viewer(server, mode, done):
    viewer = bridge = None
    try:
        server.settimeout(0.25)
        while not done.is_set():
            try:
                stream, _ = server.accept()
                break
            except socket.timeout:
                continue
        else:
            return
        with stream, LOG.open("w") as log:
            env = tools_env.environment()
            env.setdefault("RERUN_FLUSH_NUM_BYTES", "8000")
            script = Path(__file__).resolve().parents[1] / "dataset/rerun_view.py"
            viewer = subprocess.Popen(
                [tools_env.VIEWER, "--bind", "127.0.0.1", "--port", "0", "--memory-limit", "768MB",
                 "--hide-welcome-screen", "-"], env=env, stdin=subprocess.PIPE,
                stdout=log, stderr=log, start_new_session=True)
            bridge = subprocess.Popen(
                [tools_env.PYTHON, "-u", script, "live", mode], env=env,
                stdin=stream, stdout=viewer.stdin, stderr=log, start_new_session=True)
            viewer.stdin.close()
            stream.close()
            while not done.wait(0.25) and viewer.poll() is None and bridge.poll() is None:
                pass
    except OSError as exc:
        console.print(f"Rerun 预览失败：{exc}", style="bright_yellow")
    finally:
        stop(bridge)
        stop(viewer)


@contextmanager
def host_viewer(cfg):
    """Private local stream shared through the project's .ros mount."""
    if not cfg.get("visualize", True):
        yield None
        return
    if not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
        console.print("当前没有图形显示，继续无预览采集。", style="bright_yellow")
        yield None
        return
    LOG.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=LOG.parent) as tmp, socket.socket(socket.AF_UNIX) as server:
        path = str(Path(tmp) / "preview")
        try:
            server.bind(path)
            server.listen(1)
        except OSError as exc:
            console.print(f"无法启动预览，继续采集：{exc}", style="bright_yellow")
            yield None
            return
        done = Event()
        worker = Thread(target=serve_viewer, args=(server, cfg["type"], done), daemon=True)
        worker.start()
        try:
            yield path
        finally:
            done.set()
            worker.join(timeout=8)


@contextmanager
def preview(cfg):
    import rospy

    if not cfg.get("preview_socket"):
        yield
        return

    latest = {}
    lock = Lock()
    done = Event()
    ready = Event()
    subscriptions = []
    worker = None
    stream = socket.socket(socket.AF_UNIX)

    def receive(msg, key):
        with lock:
            latest[key] = msg
            if key[1] not in ("pose", "gripper"):
                ready.set()

    def unsubscribe():
        while subscriptions:
            with suppress(rospy.ROSException):
                subscriptions.pop().unregister()

    def relay():
        # Backpressure can drop preview frames, never frames in the ROS recorder.
        try:
            next_sensors = time.monotonic()
            while not done.is_set():
                # Cameras trigger delivery. Sample the faster scalar topics separately.
                ready.wait(max(0, next_sensors - time.monotonic()))
                if done.is_set():
                    break
                now = time.monotonic()
                with lock:
                    ready.clear()
                    keys = [key for key in latest if now >= next_sensors or key[1] not in ("pose", "gripper")]
                    samples = [(key, latest.pop(key)) for key in keys]
                if now >= next_sensors:
                    next_sensors = now + 1 / 30
                for key, msg in samples:
                    header, payload = packet(key, msg)
                    stream.sendall(header)
                    stream.sendall(payload)
        except (OSError, ValueError):
            pass
        finally:
            if not done.is_set():
                console.print(f"Rerun 预览已关闭，采集继续。日志见 {LOG}", style="bright_yellow")
                stream.close()
                unsubscribe()

    multi = cfg["type"] == "multi_pika"
    try:
        try:
            stream.connect(cfg["preview_socket"])
            for topic, msg_type, key in topics(multi):
                subscriptions.append(rospy.Subscriber(topic, msg_type, receive, callback_args=key,
                                                      queue_size=1, buff_size=2**21))
            worker = Thread(target=relay, daemon=True)
            worker.start()
            console.print("正在打开 Rerun 实时预览…", style="bright_cyan")
        except (OSError, ImportError, rospy.ROSException) as exc:
            console.print(f"无法启动 Rerun，继续采集：{exc}", style="bright_yellow")
        yield
    finally:
        done.set()
        ready.set()
        with suppress(OSError):
            stream.shutdown(socket.SHUT_RDWR)
        stream.close()
        if worker:
            worker.join(timeout=2)
        unsubscribe()
