"""Project-local Python 3.10 tools, isolated from the Noetic Python 3.8 process."""
import json
import os
from pathlib import Path
import subprocess

import yaml

from .host import ROOT
from .ui import console

PROJECT = ROOT / "scripts/lerobot"
KINEMATICS = ROOT / "scripts/kinematics"
RECORDING = ROOT / "scripts/recording"
PYTHON = PROJECT / ".venv/bin/python"
VIEWER = PROJECT / ".venv/bin/rerun"
CONFIG = ROOT / "configs/visualize.yaml"


def environment():
    cache = ROOT / ".cache/huggingface"
    env = dict(os.environ, HF_HUB_OFFLINE="1", HF_DATASETS_OFFLINE="1", SVT_LOG="1",
               HF_HOME=str(cache), HF_DATASETS_CACHE=str(cache / "datasets"),
               HF_DATASETS_DISABLE_PROGRESS_BARS="1", RERUN_ANALYTICS_ENABLED="false")
    for key in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "PYTHONPATH", "PYTHONHOME", "LD_LIBRARY_PATH"):
        env.pop(key, None)
    return env


def _sync(project, title):
    # scripts/ros/run.sh resets PATH. uv run exposes its own executable to child processes.
    command = [os.environ.get("UV", "uv"), "sync", "--locked", "--project", str(project), "--python", "3.10",
               "--cache-dir", str(ROOT / ".cache/uv")]
    with console.status(f"正在检查 {title} 环境…", spinner="dots"):
        subprocess.run(command, env=environment(), check=True)


def install():
    _sync(PROJECT, "LeRobot 和 Rerun")


def install_kinematics():
    _sync(KINEMATICS, "Pinocchio")


def start_recording(url, destination):
    """Keep Chromium and encoding out of the ROS and Pinocchio processes."""
    _sync(RECORDING, "网页录制")
    return subprocess.Popen(
        [RECORDING / ".venv/bin/python", "-u", RECORDING / "record.py", url, destination],
        stdin=subprocess.PIPE, start_new_session=True, cwd=ROOT, env=environment(),
    )


def execute_kinematics():
    install_kinematics()
    python = KINEMATICS / ".venv/bin/python"
    env = dict(environment(), OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    os.execve(python, [python, "-u", KINEMATICS / "check.py"], env)


def execute(script, cfg):
    install()
    path = Path(__file__).resolve().parents[1] / "dataset" / script
    os.execve(PYTHON, [PYTHON, "-u", path, json.dumps(cfg, ensure_ascii=False)], environment())


def load_visualization():
    cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    if not isinstance(cfg, dict) or set(cfg) != {"datasetDir", "episodeIndex"}:
        raise ValueError("请在 visualize.yaml 中填写 datasetDir 和 episodeIndex。")
    if not isinstance(cfg["datasetDir"], str) or not cfg["datasetDir"].strip():
        raise ValueError("请在 visualize.yaml 中填写 LeRobot 数据集目录。")
    path = (ROOT / Path(cfg["datasetDir"]).expanduser()).resolve()
    if not (path / "meta/info.json").is_file():
        raise ValueError(f"未找到 LeRobot 数据集：{path}")
    if type(cfg["episodeIndex"]) is not int or cfg["episodeIndex"] < 0:
        raise ValueError("episodeIndex 须为非负整数。")
    return dict(cfg, datasetDir=str(path))
