"""Ubuntu prerequisites for the Pika installer."""
import platform
import subprocess
from pathlib import Path

from .ui import console

ROOT = Path(__file__).resolve().parents[3]

# Guide §2.3. The four ros-noetic-* packages and python3-pcl live in
# scripts/install/native.sha256. opencv-python is managed by uv.
BUILD_PACKAGES = """
libjsoncpp-dev libpcap-dev libqt5serialport5-dev build-essential zlib1g-dev
libx11-dev libusb-1.0-0-dev freeglut3-dev liblapacke-dev libopenblas-dev
libatlas-base-dev cmake git libssl-dev pkg-config libgtk-3-dev libglfw3-dev
libgl1-mesa-dev libglu1-mesa-dev g++ python3-pip libopenvr-dev
""".split()

# Extracting the Noetic binaries with dpkg-deb does not resolve Ubuntu libraries.
RUNTIME_PACKAGES = """
curl tar unzip libboost-filesystem1.71.0 libboost-chrono1.71.0
libboost-iostreams1.71.0 libboost-program-options1.71.0 libboost-python1.71.0
libboost-regex1.71.0 libboost-thread1.71.0 libconsole-bridge0.4 liblog4cxx10v5
libyaml-cpp0.6 libtinyxml2-6a libtinyxml2.6.2v5 libpocofoundation62
libopencv-imgcodecs4.2 libopencv-imgproc4.2 libogre-1.9.0v5 libassimp5
libqhull7 libqt5opengl5 libqt5widgets5 python3-dev
""".split()


def check_host():
    release = Path("/etc/os-release")
    info = release.read_text().splitlines() if release.exists() else []
    fields = dict(line.split("=", 1) for line in info if "=" in line)
    if (platform.machine() != "x86_64" or fields.get("ID", "").strip('"') != "ubuntu"
            or fields.get("VERSION_ID", "").strip('"') != "20.04"):
        raise SystemExit("松灵 ROS 1 二进制包需要 Ubuntu 20.04 x86_64。")


def missing_packages():
    result = subprocess.check_output(
        ["dpkg-query", "-W", "-f=${Package} ${db:Status-Status}\\n"], text=True
    )
    installed = {line.split()[0] for line in result.splitlines() if line.endswith(" installed")}
    return sorted(set(BUILD_PACKAGES + RUNTIME_PACKAGES) - installed)


def install_packages():
    missing = missing_packages()
    if not missing:
        console.print("Ubuntu 依赖已就绪。", style="bright_green")
        return
    console.print("即将使用 sudo 安装缺少的 Ubuntu 软件包", *missing, style="bright_yellow")
    command = ["sudo", "apt-get", "install", "-y", "--no-upgrade", "--no-remove",
               "--no-install-recommends", *missing]
    try:
        subprocess.run(command, check=True)
    except subprocess.CalledProcessError as error:
        # APT returns 100 for errors such as stale package indexes.
        if error.returncode != 100:
            raise
        subprocess.run(["sudo", "apt-get", "update"], check=True)
        subprocess.run(command, check=True)
    missing = missing_packages()
    if missing:
        raise SystemExit(f"仍缺少 Ubuntu 依赖：{' '.join(missing)}")
