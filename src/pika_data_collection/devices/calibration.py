"""Format live survive-cli calibration output without touching vendor files."""
import json
import math
import os
import re
import select
import signal
import subprocess
import sys
import shutil
import tempfile
import termios
import time
import tty
import uuid
from collections import defaultdict, deque
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path

import yaml
from rich.live import Live
from rich.text import Text
from scipy.spatial.distance import pdist
from scipy.spatial.transform import Rotation

from .binding import CONFIG, SIDES, TRACKER_ID, wired_trackers
from .calibration_frame import WorldFrame, imu_offset, imu_pose
from ..common.host import ROOT
from ..common import docker
from ..common.ui import SIDE, console

CALIBRATE_CONFIG = ROOT / "configs/calibrate.yaml"
# The pinned Pika locator applies Rx(-20) Ry(-90) Rx(-90), then translates
# to the TCP in gripper axes. The neutral Sense CAD fingertips are ~115 mm
# ahead of its root. This last offset is for drawing the mesh only.
MOUNT = Rotation.from_euler("XYX", [-20, -90, -90], degrees=True)
FORWARD = MOUNT.apply([1, 0, 0])
TRACKER_TO_TCP = [0.172, 0, -0.076]
ROOT_TO_TCP = [0.115, 0, 0]
ANSI = re.compile(r"\x1b\[[0-9;]*m")
NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?"
ERROR = re.compile(
    rf"(?P<label>MPFIT (?:success|failure)\s+|error of\s+|(?:err(?:or)?|error failures)[:= ]+)"
    rf"(?P<value>{NUMBER}(?:/{NUMBER})*)", re.I)
GLOBAL_FIT = re.compile(rf"Global solve .*?error of\s+({NUMBER}/{NUMBER})(?=\s|$)")
REFERENCE = re.compile(r"Using LH \d+ \(([0-9a-fA-F]+)\) as reference lighthouse")
CHANNEL = re.compile(r"(?:LH in channel |lighthouse ch |OOTX packet )(\d+)")
SERIAL = re.compile(r'"device_serial_number"\s*:\s*"(LHR-[A-Z0-9]{8})"')
WHITE, YELLOW, RESET = "\033[0;37m", "\033[1;93m", "\033[0m"


def signed_bearing(pose, station):
    """Horizontal bearing from the tracker, positive left of the Sense heading."""
    x, y, _, w, qx, qy, qz = pose
    dx, dy = station[0] - x, station[1] - y
    if math.hypot(dx, dy) < 0.01:
        return "正上方或正下方", None
    fx, fy, _ = Rotation.from_quat([qx, qy, qz, w]).apply(FORWARD)
    if math.hypot(fx, fy) < 0.1:
        return "朝向不明", None
    angle = math.degrees(math.atan2(fx * dy - fy * dx, fx * dx + fy * dy))
    degrees = abs(angle)
    side = "左" if angle > 0 else "右"
    if degrees < 5:
        name = "正前方"
    elif degrees > 175:
        name = "正后方"
    elif abs(degrees - 90) < 5:
        name = "正" + side + "方"
    else:
        name = side + ("前方" if degrees < 90 else "后方")
    return name, angle


def bearing(pose, station):
    name, angle = signed_bearing(pose, station)
    return name, abs(angle) if angle is not None else None


def web_pose(pose):
    """Convert libsurvive's wxyz convention to the viewer's xyzw."""
    x, y, z, w, qx, qy, qz = pose
    return [x, y, z, qx, qy, qz, w]


def sense_poses(tracker):
    """Return the drawing origin and the locator's TCP in the same frame."""
    rotation = Rotation.from_quat(tracker[3:]) * MOUNT
    tcp = tracker[:3] + rotation.apply(TRACKER_TO_TCP)
    root = tcp - rotation.apply(ROOT_TO_TCP)
    xyzw = rotation.as_quat().tolist()
    return root.tolist() + xyzw, tcp.tolist() + xyzw


def direction(pose, station):
    return bearing(pose, station)[0]


def tracker_labels():
    # Calibration can precede USB binding. Never infer left/right from T20/T21.
    try:
        units = yaml.safe_load(CONFIG.read_text())
    except (OSError, ValueError, yaml.YAMLError):
        return {}
    if not isinstance(units, dict):
        return {}
    if all(isinstance(units.get(k), dict) and
           all(isinstance(units[k].get(field), str) for field in ("serial", "fisheye"))
           for k in SIDES):
        wired = wired_trackers(units)
        if wired:
            return {serial: SIDE[k] for k, serial in wired.items()}
    labels = {}
    for side in SIDES:
        unit = units.get(side)
        serial = unit.get("tracker") if isinstance(unit, dict) else None
        if isinstance(serial, str) and TRACKER_ID.fullmatch(serial):
            labels[serial] = SIDE[side]
    return labels if len(labels) == 2 else {}


class Monitor:
    def __init__(self, color, stability=None, reuse_world=False):
        self.stability = stability
        self.color = color
        self.labels = tracker_labels()
        self.serials = {}
        self.offsets = {}
        self.frame = None
        self.candidate = None
        self.reuse_world = reuse_world
        self.cached_stations = {}
        self.angle_saved = False
        self.next_publish = 0.0
        self.clear_scene()

    def reference_pair(self):
        serial = self.serials.get(self.anchor)
        if serial and self.reference is not None:
            return serial, self.reference

    def clear_scene(self):
        self.stations = {}
        self.solved = set()
        self.poses = {}
        self.anchor = None
        self.channels = set()
        self.reference = None

    def highlight(self, text, color):
        return color + text + WHITE if self.color else text

    def log(self, line):
        fixed = re.search(r"Best object for fixing was (\w+)", line)
        if fixed and self.frame is None:
            self.candidate = fixed[1]
        ref = REFERENCE.search(line)
        if ref and self.frame is None:
            self.reference = int(ref[1], 16)
            if self.anchor is None:
                self.anchor = self.candidate
            # During refinement libsurvive may emit only the *other* LH_POSE.
            if self.reference in self.cached_stations:
                channel, pose = self.cached_stations[self.reference]
                self.stations.setdefault(channel, (self.reference, pose))
        channel = CHANNEL.search(line)
        if channel:
            self.channels.add(int(channel[1]))
        if self.stability is not None:
            if "MPFIT" in line and "failure" in line:
                self.stability.reset()
            elif GLOBAL_FIT.search(line):
                if not self.stability.solved and self.frame is None:
                    # Discard samples from cached startup or an earlier failed fit.
                    self.clear_scene()
                self.stability.solved = True
        if "reset" in line.lower() and "calibration" in line.lower():
            if self.frame is not None:
                raise ReferenceChanged("定位器已重置，请重新校准。")
            if self.stability is not None:
                self.stability.reset()
            self.clear_scene()
            self.cached_stations.clear()
            self.candidate = None
        if self.color:
            def color_error(match):
                values = match["value"].split("/")
                return match["label"] + "/".join(self.highlight(v, YELLOW) for v in values)

            line = ERROR.sub(color_error, line)
        return line

    def update(self, line):
        # --record-stdout interleaves timestamped events with normal log lines.
        line = ANSI.sub("", line).strip()
        if not line or line == "Info: Recording to stdout":
            return
        if not re.match(r"^\d+\.\d+\s", line):
            return self.log(line)
        fields = line.split(maxsplit=3)
        if len(fields) != 4:
            return
        _, tag, event, payload = fields
        if event == "CONFIG":
            match = SERIAL.search(payload)
            if match:
                if self.frame and tag in self.serials and self.serials[tag] != match[1]:
                    raise ReferenceChanged("定位器已更换，请重新校准。")
                self.serials[tag] = match[1]
                try:
                    self.offsets[match[1]] = imu_offset(json.loads(payload))
                except (ValueError, KeyError, TypeError, IndexError):
                    self.offsets.pop(match[1], None)
        elif tag == "SPHERE":
            # A solved scene is recorded as "SPHERE T20_2 ...". CONFIG alone
            # only means the USB device was discovered.
            self.solved.add(event.split("_")[0])
        elif event in ("LH_POSE", "POSE"):
            values = payload.split()
            try:
                pose = tuple(map(float, values[:7]))
                if len(pose) != 7 or not all(map(math.isfinite, pose)) or math.hypot(*pose[3:]) < 0.5:
                    return
                if self.frame:
                    pose = self.frame.apply(pose)
                if event == "LH_POSE":
                    channel = int(tag)
                    if self.frame and channel in self.stations and self.stations[channel][0] != int(values[7]):
                        raise ReferenceChanged("基站频道对应的设备已更换，请重新校准。")
                    self.stations[channel] = (int(values[7]), pose)
                    if self.reuse_world and self.reference is None:
                        self.cached_stations[int(values[7])] = (channel, pose)
                    # The solver emits the active LH_POSEs just after selecting
                    # its reference. Cached startup poses alone are insufficient.
                    if self.reference is not None:
                        self.channels.add(channel)
                elif tag in self.serials:
                    self.poses[tag] = (time.monotonic(), pose)
                    if self.stability is not None:
                        self.stability.add(tag, float(fields[0]), pose[:3], web_pose(pose)[3:])
            except (ValueError, IndexError):
                return  # Ignore incomplete telemetry, never substitute a guessed pose.

    def active_senses(self, now):
        """Return only fresh poses from devices used by the global scene solver."""
        for tag in sorted(self.solved):
            if tag not in self.serials or tag not in self.poses:
                continue
            received, pose = self.poses[tag]
            if now - received > 0.6:
                continue
            serial = self.serials[tag]
            yield serial, self.labels.get(serial, "未绑定"), pose

    def active_stations(self):
        for channel, (station_id, station) in sorted(self.stations.items()):
            if station_id == self.reference or channel in self.channels:
                yield channel, station_id, station

    def confirm(self, now):
        """Lock the preview transform without restarting the locator or its clock."""
        active = {serial: pose for serial, _, pose in self.active_senses(now)}
        serial = self.serials.get(self.anchor)
        station = next((p for _, sid, p in self.active_stations() if sid == self.reference), None)
        if serial not in active or station is None or any(
                tag not in self.poses or now - self.poses[tag][0] > Stability.MAX_GAP for tag in self.solved):
            raise RuntimeError("定位数据已中断，请保持定位器无遮挡后重试。")
        if not active.keys() <= self.offsets.keys():
            raise RuntimeError("未读取到定位器的 IMU 出厂参数，无法确定世界原点。")
        imus = {s: imu_pose(p, self.offsets[s]) for s, p in active.items()}
        self.frame = WorldFrame.confirm(imus[serial], station, [p[2] for p in imus.values()])
        self.poses = {tag: (t, self.frame.apply(p)) for tag, (t, p) in self.poses.items()}
        self.stations = {ch: (sid, self.frame.apply(p)) for ch, (sid, p) in self.stations.items()}
        self.stability = Stability()
        self.stability.solved = True
        self.next_publish = 0
        self.color = sys.stdout.isatty() and "NO_COLOR" not in os.environ

    def bearing_origin(self, serial, pose):
        return imu_pose(pose, self.offsets[serial]) if serial in self.offsets else pose

    def snapshot(self, now):
        rows = []
        for serial, side, pose in self.active_senses(now):
            pose = self.bearing_origin(serial, pose)
            stations = [(station_id != self.reference, channel, *bearing(pose, station))
                        for channel, station_id, station in self.active_stations()]
            if stations:
                rows.append((serial, side, sorted(stations)))
        return rows

    def scene(self, now):
        """Both browser and terminal use the same fresh samples and solver IDs."""
        check = self.stability
        stations, senses = [], []
        ref_pose = name = angle = target = None
        if check is None or check.solved:
            for channel, station_id, station in self.active_stations():
                reference = station_id == self.reference
                if reference:
                    ref_pose = station
                stations.append(dict(channel=channel, id=f"{station_id:08x}",
                                     pose=web_pose(station), reference=reference))
            for serial, side, pose in self.active_senses(now):
                reference = serial == self.serials.get(self.anchor)
                tracker = web_pose(pose)
                origin = self.bearing_origin(serial, pose)
                root, tcp = sense_poses(tracker)
                senses.append(dict(serial=serial, side=side, tracker=tracker,
                                   imu=list(origin[:3]), pose=root, tcp=tcp, reference=reference))
                if reference and ref_pose is not None:
                    name, angle = signed_bearing(origin, ref_pose)
                    target = 45 if "左" in name else -45 if "右" in name else None
        world = check is not None and ref_pose is not None and any(s["reference"] for s in senses)
        phase = "preview" if check is None else "solved" if world else "calibrating"
        mm = check.mm if world and check.fresh(self, now) else None
        return dict(phase=phase, world=world, stations=stations, senses=senses,
                    angle=angle, target=target, direction=name, stabilityMm=mm,
                    angleSaved=self.angle_saved, limitMm=Stability.LIMIT_MM,
                    passed=mm is not None and mm < Stability.LIMIT_MM)

    def publish(self, studio, now):
        if studio is not None and now >= self.next_publish:
            decision = studio.publish(self.scene(now))
            # Stick to the 60 Hz display clock even if sensor arrivals jitter.
            period = 1 / 60
            if now - self.next_publish >= period:
                self.next_publish = now
            self.next_publish += period
            return decision


def section(title):
    console.print()
    console.print(f"── {title} ──", style="bold bright_green")


def placement_reference(rows, anchor):
    for serial, side, stations in rows:
        if serial == anchor:
            for other, channel, name, angle in stations:
                if not other and angle is not None:
                    return side, serial, channel, name, angle
    return None


def placement_text(reference):
    side, serial, channel, name, angle = reference
    gripper = f"{side}夹爪" if side != "未绑定" else "该夹爪"
    text = Text()
    text.append(f"参考 Pika Sense：{side}（{serial}）\n", style="bold bright_red")
    text.append(f"参考基站 CH {channel}：当前位于{gripper}的{name} {angle:.0f}°。\n\n",
                style="bold bright_green")
    text.append("保持夹爪与桌面平行，夹爪的 X 轴垂直于桌沿。\n", style="bright_white")
    target = "左前方" if "左" in name else "右前方" if "右" in name else None
    if target:
        text.append(f"沿桌沿平移，使参考基站位于夹爪{target}约 45°。", style="bright_yellow")
    else:
        text.append("沿桌沿平移，使参考基站位于左前方或右前方约 45°。", style="bright_yellow")
    return text


def preview_text(rows, anchor):
    text = Text()
    reference = placement_reference(rows, anchor)
    if not reference:
        text.append("正在确认参考设备，请保持静止并避免遮挡。\n按 N 取消", style="bright_white")
        return text
    text.append_text(placement_text(reference))
    text.append("\n保持静止后按 Y 开始校准，按 N 取消", style="bold bright_white")
    return text


@contextmanager
def locator(args, config=None):
    name = "pika-locator-" + uuid.uuid4().hex
    cmd = docker.command("stdbuf", "-oL", "./survive-cli", *args, "--record-stdout",
                         "--no-record-imu", "--no-record-angle", "--no-record-rawlight",
                         cwd=ROOT / ".venv/install/lib", config=config, interactive=False, name=name)
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, start_new_session=True) as child:
        try:
            yield child
        finally:
            if child.poll() is None:
                # The solver can ignore SIGINT. Let the daemon enforce the stop
                # deadline even if another Ctrl+C interrupts the Python client.
                # Only the disposable calibration copy is mounted here.
                try:
                    with subprocess.Popen(docker.client("stop", "--time", "1", name),
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                          start_new_session=True):
                        child.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    subprocess.run(docker.client("kill", name), stdout=subprocess.DEVNULL)
                    child.kill()


@contextmanager
def staged_config():
    # libsurvive writes before we can verify the selected devices.
    with tempfile.TemporaryDirectory(prefix="pika-calibration-") as home:
        config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        source = config / "libsurvive/config.json"
        dest = Path(home) / "config.json"
        if source.is_file():
            shutil.copyfile(source, dest)
        yield dest, source


def preview(child, monitor, studio, force):
    def finish(start):
        if start:
            monitor.confirm(time.monotonic())
            monitor.publish(studio, time.monotonic())
            return buffer  # Keep the partial telemetry line across the Y boundary.
        if studio is not None:
            studio.publish(dict(phase="cancelled", world=False, stations=[], senses=[]))
        return None

    section("1/2 校准准备")
    if force:
        console.print("强制校准，重新求解基站位姿。", style="bright_yellow")
    else:
        console.print("普通校准，沿用并修正已有基站位姿。", style="bright_white")
    section("参考设备选择规则")
    console.print("优先选光敏传感器最多的定位器。\n"
                  "数量相同时，选最先参与求解的定位器。\n"
                  "默认选硬件 ID 最小的有效基站，与频道号无关。",
                  style="bright_white")
    console.print()
    fd = sys.stdin.fileno() if sys.stdin.isatty() else None
    settings = termios.tcgetattr(fd) if fd is not None else None
    interactive = console.is_terminal and not console.is_dumb_terminal
    display = Live(console=console, auto_refresh=False) if interactive else nullcontext()
    with display as live:
        try:
            inputs = [child.stdout]
            if fd is not None:
                tty.setcbreak(fd)
                inputs.append(fd)
            buffer = b""
            next_update = 0
            deadline = time.monotonic() + 30
            confirmed_view = None
            previous = None
            last_prompt = None
            while True:
                active, _, _ = select.select(inputs, [], [], 0.1)
                if child.stdout in active:
                    chunk = os.read(child.stdout.fileno(), 65536)
                    if not chunk:
                        raise RuntimeError("预览程序已退出，请检查定位器连接和 USB 权限。")
                    *lines, buffer = (buffer + chunk).split(b"\n")
                    for line in lines:
                        monitor.update(line.decode(errors="replace"))
                now = time.monotonic()
                decision = monitor.publish(studio, now)
                if decision in ("y", "n"):
                    return finish(decision == "y")
                previous_view = confirmed_view
                if now >= next_update or fd in active:
                    rows = monitor.snapshot(now)
                    anchor = monitor.serials.get(monitor.anchor)
                    reference = placement_reference(rows, anchor)
                    if reference:
                        confirmed_view = (monitor.reference_pair(),
                                          tuple(serial for serial, _, _ in rows))
                        deadline = now + 30
                    else:
                        confirmed_view = None
                    if now > deadline:
                        raise RuntimeError("未获得有效定位。请检查基站、遮挡和设备占用情况后重试。")
                    panel = preview_text(rows, anchor)
                    if panel.plain != previous:
                        if live:
                            live.update(panel, refresh=True)
                        elif reference:
                            device, station, instructions = panel.plain.split("\n", 2)
                            prompt = (device, instructions)
                            if prompt != last_prompt:
                                console.print()
                                console.print(panel)
                                last_prompt = prompt
                            else:
                                console.print(f"\r{station}    ", end="")
                        else:
                            console.print("\n" + panel.plain)
                            last_prompt = None
                        previous = panel.plain
                    next_update = now + (0.25 if live else 1.0)
                if fd in active:
                    key = os.read(fd, 1).lower()
                    if key in (b"n", b"q", b"\x1b", b"\x04", b"", b"\n"):
                        return finish(False)
                    if key == b"y" and confirmed_view and previous_view == confirmed_view:
                        return finish(True)
        finally:
            if fd is not None:
                termios.tcsetattr(fd, termios.TCSADRAIN, settings)
            if not live:
                console.print()


class Stability:
    """Maximum pairwise displacement per tracker, independent of MPFIT residuals."""
    WINDOW = 3.0
    MAX_GAP = 0.25
    LIMIT_MM = 5.0

    def __init__(self):
        self.samples = defaultdict(deque)
        self.reset()

    def reset(self):
        self.samples.clear()
        self.solved = False
        self.mm = None

    def add(self, tag, stamp, xyz, rotation=None):
        if not self.solved or not math.isfinite(stamp):
            return
        history = self.samples[tag]
        if not history or not 0 < stamp - history[-1][0] <= self.MAX_GAP:
            history.clear()
            self.mm = None
        history.append((stamp, xyz, rotation))
        while len(history) > 1 and history[1][0] <= stamp - self.WINDOW:
            history.popleft()

    def fresh(self, monitor, now):
        tags = monitor.solved | set(self.samples)
        return bool(tags) and all(tag in monitor.poses and now - monitor.poses[tag][0] <= self.MAX_GAP
                                  for tag in tags)

    def status(self, monitor, now):
        self.mm = None
        if not self.solved:
            return Text("等待基站求解成功…", style="bright_yellow")
        if not self.fresh(monitor, now):
            return Text("等待连续定位数据，请保持静止并避免遮挡。", style="bright_yellow")
        largest = 0.0
        for tag in monitor.solved | set(self.samples):
            history = self.samples[tag]
            if not history or history[-1][0] - history[0][0] < self.WINDOW:
                return Text("正在采样，请保持静止 3 秒…", style="bright_yellow")
            largest = max(largest, pdist([sample[1] for sample in history]).max() * 1000)
        self.mm = mm = round(float(largest), 2)
        passed = mm < self.LIMIT_MM
        label = "稳定性达标，可按 Ctrl+C 退出" if passed else "未达标，请保持静止"
        return Text(f"3 秒最大位移 {mm:.2f} mm / < {self.LIMIT_MM:g} mm  |  {label}",
                    style="bold bright_green" if passed else "bold bright_red")


def table_edge_angle(monitor):
    """The table tangent is perpendicular to gripper X, just as world Y is to X."""
    check = monitor.stability
    if (not check or not check.solved or check.mm is None or check.mm >= check.LIMIT_MM
            or monitor.anchor not in monitor.solved or monitor.reference is None):
        return None
    history = check.samples.get(monitor.anchor)
    if not history:
        return None
    # Use the actual world frame even when libsurvive reused a saved station pose.
    forward = Rotation.from_quat([sample[2] for sample in history]).apply(FORWARD).mean(axis=0)
    if math.hypot(*forward[:2]) < 0.1:
        return None
    yaw = math.degrees(math.atan2(forward[1], forward[0]))
    return round((round(yaw, 4) + 90) % 180 - 90, 4)


def save_table_edge(angle):
    # Replace only the scalar, keeping the user's flags and YAML comments.
    path = CALIBRATE_CONFIG
    text = path.read_text(encoding="utf-8")
    key = "table_edge_angle_deg"
    node = yaml.compose(text)
    for field, value in node.value:
        if field.value == key:
            text = text[:value.start_mark.index] + str(angle) + text[value.end_mark.index:]
            break
    else:
        text = text.rstrip() + f"\n{key}: {angle}\n"
    if yaml.safe_load(text).get(key) != angle:
        raise ValueError("无法更新 calibrate.yaml 的桌沿角度。")
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as out:
        out.write(text)
    temp = Path(out.name)
    try:
        shutil.copymode(path, temp)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class ReferenceChanged(RuntimeError):
    pass


def save_solution(files, angle, monitor):
    staged, target = files
    required = {sid for _, sid, _ in monitor.active_stations()}
    required.add(monitor.reference)
    data = monitor.frame.station_config(staged.read_text(), required).encode()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        temp = Path(folder) / "config.json"
        temp.write_bytes(data)
        backup = temp.with_suffix(".bak")
        if target.exists():
            shutil.copy2(target, backup)
        temp.replace(target)
        try:
            save_table_edge(angle)
        except BaseException:
            if backup.exists():
                backup.replace(target)
            else:
                target.unlink(missing_ok=True)
            raise


def show_calibration(child, monitor, studio, should_stop, files, buffer):
    # Poll even when telemetry stops so a previous pass cannot remain on screen.
    interactive = console.is_terminal and not console.is_dumb_terminal
    display = Live(console=console, auto_refresh=False) if interactive else nullcontext()
    next_update = 0
    previous = None
    with display as live:
        while not should_stop():
            if select.select([child.stdout], [], [], 0.1)[0]:
                chunk = os.read(child.stdout.fileno(), 65536)
                *lines, buffer = (buffer + chunk).split(b"\n")
                if not chunk and buffer:
                    lines.append(buffer)
                for raw in lines:
                    line = monitor.update(raw.decode(errors="replace"))
                    # libsurvive uses Info for both ordinary logs and --v 10
                    # diagnostics. Keep solve reports and all warnings/errors.
                    if line and line.startswith("Info:") and not any(
                            key in line for key in ("MPFIT", "Global solve", "reference lighthouse",
                                                    "calibrat", "Warning", "Error")):
                        continue
                    if line:
                        console.print(Text.from_ansi(WHITE + line + RESET) if monitor.color else line)
                if not chunk:
                    break
            now = time.monotonic()
            if now >= next_update:
                status = monitor.stability.status(monitor, now)
                if not monitor.angle_saved and not should_stop():
                    angle = table_edge_angle(monitor)
                    if angle is not None and monitor.scene(now)["world"]:
                        save_solution(files, angle, monitor)
                        monitor.angle_saved = True
                        console.print(f"桌沿角度 {angle:+.4f}° 已写入 configs/calibrate.yaml", style="bright_green")
                if status.plain != previous:
                    if live:
                        live.update(status, refresh=True)
                    else:
                        console.print(status)
                    previous = status.plain
                next_update = now + 0.25
            monitor.publish(studio, now)
    if not monitor.angle_saved:
        console.print("未取得稳定的参考定位器姿态，桌沿角度未更新。", style="bright_yellow")


def calibrate(args, studio):
    force = "--force-calibrate" in args
    monitor = Monitor(False, reuse_world=not force)
    # Keep raw station and live poses in the same frame until confirmation.
    # These overrides apply only to this disposable calibration process.
    args = [*args, "--v", "10", "--no-gss-auto-floor-height", "--floor-offset", "0"]
    interrupted = False

    def stop(signum, frame):
        nonlocal interrupted
        interrupted = True

    def should_stop():
        return interrupted or (studio is not None and studio.controls.stop.is_set())

    with staged_config() as files, locator(args, files[0].parent) as child:
        buffer = preview(child, monitor, studio, force)
        if buffer is None:
            console.print("已取消，原校准结果不变。", style="bright_yellow")
            return 0
        serial, station = monitor.reference_pair()
        section("2/2 世界坐标系已建立")
        console.print(f"参考设备：{monitor.labels.get(serial, 'Pika Sense')} {serial} / 基站 {station:08x}",
                      style="bold bright_green")
        console.print("请保持 Pika Sense 静止，稳定后自动保存。", style="bright_yellow")
        old = {sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM)}
        try:
            show_calibration(child, monitor, studio, should_stop, files, buffer)
        except ReferenceChanged as exc:
            if not monitor.angle_saved:
                raise
            console.print(f"{exc} 保留已保存的校准结果。", style="bright_yellow")
        finally:
            for sig, handler in old.items():
                signal.signal(sig, handler)
        if should_stop() or monitor.angle_saved:
            return 0
        return child.wait() or 1


@contextmanager
def calibration_studio():
    cfg = yaml.safe_load(CALIBRATE_CONFIG.read_text(encoding="utf-8"))
    if isinstance(cfg, dict):
        cfg.pop("table_edge_angle_deg", None)
        cfg.setdefault("record_video", False)
    if not isinstance(cfg, dict) or set(cfg) != {"visualize", "record_video"} or not all(
            isinstance(value, bool) for value in cfg.values()):
        raise ValueError("请在 configs/calibrate.yaml 中将 visualize 和 record_video 设为 true 或 false。")
    with ExitStack() as stack:
        studio = None
        if cfg["visualize"]:
            from ..visualization.studio import Studio
            try:
                studio = stack.enter_context(Studio("calibration", record_video=cfg["record_video"]))
            except (OSError, RuntimeError) as exc:
                console.print(f"校准网页启动失败，将使用终端继续。{exc}", style="bright_yellow")
        yield studio


def main(args=None):
    try:
        with calibration_studio() as studio:
            if studio is None and not sys.stdin.isatty():
                console.print("请打开校准网页或在交互终端中运行校准。", style="bright_red")
                return 1
            options = sys.argv[1:] if args is None else args
            return calibrate(options, studio)
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError, ValueError, yaml.YAMLError, termios.error) as exc:
        console.print(f"校准失败：{exc}", style="bright_red")
        return 1
    console.print("已取消，原校准结果不变。", style="bright_yellow")
    return 0


if __name__ == "__main__":
    sys.exit(main())
