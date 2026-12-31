"""Exercise the calibration display using synthetic libsurvive events."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scipy.spatial.transform import Rotation

from pika_data_collection.devices import calibration as cal


def pose(yaw):
    mount = Rotation.from_euler("XYX", [-20, -90, -90], degrees=True)
    x, y, z, w = (Rotation.from_euler("z", yaw, degrees=True) * mount.inv()).as_quat()
    return (1, 2, 3, w, x, y, z)


class CalibrationTests(unittest.TestCase):
    def test_cancel_stops_only_its_own_locator_with_a_daemon_timeout(self):
        with patch.object(cal.docker, "command") as launch, patch.object(cal.docker, "client") as client, \
                patch.object(cal.subprocess, "Popen") as popen:
            with self.assertRaises(cal.ReferenceChanged), cal.locator([], Path("/tmp")) as child:
                child.poll.return_value = None
                raise cal.ReferenceChanged()
            name = launch.call_args.kwargs["name"]
            client.assert_called_once_with("stop", "--time", "1", name)
            child.communicate.assert_called_once_with(timeout=3)
            self.assertTrue(popen.call_args.kwargs["start_new_session"])

    def test_wait_for_reference_before_showing_confirmation(self):
        panel = cal.preview_text([], None).plain
        self.assertIn("按 N", panel)
        self.assertNotIn("按 Y", panel)
        self.assertNotIn("45°", panel)

    def test_reference_summary_uses_exact_tracker_and_reference_station(self):
        rows = [("LHR-ABCDEF12", "左手", [(False, 14, "左前方", 31)]),
                ("LHR-ABCDEF13", "右手", [(False, 14, "右前方", 47), (True, 1, "左后方", 140)])]
        panel = cal.preview_text(rows, "LHR-ABCDEF13")
        red = "".join(panel.plain[span.start:span.end] for span in panel.spans
                      if span.style == "bold bright_red")
        self.assertIn("参考 Pika Sense：右手（LHR-ABCDEF13）", red)
        self.assertNotIn("基站", red)
        self.assertNotIn("°", red)
        self.assertEqual(panel.plain.splitlines()[1], "参考基站 CH 14：当前位于右手夹爪的右前方 47°。")
        self.assertIn("右前方约 45°", panel.plain)
        self.assertIn("夹爪与桌面平行，夹爪的 X 轴垂直于桌沿", panel.plain)
        self.assertEqual(panel.plain.count("47°"), 1)
        self.assertEqual(panel.plain.count("CH 14"), 1)
        self.assertNotIn("左手", panel.plain)
        self.assertNotIn("LHR-ABCDEF12", panel.plain)
        self.assertNotIn("按 Y", cal.preview_text(rows, None).plain)

    def test_heading_and_quadrants(self):
        for station, expected in [((2, 3), "左前方"), ((2, 1), "右前方"),
                                  ((0, 3), "左后方"), ((0, 1), "右后方"),
                                  ((2, 2), "正前方"), ((0, 2), "正后方"),
                                  ((1, 3), "正左方"), ((1, 1), "正右方")]:
            self.assertEqual(cal.direction(pose(0), station), expected)
        self.assertEqual(cal.direction(pose(90), (2, 2)), "正右方")
        self.assertEqual(cal.direction(pose(180), (2, 2)), "正后方")
        self.assertEqual(cal.direction(pose(0), (1, 2)), "正上方或正下方")

    def test_stability_requires_continuous_poses_after_success(self):
        check = cal.Stability()
        monitor = cal.Monitor(False, check)
        monitor.update('0.00 T20 CONFIG {"device_serial_number":"LHR-ABCDEF12"}')
        monitor.update("Info: Global solve with 2 scenes for 0 with error of 12.3/4.56 (acc err 0.0004)")
        def status():
            return check.status(monitor, cal.time.monotonic()).plain
        self.assertNotIn("可按", status())
        for i in range(31):
            monitor.update(f"{i/10:.2f} T20 POSE 0 0 0 1 0 0 0")
        self.assertIn("可按", status())
        monitor.update("3.10 T20 POSE 0.003 0.004 0 1 0 0 0")
        self.assertIn("5.00 mm", status())
        self.assertIn("未达标", status())
        self.assertNotIn("可按", check.status(monitor, cal.time.monotonic()+1).plain)
        monitor.update("4.00 T20 POSE 0 0 0 1 0 0 0")
        self.assertIn("采样", status())
        monitor.update("Info: MPFIT status failure 1/2/3")
        self.assertFalse(check.solved)

    def test_numeric_errors_only(self):
        monitor = cal.Monitor(True)
        line = "Info: MPFIT success 10.1/2/3e-4 (47 measurements, up err 0.02, trace 0.1)"
        result = monitor.update(line)
        self.assertEqual(cal.ANSI.sub("", result), line)
        self.assertEqual(result.count(cal.YELLOW), 4)
        self.assertIn("47 measurements", result)
        self.assertIn("trace 0.1", result)
        for text in ("acc err 0.001", "error failures    0", "err: -2.0e-5"):
            self.assertIn(cal.YELLOW, monitor.update(text))
        self.assertEqual(monitor.update("\033[31mWarning: T20\033[0m"), "Warning: T20")
        self.assertEqual(cal.Monitor(False).update(line), line)

    @patch.object(cal, "tracker_labels", return_value={"LHR-ABCDEF12": "右手"})
    def test_live_ids_reference_and_no_cached_only_station(self, labels):
        monitor = cal.Monitor(True)
        monitor.update('0.00 T20 CONFIG { "device_serial_number": "LHR-ABCDEF12" }')
        for channel in (1, 10, 14):
            monitor.update(f"0.01 {channel} LH_POSE 2 3 5 1 0 0 0 {channel}")
        monitor.update("Info: OOTX not set for LH in channel 10")
        monitor.update("Info: Using LH 0 (0000000e) as reference lighthouse")
        data = " T20 POSE " + " ".join(map(str, pose(0)))
        self.assertIsNone(monitor.update("0.4" + data))
        self.assertIsNone(monitor.update("0.7" + data))
        monitor.update("0.71 SPHERE T20_2 0.05 255")
        rows = monitor.snapshot(cal.time.monotonic())
        self.assertEqual([ch for _, ch, _, _ in rows[0][2]], [14, 10])
        for bad in ("0.1 T20 POSE nan 0 0 1 0 0 0", "0.2 1 LH_POSE invalid", "0.3 T21 POSE 1"):
            self.assertIsNone(monitor.update(bad))

    @patch.object(cal, "tracker_labels", return_value={"LHR-ABCDEF12": "左手"})
    def test_preview_requires_solved_and_fresh_tracker(self, labels):
        monitor = cal.Monitor(False)
        monitor.update('0.00 T20 CONFIG {"device_serial_number":"LHR-ABCDEF12"}')
        monitor.update('0.00 T21 CONFIG {"device_serial_number":"LHR-ABCDEF13"}')
        monitor.update("Info: Best object for fixing was T20 (0)")
        monitor.update("Info: Using LH 0 (0000000e) as reference lighthouse")
        monitor.update("0.10 14 LH_POSE 2 3 5 1 0 0 0 14")
        with patch.object(cal.time, "monotonic", return_value=10):
            for tag in ("T20", "T21"):
                monitor.update(f"0.20 {tag} POSE " + " ".join(map(str, pose(0))))
        self.assertEqual(monitor.snapshot(10), [])
        monitor.update("0.22 SPHERE T20_2 0.05 255")
        rows = monitor.snapshot(10.1)
        panel = cal.preview_text(rows, monitor.serials[monitor.anchor]).plain
        for label in ("参考 Pika Sense：左手", "LHR-ABCDEF12", "当前位于左手夹爪的左前方 45°", "CH 14", "左前方约 45°", "夹爪与桌面平行", "按 Y"):
            self.assertIn(label, panel)
        self.assertNotIn("LHR-ABCDEF13", panel)
        self.assertEqual(monitor.snapshot(11), [])
        monitor.update("Info: Reset calibration")
        self.assertEqual(monitor.snapshot(10.2), [])

    @patch.object(cal, "calibration_studio", return_value=cal.nullcontext(None))
    @patch.object(cal.sys.stdin, "isatty", return_value=True)
    @patch.object(cal, "locator")
    @patch.object(cal, "preview", return_value=None)
    def test_cancel_discards_preview(self, preview, locator, isatty, studio):
        with patch.object(cal, "show_calibration") as show:
            self.assertEqual(cal.main(["--force-calibrate"]), 0)
            show.assert_not_called()
            locator.assert_called_once()
            locator.return_value.__exit__.assert_called_once()

    def test_web_cancel_preserves_existing_calibration(self):
        studio = Mock()
        studio.publish.side_effect = ["n", None]
        with TemporaryDirectory() as folder, patch.dict(cal.os.environ, XDG_CONFIG_HOME=folder), \
                patch.object(cal, "locator") as locator, patch.object(cal, "save_solution") as save, \
                patch.object(cal.sys.stdin, "isatty", return_value=False), \
                patch.object(cal.select, "select", return_value=([], [], [])):
            target = Path(folder) / "libsurvive/config.json"
            target.parent.mkdir()
            target.write_text("previous world")
            self.assertEqual(cal.calibrate([], studio), 0)
            self.assertEqual(target.read_text(), "previous world")
            self.assertEqual(studio.publish.call_args.args[0]["phase"], "cancelled")
            self.assertNotIn("--force-calibrate", locator.call_args.args[0])
            save.assert_not_called()

    def test_failed_attempt_preserves_previous_world(self):
        with TemporaryDirectory() as folder, patch.dict(cal.os.environ, XDG_CONFIG_HOME=folder):
            path = Path(folder) / "libsurvive/config.json"
            path.parent.mkdir()
            path.write_text("previous world")
            with cal.staged_config() as files:
                files[0].write_text('"lighthouse0":{"id":"14","pose":[0,1,2,1,0,0,0],"PositionSet":"1"}')
                monitor = cal.Monitor(False)
                monitor.reference = 14
                monitor.frame = cal.WorldFrame.confirm([0, 0, 0], [0, 1, 2], [0])
                self.assertEqual(path.read_text(), "previous world")
                with patch.object(cal, "save_table_edge", side_effect=OSError), self.assertRaises(OSError):
                    cal.save_solution(files, 45, monitor)
                self.assertEqual(path.read_text(), "previous world")
                with patch.object(cal, "save_table_edge") as save:
                    cal.save_solution(files, 45, monitor)
                    save.assert_called_once_with(45)
                    self.assertIn('"floor-offset":"0.000000000000"', path.read_text())


class CalibrationSceneTests(unittest.TestCase):
    def setUp(self):
        devices = patch.object(cal, "tracker_labels", return_value={
            "LHR-ABCDEF12": "左手", "LHR-ABCDEF13": "右手"})
        devices.start()
        self.addCleanup(devices.stop)
        clock = patch.object(cal.time, "monotonic", return_value=10)
        clock.start()
        self.addCleanup(clock.stop)

    def feed(self, monitor, dual=False):
        monitor.update('0.01 T20 CONFIG {"imu":{"position":[0,0,0]},"device_serial_number":"LHR-ABCDEF12"}')
        if dual:
            monitor.update('0.01 T21 CONFIG {"imu":{"position":[0,0,0]},"device_serial_number":"LHR-ABCDEF13"}')
        monitor.update("0.02 3 LH_POSE 0 0 1 1 0 0 0 33")
        monitor.update("Info: Best object for fixing was T20 (0)")
        monitor.update("Info: Global solve with 2 scenes for 0 with error of 12.3/4.56")
        monitor.update("Info: Using LH 0 (0000000e) as reference lighthouse")
        monitor.update("0.10 14 LH_POSE 2 1 5 0 1 0 0 14")
        monitor.update("0.11 10 LH_POSE 3 0 5 1 0 0 0 16")
        for tag in ("T20", "T21") if dual else ("T20",):
            monitor.update(f"0.12 SPHERE {tag}_2 0.05 255")
            monitor.update(f"0.20 {tag} POSE " + " ".join(map(str, pose(0))))

    def test_preview_dual_targets_models_and_stale_devices(self):
        monitor = cal.Monitor(False)
        self.feed(monitor, dual=True)
        frame = monitor.scene(10.1)
        json.dumps(frame, allow_nan=False)
        self.assertEqual(frame["phase"], "preview")
        self.assertFalse(frame["world"])
        self.assertEqual([s["channel"] for s in frame["stations"]], [10, 14])
        self.assertEqual(frame["stations"][1], dict(channel=14, id="0000000e",
                         pose=[2, 1, 5, 1, 0, 0, 0], reference=True))
        self.assertEqual([(s["side"], s["reference"]) for s in frame["senses"]],
                         [("左手", True), ("右手", False)])
        left = frame["senses"][0]
        self.assertEqual(left["tracker"][:3], [1, 2, 3])
        for actual, expected in zip(left["pose"][:3], [1.057, 2, 2.924]):
            self.assertAlmostEqual(actual, expected)
        for actual, expected in zip(left["tcp"][:3], [1.172, 2, 2.924]):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual(left["tcp"][3:], left["pose"][3:])
        self.assertAlmostEqual(Rotation.from_quat(left["pose"][3:]).magnitude(), 0)
        self.assertAlmostEqual(frame["angle"], -45)
        self.assertEqual(frame["target"], -45)
        self.assertEqual(frame["direction"], "右前方")
        self.assertEqual(monitor.scene(11)["senses"], [])
        self.assertIsNone(monitor.scene(11)["target"])
        monitor.update("Info: Reset calibration")
        self.assertEqual(monitor.scene(10)["stations"], [])

    def test_table_angle_in_solved_world(self):
        for yaw, expected in [(135, -45), (45, 45), (-45, -45), (-135, 45), (133.7, -46.3)]:
            monitor = cal.Monitor(False, cal.Stability())
            self.feed(monitor)
            self.assertIsNone(cal.table_edge_angle(monitor))
            for i in range(3, 36):
                monitor.update(f"{i/10:.2f} T20 POSE " + " ".join(map(str, pose(yaw))))
            monitor.stability.status(monitor, 10)
            self.assertAlmostEqual(cal.table_edge_angle(monitor), expected)

    def test_web_confirmation_reuses_process_and_keeps_partial_line(self):
        studio = Mock()
        studio.controls.stop.is_set.side_effect = [False, False, True, True]
        studio.publish.side_effect = lambda frame: "y" if frame["phase"] == "preview" else None
        payload = (b'0.01 T20 CONFIG {"device_serial_number":"LHR-ABCDEF12","imu":{"position":[0,0,0]}}\n'
                   b'Info: Best object for fixing was T20 (0)\n'
                   b'Info: Global solve with 2 scenes for 0 with error of 12.3/4.56\n'
                   b'Info: Using LH 0 (0000000e) as reference lighthouse\n'
                   b'0.10 14 LH_POSE 2 1 5 1 0 0 0 14\n0.12 SPHERE T20_2 0.05 255\n'
                   b'0.20 T20 POSE 1 2 3 1 0 0 0\n0.21 T20 PO')
        with patch.object(cal, "locator") as locator, patch.object(cal, "save_solution") as save, \
                patch.object(cal.sys.stdin, "isatty", return_value=False), \
                patch.object(cal.select, "select", side_effect=lambda fds, *_: (fds, [], [])), \
                patch.object(cal.os, "read", side_effect=[payload, b'SE 1 2 3 1 0 0 0\n']), \
                patch.object(cal, "show_calibration", wraps=cal.show_calibration) as show:
            self.assertEqual(cal.calibrate(["--force-calibrate"], studio), 0)
            locator.assert_called_once()
            self.assertIn("--force-calibrate", locator.call_args.args[0])
            locator.return_value.__exit__.assert_called_once()
            self.assertTrue(studio.publish.call_args.args[0]["world"])
            monitor = show.call_args.args[1]
            self.assertEqual(monitor.stability.samples["T20"][0][0], 0.21)
            save.assert_not_called()

    def test_confirmation_locks_pair_and_converts_new_samples(self):
        monitor = cal.Monitor(False)
        self.feed(monitor, dual=True)
        monitor.confirm(10)
        self.assertTrue(monitor.scene(10)["world"])
        self.assertFalse(monitor.stability.samples)
        monitor.update("Info: Best object for fixing was T21 (0)")
        monitor.update("Info: Using LH 1 (00000010) as reference lighthouse")
        self.assertEqual(monitor.reference_pair(), ("LHR-ABCDEF12", 14))
        for i in range(3, 36):
            for tag in ("T20", "T21"):
                monitor.update(f"{i/10:.2f} {tag} POSE " + " ".join(map(str, pose(0))))
        monitor.stability.status(monitor, 10)
        self.assertAlmostEqual(cal.table_edge_angle(monitor), -45)
        frame = monitor.scene(10)
        self.assertAlmostEqual(frame["stations"][1]["pose"][0], 0)
        self.assertAlmostEqual(frame["stations"][1]["pose"][1], 2**.5)
        self.assertAlmostEqual(frame["senses"][0]["tracker"][0], 0)
        self.assertAlmostEqual(frame["angle"], -45)
        with self.assertRaises(cal.ReferenceChanged):
            monitor.update('4.01 T20 CONFIG {"device_serial_number":"LHR-ABCDEF13"}')

    def test_factory_offset_and_floor_applied_exactly_once(self):
        offset = cal.imu_offset({"head": {"plus_x": [1, 0, 0], "plus_z": [0, 0, -1],
                                          "position": [0, 0, -.0015]},
                                 "imu": {"position": [.01376034, -.00313554, .00624996]}})
        imu = cal.imu_pose((.000980, .013775, -.008414, -.121103, -.677185, .714461, .127673), offset)
        self.assertLess(max(map(abs, imu[:3])), .0001)
        frame = cal.WorldFrame.confirm([1, 2, 3], [2, 2, 5], [3, 2.98])
        station = (2, 2, 5, 1, 0, 0, 0)
        disabled = '"lighthouse1":{"PositionSet":"0","pose":[0,0,0,0,0,0,0]}'
        raw = ('"floor-offset":"-0.8"\n"lighthouse0":{"id":"14","PositionSet":"1",'
               '"pose":[2,2,5,1,0,0,0],"OOTXSet":"1"}\n' + disabled)
        saved = frame.station_config(raw, {14})
        self.assertIn(disabled, saved)
        self.assertIn('"floor-offset":"-0.020000000000"', saved)
        pose = json.loads(saved.splitlines()[1].split(":", 1)[1])["pose"]
        self.assertAlmostEqual(float(pose[2]), 2)
        self.assertAlmostEqual(frame.apply(station)[2], 2.02)
        self.assertAlmostEqual(float(pose[6]), 2**-.5)
        for invalid in (raw[:-1], raw.replace('"14"', '"12"')):
            with self.assertRaises(ValueError):
                frame.station_config(invalid, {14})

    def test_missing_imu_stale_samples_and_device_reset(self):
        monitor = cal.Monitor(False)
        self.feed(monitor)
        with self.assertRaisesRegex(RuntimeError, "中断"):
            monitor.confirm(11)
        monitor.offsets.clear()
        with self.assertRaisesRegex(RuntimeError, "IMU"):
            monitor.confirm(10)
        self.assertIsNone(monitor.frame)
        self.feed(monitor)
        monitor.confirm(10)
        with self.assertRaises(cal.ReferenceChanged):
            monitor.update("Info: Reset calibration")

    def test_reference_follows_serial_not_solver_tag(self):
        monitor = cal.Monitor(False, cal.Stability())
        self.feed(monitor, dual=True)
        self.assertEqual(monitor.reference_pair(), ("LHR-ABCDEF12", 14))
        monitor.update('0.30 T20 CONFIG {"device_serial_number":"LHR-ABCDEF13"}')
        self.assertEqual(monitor.reference_pair(), ("LHR-ABCDEF13", 14))

    def test_refinement_recovers_only_the_confirmed_cached_station(self):
        monitor = cal.Monitor(False, cal.Stability(), reuse_world=True)
        monitor.update("0.01 14 LH_POSE 2 1 5 0 1 0 0 14")
        monitor.update("0.02 10 LH_POSE 3 0 5 1 0 0 0 16")
        monitor.update("Info: Best object for fixing was T20 (0)")
        monitor.update("Info: Global solve with 2 scenes for 0 with error of 12.3/4.56")
        self.assertFalse(monitor.stations)
        monitor.update("Info: Using LH 0 (0000000e) as reference lighthouse")
        self.assertEqual(list(monitor.stations), [14])

    def test_stable_terminal_calibration_writes_angle_without_browser(self):
        monitor = cal.Monitor(False, cal.Stability())
        self.feed(monitor)
        for i in range(3, 36):
            monitor.update(f"{i/10:.2f} T20 POSE " + " ".join(map(str, pose(135))))
        with patch.object(cal, "console", is_terminal=False), patch.object(cal, "save_solution") as save, \
                patch.object(cal.select, "select", side_effect=[([], [], []), ([1], [], [])]), \
                patch.object(cal.os, "read", return_value=b""):
            cal.show_calibration(Mock(), monitor, None, lambda: False, (), b"")
            save.assert_called_once_with((), -45.0, monitor)

    def test_angle_yaml_preserves_flags_and_comments(self):
        with TemporaryDirectory() as folder, patch.object(cal, "CALIBRATE_CONFIG", Path(folder) / "calibrate.yaml"):
            path = cal.CALIBRATE_CONFIG
            flags = "visualize: false  # keep\nrecord_video: true\n"
            path.write_text(flags)
            cal.save_table_edge(-45)
            cal.save_table_edge(43.21)
            self.assertEqual(path.read_text(), flags + "table_edge_angle_deg: 43.21\n")

    def test_stability_requires_valid_solve_and_fresh_samples(self):
        monitor = cal.Monitor(False, cal.Stability())
        monitor.update("0.01 14 LH_POSE 1 4 3 1 0 0 0 14")
        self.assertEqual(monitor.scene(10)["phase"], "calibrating")
        self.assertFalse(monitor.scene(10)["world"])
        self.feed(monitor)
        frame = monitor.scene(10)
        self.assertEqual(frame["phase"], "solved")
        self.assertTrue(frame["world"])
        self.assertEqual(len(frame["senses"]), 1)
        self.assertFalse(frame["passed"])
        for i in range(3, 34):
            monitor.update(f"{i/10:.2f} T20 POSE " + " ".join(map(str, pose(-90))))
        monitor.stability.status(monitor, 10)
        frame = monitor.scene(10)
        self.assertTrue(frame["passed"])
        self.assertEqual(frame["stabilityMm"], 0)
        self.assertFalse(monitor.scene(10.3)["passed"])
        self.assertIsNone(monitor.scene(10.3)["stabilityMm"])
        self.assertAlmostEqual(frame["angle"], 45)
        self.assertEqual(frame["target"], 45)
        self.assertAlmostEqual(frame["senses"][0]["pose"][1], 1.943)
        self.assertAlmostEqual(frame["senses"][0]["tcp"][1], 1.828)
        monitor.update("Info: MPFIT failure")
        self.assertEqual(monitor.scene(10)["phase"], "calibrating")
        self.assertFalse(monitor.scene(10)["world"])
        self.assertIsNone(monitor.scene(10)["stabilityMm"])

    def test_web_is_optional_and_rate_limited(self):
        monitor = cal.Monitor(False)
        studio = Mock()
        with patch.object(monitor, "scene", wraps=monitor.scene) as scene:
            monitor.publish(None, 10)
            scene.assert_not_called()
            for now in (10.0, 10.01, 10.02, 10.03, 10.04, 10.06):
                monitor.publish(studio, now)
            self.assertEqual(studio.publish.call_count, 4)
        with patch.object(cal, "CALIBRATE_CONFIG") as cfg, \
                patch("pika_data_collection.visualization.studio.Studio") as factory:
            cfg.read_text.return_value = "visualize: false"
            with cal.calibration_studio() as disabled:
                self.assertIsNone(disabled)
            factory.assert_not_called()
            cfg.read_text.return_value = "visualize: true"
            with cal.calibration_studio() as enabled:
                self.assertIs(enabled, factory.return_value.__enter__.return_value)
            factory.assert_called_once_with("calibration", record_video=False)
            cfg.read_text.return_value = "visualize: true\nrecord_video: true"
            with cal.calibration_studio():
                factory.assert_called_with("calibration", record_video=True)
            cfg.read_text.return_value = "visualize: true\nrecord_video: 'false'"
            with self.assertRaises(ValueError), cal.calibration_studio():
                self.fail()
            cfg.read_text.return_value = "visualize: 'false'"
            with self.assertRaises(ValueError), cal.calibration_studio():
                self.fail()
