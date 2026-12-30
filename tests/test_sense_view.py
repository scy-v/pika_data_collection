import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import unquote, urlparse
from xml.etree import ElementTree as ET

import yaml

from pika_data_collection.ros import view


class SensePreviewTest(unittest.TestCase):
    def test_model_and_frame_mapping(self):
        for multi, devices in [(False, [["sense", ""]]), (True, [["left_sense", "_l"], ["right_sense", "_r"]])]:
            with self.subTest(multi=multi), TemporaryDirectory() as tmp, patch.object(view, "OUTPUT", Path(tmp)):
                root = ET.Element("launch")
                rviz = ET.SubElement(root, "node", pkg="rviz")
                view._sense_preview(root, rviz, multi)
                node = root.find("node[@pkg='pika_rviz']")
                self.assertEqual(yaml.safe_load(node.findtext("rosparam")), devices)
                self.assertEqual(node.find("remap").attrib, rviz.find("remap").attrib)
                model = ET.parse(root.find("param").get("textfile"))
                for mesh in model.iter("mesh"):
                    self.assertTrue(Path(unquote(urlparse(mesh.get("filename")).path)).is_file())
                config = yaml.safe_load(view.sense_config(multi).read_text())
                self.assertTrue(config["Window Geometry"]["Hide Left Dock"])
                displays = config["Visualization Manager"]["Displays"]
                prefixes = [d["TF Prefix"] for d in displays if d["Class"] == "rviz/RobotModel"]
                self.assertEqual(prefixes, [name for name, _ in devices])
                frames = next(d["Frames"] for d in displays if d["Class"] == "rviz/TF")
                enabled = {name for name, props in frames.items() if props and props["Value"]}
                self.assertEqual(enabled, {"base_link"} | {name + "/tcp" for name in prefixes})
