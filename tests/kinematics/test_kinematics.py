"""Run with the locked scripts/kinematics project. No ROS or hardware required."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import pinocchio as pin
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from pika_data_collection.kinematics import ik_check as check
from pika_data_collection.kinematics.solver import DualArm, transform


class KinematicsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.robot = DualArm(check.ROOT / "urdf/mobile_dual_ur5e/mobile_dual_ur5e.urdf")
        cls.world = cls.robot.world_pose("pedestal", [0, -31, 13], [0, 0, 135])

    def state(self, q, gap=0.04):
        model = self.robot.model
        data = model.createData()
        pin.framesForwardKinematics(model, data, q)
        tcp = [self.world.actInv(data.oMf[arm.tcp]) for arm in self.robot.arms]
        return np.array([np.r_[p.translation, pin.rpy.matrixToRpy(p.rotation), gap] for p in tcp])

    def test_registration_direction_units_and_reference(self):
        model = self.robot.model
        pedestal = model.frames[model.getFrameId("pedestal", pin.BODY)].placement
        ref = pedestal.actInv(self.world)
        np.testing.assert_allclose(ref.translation, [0, -0.31, 0.13], atol=1e-9)
        np.testing.assert_allclose(ref.rotation[:, 0], [-(0.5**0.5), 0.5**0.5, 0], atol=1e-9)
        # Moving R by +2 cm along its Y must move the expressed TCP by -2 cm in R.
        other = self.robot.world_pose("pedestal", [0, -33, 13], [0, 0, 135])
        tcp = transform([0.2, 0.3, 0], [0.1, -0.2, 0.7])
        shift = pedestal.actInv(other * tcp).translation - pedestal.actInv(self.world * tcp).translation
        np.testing.assert_allclose(shift, [0, -0.02, 0], atol=1e-9)
        for invalid in ("left_grasp_tcp", "unknown"):
            with self.assertRaises(ValueError):
                self.robot.world_pose(invalid, [0] * 3, [0] * 3)

    def test_center_uses_only_first_frame_lateral_projection(self):
        first = np.array([[0.12, 0.07, 0.2], [-0.05, 0.3, 0.1]])

        for angle in (-45, 45, 0, -90, 22.5):
            theta = np.deg2rad(angle)
            edge = np.array([-np.sin(theta), np.cos(theta), 0])
            for yaw in (135, 0, 73):
                def frames(points):
                    return self.robot.registration("pedestal", [0, -31, 13], [0, 0, yaw], points, angle)
                w, c, distance = frames(first)
                np.testing.assert_allclose(w.rotation, c.rotation)
                self.assertAlmostEqual(distance, edge @ first.mean(axis=0))
                self.assertAlmostEqual(edge @ c.actInv(w * first.mean(axis=0)), 0)
                lateral = edge * 0.12
                shifted, _, _ = frames(first + lateral)
                for point in first:
                    np.testing.assert_allclose(shifted * (point + lateral), w * point)

    def test_pose_round_trip_independent_of_first_frame(self):
        q = self.robot.initial_guess()
        q[[0, 2, 8, 10]] += [0.08, -0.04, -0.08, 0.04]
        state = self.state(q).astype(np.float32)
        frame = check.check_path(self.robot, self.world, [state], 30)[0]
        self.assertTrue(frame["valid"], frame)
        data = self.robot.model.createData()
        pin.framesForwardKinematics(self.robot.model, data, np.array(frame["q"]))
        for arm, s in zip(self.robot.arms, state):
            actual = self.world.actInv(data.oMf[arm.tcp])
            np.testing.assert_allclose(actual.homogeneous, transform(s[:3], s[3:6]).homogeneous, atol=1e-5)

    def test_speed_limit_and_unreachable(self):
        q = self.robot.initial_guess()
        first = self.state(q)
        q[0] += 0.2
        fast = self.state(q)
        far = first.copy()
        far[0, 0] += 8
        frames = check.check_path(self.robot, self.world, [first, fast, far, fast], 30)
        self.assertTrue(frames[0]["valid"])
        self.assertIn("速度超限", frames[1]["reason"])
        self.assertFalse(frames[2]["left"]["ok"])
        self.assertFalse(frames[2]["valid"])
        self.assertTrue(frames[3]["valid"])

    def test_collision_after_normal_finger_contact(self):
        q = self.robot.initial_guess()
        for arm in self.robot.arms:
            self.assertTrue(arm.set_width(q, 0.1))
            self.assertFalse(arm.set_width(q, 0))
        self.assertIsNone(self.robot.collision(q))
        q[0] = 4.0
        self.assertIn("base_footprint", self.robot.collision(q))
        self.assertIsNone(self.robot.collision(self.robot.initial_guess()))

    def test_sync_to_npz_and_no_browser(self):
        with TemporaryDirectory() as folder:
            base = Path(folder)
            episode = base / "cup/episode0"
            conf = base / "kinematics.yaml"
            cfg = dict(
                urdf="urdf/mobile_dual_ur5e/mobile_dual_ur5e.urdf",
                datasetDir=str(episode),
                visualize=False,
                reference="pedestal",
                xyz=[0, -31, 13],
                rpy=[0, 0, 135],
            )
            conf.write_text(yaml.safe_dump(cfg))
            state = self.state(self.robot.initial_guess(), gap=0.098)
            for side, s in zip(("pika_l", "pika_r"), state):
                for field in ("localization/pose", "gripper/encoder"):
                    path = episode / field / side
                    path.mkdir(parents=True)
                    names = ["1.00000.json", "1.03333.json"]
                    (path / "sync.txt").write_text("\n".join(names))
                    for i, name in enumerate(names):
                        row = dict(zip(("x", "y", "z", "roll", "pitch", "yaw", "distance"), s))
                        if i == 1 and side == "pika_l":
                            row["x"] += 10
                        (path / name).write_text(json.dumps(row))
            calibration_path = base / "calibrate.yaml"
            calibration_path.write_text("table_edge_angle_deg: -45")
            patcher = patch.object(check, "CALIBRATE_CONFIG", calibration_path)
            patcher.start()
            self.addCleanup(patcher.stop)
            prepared = check.load(conf)
            self.assertEqual(prepared["table_edge_angle_deg"], -45)
            for value in ("null", "true", ".nan", "90", "-91"):
                calibration_path.write_text("table_edge_angle_deg: " + value)
                with self.assertRaisesRegex(ValueError, "table_edge_angle_deg"):
                    check.load(conf)
            calibration_path.write_text("table_edge_angle_deg: 34.6")
            self.assertEqual(check.load(conf)["table_edge_angle_deg"], 34.6)
            conf.write_text(yaml.safe_dump(dict(cfg, reference="not_a_link")))
            with self.assertRaisesRegex(ValueError, "not_a_link"):
                check.load(conf)
            conf.write_text(yaml.safe_dump(dict(cfg, urdf="missing.urdf")))
            with self.assertRaisesRegex(ValueError, "URDF"):
                check.load(conf)
            self.assertFalse(prepared["record_video"])
            conf.write_text(yaml.safe_dump(dict(cfg, record_video=True)))
            self.assertTrue(check.load(conf)["record_video"])
            conf.write_text(yaml.safe_dump(dict(cfg, record_video="false")))
            with self.assertRaisesRegex(ValueError, "record_video"):
                check.load(conf)
            self.assertFalse(prepared["save_result"])
            for value in ("true", "True", "TRUE", "false", "False", "FALSE"):
                conf.write_text(yaml.safe_dump(cfg) + f"save_result: {value}\n")
                self.assertIs(check.load(conf)["save_result"], value.lower() == "true")
            conf.write_text(yaml.safe_dump(dict(cfg, save_result="False")))
            with self.assertRaisesRegex(ValueError, "save_result"):
                check.load(conf)
            run = check.run
            with (
                patch.object(check, "load", return_value=prepared),
                patch.object(check, "DualArm", return_value=self.robot),
                patch.object(check, "Studio") as server,
                patch.object(check, "run", side_effect=lambda cfg, app: run(cfg, app, base / "out")),
            ):
                self.assertEqual(check.main(), 1)
                self.assertFalse((base / "out").exists())
                prepared["save_result"] = True
                self.assertEqual(check.main(), 1)
                server.assert_not_called()
            with np.load(next((base / "out").rglob("*.npz"))) as result:
                self.assertEqual(result["q"].shape, (2, 12))
                np.testing.assert_array_equal(result["valid"], [True, False])
                self.assertTrue(np.isnan(result["q"][1]).all())
                self.assertTrue(np.isfinite(result["q"][0]).all())
                self.assertTrue(result["clipped"].all())
                self.assertEqual(result["fps"], 30)
            (path / "sync.txt").write_text("1.00000.json")
            with self.assertRaisesRegex(ValueError, "同步帧数"):
                check.read_sync(episode)
            cfg.update(visualize="false")
            conf.write_text(yaml.safe_dump(cfg))
            with self.assertRaisesRegex(ValueError, "visualize"):
                check.load(conf)
