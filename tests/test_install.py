"""Installer checks without real sudo or device access."""
from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase
from unittest.mock import patch

from pika_data_collection.common import host


class TestHost(TestCase):
    def test_install_only_missing_packages(self):
        with patch.object(host, "missing_packages", side_effect=[["libgl1"], []]), \
                patch.object(host.subprocess, "run") as run, redirect_stdout(StringIO()):
            host.install_packages()
            self.assertEqual(run.call_count, 1)
            self.assertIn("libgl1", run.call_args.args[0])
            self.assertIn("--no-remove", run.call_args.args[0])
            self.assertNotIn("librealsense2", run.call_args.args[0])
