"""Shared synchronized pose and gripper streams for IK and LeRobot."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

POSE_FIELDS = ("x", "y", "z", "roll", "pitch", "yaw")


def sync_files(directory: Path) -> list[Path]:
    sync = directory / "sync.txt"
    if not sync.is_file():
        raise ValueError(f"缺少 {sync}，请先完成双 Pika Sense 数据同步。")
    names = sync.read_text(encoding="utf-8").splitlines()
    if any(not name.strip() for name in names):
        raise ValueError(f"{sync} 存在空行，无法保证逐帧对齐")
    files = []
    for line in names:
        name = line.strip()
        if Path(name).name != name or not (directory / name).is_file():
            raise ValueError(f"{sync} 索引对应的文件不存在或文件名无效：{name}")
        files.append(directory / name)
    return files


def read_arm(poses: list[Path], grippers: list[Path]) -> np.ndarray:
    values = np.empty((len(poses), 7), dtype=np.float32)
    for i, (pose_file, gripper_file) in enumerate(zip(poses, grippers, strict=True)):
        pose = json.loads(pose_file.read_text(encoding="utf-8"))
        gripper = json.loads(gripper_file.read_text(encoding="utf-8"))
        values[i, :6] = [pose[key] for key in POSE_FIELDS]
        values[i, 6] = gripper["distance"]
        if not np.isfinite(values[i]).all():
            raise ValueError(f"位姿或开口含非有限值：{pose_file}, {gripper_file}")

    return values
