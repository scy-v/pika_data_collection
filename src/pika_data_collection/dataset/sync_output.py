"""Show synchronization progress without roslaunch's parameter dump."""
import re
import subprocess
from pathlib import Path

from ..common.host import ROOT
from ..common.ui import console

LOG = ROOT / ".ros/sync.log"
ANSI = re.compile(r"\x1b\[[0-9;]*m")
ERROR = re.compile(r"\berror\b|exception|failed|has no data|process has died|exit code|"
                   r"terminate called|what\(\)|permission denied|no such file", re.I)


def summarize(lines, index):
    episode = index
    raw = None
    total = 0
    done = clean = False
    errors = []
    for text in lines:
        line = ANSI.sub("", text).strip()
        match = re.fullmatch(r"episode(\d+) processing", line)
        if match:
            episode = int(match[1])
            raw = None
        elif re.fullmatch(r"allTimeSeries:\s*\d+", line):
            raw = int(line.split(":")[1])
        elif re.fullmatch(r"sync frame num:\s*\d+", line):
            frames = int(line.split(":")[1])
            if episode < 0 or raw is None:
                errors.append("无法识别同步节点输出的记录编号或原始数据量。")
                continue
            console.print(f"episode{episode}", style="bold bright_cyan")
            console.print(f"  原始数据  {raw} 条")
            console.print(f"  同步结果  {frames} 帧", style="bright_green" if frames else "bright_red")
            if frames == 0:
                errors.append(f"episode{episode} 未匹配到同步帧。")
            total += 1
        elif line == "Done":
            done = True
        elif line == "process has finished cleanly":
            clean = True
        elif ERROR.search(line):
            errors.append(line)
        elif "[WARN" in line:
            console.print(line, style="bright_yellow")
    # roslaunch may exit with status 0 even if its required node crashed.
    if not (done and clean and total) and not errors:
        errors.append("未确认同步节点正常完成。")
    return total, errors


def run(command, cfg):
    LOG.parent.mkdir(exist_ok=True)
    console.print("开始数据同步", style="bold bright_cyan")
    console.print(f"任务目录  {Path(cfg['datasetDir']).name}")
    with LOG.open("w", encoding="utf-8") as log, subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace"
    ) as proc:
        def output():
            for line in proc.stdout:
                log.write(line)
                yield line

        total, errors = summarize(output(), cfg["episodeIndex"])
        status = proc.wait()
    if status or errors:
        if status:
            errors.append(f"roslaunch 退出码为 {status}。")
        for error in errors:
            console.print(error, style="bright_red")
        console.print(f"同步未完成，完整日志见 {LOG}", style="bold bright_red")
        return 1
    console.print(f"同步完成，共 {total} 条", style="bold bright_green")
    return 0
