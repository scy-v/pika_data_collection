"""Public commands for the project-local AgileX Pika Sense environment."""
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

import typer
import yaml

from .devices import binding
from .capture import capture_config, frame_check
from .dataset import export_config, sync_config, sync_output
from .common import docker, host, tools_env
from .ros import view
from .common.ui import console, section

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
app = typer.Typer(
    name="pika",
    help="安装与运行 Pika Sense 数据采集工具。",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)


def _launch_view(package, filename, *args):
    _ros("roslaunch", view.launch_file(package, filename), *args)


def _ros_command(*args, **options):
    return docker.command(*args, **options)


def _ros(*args, **options):
    command = _ros_command(*args, **options)
    sys.stdout.flush()
    sys.stderr.flush()
    os.execvp(command[0], command)


def _finish_docker():
    section("Docker 镜像  ·  Ubuntu 20.04")
    try:
        docker.build()
    except (subprocess.CalledProcessError, OSError) as exc:
        typer.echo(f"镜像构建失败：{exc}\n重试命令：uv run pika docker-setup", err=True)
        raise typer.Exit(1) from exc
    section("安装检查")
    check()


@app.command("docker-setup")
def docker_setup():
    """配置 Docker 权限，构建镜像并检查 ROS1 环境。"""
    host.check_host()
    section("Docker 权限")
    try:
        if not docker.ensure_access():
            console.print("已取消 Docker 配置。", style="bright_yellow")
            return
    except (subprocess.CalledProcessError, OSError) as exc:
        typer.echo(f"Docker 配置失败：{exc}", err=True)
        raise typer.Exit(1) from exc
    _finish_docker()


@app.command()
def install():
    """安装 Docker 版 ROS1、Pika、LeRobot、Rerun 和 Pinocchio。"""
    host.check_host()
    failed = False
    try:
        section("Ubuntu 系统依赖")
        host.install_packages()
        section("Docker 权限")
        try:
            ready = docker.ensure_access(installing=True)
        except (subprocess.CalledProcessError, OSError) as exc:
            console.print(f"Docker 配置失败：{exc}", style="bright_red")
            ready, failed = False, True
        if not ready:
            console.print("暂跳过 Docker 配置，继续安装其他依赖。", style="bright_yellow")
        section("ROS Noetic 和 Pika")
        subprocess.run([sys.executable, "-I", SCRIPTS / "install/install_native.py"], check=True)
        console.print("ROS Noetic 和 Pika 运行包已就绪，使用 Docker 启动。", style="bright_green")
        section("LeRobot 和 Rerun")
        tools_env.install()
        section("Pinocchio 双臂运动学")
        tools_env.install_kinematics()
    except (subprocess.CalledProcessError, OSError) as exc:
        typer.echo(f"安装未完成：{exc}", err=True)
        raise typer.Exit(1) from exc
    if ready:
        return _finish_docker()
    section("安装结果")
    console.print("其他依赖已安装。", style="bright_green")
    console.print("运行 ROS1 前，请完成 Docker 权限配置、镜像构建和安装检查。")
    console.print("uv run pika docker-setup", style="bold bright_blue")
    if failed:
        raise typer.Exit(1)


@app.command()
def check():
    """检查 ROS 节点和动态库，无需连接硬件。"""
    _ros("python", SCRIPTS / "install/check.py", hardware=False)


@app.command()
def smoke():
    """启动临时 ROS 主节点，测试消息收发。"""
    _ros("python", ROOT / "tests/manual/ros_smoke.py", hardware=False)


@app.command()
def bind(
    single: bool = typer.Option(False, "--single", help="使用单台 USB 规则。"),
    multi: bool = typer.Option(False, "--multi", help="依次确认左右鱼眼画面并绑定 USB 端口。"),
):
    """配置单台或双台 Sense 的 USB 权限和设备名。"""
    if single and multi:
        raise typer.BadParameter("请在 --single 和 --multi 中选择一个。")
    try:
        binding.bind(single, multi)
    except (subprocess.CalledProcessError, OSError) as exc:
        typer.echo(f"USB 配置失败：{exc}", err=True)
        raise typer.Exit(1) from exc


@app.command()
def calibrate(
    force: bool = typer.Option(False, "--force", help="首次校准或更改基站数量、频道时使用。"),
):
    """预览定位器和基站方位，按 Y 开始基站校准。"""
    from .devices import calibration
    raise typer.Exit(calibration.main(["--force-calibrate"] if force else []))


@app.command()
def trackers(
    motion: bool = typer.Option(False, "--motion", help="通过移动设备识别左右手。"),
    view_only: bool = typer.Option(False, "--view", help="只在 RViz 中查看定位器坐标系。"),
):
    """通过 USB 或移动识别左右定位器并保存编号。"""
    if motion and view_only:
        raise typer.BadParameter("请在 --motion 和 --view 中选择一个。")
    if view_only:
        return _launch_view("pika_locator", "get_code.launch")
    if not motion:
        binding.wait_for_trackers()
    args = ["--motion"] if motion else []
    _ros("python", "-m", "pika_data_collection.devices.tracking", *args)


@app.command()
def sensor(
    serial: Optional[Path] = typer.Option(None, help="单台串口，默认 /dev/ttyUSB50。"),
    fisheye: Optional[int] = typer.Option(None, min=0, help="单台鱼眼相机编号，默认 50。"),
    multi: bool = typer.Option(False, "--multi", help="读取已保存的左右手绑定。"),
):
    """启动 Pika Sense 和 RViz，测试传感器与定位。"""
    filename, args = sensor_launch(multi, serial, fisheye)
    _launch_view("sensor_tools", filename, *args)


def sensor_launch(multi, serial=None, fisheye=None):
    if multi:
        if serial is not None or fisheye is not None:
            raise typer.BadParameter("--serial 和 --fisheye 仅适用于单台。")
        try:
            units = binding.load_pair()
            args = []
            for number, side in enumerate(binding.SIDES, 50):
                port = Path(f"/dev/ttyUSB{number}")
                _check_devices(port, number)
                args.extend([f"{side[0]}_serial_port:={port}", f"{side[0]}_fisheye_port:={number}",
                             f"{side[0]}_depth_usb_port:={units[side]['depth']}"])
            binding.use_trackers(units)
        except (OSError, ValueError) as exc:
            raise typer.BadParameter(f"双台启动失败：{exc}") from exc
        return "open_multi_sensor.launch", args
    if serial is None and fisheye is None:
        binding.check_single()
    serial = serial or Path("/dev/ttyUSB50")
    fisheye = 50 if fisheye is None else fisheye
    _check_devices(serial, fisheye)
    return "open_single_sensor.launch", [f"serial_port:={serial}", f"fisheye_port:={fisheye}"]


def _check_devices(serial, fisheye):
    for device in (serial, Path(f"/dev/video{fisheye}")):
        if not os.access(device, os.R_OK | os.W_OK):
            raise typer.BadParameter(f"无法访问 {device}，请运行 uv run pika bind 后重新插拔。")


@app.command()
def capture(
    episode: Optional[int] = typer.Option(None, "--episode", "-e", help="新采集序号。"),
    directory: Optional[Path] = typer.Option(None, "--dir", help="临时指定保存目录。"),
    multi: Optional[bool] = typer.Option(None, "--multi/--single", help="临时指定设备模式。"),
    index: Optional[int] = typer.Argument(None, help="采集序号，可代替 --episode。"),
):
    """读取 configs/capture.yaml，自动启动或复用传感器并采集数据。"""
    if index is not None and episode is not None:
        raise typer.BadParameter("请只指定一个采集序号。")
    try:
        cfg = capture_config.load(index if index is not None else episode, directory, multi)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    if cfg.get("visualize", True) and not tools_env.VIEWER.is_file():
        try:
            tools_env.install()
        except (OSError, subprocess.CalledProcessError) as exc:
            console.print(f"Rerun 安装失败，继续无预览采集：{exc}", style="bright_yellow")
            cfg["visualize"] = False
    from .capture import live_preview
    with live_preview.host_viewer(cfg) as channel:
        if channel:
            cfg["preview_socket"] = channel
        else:
            cfg["visualize"] = False
        command = _ros_command("python", "-m", "pika_data_collection.capture.recording",
                               json.dumps(cfg, ensure_ascii=False), dataset=cfg["datasetDir"])
        raise typer.Exit(docker.run_capture(command))


@app.command("check-data")
def check_data(source: Optional[Path] = typer.Argument(None, help="任务目录或单个 episode。")):
    """检查 capture.yaml 中 checkDir 指定目录的丢帧情况。"""
    try:
        path = capture_config.check_directory() if source is None else source.expanduser().resolve()
        passed = frame_check.check_dataset(path)
    except (ValueError, OSError, yaml.YAMLError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    if not passed:
        raise typer.Exit(1)


@app.command()
def sync():
    """读取 configs/sync.yaml，同步指定任务的传感器数据。"""
    try:
        cfg = sync_config.load()
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    command = _ros_command("roslaunch", "data_tools", "run_data_sync.launch", *sync_config.launch_args(cfg),
                           hardware=False, interactive=False, dataset=cfg["datasetDir"])
    try:
        status = sync_output.run(command, cfg)
    except OSError as exc:
        raise typer.BadParameter(str(exc)) from exc
    raise typer.Exit(status)


@app.command()
def lerobot():
    """读取 configs/lerobot.yaml，将同步后的双手数据转为 LeRobot v3.0。"""
    try:
        cfg = export_config.load()
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    _run_tool("lerobot_export.py", cfg)


def _run_tool(script, cfg):
    try:
        tools_env.execute(script, cfg)
    except subprocess.CalledProcessError as exc:
        raise typer.Exit(exc.returncode) from exc


@app.command()
def visualize():
    """按 configs/visualize.yaml 在 Rerun 中回放一条 LeRobot 记录。"""
    try:
        cfg = tools_env.load_visualization()
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    _run_tool("rerun_view.py", cfg)


@app.command()
def kinematics():
    """读取 configs/kinematics.yaml，检查同步轨迹的双臂逆解并按配置回放。"""
    try:
        tools_env.execute_kinematics()
    except subprocess.CalledProcessError as exc:
        raise typer.Exit(exc.returncode) from exc
    except OSError as exc:
        raise typer.BadParameter(f"无法启动运动学检查：{exc}") from exc


@app.command()
def model(port: int = typer.Option(8765, min=1, max=65535),
          browser: bool = typer.Option(True, "--browser/--no-browser")):
    """在本地网页查看双臂机器人和手持 Pika Sense。"""
    from .visualization.model_viewer import serve

    try:
        serve(ROOT, port, browser)
    except OSError as exc:
        raise typer.BadParameter(f"无法启动预览，请检查端口 {port} 或用 --port 更换端口。{exc}") from exc


@app.command("exec", context_settings={"allow_extra_args": True, "ignore_unknown_options": True,
                                       "allow_interspersed_args": False})
def execute(ctx: typer.Context, command: str = typer.Argument(..., help="例如 rostopic list"),
            mount_ro: Optional[List[Path]] = typer.Option(None, "--mount-ro", exists=True, resolve_path=True,
                                                        help="只读挂载额外的资源目录。")):
    """在项目 ROS 环境中运行命令。"""
    _ros(command, *ctx.args, readonly=mount_ro or ())


def main():
    os.environ.update(LC_ALL="C.UTF-8")
    app()
