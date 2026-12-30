"""Standalone asset checks, without ROS or CAD dependencies."""
from math import cos, pi, sin
from pathlib import Path
import struct
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1] / "urdf"


def model(name):
    return ET.parse(ROOT / name / (name + ".urdf")).getroot()


class RobotDescriptions(unittest.TestCase):
    def test_trees_and_local_meshes(self):
        for name, root in (("mobile_dual_ur5e", "base_footprint"), ("pika_sense", "base_link"),
                           ("lighthouse_2_0", "lighthouse")):
            robot = model(name)
            links = {link.get("name") for link in robot.findall("link")}
            self.assertEqual(len(links), len(robot.findall("link")))
            parents = {j.find("child").get("link"): j.find("parent").get("link")
                       for j in robot.findall("joint")}
            self.assertEqual(len(parents), len(robot.findall("joint")))
            self.assertEqual(set(parents), links - {root})
            for link in links:
                seen = set()
                while link != root:
                    self.assertNotIn(link, seen)
                    seen.add(link)
                    link = parents[link]
            for mesh in robot.iter("mesh"):
                path = (ROOT / name / mesh.get("filename")).resolve()
                self.assertIn(ROOT / name, path.parents)
                self.assertGreater(path.stat().st_size, 84)

    def test_fixed_reversed_head_and_two_execution_tools(self):
        robot = model("mobile_dual_ur5e")
        joints = {j.get("name"): j for j in robot.findall("joint")}
        neck = joints["neck_303_joint"]
        self.assertEqual(neck.get("type"), "fixed")
        self.assertEqual(neck.find("parent").get("link"), "base_footprint")
        self.assertAlmostEqual(float(neck.find("origin").get("rpy").split()[2]), pi)
        self.assertEqual(joints["head_303_joint"].get("type"), "fixed")
        self.assertEqual(joints["head_303_joint"].find("parent").get("link"), "neck_303")
        self.assertEqual(joints["head_303_joint"].find("origin").get("xyz"), "0.045 0 0.23775")
        for link, x in (("neck_303", 0), ("head_303", -.09)):
            node = robot.find(f"link[@name='{link}']")
            for origin in node.findall("visual/origin"):
                self.assertEqual(float(origin.get("xyz").split()[0]), x)
                self.assertAlmostEqual(float(origin.get("rpy").split()[1]), pi / 12 if x else 0.)
                self.assertAlmostEqual(float(origin.get("rpy").split()[2]), pi)
        head = robot.find("link[@name='head_303']")
        proxy = head.find("collision/origin")
        self.assertEqual(proxy.get("rpy"), head.find("visual/origin").get("rpy"))
        x, _, z = map(float, proxy.get("xyz").split())
        self.assertAlmostEqual(x, -.09 - .084*cos(pi/12) + .005*sin(pi/12))
        self.assertAlmostEqual(z, -.084*sin(pi/12) - .005*cos(pi/12))
        for side in ("left_", "right_"):
            arm = [j for key, j in joints.items() if key.startswith(side)]
            self.assertEqual(sum(j.get("type") == "revolute" for j in arm), 6)
            self.assertEqual(sum(j.get("type") == "prismatic" for j in arm), 2)
            self.assertEqual(joints[side + "pika_adapter_mount"].find("parent").get("link"), side + "flange")
            tcp = joints[side + "grasp_tcp_joint"]
            self.assertEqual(tcp.find("parent").get("link"), side + "pika_gripper_base")
            self.assertEqual(list(map(float, tcp.find("origin").get("xyz").split())), [0.19, 0, 0])

    def test_handheld_linkage(self):
        robot = model("pika_sense")
        self.assertIsNotNone(robot.find("joint[@name='center_joint']"))
        self.assertEqual([m.get("joint") for m in robot.iter("mimic")], ["center_joint"] * 10)

    def test_finishes_do_not_change_collision_meshes(self):
        for name, link, source in [("pika_sense", "base_link", "base_link.STL"),
                                   ("mobile_dual_ur5e", "left_pika_gripper_base", "gripper_base_link.STL")]:
            robot = model(name)
            base = robot.find(f"link[@name='{link}']")
            self.assertEqual(base.find("collision/geometry/mesh").get("filename"), "meshes/" + source)
            materials = {m.get("name") for m in base.findall("visual/material")}
            self.assertTrue({"finish_rail", "finish_mark", "finish_optics", "finish_graphite"} <= materials)
            self.assertFalse(any("finishes/" in m.get("filename") for m in robot.findall(".//collision/geometry/mesh")))

    def test_station_faces_negative_z(self):
        robot = model("lighthouse_2_0")
        self.assertEqual({v.get("name") for v in robot.iter("visual")},
                         {"station_shell", "station_window", "station_mount"})
        for name, sign in (("station_window", -1), ("station_mount", 1)):
            mesh = robot.find(f"link/visual[@name='{name}']/geometry/mesh")
            data = (ROOT / "lighthouse_2_0" / mesh.get("filename")).read_bytes()
            # Binary STL stores a normal, three XYZ vertices and an attribute.
            depth = [v * sign for tri in struct.iter_unpack("<12fH", data[84:]) for v in tri[5:12:3]]
            self.assertGreater(min(depth), 0)
            self.assertAlmostEqual(max(depth), .03153, places=4)
