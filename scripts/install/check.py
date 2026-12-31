"""Offline preflight. Resolve every Sense/capture node and its shared libraries."""
import shlex
import subprocess
import sys
from pathlib import Path

import cv2
import dm_env
import h5py
import numpy as np
import pcl
import ros_numpy
import roslaunch
import roslib.packages
import rospy
import tf
from cv_bridge import CvBridge
from data_msgs.msg import Gripper
from scipy.spatial.transform import Rotation

from pika_data_collection.devices.tracking import TRACKERS_LAUNCH
from pika_data_collection.common.ui import console
from pika_data_collection.ros.view import VIEW, launch_file, sense_config

venv = Path(__file__).resolve().parents[2] / ".venv"
pika = venv / "install"
for module in (rospy, roslaunch, pcl, ros_numpy):
    if venv not in Path(module.__file__).resolve().parents:
        raise SystemExit(f"模块路径异常：{module.__file__}")
bridge = CvBridge()
frame = np.zeros((2, 2, 3), dtype=np.uint8)
bridge.imgmsg_to_cv2(bridge.cv2_to_imgmsg(frame, "bgr8"), "rgb8")
print(f"Python {sys.version.split()[0]}, OpenCV {cv2.__version__}, {Gripper._type}, ROS Noetic")

binaries = {pika / "lib/librealsense2_camera.so", pika / "lib/survive-cli"}
binaries.update((pika / "lib/plugins").glob("*.so"))
launches = [(launch_file("pika_locator", "get_code.launch"), []), (TRACKERS_LAUNCH, [])]
# Use distinct test ports to verify ROS resolves each side without hardware.
test_ports = {"l": "2-4.1", "r": "2-3.1"}
for mode in ("single", "multi"):
    ports = [f"{side}_depth_usb_port:={port}" for side, port in test_ports.items()] if mode == "multi" else []
    launches.append((launch_file("sensor_tools", f"open_{mode}_sensor.launch"), ports))
    launches.append((launch_file("sensor_tools", f"open_{mode}_sensor.launch", rviz_enabled=False), ports))
    for action in ("capture", "sync"):
        launches.append((pika / f"share/data_tools/launch/run_data_{action}.launch", [f"type:={mode}_pika"]))

for path, args in launches:
    config = roslaunch.config.load_config_default([(str(path), args)], None, assign_machines=False)
    if path.name == "open_multi_sensor.launch":
        for side, port in test_ports.items():
            key = f"/camera_{side}/realsense2_camera"
            if (config.params[key + "/usb_port_id"].value != port
                    or config.params[key + "/serial_no"].value):
                raise SystemExit(f"{key} 的 USB 端口配置异常。")
        right = next(n for n in config.nodes if n.namespace == "/camera_r/" and n.name == "realsense2_camera")
        prefix = shlex.split(right.launch_prefix or "")
        if (len(prefix) != 3 or not Path(prefix[1]).is_file()
                or prefix[2] != "/camera_l/color/camera_info"):
            raise SystemExit("双台相机启动顺序配置异常。")
    if path == TRACKERS_LAUNCH:
        if [node.type for node in config.nodes] != ["get_code"]:
            raise SystemExit("定位器识别节点配置异常。")
    elif not path.name.startswith("run_data_"):
        views = [shlex.split(node.args) for node in config.nodes if node.type == "rviz"]
        expected = [] if path.name.startswith("capture_") else [["-d", str(VIEW)]]
        if path.name in ("open_multi_sensor.launch", "open_single_sensor.launch"):
            expected = [["-d", str(sense_config(path.name == "open_multi_sensor.launch"))]]
        previews = [node for node in config.nodes if node.package == "pika_rviz"]
        if len(previews) != int(path.name.startswith("open_")):
            raise SystemExit(f"{path} 中的 Sense 预览节点配置异常")
        if views != expected:
            raise SystemExit(f"{path} 中的 RViz 配置异常")
    for node in config.nodes:
        paths = roslib.packages.find_node(node.package, node.type)
        if node.package == "pika_rviz":
            if not paths or Path(paths[0]).resolve() != venv.parent / "scripts/ros/pika_rviz/sense_tf.py":
                raise SystemExit("未找到 Pika Sense 模型预览节点。")
            continue
        if not paths or venv not in Path(paths[0]).resolve().parents:
            raise SystemExit(f"缺少本地节点：{node.package}/{node.type}")
        if not node.type.endswith(".py"):
            binaries.add(Path(paths[0]))

for binary in sorted(binaries):
    result = subprocess.run(["ldd", "-r", binary], capture_output=True, text=True)
    errors = [line for line in (result.stdout + result.stderr).splitlines()
              if "not found" in line or "undefined symbol" in line or "=> /opt/ros/" in line]
    if errors or result.returncode:
        raise SystemExit(f"{binary}:\n" + "\n".join(errors or [result.stderr]))
console.print("检查通过，定位器与 Sense 的 RViz 视图、采集与同步节点、RealSense 和 Vive 库均已就绪。", style="bright_green")
