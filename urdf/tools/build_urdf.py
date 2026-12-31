# /// script
# requires-python = ">=3.10,<3.11"
# dependencies = [
#   "cadquery-ocp-novtk==7.9.3.1.1", "numpy==2.2.6", "scipy==1.15.3",
#   "trimesh==5.2.6", "fast-simplification==0.2.0",
# ]
# ///
"""Rebuild standalone models from the 0619 assembly, 303 kit and local ROS packages."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import numpy as np
import trimesh
from scipy.spatial.transform import Rotation
from OCP.BRep import BRep_Tool
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.STEPControl import STEPControl_Reader
from OCP.StlAPI import StlAPI_Writer
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDF import TDF_Label, TDF_LabelSequence
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_SOLID, TopAbs_FACE
from OCP.TopoDS import TopoDS
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.XCAFDoc import XCAFDoc_DocumentTool

if __package__:
    from . import urdf_finishes
else:
    import urdf_finishes

ROOT = Path(__file__).resolve().parents[2]
PLATFORM = "航发双臂平台0619.STEP"
KIT = "303-横屏头部与颈部-STEP.zip"
HEAD = "303-横屏头部.STEP"
NECK = "303-颈部.STEP"
# Assembly order and registration below are specific to these STEP revisions.
HASHES = {
    PLATFORM: "926545d945d750dafd06bf61a4344371dff0108d3a41c3ed9d91c67a371a9169",
    HEAD: "f6155be364f04061cae5d8c1610d6b009d5be547875a514667748f22db982c87",
    NECK: "ab9b087012cfdc1c0e370ba716b813e02813cedd82e656f86ce285cc9f8e0256",
}
# Only the external platform, cabinet, shoulder shell and mounting structure.
# Omit the old display, arm assemblies, PGI tools and enclosed electronics.
# 13 and 145 occupy the same front face. Keep the folded cover matching 144.
GROUPS = {
    "chassis": [14], "cabinet": [*range(12), 15, 16, 144, 145, 146],
    "deck": [17], "torso": [103, 104, 117, 118, 119, 120],
    "trim": [121, 122, 140, 141],
}
WHITE = "0.83 0.82 0.79 1"
STEEL = "0.59 0.585 0.55 1"
DARK = "0.09 0.12 0.15 1"


def verify(path):
    digest = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != HASHES[path.name]:
        raise ValueError(f"CAD 版本不匹配，请重新核对装配顺序和安装面：{path}")


def tessellate(shape, file):
    BRepMesh_IncrementalMesh(shape, 0.3, False, 0.28, False)
    if file.stem == "14":
        # The large chassis contains a few faces that OCCT may fail to mesh.
        faces = TopExp_Explorer(shape, TopAbs_FACE)
        missing = []
        while faces.More():
            face = TopoDS.Face_s(faces.Current())
            if BRep_Tool.Triangulation_s(face, TopLoc_Location()) is None:
                BRepMesh_IncrementalMesh(face, 0.05, False, 0.15, False)
                if BRep_Tool.Triangulation_s(face, TopLoc_Location()) is None:
                    props = GProp_GProps()
                    BRepGProp.SurfaceProperties_s(face, props)
                    missing.append(abs(props.Mass()))
            faces.Next()
        if missing:
            print(f"底盘有 {len(missing)} 个未网格化的面，合计 {sum(missing):.3f} mm²。", flush=True)
    writer = StlAPI_Writer()
    writer.ASCIIMode = False
    if not writer.Write(shape, str(file)):
        raise ValueError(f"无法生成网格：{file}")


def platform_parts(path, raw):
    # Traverse occurrences, preserving nested assembly placements, including repeats.
    doc = TDocStd_Document(TCollection_ExtendedString("doc"))
    reader = STEPCAFControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone or not reader.Transfer(doc):
        raise ValueError(path)
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    roots = TDF_LabelSequence()
    tool.GetFreeShapes(roots)
    selected = {i for ids in GROUPS.values() for i in ids}
    count = 0

    def visit(label, loc):
        nonlocal count
        children = TDF_LabelSequence()
        if tool.GetComponents_s(label, children):
            for i in range(1, children.Length() + 1):
                ref, child = children.Value(i), TDF_Label()
                tool.GetReferredShape_s(ref, child)
                visit(child, loc * tool.GetLocation_s(ref))
        else:
            if count in selected:
                tessellate(tool.GetShape_s(label).Moved(loc), raw / f"{count}.stl")
            count += 1

    for i in range(1, roots.Length() + 1):
        visit(roots.Value(i), TopLoc_Location())
    if count != 147:
        raise ValueError(f"平台零件数量异常：{count}")


def kit_parts(path, raw, prefix, expected):
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone or not reader.TransferRoots():
        raise ValueError(path)
    solids = TopExp_Explorer(reader.OneShape(), TopAbs_SOLID)
    count = 0
    while solids.More():
        tessellate(solids.Current(), raw / f"{prefix}{count}.stl")
        count += 1
        solids.Next()
    if count != expected:
        raise ValueError(f"头颈零件数量异常：{count}")


def extract(folder, raw):
    verify(folder / PLATFORM)
    with ZipFile(folder / KIT) as archive:
        for name in (HEAD, NECK):
            (raw / name).write_bytes(archive.read(name))
            verify(raw / name)
    print("正在解析双臂平台 STEP，首次转换需要几分钟…", flush=True)
    platform_parts(folder / PLATFORM, raw)
    print("正在转换 303 横屏头部和颈部…", flush=True)
    kit_parts(raw / HEAD, raw, "h0_", 18)
    kit_parts(raw / NECK, raw, "h1_", 1)


def fixed(robot, parent, child, xyz, rpy="0 0 0"):
    link = ET.SubElement(robot, "link", name=child)
    joint = ET.SubElement(robot, "joint", name=child + "_joint", type="fixed")
    ET.SubElement(joint, "parent", link=parent)
    ET.SubElement(joint, "child", link=child)
    ET.SubElement(joint, "origin", xyz=xyz, rpy=rpy)
    return link


def box(link, xyz, size):
    collision = ET.SubElement(link, "collision")
    ET.SubElement(collision, "origin", xyz=xyz)
    ET.SubElement(ET.SubElement(collision, "geometry"), "box", size=size)


def add_cad(robot, raw, dest):
    # STEP mm, Y up. The original panel points along STEP -X (robot +X).
    pedestal = robot.find("link[@name='pedestal']")
    foot = ET.SubElement(robot, "link", name="base_footprint")
    # Keep the old base_link -> pedestal correction, place pedestal on the deck.
    mount = ET.SubElement(robot, "joint", name="platform_to_base", type="fixed")
    ET.SubElement(mount, "parent", link="base_footprint")
    ET.SubElement(mount, "child", link="base_link")
    ET.SubElement(mount, "origin", xyz="0.254165683411491 0.000122161262930 1.394938211567880")
    neck = fixed(robot, "base_footprint", "neck_303", "0.25 0 1.440998", "0 0 3.141592653589793")
    head = fixed(robot, "neck_303", "head_303", "0.045 0 0.23775")
    # Shell collision proxies only. No wheel, neck or display actuation.
    box(foot, "0 0 0.23575", "0.91 0.796 0.4715")
    box(foot, "0 0 0.6155", "0.90 0.70 0.288")
    box(pedestal, "0 0 0.315", "0.19 0.23 0.63")
    box(pedestal, "0 0 0.695", "0.40 0.215 0.14")
    box(neck, "0 0 0.119", "0.06 0.06 0.238")
    box(head, "0.084 0 -0.005", "0.108 0.302 0.28")

    def mesh(link, name, ids, origin, axes, color, budget=None):
        parts = []
        for i in ids:
            part = trimesh.load_mesh(raw / f"{i}.stl")
            if name == "cabinet" and i < 12:
                # The enclosed extrusions have dense grooves and internal bores.
                part = part.convex_hull
            # Preserve the flat front panel around the six sockets and two vents.
            elif budget and len(part.faces) > budget and not (name == "cabinet" and i == 145):
                part = part.simplify_quadric_decimation(face_count=budget)
            parts.append(part)
        model = trimesh.util.concatenate(parts)
        model.vertices = (model.vertices - origin) @ np.array(axes).T / 1000
        filename = f"meshes/platform/{name}.stl"
        (dest / filename).parent.mkdir(parents=True, exist_ok=True)
        model.export(dest / filename)
        visual = ET.SubElement(link, "visual", name=name)
        ET.SubElement(ET.SubElement(visual, "geometry"), "mesh", filename=filename)
        ET.SubElement(ET.SubElement(visual, "material", name=name + "_finish"), "color", rgba=color)

    floor = [-216.2035, 19.25, 1364.543]
    body = [-466.2035, 778.7477, 1364.543]
    base_axes = [[-1, 0, 0], [0, 0, 1], [0, 1, 0]]
    pedestal_axes = [[0, 0, 1], [1, 0, 0], [0, 1, 0]]  # pedestal has +90 deg yaw
    for name, color, budget in (("chassis", WHITE, 55000), ("cabinet", WHITE, 2500), ("deck", STEEL, 9000)):
        mesh(foot, name, GROUPS[name], floor, base_axes, color, budget)
    for name, color in (("torso", WHITE), ("trim", DARK)):
        mesh(pedestal, name, GROUPS[name], body, pedestal_axes, color, 14000)
    kit_axes = [[1, 0, 0], [0, 0, -1], [0, 1, 0]]
    mesh(neck, "neck", ["h1_0"], [-45, -237.75, -46.8], kit_axes, WHITE)
    for name, indices, color in (("housing", [0, 1, 3, 4, 5, 8, 9, 10, 11], WHITE),
                                 ("screen", [2, 6, 7], DARK), ("hardware", range(12, 18), STEEL)):
        mesh(head, name, [f"h0_{i}" for i in indices], [0, 0, -46.8], kit_axes, color)


def localize(robot, packages, dest):
    for element in robot.iter("mesh"):
        pkg, path = element.get("filename").removeprefix("package://").split("/", 1)
        target = dest / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(packages[pkg] / path, target)
        element.set("filename", path)
    # Some URDF readers reject unnamed materials, even when the color is inline.
    for i, material in enumerate(robot.iter("material")):
        if not material.get("name"):
            material.set("name", f"finish_{i}")


def reverse_head_geometry(robot):
    # Rotate both assemblies about the *same* mounting pivot. The head link
    # is 45 mm away from that pivot. Its origin therefore needs -90 mm in
    # head-local coordinates. Keep every original kinematic frame unchanged.
    yaw = "0 0 3.141592653589793"
    for name, x in (("neck_303", 0), ("head_303", -0.090)):
        link = robot.find(f"link[@name='{name}']")
        for visual in link.findall("visual"):
            visual.insert(0, ET.Element("origin", xyz=f"{x:g} 0 0", rpy=yaw))
        collision = link.find("collision/origin")
        cx, cy, cz = map(float, collision.get("xyz").split())
        collision.set("xyz", f"{x-cx:g} {0-cy:g} {cz:g}")
        collision.set("rpy", yaw)


def tilt_head(robot, original_head):
    """Pitch the fixed housing and proxy about the hinge, leaving all link frames unchanged."""
    head = robot.find("link[@name='head_303']")
    pitch = np.deg2rad(15)
    yaw = 0.0 if original_head else np.pi
    pivot = np.array([0.0 if original_head else -.09, 0., 0.])
    turn = Rotation.from_euler("y", pitch if original_head else -pitch)
    for node in head.findall("visual") + head.findall("collision"):
        origin = node.find("origin")
        if origin is None:
            origin = ET.Element("origin", xyz="0 0 0")
            node.insert(0, origin)
        center = np.fromstring(origin.get("xyz"), sep=" ")
        origin.set("xyz", " ".join(f"{x:.10g}" for x in pivot + turn.apply(center - pivot)))
        origin.set("rpy", f"0 {pitch} {yaw}")


def build_station(dest):
    """Place the Valve shell at the tracker-reported Lighthouse pose."""
    source = dest / "source/index_basestation.stl"
    if hashlib.sha256(source.read_bytes()).hexdigest() != (
            "7893c4904fe50223b65a2d43a766a39e597fe9fc3b3ca5a5762af2f4a5509b9b"):
        raise ValueError("基站 STL 版本不匹配，请检查几何分组和坐标。")
    mesh = trimesh.load_mesh(source)
    # Valve STL has Y up, front +Z. libsurvive uses Y up, front -Z.
    # External dimensions only, no calibrated housing-to-optics offset.
    mesh.vertices = (mesh.vertices - mesh.bounds.mean(axis=0)) * [-.001, .001, -.001]
    pieces = sorted(mesh.split(only_watertight=False, repair=False), key=lambda part: -part.area)
    shell = trimesh.util.concatenate([p for i, p in enumerate(pieces) if i not in (1, 4, 5)])
    window = pieces[1]
    mount = trimesh.util.concatenate([p.simplify_quadric_decimation(face_count=1000) for p in pieces[4:6]])
    robot = ET.Element("robot")
    robot.append(ET.Comment(" Valve Corporation, 2019. Adapted under CC BY-NC-SA 4.0. See README.md and LICENSE.TXT. "))
    link = ET.SubElement(robot, "link", name="lighthouse")
    (dest / "meshes").mkdir(parents=True, exist_ok=True)
    for name, model, rgba in (("station_shell", shell, "0.031 0.036 0.044 1"),
                              ("station_window", window, "0.005 0.009 0.016 1"),
                              ("station_mount", mount, "0.47 0.40 0.32 1")):
        file = f"meshes/{name}.stl"
        model.export(dest / file)
        visual = ET.SubElement(link, "visual", name=name)
        ET.SubElement(ET.SubElement(visual, "geometry"), "mesh", filename=file)
        ET.SubElement(ET.SubElement(visual, "material", name=name), "color", rgba=rgba)
    save(robot, dest, "lighthouse_2_0")


def save(robot, folder, name):
    robot.set("name", name)
    ET.indent(robot)
    path = folder / f"{name}.urdf"
    ET.ElementTree(robot).write(path, encoding="utf-8", xml_declaration=True)
    print(f"已生成 {path}")


def build(source, ur, raw, out, original_head=False):
    dual = source / "pika_data_ik_replay_dual_ur5e"
    xacro = dual / "urdf/dual_ur5e_with_pika_grippers.urdf.xacro"
    xml = subprocess.check_output([
        "uv", "run", "pika", "exec", "--mount-ro", str(dual), "--mount-ro", str(ur),
        "env", f"ROS_PACKAGE_PATH={dual}:{ur}",
        "python", ".venv/native/opt/ros/noetic/bin/xacro", str(xacro), "animate_grippers:=true"
    ], cwd=ROOT)
    robot = ET.fromstring(xml)
    for node in list(robot):
        if node.tag == "transmission" or node.get("name") in ("world", "world_to_base_link"):
            robot.remove(node)
    robot.find("link[@name='pedestal']")[:] = []
    dest = out / "mobile_dual_ur5e"
    localize(robot, {"pika_dual_ur5e": dual, "ur_description": ur,
                     "pika_gripper_description": source / "pika_gripper_description"}, dest)
    add_cad(robot, raw, dest)
    if not original_head:
        reverse_head_geometry(robot)
    tilt_head(robot, original_head)
    urdf_finishes.platform(robot.find("link[@name='base_footprint']"), dest)
    # The finished chassis meshes replace this intermediate CAD export.
    (dest / "meshes/platform/chassis.stl").unlink()
    urdf_finishes.tools(robot, dest)
    save(robot, dest, dest.name)

    sensor = source / "pika_sensor_description"
    sense = ET.parse(sensor / "urdf/pika_sensor_description.urdf").getroot()
    dest = out / "pika_sense"
    localize(sense, {"pika_sensor_description": sensor}, dest)
    urdf_finishes.tools(sense, dest, sense=True)
    save(sense, dest, dest.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cad", type=Path, nargs="?", help="包含 0619 STEP 和 303 ZIP 的目录")
    parser.add_argument("--station-only", action="store_true", help="仅从本地原始 STL 重建基站")
    parser.add_argument("--original-head", action="store_true", help="恢复旧版 303 屏幕朝向（底盘 −X）")
    parser.add_argument("--pika-src", type=Path, default=Path.home() / "pika_ros1/pika_ros/src")
    parser.add_argument("--ur-description", type=Path,
                        default=Path.home() / "dual_robot/src/dual_arm/universal_robot/ur_description")
    args = parser.parse_args()
    if args.station_only:
        build_station(ROOT / "urdf/lighthouse_2_0")
        return
    if not args.cad:
        parser.error("请指定 CAD 目录，或使用 --station-only 仅重建基站。")
    with TemporaryDirectory() as tmp:
        raw = Path(tmp)
        extract(args.cad, raw)
        build(args.pika_src.resolve(), args.ur_description.resolve(), raw, ROOT / "urdf", args.original_head)


if __name__ == "__main__":
    main()
