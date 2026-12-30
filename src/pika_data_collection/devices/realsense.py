"""Ask before installing the vendor RealSense SDK on the host."""
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from ..common.host import ROOT
from ..common.ui import console, section, confirm

VERSION = "2.55.1"
SOURCE = ROOT / "third_party/pika_ros/source"
SDK_SHA256 = "cb3bbfe105bd9964b74b41c06c5d0fd337899903b8ce59bbce0f516f4c1186c6"
CURL_SHA256 = "4d51346fe621624c3e4b9f86a8fd6f122a143820e17889f59c18f245d2d8e7a6"


def detect_sdk():
    # Inspect the host directly. A sourced Noetic can put its own 2.50 first
    # on PKG_CONFIG_PATH and LD_LIBRARY_PATH.
    found = []
    for prefix in (Path("/usr"), Path("/usr/local")):
        for lib in (prefix / "lib/x86_64-linux-gnu", prefix / "lib"):
            libraries = sorted(p.name for p in lib.glob("librealsense2.so.*.*.*") if p.is_file())
            if libraries:
                found.append(str(lib / libraries[-1]))
                continue
            pc = lib / "pkgconfig/realsense2.pc"
            if pc.is_file():
                match = re.search(r"^Version:\s*(\S+)", pc.read_text(), re.MULTILINE)
                if match:
                    found.append(f"{pc} (pkg-config 版本 {match[1]})")
        viewer = prefix / "bin/realsense-viewer"
        if viewer.is_file():
            found.append(str(viewer))
    return found


def confirm_install():
    section("RealSense SDK  ·  可选安装")
    found = detect_sdk()
    if found:
        console.print("检测到本机已有 RealSense SDK", style="bold")
        for path in found:
            console.print(f"  {path}")
    else:
        console.print("在常用安装路径中未检测到 SDK。")
    console.print(f"\n安装目标    RealSense SDK {VERSION} → /usr/local（需要 sudo）")
    if found:
        console.print("安装可能覆盖现有文件，影响其他应用。", style="bold bright_red")
    if not sys.stdin.isatty():
        console.print("当前终端无法交互，已跳过 SDK 安装。")
        return False
    if confirm("是否编译并安装 SDK？直接回车跳过。"):
        return True
    console.print("已跳过 SDK 安装，保留现有文件。")
    return False


def prepare_source(work):
    sdk = SOURCE / f"librealsense-{VERSION}.zip"
    curl = SOURCE / "curl-7.75.0.tar.gz"
    for path, expected in ((sdk, SDK_SHA256), (curl, CURL_SHA256)):
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise SystemExit(f"压缩包校验失败：{path}")
    subprocess.run(["unzip", "-q", sdk, "-d", work], check=True)
    subprocess.run(["tar", "xzf", curl, "-C", work], check=True)
    source = work / "librealsense"
    # Fix the absolute path only in this build copy, never in third_party.
    config = source / "CMake/external_libcurl.cmake"
    text = config.read_text()
    if "/home/agilex/curl-7.75.0" not in text:
        raise SystemExit("RealSense 的 libcurl 配置与预期不符")
    config.write_text(text.replace("/home/agilex/curl-7.75.0", str(work / "curl-7.75.0")))
    return source


def install_sdk():
    env = os.environ.copy()
    for key in ("CMAKE_PREFIX_PATH", "PKG_CONFIG_PATH", "LD_LIBRARY_PATH", "PYTHONPATH", "CONDA_PREFIX"):
        env.pop(key, None)
    env["PATH"] = "/usr/bin:/bin"
    with TemporaryDirectory(dir=ROOT / ".cache", prefix="realsense-") as tmp:
        source = prepare_source(Path(tmp))
        build = Path(tmp) / "build"
        subprocess.run(["cmake", "-S", source, "-B", build, "-DCMAKE_INSTALL_PREFIX=/usr/local",
                        "-DIMPORT_DEPTH_CAM_FW=OFF"], env=env, check=True)
        subprocess.run(["cmake", "--build", build, "--parallel", "4"], env=env, check=True)
        subprocess.run(["sudo", "/usr/bin/cmake", "--install", build], check=True)
        subprocess.run(["sudo", "ldconfig"], check=True)
    console.print(f"RealSense SDK {VERSION} 已安装到 /usr/local。", style="green")
