"""Validate the five arguments of the official data synchronization launch file."""
import math
import re
from pathlib import Path

import yaml

from ..common.host import ROOT

CONFIG = ROOT / "configs/sync.yaml"
FIELDS = ("project", "type", "datasetDir", "episodeIndex", "timeDiffLimit")


def load():
    cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    if not isinstance(cfg, dict) or set(cfg) != set(FIELDS):
        raise ValueError(f"请检查 {CONFIG.name} 的字段：{', '.join(FIELDS)}")
    if cfg["project"] != "data_tools" or cfg["type"] not in ("single_pika", "multi_pika"):
        raise ValueError("project 须为 data_tools，type 须为 single_pika 或 multi_pika。")
    index = cfg["episodeIndex"]
    if type(index) is not int or not -1 <= index <= 2147483647:
        raise ValueError("episodeIndex 须为 -1 或非负的 32 位整数。")
    limit = cfg["timeDiffLimit"]
    if type(limit) not in (int, float) or not math.isfinite(limit) or limit < 0:
        raise ValueError("timeDiffLimit 须为非负秒数。")
    cfg["timeDiffLimit"] = float(limit)
    name = cfg["datasetDir"]
    if not isinstance(name, str) or not name.strip():
        raise ValueError("请在 configs/sync.yaml 中填写任务目录 datasetDir。")
    session = (ROOT / Path(name).expanduser()).resolve()
    if not session.is_dir() or not re.fullmatch(r"[\w./-]+", str(session)):
        raise ValueError(f"任务目录不存在或路径包含不支持的字符：{session}")
    if index == -1:
        episodes = [p for p in session.iterdir() if re.fullmatch(r"episode[0-9]+", p.name)]
    else:
        episodes = [session / f"episode{index}"]
    if not episodes:
        raise ValueError(f"{session} 下未找到 episode，请将 datasetDir 指向采集任务目录。")
    for episode in episodes:
        if not episode.is_dir() or episode.is_symlink():
            raise ValueError(f"无效的 episode 目录：{episode}")
    cfg["datasetDir"] = str(session)
    return cfg


def launch_args(cfg):
    return [f"{key}:={cfg[key]}" for key in FIELDS]
