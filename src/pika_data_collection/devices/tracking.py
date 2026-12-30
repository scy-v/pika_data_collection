"""Bind Vive trackers by USB topology or movement relative to base_link."""
import math
import signal
import sys
import subprocess
import time
from collections import defaultdict, deque
from contextlib import contextmanager
from queue import Empty, Queue
from statistics import median

from . import binding
from .binding import wired_trackers
from ..common.host import ROOT
from ..common.ui import SIDE, confirm, console, prompt, section

TRACKERS_LAUNCH = ROOT / "scripts/devices/trackers.launch"


def positions(message):
    for tf in message.transforms:
        code = tf.child_frame_id.lstrip("/")
        if tf.header.frame_id.lstrip("/") != "base_link" or not binding.TRACKER_ID.fullmatch(code):
            continue
        p = tf.transform.translation
        point = (p.x, p.y, p.z)
        if all(map(math.isfinite, point)):
            yield code, point


@contextmanager
def tracker_source():
    import rosgraph
    import rospy
    from tf2_msgs.msg import TFMessage

    process = None
    master = rosgraph.Master("/pika_tracker_check")
    publishers = dict(master.getSystemState()[0]).get("/tf", []) if rosgraph.is_master_online() else []
    if publishers and publishers != ["/get_code"]:
        raise ValueError("请先停止其他 TF 发布节点。")
    try:
        if not publishers:
            log = ROOT / ".ros/tracker-launch.log"
            log.parent.mkdir(exist_ok=True)
            with log.open("w") as output:
                process = subprocess.Popen(
                    ["roslaunch", "--sigint-timeout=2", TRACKERS_LAUNCH],
                    stdout=output, stderr=subprocess.STDOUT, start_new_session=True,
                )
            deadline = time.monotonic() + 12
            while not rosgraph.is_master_online():
                if process.poll() is not None or time.monotonic() > deadline:
                    raise ValueError("ROS 主节点启动失败，请检查 .ros/tracker-launch.log.")
                time.sleep(0.1)

        rospy.init_node("pika_tracker_binding", anonymous=True, disable_signals=True)
        events = Queue(maxsize=512)

        def receive(message):
            for code, point in positions(message):
                if not events.full():
                    events.put_nowait((time.monotonic(), code, point))

        sub = rospy.Subscriber("/tf", TFMessage, receive, queue_size=10)

        def samples(seconds):
            start = time.monotonic()
            while time.monotonic() - start < seconds:
                if rospy.is_shutdown() or (process and process.poll() is not None):
                    raise RuntimeError("定位器发布节点已停止，请检查 .ros/tracker-launch.log.")
                try:
                    stamp, code, point = events.get(timeout=0.1)
                except Empty:
                    continue
                if stamp >= start:
                    yield stamp, code, point

        try:
            yield samples
        finally:
            sub.unregister()
    finally:
        if rospy.core.is_initialized():
            rospy.signal_shutdown("定位器绑定结束")
        if process and process.poll() is None:
            process.send_signal(signal.SIGINT)
            process.wait(timeout=30)


def baseline(samples, expected=None):
    # Require two concurrent streams and a short stationary reference for each.
    history = defaultdict(deque)
    for now, code, point in samples(20):
        if (expected and code not in expected) or (len(history) == 2 and code not in history):
            raise ValueError("检测到其他定位器，请只开启原来的两台。")
        if code not in history:
            console.print(f"已发现    {code}")
        history[code].append((now, point))
        for stream in history.values():
            while stream and now - stream[0][0] > 0.8:
                stream.popleft()
        if len(history) != 2 or any(len(s) < 5 or now - s[-1][0] > 0.15
                                    or s[-1][0] - s[0][0] < 0.6 for s in history.values()):
            continue
        centers = {key: tuple(map(median, zip(*(p for _, p in s)))) for key, s in history.items()}
        if all(math.dist(p, centers[k]) < 0.025 for k, s in history.items() for _, p in s):
            return centers
    raise ValueError("需要两台定位器稳定定位，请检查供电、遮挡和基站校准。")


def moving_tracker(samples, centers):
    # Sustain the displacement over multiple samples to reject isolated TF spikes.
    history = {key: deque(maxlen=5) for key in centers}
    last = {}
    since = None
    candidate = None
    for now, code, point in samples(12):
        if code not in centers:
            raise ValueError("移动过程中定位器列表发生变化。")
        if any(now - stamp > 0.5 for stamp in last.values()):
            raise ValueError("定位中断，请让两台定位器都处于基站视野内。")
        last[code] = now
        history[code].append(math.dist(point, centers[code]))
        if any(len(s) < 5 for s in history.values()):
            continue
        distances = {key: median(s) for key, s in history.items()}
        moved = [key for key, distance in distances.items() if distance > 0.04]
        if len(moved) > 1:
            raise ValueError("两台定位器都移动了，请只移动指定设备。")
        if not moved or distances[moved[0]] < 0.10:
            since = None
            continue
        if since is None or candidate != moved[0]:
            candidate, since = moved[0], now
        if now - since >= 0.3 and all(now - stamp < 0.1 for stamp in last.values()):
            return candidate
    raise ValueError("未检测到明显移动，请将指定设备移动约 20 cm 后保持静止。")


def assign(samples):
    codes = {}
    expected = None
    for step, side in enumerate(binding.SIDES, 1):
        section(f"{step}/2  ·  {SIDE[side]} Sense")
        while True:
            prompt("请保持两台设备静止，准备好后按回车。 ")
            console.print("正在检查两台定位器，请保持静止……")
            try:
                centers = baseline(samples, expected)
                expected = set(centers)
                console.print(f"请只移动{SIDE[side]}设备约 20 cm，然后保持静止。",
                              style="bold cyan")
                code = moving_tracker(samples, centers)
                if code in codes.values():
                    raise ValueError("与上一步是同一台定位器，请核对左右手。")
            except ValueError as exc:
                console.print(str(exc), style="yellow")
                if not confirm("是否重试这一步？"):
                    return None
            else:
                codes[side] = code
                console.print(f"{SIDE[side]}   {code}", style="green")
                break
    return codes


def run(motion=False):
    units = binding.load_pair()
    section("Vive 定位器绑定")
    codes = None if motion else wired_trackers(units)
    by_port = codes is not None
    if by_port:
        console.print("已通过绑定的 USB 口识别左右定位器。")
    else:
        console.print("将通过移动识别左右手，请保持两台定位器都在基站视野内。")
        with tracker_source() as samples:
            codes = assign(samples)
    if codes:
        section("定位器编号")
        for side, code in codes.items():
            console.print(f"{SIDE[side]:<8}{code}")
        if binding.load_pair() != units or (by_port and wired_trackers(units) != codes):
            raise ValueError("设备绑定已变化，请重新绑定定位器。")
        for side, code in codes.items():
            units[side]["tracker"] = code
        binding.save(units)
        console.print("定位器编号已自动保存到 configs/devices.yaml。", style="green")
        return
    console.print("已取消，未做更改。")


if __name__ == "__main__":
    try:
        run(motion="--motion" in sys.argv[1:])
    except (KeyboardInterrupt, EOFError):
        raise SystemExit("\n已取消，未做更改。")
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"定位器绑定失败：{exc}")
