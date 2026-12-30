"""Record the composited Pika page in its own Chromium window, without desktop capture."""
import asyncio
import base64
from fractions import Fraction
import os
from pathlib import Path
import shutil
import sys
import time
from urllib.parse import urlsplit

import av
from playwright.async_api import Error, async_playwright

WIDTH, HEIGHT, FPS = 1280, 720, 30


class Video:
    """Keep the browser timeline, including pauses and slow renders."""

    def __init__(self, path):
        self.path = path
        self.output = None
        self.start = None
        self.last = None
        self.tick = -1

    def _encode(self, frame, tick):
        # MJPEG labels every source frame as intra. Let H.264 pick its own keyframes.
        frame.pict_type = av.video.frame.PictureType.NONE
        frame.pts = tick
        frame.time_base = Fraction(1, FPS)
        self.output.mux(self.stream.encode(frame))
        self.tick = tick

    def write(self, stamp, data):
        if self.start is None:
            self.start = stamp
            self.decoder = av.CodecContext.create("mjpeg", "r")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.output = av.open(str(self.path), "w", options={"movflags": "+faststart"})
            self.stream = self.output.add_stream("libx264", rate=FPS)
            self.stream.width, self.stream.height = WIDTH, HEIGHT
            self.stream.pix_fmt = "yuv420p"
            self.stream.thread_count = 4
            self.stream.options = {"crf": "16", "preset": "veryfast", "tune": "zerolatency"}
        tick = round((stamp - self.start) * FPS)
        if tick <= self.tick:
            return
        frame, = self.decoder.decode(av.Packet(base64.b64decode(data)))
        self.last = fit_frame(frame)
        self._encode(self.last, tick)
        if tick == 0:
            print(f"正在录制网页  {WIDTH} × {HEIGHT}    {self.path}")

    def finish(self, stamp):
        if self.output is None:
            return
        try:
            # Chromium only submits changed frames. Hold the last one until exit.
            end = round((stamp - self.start) * FPS) - 1
            if end > self.tick and self.last is not None:
                self._encode(self.last, end)
            self.output.mux(self.stream.encode())
        finally:
            self.output.close()
        if self.tick >= 0:
            print(f"视频已保存  {self.path}")


def fit_frame(frame):
    """Keep the full viewport and its aspect ratio on resize and fullscreen."""
    scale = min(WIDTH / frame.width, HEIGHT / frame.height)
    w, h = (max(2, round(size * scale / 2) * 2) for size in (frame.width, frame.height))
    frame = frame.reformat(width=w, height=h, format="yuv420p")
    if (w, h) == (WIDTH, HEIGHT):
        return frame
    graph = av.filter.Graph()
    source = graph.add_buffer(template=frame, time_base=Fraction(1, FPS))
    pad = graph.add("pad", f"{WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2")
    source.link_to(pad)
    pad.link_to(graph.add("buffersink"))
    graph.configure()
    graph.push(frame)
    return graph.pull()


async def size_window(page, session):
    # In a native window the document follows manual resizes, including F11.
    # Account for the window frame so the default content is 16:9.
    window = await session.send("Browser.getWindowForTarget")
    sw, sh, dw, dh = await page.evaluate(
        "[screen.availWidth, screen.availHeight, outerWidth-innerWidth, outerHeight-innerHeight]")
    scale = min(1, (sw - dw) / WIDTH, (sh - dh) / HEIGHT)
    w, h = round(WIDTH * scale) + dw, round(HEIGHT * scale) + dh
    await session.send("Browser.setWindowBounds", dict(windowId=window["windowId"], bounds=dict(
        left=max(0, (sw-w)//2), top=max(0, (sh-h)//2), width=w, height=h)))


async def capture(page, url, path, stop):
    session = await page.context.new_cdp_session(page)
    video = Video(path)
    queue = asyncio.Queue(maxsize=2)
    first = asyncio.Event()
    started = False

    async def encode():
        while True:
            item = await queue.get()
            if item is None:
                return
            await asyncio.to_thread(video.write, *item)
            first.set()

    async def receive(event):
        # Acknowledge immediately. Never block the preview on the encoder.
        try:
            await session.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})
        except Error:
            return
        if stop.is_set() or page.url != url:
            return
        if queue.full():
            queue.get_nowait()
        queue.put_nowait((event["metadata"]["timestamp"], event["data"]))

    async def start():
        nonlocal started
        if started or page.url != url:
            return
        started = True
        await session.send("Page.startScreencast", dict(
            format="jpeg", quality=97, maxWidth=WIDTH, maxHeight=HEIGHT, everyNthFrame=1))
        try:
            await asyncio.wait_for(first.wait(), 5)
        except asyncio.TimeoutError:
            print("录制尚未收到画面，请将预览窗口保持在前台。")

    session.on("Page.screencastFrame", receive)
    await page.expose_function("pikaStartRecording", start)
    page.on("close", lambda _: stop.set())
    page.on("crash", lambda _: stop.set())
    # Only the original local app is ever eligible for capture.
    page.on("framenavigated", lambda frame: stop.set() if frame == page.main_frame and frame.url != url else None)
    await page.goto(url, wait_until="domcontentloaded")
    writer = asyncio.create_task(encode())
    closed = asyncio.create_task(stop.wait())
    try:
        await asyncio.wait([writer, closed], return_when=asyncio.FIRST_COMPLETED)
        stop.set()
        if not writer.done():
            await queue.put(None)
        await writer
    finally:
        closed.cancel()
        await asyncio.to_thread(video.finish, time.time())


async def main(url, path):
    if urlsplit(url).hostname != "127.0.0.1" or urlsplit(url).path not in ("/kinematics.html", "/calibration.html"):
        raise ValueError("录制仅支持本机 Pika 预览页。")
    choices = ("google-chrome", "microsoft-edge", "chromium", "chromium-browser")
    browser_path = next((p for name in choices if (p := shutil.which(name))), None)
    if not browser_path:
        raise RuntimeError("请安装 Chrome、Edge 或 Chromium。")

    # The parent closes its pipe on Ctrl+C, cancellation or normal exit.
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    def finish():
        loop.remove_reader(sys.stdin.fileno())
        stop.set()

    loop.add_reader(sys.stdin.fileno(), finish)
    desktop = bool(os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY"))
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            executable_path=browser_path,
            headless=not desktop,
            chromium_sandbox=True,
            ignore_default_args=["--enable-automation"],
            args=["--enable-gpu"],
        )
        try:
            if desktop:
                page = await browser.new_page(no_viewport=True)
                await size_window(page, await page.context.new_cdp_session(page))
            else:
                page = await browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
            await capture(page, url, path, stop)
        finally:
            await browser.close()


if __name__ == "__main__":
    try:
        asyncio.run(main(sys.argv[1], Path(sys.argv[2])))
    except (Error, OSError, ValueError, RuntimeError, av.FFmpegError) as exc:
        print(f"网页录制失败  {exc}", file=sys.stderr)
        sys.exit(1)
