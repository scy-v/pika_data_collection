"""Check original Pika timestamps before synchronization, without changing files."""
import re
from decimal import Decimal
from pathlib import Path

from ..common.ui import console

GAP_PERIODS = Decimal("2.5")
# 夹爪串口以 100 Hz 轮询，一次可能解析多条消息，按轮询周期判断时间空档。
STREAMS = (
    ("camera/color/pikaDepthCamera", (".jpg", ".png"), 30),
    ("camera/color/pikaFisheyeCamera", (".jpg", ".png"), 30),
    ("camera/depth/pikaDepthCamera", (".png",), 30),
    ("localization/pose/pika", (".json",), 120),
    ("gripper/encoder/pika", (".json",), 100),
)


def check_stream(directory: Path, extensions: tuple, hz: int):
    times = []
    for file in directory.iterdir():
        if file.suffix not in extensions or not file.is_file():
            continue
        if not re.fullmatch(r"[0-9]+\.[0-9]+", file.stem):
            raise ValueError(f"无法识别时间戳：{file.name}")
        times.append(Decimal(file.stem))
    if len(times) < 2:
        raise ValueError(f"仅有 {len(times)} 帧，无法检查间隔")

    times.sort()
    gaps = []
    for start, end in zip(times, times[1:]):
        periods = (end - start) * hz
        if periods >= GAP_PERIODS:
            missing = int(periods + Decimal("0.5")) - 1
            gaps.append((start, end, missing))
    return gaps


def check_episode(episode: Path) -> bool:
    single = (episode / "localization/pose/pika").is_dir()
    sides = ("",) if single else ("_l", "_r")
    failures = []
    for prefix, extensions, hz in STREAMS:
        for side in sides:
            name = prefix + side
            try:
                gaps = check_stream(episode / name, extensions, hz)
            except (OSError, ValueError) as error:
                failures.append((name, str(error)))
                continue
            if gaps:
                limit = GAP_PERIODS * 1000 / hz
                details = [f"{len(gaps)} 处长间隔，阈值 {limit:.2f} ms"]
                for start, end, missing in gaps:
                    details.append(f"  {start} → {end}  {(end-start)*1000:.2f} ms，疑似缺 {missing} 帧")
                failures.append((name, "\n".join(details)))

    total = len(STREAMS) * len(sides)
    if not failures:
        console.print(f"  {episode.name}  {total} 路全部通过", style="bright_green")
        return True
    console.print(f"  {episode.name}  {len(failures)}/{total} 路异常", style="bold bright_red")
    for name, detail in failures:
        console.print(f"    {name}", style="bright_yellow")
        console.print(f"    {detail}")
    return False


def check_dataset(source: Path) -> bool:
    candidates = [source] if re.fullmatch(r"episode[0-9]+", source.name) else source.glob("episode*")
    episodes = sorted(
        (p for p in candidates if p.is_dir() and re.fullmatch(r"episode[0-9]+", p.name)),
        key=lambda p: int(p.name[7:]),
    )
    if not episodes:
        raise ValueError(f"未找到 episode，请检查数据目录：{source}")
    console.print("检查原始数据帧", style="bold bright_cyan")
    console.print(f"任务目录  {episodes[0].parent.name}", style="bold bright_cyan")
    passed = sum(check_episode(episode) for episode in episodes)
    failed = len(episodes) - passed
    console.print(f"共 {len(episodes)} 条，{passed} 条通过，{failed} 条异常",
                  style="bold bright_red" if failed else "bold bright_green")
    return not failed
