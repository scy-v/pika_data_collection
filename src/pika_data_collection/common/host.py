"""Ubuntu prerequisites for the Pika installer."""
import platform
import shutil
import subprocess
from pathlib import Path

from .ui import console

ROOT = Path(__file__).resolve().parents[3]

# USB binding (OpenCV) and desktop tools run on the host.
HOST_PACKAGES = "git curl tar unzip libgl1 libxkbcommon-x11-0 libxcb-xinerama0".split()


def check_host():
    release = Path("/etc/os-release")
    info = release.read_text().splitlines() if release.exists() else []
    fields = dict(line.split("=", 1) for line in info if "=" in line)
    if platform.machine() != "x86_64" or fields.get("ID", "").strip('"') != "ubuntu":
        raise SystemExit("请在 x86_64 Ubuntu 主机上运行。")


def missing_packages(packages):
    result = subprocess.check_output(
        ["dpkg-query", "-W", "-f=${Package} ${db:Status-Status}\\n"], text=True
    )
    installed = {line.split()[0] for line in result.splitlines() if line.endswith(" installed")}
    return sorted(set(packages) - installed)


def install_packages():
    packages = HOST_PACKAGES
    if not shutil.which("docker"):
        packages = packages + ["docker.io"]
    missing = missing_packages(packages)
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
    missing = missing_packages(packages)
    if missing:
        raise SystemExit(f"仍缺少 Ubuntu 依赖：{' '.join(missing)}")
