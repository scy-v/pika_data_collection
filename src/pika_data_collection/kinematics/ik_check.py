"""Read one synchronized episode, evaluate a fixed registration and export a diagnostic trajectory."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from threading import Event
import time
from xml.etree import ElementTree

import numpy as np
import yaml
from rich.progress import BarColumn, Progress, TextColumn

from .solver import DualArm, SIDES, pose7, transform
from ..dataset.sync_data import read_arm, sync_files
from ..visualization.studio import Studio
from ..common.ui import console

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "configs/kinematics.yaml"
CALIBRATE_CONFIG = ROOT / "configs/calibrate.yaml"


def load(path=CONFIG):
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    fields = ("urdf", "datasetDir", "visualize", "record_video", "save_result", "reference", "xyz", "rpy")
    if isinstance(config, dict):
        config.setdefault("record_video", False)
        config.setdefault("save_result", False)
    if not isinstance(config, dict) or set(config) != set(fields):
        raise ValueError(f"请检查 {path.name} 的字段：{', '.join(fields)}")
    for field in ("visualize", "record_video", "save_result"):
        if not isinstance(config[field], bool):
            raise ValueError(f"{field} 须为 true 或 false。")
    for field in ("urdf", "reference", "datasetDir"):
        if not isinstance(config[field], str) or not config[field].strip():
            raise ValueError(f"{field} 须为非空字符串。")
    for field in ("xyz", "rpy"):
        vector = config[field]
        if (
            not isinstance(vector, list)
            or len(vector) != 3
            or not all(type(n) in (int, float) and np.isfinite(float(n)) for n in vector)
        ):
            raise ValueError(f"{field} 须填写三个有限数值。")
    urdf = Path(config["urdf"])
    if urdf.is_absolute() or not (ROOT / urdf).resolve().is_relative_to(ROOT):
        raise ValueError("urdf 须填写仓库内的相对路径。")
    if urdf.suffix.lower() != ".urdf" or not (ROOT / urdf).is_file():
        raise ValueError(f"找不到 URDF 文件：{urdf}")
    config["urdf"] = (ROOT / urdf).resolve()
    try:
        links = ElementTree.parse(config["urdf"]).getroot().findall("link")
    except ElementTree.ParseError as exc:
        raise ValueError(f"无法解析 URDF 文件 {urdf}：{exc}") from exc
    if not any(link.get("name") == config["reference"] for link in links):
        raise ValueError(f"URDF {urdf} 中找不到参考 link：{config['reference']}")
    calibration = yaml.safe_load(CALIBRATE_CONFIG.read_text(encoding="utf-8"))
    angle = calibration.get("table_edge_angle_deg") if isinstance(calibration, dict) else None
    if type(angle) not in (float, int) or not -90 <= angle < 90:
        raise ValueError("请先校准或在 configs/calibrate.yaml 中填写 table_edge_angle_deg，范围 [-90, 90)。")
    config["table_edge_angle_deg"] = angle
    episode = (ROOT / Path(config["datasetDir"]).expanduser()).resolve()
    if not episode.is_dir():
        raise ValueError(f"目录不存在：{episode}")
    if not (episode / "localization/pose").is_dir():
        folders = [p for p in episode.glob("episode[0-9]*") if p.is_dir() and p.name[7:].isdigit()]
        if len(folders) != 1:
            raise ValueError("请将 datasetDir 指向单个已同步的 episode 目录。")
        episode = folders[0]
    config["datasetDir"] = episode
    return config


def read_sync(episode):
    streams = [
        (sync_files(episode / "localization/pose" / side), sync_files(episode / "gripper/encoder" / side))
        for side in ("pika_l", "pika_r")
    ]
    lengths = [len(files) for pair in streams for files in pair]
    if not lengths[0] or len(set(lengths)) != 1:
        raise ValueError(f"左右位姿和夹爪的同步帧数须一致且非空，当前为 {lengths}。")
    states = np.stack([read_arm(*pair) for pair in streams], axis=1)
    stamps = np.array([[float(file.stem) for file in files] for pair in streams for files in pair]).T
    if not np.isfinite(stamps).all() or np.any(np.diff(stamps, axis=0) <= 0):
        raise ValueError("同步索引中的时间戳须严格递增。")
    # sync.txt groups samples but does not resample them. Estimate the playback rate
    # from the two pose streams, keeping all four original clocks in the export.
    dt = np.diff(stamps[:, [0, 2]], axis=0)
    fps = max(1, round(1 / float(np.median(dt)))) if len(dt) else 30
    return states, stamps, fps


def check_path(robot, world, states, fps, progress=None):
    """The desired TCP is the recorded grasp frame, not the tracker's body or tool0."""
    prior = robot.initial_guess()
    prior_ok = [False, False]
    frames = []
    for number, state in enumerate(states):
        targets = [world * transform(s[:3], s[3:6]) for s in state]
        q, solutions, clipped = robot.solve_pair(prior, targets, state[:, 6])
        reasons = []
        frame = {"q": q.tolist(), "clipped": clipped}
        for i, (arm, result, target) in enumerate(zip(robot.arms, solutions, targets, strict=True)):
            issue = "" if result.ok else "未找到达标的逆解"
            if result.ok and prior_ok[i]:
                speed = np.abs(q[arm.indices] - prior[arm.indices]) * fps
                if np.any(speed > arm.velocity + 1e-8):
                    issue = f"J{int(np.argmax(speed / arm.velocity)) + 1} 相邻帧速度超限"
            if issue:
                reasons.append(("左臂", "右臂")[i] + issue)
            frame[arm.side] = dict(
                target=pose7(target), ok=result.ok, mm=result.mm, deg=result.deg, reason=issue
            )
        # A failed IK candidate is for diagnosis only, never a successful arm pose.
        pair = robot.collision(q) if all(result.ok for result in solutions) else None
        if pair:
            reasons.append(f"模型碰撞：{pair[0]} / {pair[1]}")
        frame.update(collision=bool(pair), valid=not reasons, reason="；".join(reasons))
        frames.append(frame)
        for i, arm in enumerate(robot.arms):
            prior_ok[i] = solutions[i].ok
            if prior_ok[i]:
                prior[arm.indices] = q[arm.indices]
        if progress:
            progress(number + 1)
    return frames


def save_result(path, snapshot, states, stamps):
    """Store the diagnostic candidates separately from valid arm configurations."""
    frames = snapshot["frames"]
    valid = np.array([frame["valid"] for frame in frames])
    candidates = np.array([frame["q"] for frame in frames])
    arm_columns = [i for i, name in enumerate(snapshot["joints"]) if "_pika_finger_" not in name]
    angles = candidates[:, arm_columns].copy()
    angles[~valid] = np.nan

    def both(field):
        return np.array([[frame[side][field] for side in SIDES] for frame in frames])

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        np.savez_compressed(
            stream,
            joint_names=np.array(snapshot["joints"])[arm_columns],
            q=angles,
            valid=valid,
            preview_names=snapshot["joints"],
            preview_q=candidates,
            target_xyz_xyzw=both("target"),
            ik_ok=both("ok"),
            error_mm=both("mm"),
            error_deg=both("deg"),
            collision=[f["collision"] for f in frames],
            reason=[f["reason"] for f in frames],
            widths_m=states[:, :, 6],
            clipped=[f["clipped"] for f in frames],
            source_timestamps=stamps,
            fps=snapshot["fps"],
            reference=snapshot["reference"],
            xyz_cm=snapshot["xyz"],
            rpy_deg=snapshot["rpy"],
            world_xyz_xyzw=snapshot["world"],
            anchor_xyz_xyzw=snapshot["anchor"],
            reference_xyz_xyzw=snapshot["robotReference"],
            urdf=snapshot["urdf"],
            table_edge_angle_deg=snapshot["table_edge_angle_deg"],
            lateral_offset_m=snapshot["offset"],
            source=snapshot["source"],
        )


def run(cfg, studio, output=ROOT / "data/kinematics"):
    episode = cfg["datasetDir"]
    state = {k: cfg[k] for k in ("reference", "xyz", "rpy")}
    state.update(
        status="solving",
        urdf=str(cfg["urdf"].relative_to(ROOT)),
        table_edge_angle_deg=cfg["table_edge_angle_deg"],
        task=episode.parent.name,
        episode=episode.name,
        source=str(episode),
        progress=0,
        total=0,
    )
    if studio:
        studio.publish(state)
    console.print("\n── 操作空间运动学检查 ──", style="bold bright_green")
    console.print(f"{state['task']} / {state['episode']}", style="bold bright_cyan")
    console.print(f"桌沿参考系在 {state['reference']} 下的位姿")
    console.print(f"  XYZ  {state['xyz']} cm    RPY  {state['rpy']} °", style="bright_cyan")
    with console.status("读取同步帧，加载关节及碰撞模型…"):
        states, stamps, fps = read_sync(episode)
        robot = DualArm(cfg["urdf"])
        world, anchor, offset = robot.registration(
            cfg["reference"], cfg["xyz"], cfg["rpy"], states[0, :, :3],
            cfg["table_edge_angle_deg"],
        )
    state.update(
        total=len(states),
        fps=fps,
        world=pose7(world),
        joints=robot.joints,
        anchor=pose7(anchor),
        offset=offset,
        robotReference=pose7(robot.fixed_pose(cfg["reference"])),
    )
    console.print(
        f"桌沿角度 {cfg['table_edge_angle_deg']:+.4f}°    沿桌沿平移 {abs(offset) * 1000:.2f} mm，姿态不变。"
    )
    console.print(f"同步帧数  {len(states)}    回放频率  {fps} Hz")
    with Progress(
        TextColumn("[bold cyan]双臂逆解与自碰撞检查"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}"),
        console=console,
    ) as bar:
        task = bar.add_task("ik", total=len(states))
        last = 0

        def report(n):
            nonlocal last
            bar.update(task, completed=n)
            if studio and time.monotonic() - last >= 0.1:
                state.update(progress=n)
                studio.publish(state)
                last = time.monotonic()

        frames = check_path(robot, world, states, fps, report)
    state.update(status="done", progress=len(states), frames=frames)
    console.print("\n── 检查结果 ──", style="bold bright_green")
    for side, title in zip(SIDES, ("左臂", "右臂")):
        results = [f[side] for f in frames]
        count = sum(r["ok"] for r in results)
        console.print(
            f"{title}  IK 达标 {count}/{len(results)}    最大误差  "
            f"{max(r['mm'] for r in results):.4f} mm   {max(r['deg'] for r in results):.4f}°",
            style="bright_green" if count == len(results) else "bright_yellow",
        )
    bad = [i for i, f in enumerate(frames) if not f["valid"]]
    console.print(
        f"双臂通过 {len(frames) - len(bad)}/{len(frames)} 帧    "
        f"模型碰撞 {sum(f['collision'] for f in frames)} 帧",
        style="bold bright_green" if not bad else "bold bright_red",
    )
    for i in bad[:3]:
        console.print(f"  第 {i + 1} 帧  {frames[i]['reason']}", style="bright_yellow")
    clipped = np.sum([f["clipped"] for f in frames], axis=0)
    if clipped.any():
        console.print(
            f"夹爪开口超出行程  左手 {clipped[0]} 帧    右手 {clipped[1]} 帧\n"
            "模型按限位显示，原始开口已保留。",
            style="bright_yellow",
        )
    if cfg["save_result"]:
        dest = output / episode.parent.name / f"{episode.name}_{time.time_ns()}.npz"
        save_result(dest, state, states, stamps)
        display_path = dest.relative_to(ROOT) if dest.is_relative_to(ROOT) else dest
        console.print(f"已保存\n{display_path}", style="bright_cyan", soft_wrap=True)
    if studio:
        studio.publish(state)
    return 1 if bad else 0


def main():
    try:
        cfg = load()
        viewer = Studio("kinematics", urdf=cfg["urdf"], record_video=cfg["record_video"]) if cfg["visualize"] else nullcontext()
        with viewer as studio:
            try:
                code = run(cfg, studio)
            except (OSError, KeyError, ValueError, RuntimeError, TypeError, np.linalg.LinAlgError) as exc:
                if studio:
                    studio.publish(dict(status="error", message=str(exc)))
                raise
            if studio:
                console.print("按 Ctrl+C 关闭回放", style="#ffafaf")
                try:
                    Event().wait()
                except KeyboardInterrupt:
                    pass
            return code
    except KeyboardInterrupt:
        return 130
    except (
        OSError,
        KeyError,
        ValueError,
        RuntimeError,
        TypeError,
        OverflowError,
        np.linalg.LinAlgError,
        yaml.YAMLError,
    ) as exc:
        console.print(f"运动学检查未完成：{exc}", style="bold bright_red")
        return 2
