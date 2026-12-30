"""Installer checks without real sudo, SDK compilation or device access."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from pika_data_collection.common import host
from pika_data_collection.devices import realsense


class TestRealSense(TestCase):
    def test_prompt_requires_explicit_yes(self):
        for answer in ("", "n", "no", "whatever", "y", "YES"):
            with self.subTest(answer=answer), patch.object(realsense, "detect_sdk", return_value=["2.56.5"]), \
                    patch("sys.stdin.isatty", return_value=True), patch("builtins.input", return_value=answer), \
                    redirect_stdout(StringIO()) as output:
                self.assertEqual(realsense.confirm_install(), answer in ("y", "YES"))
                self.assertIn("2.56.5", output.getvalue())
                self.assertIn("覆盖", output.getvalue())
                self.assertNotIn("USB", output.getvalue())
                self.assertRegex(output.getvalue(), "[一-鿿]")

    def test_no_interactive_terminal_skips_sdk(self):
        with patch.object(realsense, "detect_sdk", return_value=[]), \
                patch("sys.stdin.isatty", return_value=False), patch("builtins.input") as prompt, \
                redirect_stdout(StringIO()):
            self.assertFalse(realsense.confirm_install())
            prompt.assert_not_called()

    def test_sdk_install_does_not_write_rules(self):
        with TemporaryDirectory() as tmp, patch.object(realsense, "ROOT", Path(tmp)), \
                patch.object(realsense, "prepare_source", return_value=Path(tmp)), \
                patch.object(realsense.subprocess, "run") as run, redirect_stdout(StringIO()):
            (Path(tmp) / ".cache").mkdir()
            realsense.install_sdk()
            sudo = [call.args[0][1] for call in run.call_args_list if call.args[0][0] == "sudo"]
            self.assertEqual(sudo, ["/usr/bin/cmake", "ldconfig"])

    def test_build_failure_does_not_touch_system(self):
        with TemporaryDirectory() as tmp, patch.object(realsense, "ROOT", Path(tmp)), \
                patch.object(realsense, "prepare_source", return_value=Path(tmp)), \
                patch.object(realsense.subprocess, "run") as run:
            (Path(tmp) / ".cache").mkdir()
            run.side_effect = realsense.subprocess.CalledProcessError(1, "cmake")
            with self.assertRaises(realsense.subprocess.CalledProcessError):
                realsense.install_sdk()
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0][0], "cmake")


class TestHost(TestCase):
    def test_install_only_missing_packages(self):
        with patch.object(host, "missing_packages", side_effect=[["libopenvr-dev"], []]), \
                patch.object(host.subprocess, "run") as run, redirect_stdout(StringIO()):
            host.install_packages()
            self.assertEqual(run.call_count, 1)
            self.assertIn("libopenvr-dev", run.call_args.args[0])
            self.assertIn("--no-remove", run.call_args.args[0])
            self.assertNotIn("librealsense2", run.call_args.args[0])
