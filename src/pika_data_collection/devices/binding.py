"""Identify Pika devices and keep host USB rules separate from SDK installation."""
import os
import re
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import typer
import yaml
from rich.table import Table

from ..common.host import ROOT
from .preview import confirm_fisheye
from ..common.ui import SIDE, confirm, console, prompt, section

USB = Path("/sys/bus/usb/devices")
RULES = Path("/etc/udev/rules.d/70-pika-sense.rules")
CONFIG = ROOT / "configs/devices.yaml"
DEVICES = {"serial": "1a86:7522", "fisheye": "1bcf:2cd1", "depth": "8086:0b5b"}
SIDES = ("left", "right")
TRACKER_ID = re.compile(r"LHR-[A-Z0-9]{8}")


def scan():
    """Read USB device paths, excluding interfaces such as 1-4.3:1.0."""
    found = {key: {} for key in DEVICES}
    for device in USB.iterdir():
        if not re.fullmatch(r"[0-9]+-[0-9]+(?:\.[0-9]+)*", device.name):
            continue
        try:
            identity = ":".join((device / attr).read_text().strip() for attr in ("idVendor", "idProduct"))
            for key, expected in DEVICES.items():
                if identity == expected:
                    found[key][device.name] = (device / "serial").read_text().strip() if key == "depth" else None
        except FileNotFoundError:
            continue  # Unplugged during enumeration or missing a camera serial.
    return found


def _hub(unit):
    hub = unit["serial"].rpartition(".")[0]
    if hub and unit["fisheye"].rpartition(".")[0] == hub:
        return hub + "."
    return ""


def wired_tracker(unit):
    """Read a unique wired tracker under this Sense's hub, never a receiver."""
    prefix = _hub(unit)
    if not prefix:
        return None
    code = None
    for device in USB.glob(prefix + "*"):
        if ":" in device.name:
            continue
        try:
            if ((device / "idVendor").read_text().strip() != "28de" or
                    (device / "idProduct").read_text().strip() != "2300"):
                continue
            serial = (device / "serial").read_text().strip()
        except FileNotFoundError:
            continue
        if code is not None or not TRACKER_ID.fullmatch(serial):
            return None
        code = serial
    return code


def _valid_pair(units, codes):
    left, right = (_hub(units[side]) for side in SIDES)
    return (not left.startswith(right) and not right.startswith(left)
            and all(codes.values()) and len(set(codes.values())) == 2)


def wired_trackers(units):
    codes = {side: wired_tracker(units[side]) for side in SIDES}
    return codes if _valid_pair(units, codes) else None


def wait_for_trackers(timeout=6):
    """Wait on the host before Docker snapshots the available USB nodes."""
    if not CONFIG.is_file():
        return
    deadline = time.monotonic() + timeout
    announced = False
    while time.monotonic() < deadline:
        try:
            if wired_trackers(load_pair()):
                return
        except ValueError:
            # The cameras and serial ports may still be enumerating too.
            # The binding command validates the final configuration again.
            pass
        if not announced:
            console.print("正在等待左右定位器连接……", style="bright_blue")
            announced = True
        time.sleep(0.2)


def identify():
    devices = scan()
    for key, matches in devices.items():
        if len(matches) != 1:
            raise ValueError(f"需要一个 {key} 设备（{DEVICES[key]}），检测到 {len(matches)} 个。")
    unit = {key: next(iter(matches)) for key, matches in devices.items()}
    unit["camera"] = devices["depth"][unit["depth"]]
    if not re.fullmatch("[0-9]+", unit["camera"]):
        raise ValueError("无法读取 D405 数字序列号。")
    return unit


def check_single():
    if any(len(matches) > 1 for matches in scan().values()):
        raise typer.BadParameter("检测到多台设备，请只连接一台 Sense 或使用 --multi。")


def pair():
    units = {}
    console.print("请使用电脑上的两个独立 USB 口，每次只连接一台 Sense。")
    for step, side in enumerate(SIDES, 1):
        section(f"{step}/3  ·  {SIDE[side]} Sense")
        console.print("请只连接左手 Sense。" if step == 1 else
                      "请拔下左手 Sense，将右手 Sense 接入另一个 USB 口。")
        while True:
            prompt("设备就绪后，按回车扫描。 ")
            try:
                unit = identify()
                if step == 2 and any(unit[key] == units["left"][key] for key in unit):
                    raise ValueError("两台设备的 USB 端口和相机序列号必须不同。")
                console.print(f"已识别 D405，USB 序列号 {unit['camera']}", style="green")
                if not confirm_fisheye(side, unit["fisheye"]):
                    console.print("已取消绑定，未做更改。")
                    raise typer.Abort()
            except ValueError as exc:
                console.print(str(exc), style="yellow")
                if not confirm("是否重试？"):
                    raise typer.Abort() from None
            else:
                units[side] = unit
                console.print(f"{SIDE[side]}鱼眼相机已确认。", style="green")
                break
    return units


def render_rules(units):
    lines = [(ROOT / "scripts/devices/70-pika-sense.rules").read_text().rstrip(), "", "# Sense aliases"]
    for number, name in enumerate(("single",) if "single" in units else SIDES, 50):
        unit = units[name]
        for key, selector, alias in (
            ("serial", 'SUBSYSTEM=="tty", KERNEL=="ttyUSB*"', "ttyUSB"),
            ("fisheye", 'SUBSYSTEM=="video4linux", ATTR{index}=="0"', "video"),
        ):
            vendor, product = DEVICES[key].split(":")
            port = f', KERNELS=="{unit[key]}"' if unit else ""
            lines.append(f'{selector}{port}, ATTRS{{idVendor}}=="{vendor}", ATTRS{{idProduct}}=="{product}", '
                         f'SYMLINK+="{alias}{number}", TAG+="uaccess"')
    return "\n".join(lines) + "\n"


def save(config):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=CONFIG.parent) as tmp:
        path = Path(tmp) / CONFIG.name
        path.write_text(yaml.safe_dump(config, sort_keys=False))
        path.replace(CONFIG)


def bind(single, multi):
    section("Pika Sense  ·  USB 绑定")
    if not single and not multi:
        console.print("  1   单台 Sense\n  2   双台 Sense（左手和右手）")
        choice = prompt("请输入设备数量（1 或 2） ").strip()
        if choice not in ("1", "2"):
            raise typer.BadParameter("请输入 1 或 2。")
        multi = choice == "2"
    if not multi:
        check_single()
        console.print("单台模式一次只使用一台 Sense，可在配置后连接。")
    units = pair() if multi else {"single": {}}
    section("3/3  ·  设备绑定信息" if multi else "设备绑定信息")
    table = Table(box=None, pad_edge=False, padding=(0, 2), header_style="bold cyan")
    for heading in ("Sense", "串口", "鱼眼相机", "D405 USB 序列号"):
        table.add_column(heading)
    for number, (name, unit) in enumerate(units.items(), 50):
        ports = [f" ({unit[key]})" if unit else "" for key in ("serial", "fisheye")]
        table.add_row(SIDE[name], f"ttyUSB{number}{ports[0]}", f"video{number}{ports[1]}",
                      unit.get("camera", "自动识别"))
    console.print(table)
    rules = render_rules(units)
    changed = not RULES.exists() or RULES.read_text() != rules
    if changed:
        console.print(f"\n将写入 {RULES} 并重新加载 udev（需要 sudo）。")
    else:
        console.print("\nUSB 规则已匹配，无需 sudo。")
    if changed:
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / RULES.name
            source.write_text(rules)
            subprocess.run(["sudo", "install", "-m", "0644", source, RULES], check=True)
            subprocess.run(["sudo", "udevadm", "control", "--reload-rules"], check=True)
    save(units)
    console.print("USB 绑定已自动保存到 configs/devices.yaml。", style="bold green")
    if multi:
        console.print("请分别检查左右手 Sense 的 USB 线，左右端口不要互换。")
    else:
        console.print("请检查 Sense 的 USB 线。")
    console.print("  已拔下的线：直接插回绑定时的 USB 口。" if multi else "  未连接：插上 USB 线。")
    if changed:
        console.print("  还插着的线：拔下，再插回原 USB 口，让新规则生效。", style="bright_yellow")
        console.print("如果使用独立的无线接收器，也请将它从 USB 口拔下再插回。")
    else:
        console.print("  已插好的线：USB 规则未变，无需拔插。")
    if multi:
        console.print("接好两个 Pika Sense 后，请运行 uv run pika trackers 绑定左右定位器。", style="bright_yellow")


def load_pair():
    if not CONFIG.is_file():
        raise ValueError("请先运行 uv run pika bind --multi。")
    try:
        units = yaml.safe_load(CONFIG.read_text())
    except yaml.YAMLError as exc:
        raise ValueError("configs/devices.yaml 格式无效。请运行 uv run pika bind --multi。") from exc
    if (not isinstance(units, dict) or set(units) != set(SIDES)
            or not all(isinstance(units[side], dict) for side in SIDES)):
        raise ValueError("缺少双台绑定。请运行 uv run pika bind --multi。")
    devices = scan()
    for side in SIDES:
        unit = units[side]
        if (not all(isinstance(unit.get(key), str) and unit[key] in devices[key] for key in DEVICES)
                or not re.fullmatch("[0-9]+", str(unit.get("camera")))
                or devices["depth"][unit["depth"]] != unit["camera"]):
            raise ValueError(f"请将{SIDE[side]} Sense 接回原端口，或运行 uv run pika bind --multi。")
    if any(units["left"][key] == units["right"][key] for key in (*DEVICES, "camera")):
        raise ValueError("设备绑定重复。请运行 uv run pika bind --multi。")
    if not RULES.is_file() or RULES.read_text() != render_rules(units):
        raise ValueError("USB 规则与当前绑定不符。请运行 uv run pika bind --multi。")
    return units



def use_trackers(units):
    left, right = (units[side].get("tracker") for side in SIDES)
    if left == right or not all(isinstance(code, str) and TRACKER_ID.fullmatch(code)
                                for code in (left, right)):
        raise ValueError("请运行 uv run pika trackers 绑定有效编号。")
    os.environ.update(pika_L_code=left, pika_R_code=right)
