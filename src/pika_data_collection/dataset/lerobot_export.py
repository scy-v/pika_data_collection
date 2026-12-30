"""Export synchronized dual Pika Sense episodes as local LeRobot v3.0 data."""
from __future__ import annotations

import json
import sys
import time
import warnings
from contextlib import contextmanager
from pathlib import Path
from threading import Event, Thread

import numpy as np
from PIL import Image
from rich.console import Console

if __package__:
    from .sync_data import POSE_FIELDS, read_arm, sync_files
else:  # The isolated LeRobot interpreter starts this file as a script.
    from sync_data import POSE_FIELDS, read_arm, sync_files


SIDES = ("l", "r")
WRIST_KEYS = {"l": "left_wrist_image", "r": "right_wrist_image"}
RGB_CAMERAS = {"depth": "pikaDepthCamera", "fisheye": "pikaFisheyeCamera"}
ACTION_NAMES = [f"pika_{s}.{field}" for s in SIDES for field in (*POSE_FIELDS, "gripper")]
STATE_NAMES = ACTION_NAMES + [f"pika_r_in_l.{field}" for field in POSE_FIELDS]


def rpy_to_matrix(rpy: np.ndarray) -> np.ndarray:
    """与 ROS getRPY 一致，旋转矩阵为 Rz(yaw) @ Ry(pitch) @ Rx(roll)。"""
    rpy = np.asarray(rpy, dtype=np.float64)
    sr, sp, sy = np.sin(rpy).T
    cr, cp, cy = np.cos(rpy).T
    return np.array([
        [cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr],
        [sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr],
        [-sp, cp * sr, cp * cr],
    ]).transpose(2, 0, 1)


def right_in_left(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    """逐帧计算 inv(T_world_left) @ T_world_right，返回 XYZ/RPY。"""
    world_to_left = rpy_to_matrix(left[:, 3:6]).transpose(0, 2, 1)
    xyz = (world_to_left @ (right[:, :3] - left[:, :3])[..., None])[..., 0]
    rot = world_to_left @ rpy_to_matrix(right[:, 3:6])
    cos_pitch = np.hypot(rot[:, 0, 0], rot[:, 1, 0])
    roll = np.arctan2(rot[:, 2, 1], rot[:, 2, 2])
    pitch = np.arctan2(-rot[:, 2, 0], cos_pitch)
    yaw = np.arctan2(rot[:, 1, 0], rot[:, 0, 0])
    # 俯仰角为 ±π/2 时，固定 yaw 为零，用 roll 表示剩余旋转。
    singular = cos_pitch < 1e-7
    roll[singular] = np.arctan2(-rot[singular, 1, 2], rot[singular, 1, 1])
    yaw[singular] = 0
    return np.column_stack((xyz, roll, pitch, yaw)).astype(np.float32)


def binarize_gripper(widths: np.ndarray) -> np.ndarray:
    """逐帧判断开口，小于 50 mm 为闭合（1），否则为张开（0）。"""
    return (widths < 0.050).astype(np.float32)


def build_actions(states: np.ndarray) -> np.ndarray:
    actions = states[1:, :len(ACTION_NAMES)].copy()
    for column in (6, 13):
        actions[:, column] = binarize_gripper(states[:, column])[1:]
    return actions


def read_episode(episode: Path, task: str | None, rgb_camera: str = "depth"):
    poses = [sync_files(episode / "localization/pose" / f"pika_{s}") for s in SIDES]
    grippers = [sync_files(episode / "gripper/encoder" / f"pika_{s}") for s in SIDES]
    camera = RGB_CAMERAS[rgb_camera]
    images = {
        WRIST_KEYS[s]: sync_files(episode / "camera/color" / f"{camera}_{s}")
        for s in SIDES
    }
    lengths = [len(files) for files in (*poses, *grippers, *images.values())]
    if len(set(lengths)) != 1 or lengths[0] < 2:
        raise ValueError(f"{episode} 各路须等长且至少两帧，左右位姿、夹爪、RGB 帧数为 {lengths}")

    if task is None:
        instructions = json.loads((episode / "instructions.json").read_text(encoding="utf-8"))
        tasks = instructions.get("instructions")
        if not tasks or not isinstance(tasks, list):
            raise ValueError(f"{episode} 缺少任务指令，请在 lerobot.yaml 中指定 task")
        task = tasks[0]
    if not isinstance(task, str) or task.strip().lower() in ("", "null"):
        raise ValueError(f"{episode} 任务指令无效，请在 lerobot.yaml 中指定 task")

    left, right = [read_arm(p, g) for p, g in zip(poses, grippers)]
    states = np.column_stack((left, right, right_in_left(left, right)))
    return states, images, task.strip()


def create_dataset(output: Path, fps: int, images: dict[str, list[Path]], rgb_camera: str):
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    features = {
        key: {"dtype": "float32", "shape": (len(names),), "names": names}
        for key, names in (("observation.state", STATE_NAMES), ("action", ACTION_NAMES))
    }
    for key, paths in images.items():
        with Image.open(paths[0]) as image:
            features[key] = {
                "dtype": "video",
                "shape": (image.height, image.width, 3),
                "names": ["height", "width", "channel"],
            }
    dataset = LeRobotDataset.create(
        repo_id=output.name, root=output, robot_type="pika", fps=fps,
        features=features, use_videos=True, video_backend="pyav",
    )
    # 两种相机共用腕部字段名，保存来源供续转时校验。
    dataset.meta.info["rgb_camera"] = rgb_camera
    return dataset


def resume_dataset(output: Path, fps: int, rgb_camera: str):
    from lerobot.datasets.lerobot_dataset import LeRobotDataset, LeRobotDatasetMetadata

    meta = output / "meta"
    if output.is_symlink() or not (meta / "info.json").is_file():
        raise ValueError(f"输出目录缺少有效的 LeRobot 元数据：{output}")
    info = json.loads((meta / "info.json").read_text(encoding="utf-8"))
    if info.get("robot_type") != "pika" or info.get("codebase_version") != "v3.0":
        raise ValueError(f"只能续转 PIKA v3.0 数据集：{output}")
    if info["fps"] != fps or info.get("rgb_camera") != rgb_camera:
        raise ValueError("续转时 fps 和 rgbCamera 必须与已有数据集一致")
    for key, names in (("observation.state", STATE_NAMES), ("action", ACTION_NAMES)):
        feature = info["features"][key]
        if feature["shape"] != [len(names)] or feature["names"] != names:
            raise ValueError(f"已有数据集的 {key} 维度或字段不匹配，请指定新输出目录")
    if not all((meta / name).is_file() for name in ("stats.json", "tasks.parquet")) or not any(
        (meta / "episodes").glob("chunk-*/*.parquet")
    ):
        raise ValueError(f"输出目录缺少完整的 LeRobot 元数据：{output}")

    # v3.0 的多条轨迹可以共用同一个数据或视频文件。
    metadata = LeRobotDatasetMetadata(repo_id=output.name, root=output)
    if set(metadata.video_keys) != set(WRIST_KEYS.values()):
        raise ValueError("已有数据集的左右腕图像字段不匹配")
    indices = range(metadata.total_episodes)
    if list(metadata.episodes["episode_index"]) != list(indices):
        raise ValueError("episode 编号不连续或与总数不符")
    data_paths = {output / metadata.get_data_file_path(i) for i in indices}
    video_paths = {output / metadata.get_video_file_path(i, key) for i in indices for key in metadata.video_keys}
    if data_paths != set((output / "data").rglob("*.parquet")) or video_paths != set(output.rglob("*.mp4")):
        raise ValueError("数据或视频文件与元数据不符，请检查未完成的 episode")
    dataset = LeRobotDataset(repo_id=output.name, root=output, video_backend="pyav")
    if len(dataset.hf_dataset) != metadata.total_frames:
        raise ValueError("已有数据集的实际帧数与元数据不符")
    return dataset


console = Console(highlight=False, markup=False)
ROOT = Path(__file__).resolve().parents[3]


def display_path(path):
    return path.relative_to(ROOT) if path.is_relative_to(ROOT) else path


@contextmanager
def stage(label):
    """Keep both interactive terminals and redirected logs alive during blocking calls."""
    console.print(label, style="bright_cyan")
    started = time.monotonic()
    finished = Event()

    def report():
        while not finished.wait(10):
            console.print(f"{label}  已用 {time.monotonic() - started:.0f} 秒", style="bright_yellow")

    worker = Thread(target=report, daemon=True)
    worker.start()
    try:
        yield
    finally:
        finished.set()
        worker.join()


def convert(cfg):
    source, output = Path(cfg["datasetDir"]), Path(cfg["outputDir"])
    fps, camera = cfg["fps"], cfg["rgbCamera"]
    single = (source / "localization/pose").is_dir()
    episodes = [source] if single else sorted(
        (p for p in source.glob("episode*") if p.is_dir() and p.name[7:].isdigit()),
        key=lambda p: int(p.name[7:]),
    )
    if not episodes:
        raise ValueError(f"未找到 episode：{source}")
    console.print("转换 LeRobot v3.0", style="bold bright_cyan")
    console.print(f"输入目录  {display_path(source)}")
    console.print(f"输出目录  {display_path(output)}")
    console.print(f"图像来源  {'D405 彩色图' if camera == 'depth' else '鱼眼彩色图'}，{fps} FPS")
    with stage("正在加载 LeRobot…"):
        from lerobot.datasets.lerobot_dataset import CODEBASE_VERSION
        if CODEBASE_VERSION != "v3.0":
            raise RuntimeError(f"需要 LeRobot v3.0，当前为 {CODEBASE_VERSION}")

    dataset = None
    try:
        if output.exists():
            with stage("正在检查已有数据集…"):
                dataset = resume_dataset(output, fps, camera)
            start = dataset.meta.total_episodes
            if single:
                if source.name != f"episode{start}":
                    raise ValueError(f"已有 {start} 条，只能追加 episode{start}。")
            else:
                if start > len(episodes) or any(p.name != f"episode{i}" for i, p in enumerate(episodes)):
                    raise ValueError("续转需要包含已转换部分且从 episode0 连续编号的原始目录。")
                episodes = episodes[start:]
            if not episodes:
                console.print(f"已转换全部 {start} 条，无需重复处理。", style="bold bright_green")
                return
            console.print(f"已有 {start} 条，从 episode{start} 继续。", style="bright_green")

        for i, episode in enumerate(episodes, 1):
            console.print(f"第 {i}/{len(episodes)} 条  {episode.name}", style="bold bright_cyan")
            with stage("正在检查同步索引并读取位姿和夹爪数据…"):
                states, images, task = read_episode(episode, cfg["task"], camera)
                actions = build_actions(states)
            console.print(f"任务描述  {task}")
            if dataset is None:
                with stage("正在创建数据集…"):
                    dataset = create_dataset(output, fps, images, camera)
            with stage("正在写入双手图像和动作…"):
                for t, action in enumerate(actions):
                    frame = {"observation.state": states[t], "action": action, "task": task}
                    for key, paths in images.items():
                        with Image.open(paths[t]) as image:
                            frame[key] = np.asarray(image.convert("RGB"))
                    dataset.add_frame(frame)
                    if (t + 1) * 4 // len(actions) != t * 4 // len(actions):
                        console.print(f"  已写入 {t+1}/{len(actions)} 帧")
            with stage("正在编码左右手视频并保存数据…"):
                dataset.save_episode(parallel_encoding=False)
            console.print(f"{episode.name}  {len(states)} 组同步数据，{len(actions)} 条样本",
                          style="bold bright_green")
    finally:
        if dataset is not None:
            with stage("正在关闭数据集并整理元数据…"):
                dataset.finalize()
    console.print(f"转换完成，本次新增 {len(episodes)} 条记录。", style="bold bright_green")


if __name__ == "__main__":
    warnings.filterwarnings("ignore", message="Cannot enable progress bars:.*", module="datasets.utils.tqdm")
    try:
        convert(json.loads(sys.argv[1]))
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as exc:
        console.print(f"转换失败：{exc}", style="bold bright_red")
        sys.exit(1)
