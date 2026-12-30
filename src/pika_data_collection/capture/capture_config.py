"""Read and validate the arguments to the vendor capture launch file."""
import math
import re
from datetime import datetime
from itertools import count
from pathlib import Path

import yaml

from ..common.host import ROOT

CONFIG = ROOT / "configs/capture.yaml"
FIELDS = ("project", "type", "useService", "episodeIndex", "datasetDir", "instructions",
          "hz", "timeout", "cropTime")
MAX_INDEX = 2147483647


def next_episode(session):
    if not session.is_dir():
        raise ValueError(f"resume 目录不存在或不是文件夹：{session}")
    highest = -1
    for entry in session.iterdir():
        match = re.fullmatch(r"episode([0-9]+)", entry.name)
        if match:
            # The official recorder removes the target before writing.
            if entry.is_symlink() or not entry.is_dir():
                raise ValueError(f"续采目录中存在异常条目：{entry}")
            highest = max(highest, int(match[1]))
    if highest < 0:
        raise ValueError(f"resume 未找到 episode 目录，请填写包含 episode0 等记录的任务目录：{session}")
    if highest >= MAX_INDEX:
        raise ValueError("已有 episode 编号超出可续采范围。")
    return highest + 1


def task_slug(instructions):
    task = next(iter(instructions), "")
    return re.sub(r"[^\w]+", "_", task.lower()).strip("_")[:55] or "untitled"


def create_session(cfg):
    """Reserve a fresh directory for all episodes of one recorder process."""
    slug = task_slug(cfg["instructions"])
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = Path(cfg["datasetDir"]) / f"{slug}_{timestamp}"
    for n in count():
        path = base if not n else base.with_name(f"{base.name}_{n}")
        try:
            path.mkdir(parents=True)
        except FileExistsError:
            continue
        return path


def check_directory():
    cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    name = cfg.get("checkDir") if isinstance(cfg, dict) else None
    if not isinstance(name, str) or not name.strip():
        raise ValueError("请在 configs/capture.yaml 中填写 checkDir。")
    path = (ROOT / Path(name).expanduser()).resolve()
    if not path.is_dir():
        raise ValueError(f"checkDir 目录不存在：{path}")
    return path


def load(index=None, directory=None, multi=None):
    cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    if isinstance(cfg, dict):
        cfg.pop("checkDir", None)
    if not isinstance(cfg, dict) or set(cfg) - {"camera_fps", "resume", "visualize"} != set(FIELDS):
        raise ValueError(f"请检查 {CONFIG.name} 的字段：{', '.join(FIELDS)}, camera_fps, resume, visualize")
    resume = cfg.pop("resume", None)
    if isinstance(resume, str) and resume.strip().lower() in ("none", "null"):
        resume = None
    if resume is not None:
        if not isinstance(resume, str) or not resume.strip():
            raise ValueError("resume 须为已有任务目录或 null。")
        if index is not None or directory is not None:
            raise ValueError("续采时由 resume 确定目录和编号，请勿另行指定。")
        cfg["datasetDir"] = resume
    if index is not None:
        cfg["episodeIndex"] = index
    if directory is not None:
        cfg["datasetDir"] = str(directory.expanduser().resolve())
    if multi is not None:
        cfg["type"] = "multi_pika" if multi else "single_pika"
    if cfg["project"] != "data_tools" or cfg["type"] not in ("single_pika", "multi_pika"):
        raise ValueError("project 须为 data_tools，type 须为 single_pika 或 multi_pika。")
    if type(cfg.get("visualize", True)) is not bool:
        raise ValueError("visualize 须为 true 或 false。")
    if type(cfg["useService"]) is not bool:
        raise ValueError("useService 须为 true 或 false。")
    for key, minimum in (("hz", -1), ("timeout", 0), ("camera_fps", 1)):
        if key in cfg and (type(cfg[key]) is not int or not minimum <= cfg[key] <= MAX_INDEX):
            raise ValueError(f"{key} 须为 {minimum} 到 {MAX_INDEX} 之间的整数。")
    crop = cfg["cropTime"]
    if type(crop) not in (int, float) or not 0 <= crop <= MAX_INDEX or not math.isfinite(crop):
        raise ValueError("cropTime 须为非负秒数。")
    cfg["cropTime"] = float(crop)
    items = cfg["instructions"]
    # The vendor splits the bracketed string on ASCII commas and quotes each token.
    if not isinstance(items, list) or any(
        not isinstance(x, str) or not x.strip() or re.search(r'[,\x00-\x1f"\\]|\$\(|:=', x)
        for x in items
    ):
        raise ValueError("instructions 须为文本列表，每项不能含英文逗号、双引号、反斜杠、换行、$( 或 :=。")
    if not isinstance(cfg["datasetDir"], str) or not cfg["datasetDir"].strip():
        raise ValueError("datasetDir 须为非空路径。")
    path = (ROOT / Path(cfg["datasetDir"]).expanduser()).resolve()
    # The recorder interpolates its output path into shell commands.
    if not re.fullmatch(r"[\w./-]+", str(path)):
        raise ValueError("数据路径仅允许字母、数字、下划线、点和连字符。")
    cfg["datasetDir"] = str(path)
    if resume is not None:
        cfg["resume"] = str(path)
        cfg["episodeIndex"] = next_episode(path)
    if type(cfg["episodeIndex"]) is not int or not 0 <= cfg["episodeIndex"] <= MAX_INDEX:
        raise ValueError(f"episodeIndex 必须是 0 到 {MAX_INDEX} 之间的整数。")
    return cfg


def launch_args(cfg):
    values = dict(cfg, instructions="[" + ",".join(cfg["instructions"]) + "]",
                  useService=str(cfg["useService"]).lower())
    return [f"{key}:={values[key]}" for key in FIELDS]
