"""Rerun layouts and local LeRobot playback. Run with the tools interpreter."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np
import rerun as rr
import rerun.blueprint as bp
from rich.console import Console

console = Console(markup=False, highlight=False, stderr=True)
CAMERAS = (("color", "D405 RGB"), ("fisheye", "Fisheye"), ("depth", "Depth"))
COLORS = [(70, 196, 255), (56, 215, 164), (168, 128, 255),
          (255, 158, 68), (253, 92, 134), (252, 211, 84)]


def layout(content, timeline, fps=None):
    return bp.Blueprint(content, bp.BlueprintPanel(expanded=False), bp.SelectionPanel(expanded=False),
                        bp.TimePanel(timeline=timeline, fps=fps, expanded=timeline == "frame"),
                        auto_views=False, auto_layout=False)


def image_view(path, title):
    return bp.Spatial2DView(origin=path, name=title)


def live_layout(sides):
    panels = [image_view(f"cameras/{side}/{key}", f"{side.title()}   /   {title}")
              for side in sides for key, title in CAMERAS]
    return layout(bp.Grid(*panels, grid_columns=3 if len(sides) == 2 else 2), "capture")


def log_sample(header, payload):
    side, kind = header["side"], header["kind"]
    rr.set_time("capture", timestamp=np.datetime64(header["time"], "ns"))
    if "values" in header:
        for field, value in header["values"].items():
            rr.log(f"sensors/{side}/{kind}/{field}", rr.Scalars(value))
        return
    path = f"cameras/{side}/{kind}"
    height, width, step = header["height"], header["width"], header["step"]
    encoding = header["encoding"].lower()
    if kind == "depth":
        dtype = np.dtype("f4" if encoding == "32fc1" else "u2").newbyteorder(">" if header["bigendian"] else "<")
        image = np.ndarray((height, width), dtype=dtype, buffer=payload, strides=(step, dtype.itemsize))
        frame = rr.DepthImage(image.astype(dtype.newbyteorder("="), copy=False), meter=1 if dtype.kind == "f" else 1000)
    else:
        model = {"mono8": "L", "8uc1": "L", "bgra8": "BGRA", "rgba8": "RGBA", "bgr8": "BGR"}.get(encoding, "RGB")
        row_bytes = width * len(model)
        if step != row_bytes:
            payload = np.ndarray((height, row_bytes), dtype=np.uint8, buffer=payload, strides=(step, 1)).tobytes()
        frame = rr.Image(bytes=payload, width=width, height=height, color_model=model, datatype="U8")
    # Like LeRobot's local preview, replace the image instead of retaining a video timeline.
    rr.log(path, frame, static=True)


def live(mode):
    sides = ("left", "right") if mode == "multi_pika" else ("single",)
    rr.init("Pika / Live", strict=True)
    rr.stdout()
    rr.send_blueprint(live_layout(sides))
    stream = sys.stdin.buffer
    while line := stream.readline():
        header = json.loads(line)
        payload = stream.read(header.get("size", 0))
        log_sample(header, payload)
    rr.disconnect()


def plots(kind):
    groups = [("Position (m)", "position"), ("Rotation (rad)", "rotation"),
              ("Gripper (m)" if kind == "State" else "Gripper (0/1)", "gripper")]
    if kind == "State":
        groups.extend([("Relative XYZ", "relative_position"), ("Relative RPY", "relative_rotation")])
    return bp.Tabs(*(bp.TimeSeriesView(name=f"{kind} / {title}", origin=f"{kind}/{key}",
                                        plot_legend=bp.PlotLegend(corner="RightTop"))
                     for title, key in groups), active_tab=0)


def playback_layout(fps):
    images = bp.Horizontal(image_view("video/left", "Left wrist"), image_view("video/right", "Right wrist"))
    charts = bp.Horizontal(plots("State"), plots("Action"))
    return layout(bp.Vertical(images, charts, row_shares=[3, 2]), "frame", fps)


def log_curves(kind, names, matrix):
    frames = rr.TimeColumn("frame", sequence=np.arange(len(matrix)))
    for col, name in enumerate(names):
        arm, field = name.split(".")
        side = {"pika_l": "L", "pika_r": "R", "pika_r_in_l": "R in L"}[arm]
        group = "gripper" if field == "gripper" else "position" if field in ("x", "y", "z") else "rotation"
        if arm == "pika_r_in_l":
            group = "relative_" + group
        entity = f"{kind}/{group}/{name}"
        color = COLORS[(3 if side == "R" else 0) + (col % 7) % 3]
        rr.log(entity, rr.SeriesLines(names=[f"{side} {field}"], colors=[color]), static=True)
        rr.send_columns(entity, indexes=[frames], columns=rr.Scalars.columns(scalars=matrix[:, col]))


def episode_info(root, index):
    import pyarrow.parquet as pq

    info = json.loads((root / "meta/info.json").read_text())
    if info.get("codebase_version") != "v3.0" or info.get("robot_type") != "pika":
        raise ValueError("请选择双 Pika Sense 的 LeRobot v3.0 数据集。")
    if not 0 <= index < info["total_episodes"]:
        raise ValueError(f"找不到 episode{index}，数据集共有 {info['total_episodes']} 条。")
    for file in sorted((root / "meta/episodes").rglob("*.parquet")):
        entries = pq.read_table(file, filters=[("episode_index", "=", index)])
        if len(entries):
            return info, entries.slice(0, 1).to_pylist()[0]
    raise ValueError(f"缺少 episode{index} 元数据。")


def log_video(file, side, start, fps, count):
    import av

    # LeRobot v3 can pack multiple episodes into one MP4.
    with av.open(str(file)) as video:
        stream = video.streams.video[0]
        if start:
            video.seek(int(start / float(stream.time_base)), stream=stream)
        written = 0
        for frame in video.decode(stream):
            if frame.time + 0.5 / fps < start:
                continue
            rr.set_time("frame", sequence=written)
            rr.log(f"video/{side}", rr.Image(frame.to_ndarray(format="rgb24")).compress(jpeg_quality=90))
            written += 1
            if written == count:
                return
            if written % 300 == 0:
                console.print(f"  已加载 {written}/{count} 帧")
    raise ValueError(f"{file.name} 仅找到 {written}/{count} 帧。")


def save_episode(root, index, dest):
    import pyarrow.parquet as pq

    info, ep = episode_info(root, index)
    parquet = info["data_path"].format(chunk_index=ep["data/chunk_index"], file_index=ep["data/file_index"])
    data = pq.read_table(root / parquet, filters=[("episode_index", "=", index)]).sort_by("frame_index")
    if not len(data) or len(data) != ep["length"]:
        raise ValueError("episode 的帧数与元数据不一致。")
    console.print(f"episode{index}   {len(data)} 帧   {info['fps']} FPS", style="bold bright_cyan")
    rr.init("Pika / LeRobot", strict=True)
    rr.save(dest, default_blueprint=playback_layout(info["fps"]))
    try:
        for key, kind in (("observation.state", "State"), ("action", "Action")):
            log_curves(kind, info["features"][key]["names"], np.asarray(data[key].to_pylist()))
        for side in ("left", "right"):
            key = f"{side}_wrist_image"
            prefix = f"videos/{key}"
            video = info["video_path"].format(video_key=key, chunk_index=ep[prefix + "/chunk_index"],
                                               file_index=ep[prefix + "/file_index"])
            console.print("正在加载左手视频…" if side == "left" else "正在加载右手视频…")
            log_video(root / video, side, ep[prefix + "/from_timestamp"], info["fps"], len(data))
    finally:
        rr.disconnect()


def playback(cfg):
    root, index = Path(cfg["datasetDir"]), cfg["episodeIndex"]
    with tempfile.TemporaryDirectory(prefix="pika-rerun-") as directory:
        path = Path(directory) / f"episode{index}.rrd"
        save_episode(root, index, path)
        console.print("已加载视频和曲线，正在打开 Rerun…", style="bright_green")
        subprocess.run([Path(sys.executable).with_name("rerun"), "--bind", "127.0.0.1",
                        "--port", "0", "--hide-welcome-screen", path], check=True)


if __name__ == "__main__":
    try:
        if sys.argv[1] == "live":
            live(sys.argv[2])
        else:
            playback(json.loads(sys.argv[1]))
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as error:
        console.print(f"可视化失败：{error}", style="bright_red")
        sys.exit(1)
