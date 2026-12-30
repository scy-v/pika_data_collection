"""Generate project launch files without changing the vendor installation."""
import shlex
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

import yaml

from ..common.host import ROOT

VIEW = ROOT / "configs/vive.rviz"
SHARE = ROOT / ".venv/install/share"
OUTPUT = ROOT / ".ros/launch"


def _write(tree, filename):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    target = OUTPUT / filename
    with TemporaryDirectory(dir=OUTPUT) as tmp:
        path = Path(tmp) / filename
        tree.write(path, encoding="utf-8")
        path.replace(target)
    return target


def _dual_cameras(tree):
    # A D405's USB serial identifies the bound device but differs from the
    # RealSense serial. The ROS driver accepts the sysfs port directly.
    root = tree.getroot()
    multi = root.find("include[@file='$(find realsense2_camera)/launch/multi_camera.launch']")
    source = SHARE / "realsense2_camera/launch/includes/nodelet.launch.xml"
    if multi is None or not source.is_file():
        raise SystemExit("缺少双台 RealSense 启动配置。")
    root.remove(multi)
    right = ET.parse(source)
    loader = right.find("node[@name='realsense2_camera']")
    if loader is None or right.find("arg[@name='usb_port_id']") is None:
        raise SystemExit("当前 RealSense 驱动不支持按 USB 端口启动。")
    # Start the right driver only once the left driver has opened its device.
    script = ROOT / "scripts/devices/wait_camera.py"
    loader.set("launch-prefix", f"python {shlex.quote(str(script))} $(arg left_info)")
    loader.set("output", "screen")
    right.getroot().insert(0, ET.Element("arg", name="left_info"))
    right_path = _write(right, "right_camera.launch.xml")
    for side, path in (("l", source), ("r", right_path)):
        port = f"{side}_depth_usb_port"
        arg = root.find(f"arg[@name='{side}_depth_camera_no']")
        if arg is None:
            raise SystemExit("双台启动文件缺少深度相机参数。")
        arg.attrib = {"name": port}
        namespace = f"$(arg name)/camera_{side}"
        group = ET.SubElement(root, "group", ns=namespace)
        include = ET.SubElement(group, "include", file=str(path))
        ET.SubElement(include, "arg", name="usb_port_id", value=f"$(arg {port})")
        ET.SubElement(include, "arg", name="tf_prefix", value=namespace)
        if side == "r":
            ET.SubElement(include, "arg", name="left_info", value="$(arg name)/camera_l/color/camera_info")
        for stream in ("color", "depth"):
            for key in ("fps", "width", "height"):
                ET.SubElement(include, "arg", name=f"{stream}_{key}", value=f"$(arg camera_{key})")


def sense_config(multi):
    return OUTPUT / ("sense_multi.rviz" if multi else "sense_single.rviz")


def _sense_preview(root, rviz, multi):
    ET.SubElement(rviz, "env", name="DISABLE_ROS1_EOL_WARNINGS", value="1")
    devices = [["left_sense", "_l"], ["right_sense", "_r"]] if multi else [["sense", ""]]
    source = ROOT / "urdf/pika_sense/pika_sense.urdf"
    model = ET.parse(source)
    for mesh in model.iter("mesh"):
        mesh.set("filename", (source.parent / mesh.get("filename")).as_uri())
    # RViz 1 displays the linear mesh colours without the web viewer's sRGB pass.
    for color in model.iter("color"):
        *rgb, alpha = color.get("rgba").split()
        color.set("rgba", " ".join([f"{float(c) ** (1 / 2.2):.5f}" for c in rgb] + [alpha]))
    path = _write(model, "sense.urdf")
    ET.SubElement(root, "param", name="pika_sense_description", textfile=str(path))
    node = ET.SubElement(root, "node", pkg="pika_rviz", type="sense_tf.py", name="pika_sense_view")
    ET.SubElement(node, "rosparam", param="devices").text = yaml.safe_dump(devices)
    # Isolate the model's internal transforms from the sensor TF tree.
    for item in (node, rviz):
        ET.SubElement(item, "remap", {"from": "/tf", "to": "/pika_sense_view/tf"})
    config = yaml.safe_load(VIEW.read_text())
    manager = config["Visualization Manager"]
    manager["Views"]["Current"]["Focal Point"].update(X=-0.09, Y=0.09, Z=0.12)
    displays = manager["Displays"]
    tf = next(d for d in displays if d["Class"] == "rviz/TF")
    tf["Frames"] = {"All Enabled": False, "base_link": {"Value": True}}
    tf["Show Arrows"] = False
    tf["Show Names"] = False
    tf["Marker Scale"] = 0.36
    for prefix, _ in devices:
        for link in model.findall("link"):
            tf["Frames"][prefix + "/" + link.get("name")] = {"Value": False}
        tf["Frames"][prefix + "/tcp"] = {"Value": True}
        displays.append({"Class": "rviz/RobotModel", "Name": prefix.replace("_", " ").title(),
                         "Enabled": True, "Robot Description": "/pika_sense_description",
                         "TF Prefix": prefix, "Visual Enabled": True, "Collision Enabled": False})
    target = sense_config(multi)
    target.write_text(yaml.safe_dump(config, sort_keys=False))
    rviz.set("args", f'-d "{target}"')


def launch_file(package, filename, *, rviz_enabled=True):
    # The vendor launch files hard-code the RViz path. Sensor launches include
    # a separate locator launch, while get_code.launch starts RViz directly.
    source = SHARE / package / "launch" / filename
    if not source.is_file():
        raise SystemExit("缺少启动文件，请先运行 uv run pika install。")
    tree = ET.parse(source)
    if package == "sensor_tools":
        if filename == "open_multi_sensor.launch":
            _dual_cameras(tree)
        include = tree.find("include[@file='$(find pika_locator)/launch/pika_single_locator.launch']")
        if include is None:
            include = tree.find("include[@file='$(find pika_locator)/launch/pika_double_locator.launch']")
        if include is None:
            raise SystemExit(f"{source} 中缺少定位器启动项")
        locator = Path(include.get("file")).name
        include.set("file", str(launch_file("pika_locator", locator, rviz_enabled=rviz_enabled)))
    else:
        rviz = tree.find("node[@pkg='rviz']")
        if rviz is None or not VIEW.is_file():
            raise SystemExit(f"无法为 {source} 配置 RViz")
        if rviz_enabled:
            if filename in ("pika_single_locator.launch", "pika_double_locator.launch"):
                _sense_preview(tree.getroot(), rviz, filename == "pika_double_locator.launch")
            else:
                rviz.set("args", f'-d "{VIEW}"')
        else:
            tree.getroot().remove(rviz)

    return _write(tree, filename if rviz_enabled else "capture_" + filename)
