import os
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from pika_data_collection.devices import preview


class PreviewTests(TestCase):
    def test_match_exact_port_and_capture_index(self):
        with TemporaryDirectory() as tmp, patch.object(preview, "VIDEO", Path(tmp)):
            for i, port in enumerate(("3-2.10", "3-2.1", "3-2.1")):
                node = Path(tmp) / port / "video4linux" / f"video{i}"
                node.mkdir(parents=True)
                (node / "index").write_text(str(int(i == 1)))
                (Path(tmp) / node.name).symlink_to(node)
            self.assertEqual(preview.video_device("3-2.1"), Path("/dev/video2"))
            with self.assertRaisesRegex(ValueError, "检测到 0"):
                preview.video_device("3-2")

    def test_preview_controls_and_cleanup(self):
        for key, visible, expected in [(ord("s"), 1, True), (ord("Q"), 1, False),
                                       (27, 1, False), (-1, 0, False), (-1, 1, None)]:
            with self.subTest(key=key, visible=visible), patch.dict(os.environ, DISPLAY=":1"), \
                    patch.object(preview, "video_device", return_value=Path("/dev/video8")), \
                    patch.object(cv2, "VideoCapture") as camera, patch.object(cv2, "imshow") as show, \
                    patch.object(cv2, "waitKey", return_value=key), patch.object(cv2, "destroyWindow") as close, \
                    patch.object(cv2, "setWindowTitle") as title, \
                    patch.object(cv2, "getWindowProperty", return_value=visible) as prop, redirect_stdout(StringIO()):
                cap = camera.return_value
                cap.read.return_value = (True, np.zeros((480, 640, 3), dtype=np.uint8))
                if expected is None:
                    cap.read.return_value = (False, None)
                    with self.assertRaisesRegex(ValueError, "未收到"):
                        preview.confirm_fisheye("left", "3-2.1")
                    show.assert_not_called()
                else:
                    self.assertIs(preview.confirm_fisheye("left", "3-2.1"), expected)
                    window = show.call_args.args[0]
                    self.assertTrue(window.isascii())
                    self.assertEqual(title.call_args.args[0], window)
                    self.assertIn("左手", title.call_args.args[1])
                    if key not in (ord("Q"), 27):
                        prop.assert_called_once_with(window, cv2.WND_PROP_VISIBLE)
                    close.assert_called_once_with(window)
                camera.assert_called_once_with("/dev/video8", cv2.CAP_V4L2)
                cap.release.assert_called_once()
                close.assert_called_once()
