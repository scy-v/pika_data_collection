"""Exercise the binding wizard with simulated sysfs and no privileged writes."""
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import call, patch

import yaml
from typer.testing import CliRunner

from pika_data_collection.devices import binding, tracking
from pika_data_collection import cli
from contextlib import nullcontext, redirect_stdout
from io import StringIO


class BindingTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.runner = CliRunner()
        paths = patch.multiple(binding, USB=root / "usb", RULES=root / "rules", CONFIG=root / "devices.yaml")
        paths.start()
        self.addCleanup(paths.stop)
        binding.USB.mkdir()
        for target, name in ((cli, "_launch_view"), (subprocess, "run")):
            mock = patch.object(target, name)
            setattr(self, name, mock.start())
            self.addCleanup(mock.stop)
        self.run.side_effect = self.sudo
        preview = patch.object(binding, "confirm_fisheye", return_value=True)
        self.preview = preview.start()
        self.addCleanup(preview.stop)

    @staticmethod
    def sudo(args, check):
        if args[1] == "install":
            shutil.copyfile(args[-2], args[-1])

    def invoke(self, args, answers="", status=0):
        result = self.runner.invoke(cli.app, args.split(), input=answers)
        self.assertEqual(result.exit_code, status, (result.output, result.exception))
        return result.output

    def plug(self, port, camera):
        for name, identity in [(f"1-{port}.4", "1a86:7522"), (f"1-{port}.3", "1bcf:2cd1"),
                               (f"2-{port}.1", "8086:0b5b")]:
            path = binding.USB / name
            path.mkdir(parents=True)
            vendor, product = identity.split(":")
            (path / "idVendor").write_text(vendor)
            (path / "idProduct").write_text(product)
            if vendor == "8086":
                (path / "serial").write_text(camera)

    def bind_pair(self):
        self.plug(4, "012345678912")
        left = binding.identify()
        shutil.rmtree(binding.USB)
        self.plug(3, "123456789123")
        right = binding.identify()
        with patch.object(binding, "identify", side_effect=[left, right]):
            self.invoke("bind", "2\n\n\n")
        self.plug(4, "012345678912")

    def scan_wired_pair(self, right_codes):
        def plug_side(port, codes):
            shutil.rmtree(binding.USB)
            self.plug(port, str(port) * 12)
            for index, code in enumerate(codes):
                tracker = binding.USB / f"1-{port}.2.{index + 1}"
                tracker.mkdir()
                (tracker / "idVendor").write_text("28de")
                (tracker / "idProduct").write_text("2300")
                (tracker / "serial").write_text(code)

        ports = iter([(4, ["LHR-ABCDEF12"]), (3, right_codes)])
        def connect(_):
            plug_side(*next(ports))

        with patch.object(binding, "prompt", side_effect=connect):
            return self.invoke("bind --multi")

    def test_bind_does_not_read_or_save_wired_trackers(self):
        with patch.object(binding, "wired_tracker") as detect:
            output = self.scan_wired_pair(["LHR-87654321"])
            detect.assert_not_called()
        units = yaml.safe_load(binding.CONFIG.read_text())
        for side in binding.SIDES:
            self.assertEqual(set(units[side]), {"serial", "fisheye", "depth", "camera"})
        self.assertIn("请运行 uv run pika trackers", output)

    def test_rebinding_usb_clears_previous_tracker_assignments(self):
        self.bind_pair()
        units = binding.load_pair()
        units["left"]["tracker"] = "LHR-ABCDEF12"
        units["right"]["tracker"] = "LHR-87654321"
        binding.save(units)
        self.scan_wired_pair([])
        saved = yaml.safe_load(binding.CONFIG.read_text())
        self.assertTrue(all("tracker" not in unit for unit in saved.values()))

    def test_single_wizard_without_hardware_and_repeat(self):
        output = self.invoke("bind", "1\n")
        self.assertIn("拔下，再插回原 USB 口", output)
        self.preview.assert_not_called()
        text = binding.RULES.read_text()
        self.assertIn("ttyUSB50", text)
        self.assertIn("video50", text)
        self.assertIn("0b5b", text)
        self.assertNotIn("KERNELS==", text)
        self.assertNotIn("ttyUSB51", text)
        self.assertEqual(self.run.call_count, 2)
        self.assertIn("--reload-rules", self.run.call_args.args[0])
        self.run.reset_mock()
        output = self.invoke("bind --single")
        self.assertIn("无需拔插", output)
        self.run.assert_not_called()

    def test_cancel_and_invalid_options_preserve_files(self):
        binding.CONFIG.write_text("original")
        self.invoke("bind --multi --single", status=2)
        self.invoke("bind --multi", "\nn\n", status=1)
        self.assertEqual(binding.CONFIG.read_text(), "original")
        self.run.assert_not_called()

    def test_cancel_right_preview_preserves_prior_binding(self):
        binding.CONFIG.write_text("original")
        binding.RULES.write_text("existing")
        self.preview.side_effect = [True, False]
        units = [dict(serial=i, fisheye=i, depth=i, camera=i) for i in ("1", "2")]
        with patch.object(binding, "identify", side_effect=units):
            output = self.invoke("bind --multi", "\n\n", status=1)
        self.assertIn("未做更改", output)
        self.assertNotIn("是否保存并应用绑定？", output)
        self.assertEqual(binding.CONFIG.read_text(), "original")
        self.assertEqual(binding.RULES.read_text(), "existing")
        self.run.assert_not_called()

    def test_preview_failure_retries_same_side(self):
        self.plug(3, "123456789123")
        self.preview.side_effect = [ValueError("Camera busy"), False]
        self.invoke("bind --multi", "\ny\n\n", status=1)
        self.assertEqual(self.preview.call_args_list, [call("left", "1-3.3")] * 2)
        self.run.assert_not_called()

    def test_failed_sudo_does_not_save_binding(self):
        self.run.side_effect = subprocess.CalledProcessError(1, "sudo")
        self.invoke("bind --single", status=1)
        self.assertFalse(binding.CONFIG.exists())

    def test_rejects_duplicate_or_ambiguous_devices(self):
        self.plug(3, "123456789123")
        output = self.invoke("bind --multi", "\n\nn\n", status=1)
        self.assertIn("必须不同", output)
        self.plug(4, "012345678912")
        output = self.invoke("bind --multi", "\nn\n", status=1)
        self.assertIn("检测到 2", output)
        self.assertIn("--multi", self.invoke("bind --single", status=2))
        self.assertIn("--multi", self.invoke("sensor", status=2))
        self._launch_view.assert_not_called()
        self.run.assert_not_called()

    def test_trackers_enumerate_before_docker_starts(self):
        self.bind_pair()
        codes = {"left": "LHR-ABCDEF12", "right": "LHR-12345678"}
        with patch.object(binding, "wired_trackers", side_effect=[None, codes]) as scan, \
                patch.object(binding.time, "sleep") as sleep, patch.object(cli, "_ros") as run:
            run.side_effect = lambda *args: self.assertEqual(scan.call_count, 2)
            self.assertIn("等待左右定位器", self.invoke("trackers"))
            sleep.assert_called_once()
            run.assert_called_once()

    def test_tracker_wait_is_bounded_for_wireless_fallback(self):
        self.bind_pair()
        with patch.object(binding.time, "monotonic", side_effect=[0, 0, 7]), \
                patch.object(binding.time, "sleep") as sleep, redirect_stdout(StringIO()):
            binding.wait_for_trackers()
            sleep.assert_called_once()

    def test_wired_trackers_use_hubs_and_verify_before_save(self):
        self.bind_pair()
        units = binding.load_pair()
        for hub, code in (("1-4", "LHR-ABCDEF12"), ("1-3", "LHR-12345678"), ("1-40", "LHR-00000000")):
            device = binding.USB / (hub + ".3.3")
            device.mkdir()
            (device / "idVendor").write_text("28de")
            (device / "idProduct").write_text("2300")
            (device / "serial").write_text(code)
        self.assertEqual(tracking.wired_trackers(units), {"left": "LHR-ABCDEF12", "right": "LHR-12345678"})
        with patch.object(tracking, "tracker_source") as source, redirect_stdout(StringIO()):
            with patch.object(tracking, "confirm", side_effect=AssertionError("unexpected prompt")):
                tracking.run()
            source.assert_not_called()
            saved = binding.load_pair()
            for side in binding.SIDES:
                self.assertEqual(saved[side].pop("tracker"), tracking.wired_trackers(units)[side])
            self.assertEqual(saved, units)
            def disconnect(units):
                codes = binding.wired_trackers(units)
                (binding.USB / "1-4.3.3/serial").unlink(missing_ok=True)
                return codes
            with patch.object(tracking, "wired_trackers", side_effect=disconnect):
                with self.assertRaisesRegex(ValueError, "绑定已变化"):
                    tracking.run()
            self.assertIsNone(tracking.wired_trackers(units))
            self.assertEqual(binding.load_pair()["left"]["tracker"], "LHR-ABCDEF12")

    def test_dual_launch_and_saved_trackers(self):
        self.bind_pair()
        self.assertEqual(self.preview.call_args_list, [call("left", "1-4.3"), call("right", "1-3.3")])
        rules = binding.RULES.read_text().splitlines()
        for port, alias in (("1-4.4", "ttyUSB50"), ("1-3.4", "ttyUSB51"),
                            ("1-4.3", "video50"), ("1-3.3", "video51")):
            self.assertTrue(any(f'KERNELS=="{port}"' in line and alias in line for line in rules))
        with patch.object(cli.os, "access", return_value=True), patch.dict(os.environ):
            with patch.object(tracking, "tracker_source", return_value=nullcontext(None)), \
                    patch.object(tracking, "assign", return_value={"left": "LHR-12345678", "right": "LHR-87654321"}), \
                    patch.object(tracking, "confirm", side_effect=AssertionError("unexpected prompt")), redirect_stdout(StringIO()):
                tracking.run()
            self.invoke("sensor --multi")
            self.assertEqual(os.environ["pika_L_code"], "LHR-12345678")
            self.assertEqual(os.environ["pika_R_code"], "LHR-87654321")
            self.assertEqual(yaml.safe_load(binding.CONFIG.read_text())["left"]["tracker"], "LHR-12345678")
            self.invoke("sensor --multi")
            self.assertEqual(self._launch_view.call_count, 2)
            self._launch_view.assert_called_with("sensor_tools", "open_multi_sensor.launch",
                                         "l_serial_port:=/dev/ttyUSB50", "l_fisheye_port:=50",
                                         "l_depth_usb_port:=2-4.1", "r_serial_port:=/dev/ttyUSB51",
                                         "r_fisheye_port:=51", "r_depth_usb_port:=2-3.1")

    def test_rejects_wrong_camera_and_duplicate_trackers(self):
        self.invoke("sensor --multi", status=2)
        self.bind_pair()
        with patch.object(cli.os, "access", return_value=True):
            self.assertIn("pika trackers", self.invoke("sensor --multi", status=2))
            units = binding.load_pair()
            for unit in units.values():
                unit["tracker"] = "LHR-12345678"
            binding.save(units)
            self.assertIn("pika trackers", self.invoke("sensor --multi", status=2))
            (binding.USB / "2-4.1/serial").write_text("123456789123")
            self.assertIn("原端口", self.invoke("sensor --multi", status=2))
        self._launch_view.assert_not_called()

    def test_switching_to_single_replaces_both_aliases(self):
        self.bind_pair()
        for path in binding.USB.glob("*-3.*"):
            shutil.rmtree(path)
        self.invoke("bind --single")
        self.assertNotIn("ttyUSB51", binding.RULES.read_text())
        self.invoke("sensor --multi", status=2)
        with patch.object(cli.os, "access", return_value=True):
            self.invoke("sensor")
            self._launch_view.assert_called_once_with("sensor_tools", "open_single_sensor.launch",
                                             "serial_port:=/dev/ttyUSB50", "fisheye_port:=50")
