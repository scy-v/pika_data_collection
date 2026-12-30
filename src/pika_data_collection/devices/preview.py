"""Live fisheye confirmation for dual Sense binding."""
import os
from contextlib import suppress
from pathlib import Path

from ..common.ui import SIDE, console

VIDEO = Path("/sys/class/video4linux")


def video_device(port):
    # Match the same USB ancestor and index as the generated udev rule.
    # Existing /dev/video50 and /dev/video51 links may belong to a prior binding.
    matches = []
    for node in VIDEO.glob("video*"):
        try:
            if port in node.resolve().parts and (node / "index").read_text().strip() == "0":
                matches.append(Path("/dev") / node.name)
        except FileNotFoundError:
            continue
    if len(matches) != 1:
        raise ValueError(f"USB {port} 应有一路鱼眼视频，检测到 {len(matches)} 路。")
    return matches[0]


def confirm_fisheye(side, port):
    import cv2

    device = video_device(port)
    if not os.environ.get("DISPLAY"):
        raise ValueError("鱼眼预览需要图形桌面，请在桌面终端中运行绑定命令。")
    # OpenCV's Qt backend can report a visible window as hidden for non-ASCII keys.
    window = f"Pika Sense - {side}"
    title = f"Pika Sense | {SIDE[side]}鱼眼相机 | {device} | S 确认 / Q 取消"
    console.print(f"预览    {title}", style="bold cyan")
    console.print("请在预览窗口按 S 确认，或按 Q 取消绑定。")
    cap = cv2.VideoCapture(str(device), cv2.CAP_V4L2)
    try:
        if not cap.isOpened():
            raise ValueError(f"无法打开 {device}，请关闭其他相机程序并检查权限。")
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        cap.set(cv2.CAP_PROP_FPS, 30)
        first_frame = True
        while True:
            ok, frame = cap.read()
            if not ok or frame is None or not frame.size:
                raise ValueError(f"未收到 {device} 的视频，请检查连接后重试。")
            cv2.imshow(window, frame)
            if first_frame:
                cv2.setWindowTitle(window, title)
                first_frame = False
            key = cv2.waitKey(15) & 0xFF
            if key in (ord("q"), ord("Q"), 27) or cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1:
                return False
            if key in (ord("s"), ord("S")):
                return True
    except cv2.error as exc:
        raise ValueError(f"{device} 预览失败，请检查相机和桌面环境。") from exc
    finally:
        cap.release()
        with suppress(cv2.error):
            cv2.destroyWindow(window)
            cv2.waitKey(1)
