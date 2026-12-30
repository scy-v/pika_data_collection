"""Manage sensors and the official ROS recorder for an interactive session."""
import json
import re
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from queue import Empty, Queue
from tempfile import NamedTemporaryFile
from threading import Thread

import typer
import yaml

from .. import cli
from . import live_preview
from ..ros import view
from .capture_config import create_session, launch_args, next_episode
from ..common.ui import console

SERVICE = "/data_tools_dataCapture/capture_service"
LOG = cli.ROOT / ".ros/capture-sensors.log"


def topics(mode):
    path = view.SHARE / "data_tools/config" / f"{mode}_data_params.yaml"
    groups = yaml.safe_load(path.read_text())["dataInfo"]
    return {topic for group in groups.values() for stream in group.values()
            for topic in stream.get("topics", [])}


def reuse_sensors(required, publishers):
    if "/data_tools_dataCapture" in {node for nodes in publishers.values() for node in nodes}:
        raise RuntimeError("已有采集任务在运行。")
    if required.intersection(publishers):
        return True
    if any(t.startswith(("/pika_pose", "/gripper_", "/camera_fisheye")) for t in publishers):
        raise RuntimeError("正在运行的传感器与采集模式不匹配，请检查 configs/capture.yaml 中的 type。")
    return False


@contextmanager
def sensors(mode, required, camera_fps=30):
    import rosgraph

    online = rosgraph.is_master_online
    publishers = {}
    if online():
        published, _, services = rosgraph.Master("/pika_capture_check").getSystemState()
        if SERVICE in dict(services):
            raise RuntimeError("已有采集服务在运行，请先退出原采集命令。")
        publishers = dict(published)
    if reuse_sensors(required, publishers):
        console.print("复用正在运行的传感器。", style="bright_green")
        yield None
        return

    filename, args = cli.sensor_launch(mode == "multi_pika")
    launch = view.launch_file("sensor_tools", filename, rviz_enabled=False)
    console.print("正在启动传感器…", style="bright_blue")
    with LOG.open("w") as log:
        process = subprocess.Popen(["roslaunch", "--sigint-timeout=3", launch, *args,
                                    f"camera_fps:={camera_fps}"],
                                   stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=subprocess.STDOUT, start_new_session=True)
        try:
            deadline = time.monotonic() + 12
            while not online():
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError(f"传感器启动失败，请检查 {LOG}")
                time.sleep(0.1)
            yield process
        finally:
            if process.poll() is None:
                console.print("正在关闭本次启动的传感器…", style="bright_blue")
                process.send_signal(signal.SIGINT)
                process.wait(timeout=30)


def wait_ready(required, process):
    import rospy

    rospy.init_node("pika_capture_check", anonymous=True, disable_signals=True)
    subscriptions = []
    received = {}

    def receive(_, topic):
        received[topic] = time.monotonic()

    try:
        for topic in required:
            subscriptions.append(rospy.Subscriber(topic, rospy.AnyMsg, receive, callback_args=topic,
                                                   queue_size=1, buff_size=2**21))
        deadline = time.monotonic() + 60
        console.print("等待相机、定位器和夹爪数据…", style="bright_yellow")
        while True:
            now = time.monotonic()
            missing = [t for t in required if t not in received or now - received[t] > 1]
            if process and process.poll() is not None:
                raise RuntimeError(f"传感器已退出，请检查 {LOG}")
            if not missing:
                return
            if now >= deadline or rospy.is_shutdown():
                raise RuntimeError("未收到数据，已取消采集：" + "、".join(sorted(missing)))
            time.sleep(0.1)
    finally:
        for sub in subscriptions:
            sub.unregister()


def capture_events(stream):
    """Wake up even when the service is idle and roslaunch prints nothing."""
    lines = Queue()
    eof = object()

    def read_output():
        try:
            for line in stream:
                lines.put(line)
        except (ValueError, OSError) as error:
            # Popen can close stdout while the reader is still unwinding on Ctrl+C.
            if not stream.closed:
                lines.put(error)
        finally:
            lines.put(eof)

    def read_event():
        try:
            event = lines.get(timeout=0.15)
        except Empty:
            return None
        if isinstance(event, Exception):
            raise event
        return event

    Thread(target=read_output, daemon=True).start()
    # A callable iterator can still be drained after Ctrl+C interrupts Queue.get.
    return iter(read_event, eof)


def episode_numbers(session):
    return [int(p.name[7:]) for p in session.iterdir()
            if re.fullmatch(r"episode[0-9]+", p.name) and p.is_dir()]


def fill_instructions(episode, instructions):
    """Replace only the gripper's placeholder, after the recorder closes the file."""
    path = episode / "instructions.json"
    if episode.is_symlink() or path.is_symlink():
        raise ValueError(f"跳过符号链接：{path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "instructions" not in data:
        raise ValueError(f"指令格式错误：{path}")
    value = data["instructions"]
    if value not in (None, [None], ["null"], ["Null"], ["NULL"]):
        return
    data["instructions"] = instructions
    file = NamedTemporaryFile("w", dir=episode, encoding="utf-8", delete=False)
    temp = Path(file.name)
    try:
        with file:
            json.dump(data, file, ensure_ascii=False, indent=2)
            file.write("\n")
        temp.chmod(path.stat().st_mode & 0o777)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def display_capture(events, session, master=None, on_episode=None):
    """Observe the vendor service and each episode's temporary status publisher."""
    path = re.compile(r"path: " + re.escape(str(session)) + r"/episode([0-9]+)\s*$")
    active = None
    waiting = False
    failed = False
    config = False

    def recording_prompt():
        console.print(f"正在采集第 {active + 1} 条（episode{active}）", style="bold bright_green")
        stop = "双击任意一只 Pika Sense 夹爪结束采集" if master else "按 Enter 结束采集"
        console.print(stop, style="bright_yellow")

    for line in events:
        if line is not None:
            sys.stdout.write(line)
            sys.stdout.flush()
            match = path.search(line)
            if match:
                active = int(match[1])
                if on_episode:
                    on_episode(active)
                waiting = config = False
            elif line.strip() == "config topic: total frame":
                config = True
            elif config and not line.strip():
                # The official recorder clears the screen on every refresh.
                if active is not None and not failed:
                    recording_prompt()
                config = False
            elif "The device frequency does not match" in line and master:
                failed = True
                console.print("帧率异常，采集已中断", style="bold bright_red")
                console.print("双击任意一只 Pika Sense 夹爪结束本条", style="bright_yellow")

        if not master or line is not None:
            continue
        try:
            published, _, services = master.getSystemState()
        except OSError:
            continue
        if SERVICE not in dict(services):
            continue
        # DataCapture advertises status during construction, before cropTime.
        # It unregisters only after the recording threads have been joined.
        if "/data_tools_dataCapture/status" in dict(published):
            if active is None:
                numbers = episode_numbers(session)
                if numbers:
                    active = max(numbers)
                    waiting = False
                    recording_prompt()
        elif not waiting:
            count = len(episode_numbers(session))
            if active is None:
                console.print(f"等待采集，当前任务共 {count} 条", style="bold bright_cyan")
            elif failed:
                console.print(f"episode{active} 已结束，数据可能不完整", style="bold bright_red")
                console.print(f"当前任务共 {count} 条")
            else:
                console.print(f"episode{active} 已结束，当前任务共 {count} 条", style="bold bright_green")
            console.print("双击任意一只 Pika Sense 夹爪开始采集", style="bright_yellow")
            console.print("按 Ctrl+C 退出", style="#ffafaf")
            active = None
            waiting = True
            failed = config = False


def record(cfg):
    if cfg.get("resume"):
        session = Path(cfg["resume"])
        # Sensors may have taken a while to start. Recheck before launching ROS.
        cfg = dict(cfg, episodeIndex=next_episode(session))
        console.print(f"续采目录：{session}，从 episode{cfg['episodeIndex']} 开始。", style="bright_green")
    else:
        session = create_session(cfg)
        console.print(f"本次采集目录：{session}", style="bright_green")
    cfg = dict(cfg, datasetDir=str(session))
    command = ["roslaunch", "data_tools", "run_data_capture.launch", *launch_args(cfg)]
    master = None
    if cfg["useService"]:
        import rosgraph
        master = rosgraph.Master("/pika_capture_display")
    annotated = set()

    def annotate(number):
        if number < cfg["episodeIndex"] or number in annotated:
            return
        try:
            fill_instructions(session / f"episode{number}", cfg["instructions"])
        except (ValueError, OSError) as error:
            console.print(f"episode{number} 写入任务指令失败：{error}", style="bright_red")
        else:
            annotated.add(number)

    # Inherit stdin and stderr so official controls and diagnostics stay intact.
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True, errors="replace") as recorder:
        events = capture_events(recorder.stdout) if master else recorder.stdout
        try:
            # The first path line follows the vendor's instructionSaving() call.
            display_capture(events, session, master, annotate if master else None)
            return recorder.wait()
        except KeyboardInterrupt:
            # Ctrl+C already reaches roslaunch in the foreground process group.
            # Drain the pipe until it has finished printing shutdown diagnostics.
            for line in events:
                if line is not None:
                    sys.stdout.write(line)
            raise
        finally:
            # A quick Ctrl+C can interrupt the display before its first refresh.
            if master and session.is_dir():
                for number in episode_numbers(session):
                    annotate(number)


def run(cfg):
    import rospy

    LOG.parent.mkdir(exist_ok=True)
    mode = cfg["type"]
    required = topics(mode)
    with sensors(mode, required, cfg.get("camera_fps", 30)) as process:
        try:
            wait_ready(required, process)
            with live_preview.preview(cfg):
                return record(cfg)
        finally:
            if rospy.core.is_initialized():
                rospy.signal_shutdown("采集结束")


if __name__ == "__main__":
    import rospy
    try:
        sys.exit(run(json.loads(sys.argv[1])))
    except (KeyboardInterrupt, EOFError):
        sys.exit(130)
    except (typer.BadParameter, RuntimeError, ValueError, OSError, subprocess.TimeoutExpired,
            rospy.ROSException) as exc:
        sys.exit(f"采集失败：{exc}")
