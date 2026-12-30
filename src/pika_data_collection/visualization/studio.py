"""Local calibration preview and read-only offline IK playback."""
import json
import os
import secrets
import subprocess
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Condition, Event, Thread
from urllib.parse import unquote, urlsplit
import webbrowser

from ..common.ui import console

PACKAGE = Path(__file__).resolve().parent
WEB = PACKAGE / "studio_web"
MODELS = PACKAGE.parents[2] / "urdf"
VENDOR = PACKAGE / "web/vendor"


class PreviewControls:
    """One Y/N per preview. The calibration loop consumes it on a fresh pose."""

    def __init__(self):
        self.devices = self.token = self.pending = None
        self.stop_token = None
        self.stop = Event()

    def submit(self, token, key):
        if key == "stop":
            if not self.stop_token or token != self.stop_token or self.stop.is_set():
                return False
            self.stop.set()
            return True
        if not self.token or token != self.token or self.pending or key not in ("y", "n"):
            return False
        if key == "y" and not self.devices:
            return False
        self.pending = key
        return True

    def update(self, state):
        if state.get("phase") != "preview":
            self.devices = self.token = self.pending = None
            if state.get("phase") in ("calibrating", "solved"):
                self.stop_token = self.stop_token or secrets.token_hex(16)
                return dict(state, stopId=self.stop_token), None
            self.stop_token = None
            return state, None
        self.stop_token = None
        senses = state.get("senses", [])
        anchor = next((d["serial"] for d in senses if d["reference"]), None)
        station = next((d["id"] for d in state.get("stations", []) if d["reference"]), None)
        devices = None
        if anchor and station and state.get("angle") is not None:
            devices = (anchor, station, tuple(d["serial"] for d in senses))
        # Never apply a click to a different reference, or after tracking loss.
        decision = self.pending
        if devices != self.devices and decision == "y":
            decision = None
        if devices != self.devices or not self.token:
            self.token = secrets.token_hex(16)
        self.devices, self.pending = devices, None
        if decision:
            self.token = None
        return dict(state, previewId=self.token, canConfirm=bool(devices)), decision


class _Handler(SimpleHTTPRequestHandler):
    disable_nagle_algorithm = True

    def stream(self):
        # A slow viewer skips intermediate poses. Never block the calibration reader.
        server = self.server
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        last = None
        while True:
            with server.changed:
                server.changed.wait_for(lambda: server.closing or server.snapshot is not last, timeout=2)
                if server.closing and server.snapshot is last:
                    return
                packet = server.snapshot
            self.wfile.write(b": live\n\n" if packet is last else b"data: " + packet + b"\n\n")
            last = packet

    def log_message(self, *args):
        pass

    def translate_path(self, path):
        url = unquote(urlsplit(path).path)
        base, relative = WEB, url.lstrip("/")
        for prefix, directory in (("/vendor/", VENDOR), ("/urdf/", MODELS)):
            if url.startswith(prefix):
                base, relative = directory, url[len(prefix):]
                break
        if url.startswith("/robot/") and self.server.urdf:
            base = self.server.urdf.parent
            relative = url[len("/robot/"):]
            if relative == "model.urdf":
                return str(self.server.urdf)
            if Path(relative).suffix.lower() not in {".stl", ".dae", ".png", ".jpg"}:
                return str(WEB / ".missing")
        file = (base / relative).resolve()
        if base not in file.parents or not file.is_file() or file.suffix.lower() not in {
            ".js", ".css", ".html", ".svg", ".png", ".jpg", ".urdf", ".stl", ".dae", ".woff2"
        }:
            return str(WEB / ".missing")
        return str(file)

    def end_headers(self):
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        super().end_headers()

    def do_POST(self):
        host = self.headers.get("Host")
        if host not in self.server.hosts or self.headers.get("Origin") != f"http://{host}":
            return self.send_error(403)
        if not self.server.live or self.path != "/decision":
            return self.send_error(404)
        with self.server.changed:
            accepted = not self.server.closing and self.server.controls.submit(
                self.headers.get("X-Preview-Id"), self.headers.get("X-Decision"))
        self.send_response(202 if accepted else 409)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if self.headers.get("Host") not in self.server.hosts:
            return self.send_error(403)
        try:
            if urlsplit(self.path).path == "/poses" and self.server.live:
                return self.stream()
            if urlsplit(self.path).path != "/state":
                return super().do_GET()
            payload = self.server.snapshot
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass


def _open_browser(url):
    # The ROS shell's private LD_LIBRARY_PATH must not leak into the desktop browser.
    import shutil
    opener = shutil.which("xdg-open")
    if opener:
        env = os.environ.copy()
        for key in ("LD_LIBRARY_PATH", "PYTHONPATH", "PYTHONHOME"):
            env.pop(key, None)
        try:
            subprocess.run([opener, url], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, start_new_session=True, check=True)
            return
        except (OSError, subprocess.CalledProcessError):
            pass
    webbrowser.open(url)


class Studio:
    """A session owns one ephemeral loopback port."""

    def __init__(self, page, *, record_video=False, urdf=None):
        self.urdf = urdf
        if page not in ("calibration", "kinematics"):
            raise ValueError(page)
        self.page = page
        self.changed = Condition()
        self.controls = PreviewControls() if page == "calibration" else None
        self.record_video = record_video
        self.recorder = None

    def __enter__(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        port = self.server.server_port
        self.url = f"http://127.0.0.1:{port}/{self.page}.html"
        self.server.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.server.urdf = self.urdf
        self.server.snapshot = b"{}"
        self.server.live = self.page == "calibration"
        self.server.controls = self.controls
        self.server.changed = self.changed
        self.server.closing = False
        self.thread = Thread(target=self.server.serve_forever, args=(0.1,), daemon=True)
        self.thread.start()
        console.print(f"本机预览  {self.url}", style="bright_cyan", soft_wrap=True)
        if self.record_video:
            from ..common.tools_env import start_recording
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            path = Path("data/videos") / f"{self.page}_{stamp}.mp4"
            try:
                self.recorder = start_recording(self.url, path)
            except (OSError, subprocess.CalledProcessError) as exc:
                console.print(f"无法启动录制，继续普通预览。{exc}", style="bright_yellow")
        if self.recorder is None and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            Thread(target=_open_browser, args=(self.url,), daemon=True).start()
        return self

    def publish(self, state):
        with self.changed:
            decision = None
            if self.controls:
                state, decision = self.controls.update(state)
            self.server.snapshot = json.dumps(state, ensure_ascii=False, allow_nan=False,
                                              separators=(",", ":")).encode("utf-8")
            self.changed.notify_all()
            return decision

    def __exit__(self, *args):
        # End the video before closing the pose stream to avoid a disconnect banner.
        if self.recorder is not None:
            self.recorder.stdin.close()
            try:
                self.recorder.wait(timeout=12)
            except subprocess.TimeoutExpired:
                self.recorder.terminate()
                self.recorder.wait()
                console.print("录制程序退出超时，请检查视频文件。", style="bright_yellow")
        with self.changed:
            self.server.closing = True
            self.changed.notify_all()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
