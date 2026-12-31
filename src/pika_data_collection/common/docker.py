"""Local Docker Engine boundary for the Ubuntu 20.04 ROS runtime."""
import grp
import hashlib
import os
import pwd
import shlex
import shutil
import socket
import subprocess
import sys
from pathlib import Path

from .host import ROOT
from .ui import confirm, console

CONTEXT = ROOT / "docker"
ROS = ROOT / ".ros"
ENV = ROOT / ".venv"
SOCKET = Path("/var/run/docker.sock")
LOCAL_ENDPOINTS = ("unix:///var/run/docker.sock", "unix:///run/docker.sock")


def image():
    digest = hashlib.sha256((CONTEXT / "Dockerfile").read_bytes()).hexdigest()
    return "pika-noetic:20.04-" + digest[:12]


def _docker_group():
    try:
        return grp.getgrnam("docker")
    except KeyError:
        return None


def client(*args):
    """Use newly granted membership for Docker alone until the next login."""
    cmd = ["docker", *args]
    group = _docker_group()
    if (group and group.gr_gid not in (os.getgid(), *os.getgroups())
            and pwd.getpwuid(os.getuid()).pw_name in group.gr_mem
            and SOCKET.is_socket() and SOCKET.stat().st_gid == group.gr_gid
            and not os.access(SOCKET, os.W_OK) and shutil.which("sg")):
        return ["sg", "docker", "-c", "exec " + shlex.join(cmd)]
    return cmd


def _probe():
    result = subprocess.run(client("info", "--format", "{{.ServerVersion}}"),
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if not result.returncode:
        return ""
    error = result.stderr.strip() or "docker info 失败"
    if (os.environ.get("DOCKER_HOST", "") in ("", *LOCAL_ENDPOINTS)
            and os.environ.get("DOCKER_CONTEXT", "") in ("", "default")
            and any(endpoint in error for endpoint in LOCAL_ENDPOINTS)):
        if "permission denied" in error.lower():
            return "permission"
        if "cannot connect" in error.lower() or "connection refused" in error.lower():
            return "stopped"
    raise OSError(error)


def ensure_access(*, installing=False):
    """Return False only when the user defers local Docker setup."""
    if not shutil.which("docker"):
        raise OSError("未安装 Docker，请先运行 uv run pika install。")
    problem = _probe()
    if not problem:
        console.print("Docker 已就绪。", style="bright_green")
        return True

    user = pwd.getpwuid(os.getuid()).pw_name
    if problem == "stopped":
        console.print(f"Y  使用 sudo 启动 Docker，必要时将 {user} 加入 docker 组。")
    else:
        console.print(f"Y  使用 sudo 将 {user} 加入 docker 组。")
    if installing:
        console.print("N  暂时跳过，不影响其他依赖安装。")
    else:
        console.print("N  取消配置。")
    console.print("注意  docker 组拥有等同 root 的主机权限。", style="bright_red")
    if not confirm("是否自动配置 Docker 权限？"):
        return False

    if problem == "stopped":
        subprocess.run(["sudo", "systemctl", "start", "docker"], check=True)
        problem = _probe()
    if problem == "permission":
        group = _docker_group()
        if not group or SOCKET.stat().st_gid != group.gr_gid:
            raise OSError("Docker 套接字未使用 docker 组，未更改用户权限。")
        if user not in group.gr_mem and group.gr_gid not in (os.getgid(), *os.getgroups()):
            subprocess.run(["sudo", "usermod", "-aG", "docker", user], check=True)
            problem = _probe()
        if problem == "permission":
            raise OSError("Docker 权限尚未生效，请注销并重新登录后重试。")
    if problem:
        raise OSError("无法连接本机 Docker 服务。")
    console.print("Docker 已就绪。", style="bright_green")
    return True


def build():
    subprocess.run(client("build", "-t", image(), str(CONTEXT)), check=True)


def mount(path, dest=None, *, writable=False):
    flags = "" if writable else ",readonly"
    return ["--mount", f"type=bind,src={path},dst={dest or path}{flags}"]


def devices():
    """Bind real character nodes to preserve udev ACLs and the Sense aliases."""
    paths = set()
    ports = set()
    for node in Path("/sys/bus/usb/devices").glob("*"):
        try:
            vendor = (node / "idVendor").read_text().strip()
            product = (node / "idProduct").read_text().strip()
            if (vendor, product) in (("1a86", "7522"), ("1bcf", "2cd1")):
                ports.add(node.name)
                continue
            if vendor not in ("28de", "0bb4", "114d") and (vendor, product) != ("8086", "0b5b"):
                continue
            ports.add(node.name)
            bus, dev = (int((node / key).read_text()) for key in ("busnum", "devnum"))
            paths.add(Path(f"/dev/bus/usb/{bus:03}/{dev:03}"))
        except FileNotFoundError:
            continue
    for pattern, kind in (("video*", "video4linux"), ("ttyUSB*", "tty"), ("hidraw*", "hidraw")):
        for path in Path("/dev").glob(pattern):
            node = Path("/sys/class") / kind / path.resolve().name
            if ports.intersection(node.resolve().parts):
                paths.add(path)
    paths.update(Path("/dev/dri").glob("renderD*"))
    groups = set(os.getgroups()) - {os.getgid()}
    for path in sorted(paths):
        if path.is_char_device() and os.access(path, os.R_OK | os.W_OK):
            info = path.stat()
            if info.st_gid in groups:
                groups.remove(info.st_gid)
                yield from ("--group-add", str(info.st_gid))
            number = info.st_rdev
            yield from mount(path.resolve(), path, writable=True)
            yield from ("--device-cgroup-rule", f"c {os.major(number)}:{os.minor(number)} rw")


def command(*args, cwd=None, config=None, dataset=None, interactive=True, hardware=True,
            name=None, readonly=()):
    if not shutil.which("docker"):
        raise SystemExit("未安装 Docker，请先运行 uv run pika install。")
    if not all((prefix / "local_setup.bash").is_file() for prefix in
               (ENV / "native/opt/ros/noetic", ENV / "install")):
        raise SystemExit("未找到 ROS 运行包，请先运行 uv run pika install。")
    ROS.mkdir(exist_ok=True)
    config = config or Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "libsurvive"
    config.mkdir(parents=True, exist_ok=True)
    cmd = ["run", "--rm", "--network=host", "--pull=never", "--log-driver=none",
           "--user", f"{os.getuid()}:{os.getgid()}", "--cap-drop=ALL", "--security-opt=no-new-privileges",
           "--tmpfs", f"/tmp/pika:uid={os.getuid()},gid={os.getgid()},mode=700",
           "-e", "HOME=/tmp/pika", "-e", "USER=pika", "-e", "PIKA_MASTER_URI",
           "--workdir", str(cwd or ROOT)]
    if name:
        cmd += ["--name", name]
    if Path("/etc/localtime").is_file():
        cmd += mount("/etc/localtime")
    for path in readonly:
        cmd += mount(path)
    if interactive:
        cmd.append("-it" if sys.stdin.isatty() and sys.stdout.isatty() else "-i")
    for name in ("src", "scripts/ros", "scripts/install", "scripts/devices", "tests/manual",
                 "urdf", ".venv/native", ".venv/install", ".venv/lib/python3.8/site-packages"):
        cmd += mount(ROOT / name)
    cmd += mount(ROS, writable=True) + mount(ROOT / "configs", writable=True)
    cmd += mount(config, "/tmp/pika/.config/libsurvive", writable=True)
    if dataset:
        directory = Path(dataset).resolve()
        directory.mkdir(parents=True, exist_ok=True)
        cmd += mount(directory, writable=True)
    if hardware:
        cmd += list(devices())
        for name in ("/run/udev/data", "/etc/udev/rules.d/70-pika-sense.rules"):
            if Path(name).exists():
                cmd += mount(name)
        for key in ("pika_L_code", "pika_R_code"):
            cmd += ["-e", key]
        if os.environ.get("DISPLAY") and Path("/tmp/.X11-unix").is_dir():
            cmd += ["-e", "DISPLAY", "-e", "QT_X11_NO_MITSHM=1", "--hostname", socket.gethostname()]
            cmd += mount("/tmp/.X11-unix")
            auth = Path(os.getenv("XAUTHORITY") or Path.home() / ".Xauthority")
            if auth.is_file():
                cmd += mount(auth, "/tmp/pika.Xauthority") + ["-e", "XAUTHORITY=/tmp/pika.Xauthority"]
    return client(*cmd, image(), "bash", str(ROOT / "scripts/ros/run.sh"), *map(str, args))


def run_capture(command):
    # Keep the host viewer alive while Docker owns the terminal. With redirected
    # stdin Docker forwards SIGINT to PID 1; allow ROS to finish its shutdown.
    with subprocess.Popen(command) as client:
        try:
            return client.wait()
        except KeyboardInterrupt:
            return client.wait()
