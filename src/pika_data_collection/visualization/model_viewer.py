"""Read-only loopback server for the URDF inspector."""
from functools import partial
from io import BytesIO
import json
import os
from xml.etree.ElementTree import ParseError, tostring
from defusedxml.ElementTree import parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit
import webbrowser

from ..common.ui import console


def resolve_asset(uri, folder, packages):
    if not uri.startswith("package://"):
        path = uri[7:] if uri.startswith("file://") else uri
        return (folder / unquote(path)).resolve()
    package, _, path = uri[10:].partition("/")
    candidates = [packages[package]] if package in packages else []
    for base in (folder, *folder.parents):
        if base.name == package or (base / "package.xml").is_file() and parse(base / "package.xml").findtext("name") == package:
            candidates.append(base)
        candidates.append(base / package)
    for directory in os.environ.get("ROS_PACKAGE_PATH", "").split(os.pathsep):
        if directory:
            candidates.append(Path(directory) / package)
    for base in candidates:
        file = base / unquote(path)
        if file.is_file():
            return file.resolve()
    raise ValueError(f"找不到 {uri}，请检查路径或添加 --package {package}=/path/to/package")


def custom_model(file, packages):
    """Map only explicitly referenced model assets, never serve the user's whole directory."""
    file = file.expanduser().resolve(strict=True)
    try:
        robot = parse(file).getroot()
    except ParseError as exc:
        raise ValueError(f"无法解析 URDF：{exc}") from exc
    if robot.tag != "robot" or robot.find("link") is None:
        raise ValueError("请选择已展开的 URDF 文件。")
    assets = {}
    # Only the visual geometry is loaded by the viewer.
    for link in robot.findall("link"):
        for collision in link.findall("collision"):
            link.remove(collision)
    for node in robot.iter():
        if node.tag not in ("mesh", "texture") or "filename" not in node.attrib:
            continue
        path = resolve_asset(node.get("filename"), file.parent, packages)
        if not path.is_file():
            raise ValueError(f"缺少模型资源：{path}")
        if path.suffix.lower() not in {".stl", ".dae", ".obj", ".glb", ".png", ".jpg", ".jpeg", ".webp"}:
            raise ValueError(f"暂不支持该资源格式：{path.name}")
        url = assets.setdefault(path, f"asset{len(assets)}{path.suffix.lower()}")
        node.set("filename", url)
    return tostring(robot, encoding="utf-8"), {"/custom/" + url: path for path, url in assets.items()}


class ModelFiles(SimpleHTTPRequestHandler):
    def send_head(self):
        path = urlsplit(self.path).path
        if path in self.server.documents:
            content, mime = self.server.documents[path]
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return BytesIO(content)
        return super().send_head()

    def translate_path(self, path):
        url = unquote(urlsplit(path).path)
        if url in self.server.resources:
            return str(self.server.resources[url])
        assets = Path(__file__).with_name("web")
        models = Path(self.directory) / "urdf"
        base = models if url.startswith("/urdf/") else assets
        relative = url[6:] if base == models else url.lstrip("/")
        file = (base / (relative or "index.html")).resolve()
        if base not in file.parents or not file.is_file():
            return str(assets / "missing")
        return str(file)

    def log_request(self, code="-", size="-"):
        if str(code) != "200" and str(code) != "304":
            super().log_request(code, size)


def serve(root, port, browser, file=None, packages=None):
    documents, resources = {}, {}
    initial = "mobile_dual_ur5e"
    if file:
        file = file.expanduser().resolve(strict=True)
        if file in (root / "urdf" / name / (name + ".urdf") for name in (initial, "pika_sense")):
            initial = file.stem
        else:
            model, resources = custom_model(file, packages or {})
            documents["/custom/model.urdf"] = (model, "application/xml")
            initial = "custom"
    config = {"initial": initial, "label": file.stem if file else ""}
    documents["/model.json"] = (json.dumps(config).encode(), "application/json")
    with ThreadingHTTPServer(("127.0.0.1", port), partial(ModelFiles, directory=str(root))) as server:
        server.documents = documents
        server.resources = resources
        url = f"http://127.0.0.1:{server.server_port}/"
        console.print(f"机器人模型  {url}", style="bright_cyan")
        console.print("按 Ctrl+C 退出", style="#ffafaf")
        if browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
