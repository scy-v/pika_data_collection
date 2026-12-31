"""Stage verified Ubuntu/Noetic packages and the unmodified AgileX distribution."""
import hashlib
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from pika_data_collection.common.ui import console

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / ".cache"
ENV = ROOT / ".venv"
VENDOR = ROOT / "third_party/pika_ros"
REV = "1ec77880011af608f7f6af8d3c0e7c163b300984"
ARCHIVE = "281b7e427738f312a1c43eef3f029de6aae00f8a8d816adabc7ca52db6b621f9"
INSTALL_ZIP = "3bf19782d04d8e9658ba6575a35898fba4b32d8197db949bb2704fc11ecd710d"


def check_tools():
    for cmd in ("git", "curl", "tar", "unzip", "dpkg-deb"):
        if not shutil.which(cmd):
            raise SystemExit(f"缺少命令：{cmd}")


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def report(message, transient=False):
    if sys.stdout.isatty():
        print(f"\r{message:<76}", end="" if transient else "\n", flush=True)
    else:
        print(message, flush=True)


def transfer(url, tmp, name):
    command = ["curl", "-fsSL", "--connect-timeout", "15", "--max-time", "300",
               "-o", tmp, url]
    start = monotonic()
    previous = 0
    with subprocess.Popen(command) as process:
        try:
            while True:
                try:
                    return process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    size = tmp.stat().st_size if tmp.exists() else 0
                    status = "正在接收" if size > previous else "等待数据"
                    report(f"  {name}  {size / 1048576:.1f} MiB  "
                           f"{monotonic() - start:.0f} 秒  ({status})")
                    previous = size
        finally:
            if process.poll() is None:
                process.kill()


def download(entry):
    expected, url = entry.split()
    path = CACHE / url.split("/")[-1]
    if path.exists() and digest(path) == expected:
        return path
    tmp = path.with_name(path.name + ".part")
    name = path.name.split("_")[0] if path.suffix == ".deb" else "pika_ros"
    for attempt in range(1, 4):
        tmp.unlink(missing_ok=True)
        code = transfer(url, tmp, name)
        if code == 0 and digest(tmp) == expected:
            tmp.replace(path)
            return path
        reason = f"curl 退出码  {code}" if code else "SHA256 不匹配"
        report(f"  {name}  第 {attempt}/3 次下载失败（{reason}）。")
    raise RuntimeError(f"下载或 SHA256 校验失败：{url}")


def installed(marker, version, required):
    return required.exists() and marker.is_file() and marker.read_text() == version


def progress(stage, count, total, deb):
    name = deb.name.split("_")[0]
    text = f"  {stage:<10} {count:>3}/{total}  {name}"
    if sys.stdout.isatty() or count == 1 or count % 10 == 0 or count == total:
        report(text, transient=count < total)


def install_noetic():
    native = ENV / "native"
    manifest = Path(__file__).with_name("native.sha256")
    marker = native / ".manifest"
    version = digest(manifest)
    noetic = native / "opt/ros/noetic"
    if (installed(marker, version, noetic / "local_setup.bash")
            and (noetic / "lib/x86_64-linux-gnu/librealsense2.so.2.50").is_file()):
        console.print("ROS Noetic 和本地库已就绪。", style="bright_green")
        return
    entries = manifest.read_text().splitlines()
    total = len(entries)
    console.print(f"正在下载并校验 {total} 个 ROS Noetic 和本地依赖包……", style="bright_blue")
    native.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [pool.submit(download, entry) for entry in entries]
        for count, job in enumerate(as_completed(jobs), 1):
            progress("已校验", count, total, job.result())
    # Unpack in manifest order even when downloads finish out of order.
    console.print("正在解压到 .venv/native ……", style="bright_blue")
    for count, job in enumerate(jobs, 1):
        deb = job.result()
        subprocess.run(["dpkg-deb", "-x", deb, native], check=True)
        progress("已解压", count, total, deb)
    marker.write_text(version)


def git(directory, *args, **kwargs):
    return subprocess.check_output(["git", "-C", directory, *args], text=True, **kwargs).strip()


def install_sources():
    # The verified archive supplies the large blobs. Fetch just the Git tree and
    # commit so existing archive installs can also initialize real submodules.
    if not (VENDOR / ".git").exists():
        with TemporaryDirectory(dir=CACHE) as temp:
            git(temp, "init", "-q")
            git(temp, "remote", "add", "origin", "https://github.com/agilexrobotics/pika_ros.git")
            # Git 2.25 on Focal requires a promisor remote before a filtered fetch.
            git(temp, "config", "core.repositoryformatversion", "1")
            git(temp, "config", "remote.origin.promisor", "true")
            git(temp, "config", "remote.origin.partialclonefilter", "blob:none")
            git(temp, "fetch", "--depth=1", "--filter=blob:none", "origin", REV)
            tree = git(temp, "ls-tree", "-r", REV).splitlines()
            paths = [line.split("\t", 1)[1] for line in tree if line.startswith("100")]
            git(temp, "hash-object", "-w", "--no-filters", "--stdin-paths",
                input="".join(f"{VENDOR / path}\n" for path in paths))
            git(temp, "read-tree", REV)
            git(temp, "update-ref", "HEAD", REV)
            (Path(temp) / ".git").rename(VENDOR / ".git")
    if git(VENDOR, "rev-parse", "HEAD") != REV:
        raise SystemExit(f"需要 pika_ros {REV}，已保留现有源码。")

    # This release omits src/PikaAnyArm from .gitmodules despite its gitlink.
    git(VENDOR, "submodule", "update", "--init", "--recursive", "--",
        "src/data_msgs", "src/data_tools")
    arm = VENDOR / "src/PikaAnyArm"
    version = git(VENDOR, "rev-parse", "HEAD:src/PikaAnyArm")
    if not (arm / ".git").exists():
        if arm.exists() and any(arm.iterdir()):
            raise SystemExit(f"已停止安装，避免覆盖 {arm}")
        with TemporaryDirectory(dir=CACHE) as stage:
            temp = Path(stage) / "PikaAnyArm"
            temp.mkdir()
            git(temp, "init", "-q")
            git(temp, "remote", "add", "origin", "https://github.com/agilexrobotics/PikaAnyArm.git")
            git(temp, "fetch", "--depth=1", "origin", version)
            git(temp, "checkout", "-q", "--detach", version)
            temp.rename(arm)
    if git(arm, "rev-parse", "HEAD") != version:
        raise SystemExit(f"需要 PikaAnyArm {version}，已保留现有源码。")
    git(arm, "submodule", "update", "--init", "--recursive")


def install_pika():
    marker = VENDOR.parent / ".pika_ros_revision"
    if not installed(marker, REV, VENDOR / "source/install.zip"):
        if VENDOR.exists():
            raise SystemExit(f"请先移走已有的 {VENDOR}，再安装 {REV}。")
        console.print("正在下载并校验 pika_ros ……", style="bright_blue")
        archive = download(f"{ARCHIVE} https://codeload.github.com/agilexrobotics/pika_ros/tar.gz/{REV}")
        console.print("正在解压 pika_ros 源码……", style="bright_blue")
        subprocess.run(["tar", "xzf", archive, "-C", CACHE], check=True)
        VENDOR.parent.mkdir(exist_ok=True)
        (CACHE / f"pika_ros-{REV}").rename(VENDOR)
        marker.write_text(REV)

    console.print("正在检查 pika_ros 源码并初始化子模块……", style="bright_blue")
    install_sources()
    marker = ENV / ".pika-revision"
    if not installed(marker, REV, ENV / "install/local_setup.bash"):
        archive = VENDOR / "source/install.zip"
        if digest(archive) != INSTALL_ZIP:
            raise SystemExit(f"压缩包校验失败：{archive}")
        console.print("正在将 Pika 解压到 .venv/install ……", style="bright_blue")
        subprocess.run(["unzip", "-qo", archive, "-d", ENV], check=True)
        marker.write_text(REV)


if __name__ == "__main__":
    check_tools()
    CACHE.mkdir(exist_ok=True)
    install_noetic()
    install_pika()
