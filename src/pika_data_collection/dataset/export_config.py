"""Resolve the inputs before starting the separate LeRobot environment."""
from pathlib import Path

import yaml

from ..common.host import ROOT

CONFIG = ROOT / "configs/lerobot.yaml"


def load():
    cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    if not isinstance(cfg, dict) or set(cfg) != {"datasetDir", "outputDir", "fps", "rgbCamera", "task"}:
        raise ValueError("请检查 lerobot.yaml 的 datasetDir、outputDir、fps、rgbCamera 和 task。")
    if not isinstance(cfg["datasetDir"], str) or not cfg["datasetDir"].strip():
        raise ValueError("请在 configs/lerobot.yaml 中填写 datasetDir。")
    for key in ("outputDir", "task"):
        value = cfg[key]
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f"{key} 须为非空文本或 null。")
    if type(cfg["fps"]) is not int or cfg["fps"] <= 0:
        raise ValueError("fps 须为正整数。")
    if cfg["rgbCamera"] not in ("depth", "fisheye"):
        raise ValueError("rgbCamera 须为 depth 或 fisheye。")
    source = (ROOT / Path(cfg["datasetDir"]).expanduser()).resolve()
    if not source.is_dir():
        raise ValueError(f"configs/lerobot.yaml 中的 datasetDir 不是有效目录：{source}")
    single = (source / "localization/pose").is_dir()
    task_dir = source.parent if single else source
    output = (ROOT / Path(cfg["outputDir"]).expanduser() if cfg["outputDir"] is not None
              else ROOT / "data/lerobot" / f"{task_dir.name}_{cfg['rgbCamera']}")
    if output.is_symlink() or output.resolve() == task_dir or task_dir in output.resolve().parents:
        raise ValueError("请将 outputDir 设为原始任务目录之外的独立目录。")
    return dict(cfg, datasetDir=str(source), outputDir=str(output.resolve()))
