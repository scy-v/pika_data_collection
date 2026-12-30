"""Keep ROS controls separate from the Rerun tools."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from typer.testing import CliRunner
import yaml

from pika_data_collection import cli
from pika_data_collection.capture import live_preview
from pika_data_collection.common import tools_env


class Visualization(TestCase):
    def test_visualize_selects_own_dataset(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / "visualize.yaml"
            task = root / "data/lerobot/task"
            (task / "meta").mkdir(parents=True)
            (task / "meta/info.json").write_text("{}")
            cfg = dict(datasetDir="data/lerobot/task", episodeIndex=4)
            with patch.multiple(tools_env, ROOT=root, CONFIG=config), patch.object(tools_env, "execute") as run:
                config.write_text(yaml.safe_dump(cfg))
                result = CliRunner().invoke(cli.app, ["visualize"])
                self.assertEqual(result.exit_code, 0, result.output)
                run.assert_called_once_with("rerun_view.py", dict(cfg, datasetDir=str(task)))
                run.reset_mock()
                for bad in ({"episodeIndex": -1}, {"episodeIndex": True}, {"datasetDir": "missing"}):
                    config.write_text(yaml.safe_dump(dict(cfg, **bad)))
                    self.assertEqual(CliRunner().invoke(cli.app, ["visualize"]).exit_code, 2)
                run.assert_not_called()

    def test_disabled_preview_starts_no_viewer(self):
        with patch.dict("sys.modules", rospy=object()), patch.object(live_preview.subprocess, "Popen") as popen:
            with live_preview.preview({"visualize": False}):
                popen.assert_not_called()

    def test_slow_viewer_only_keeps_latest_image(self):
        blocked, release, delivered = Event(), Event(), Event()
        viewer, bridge = Mock(), Mock()
        viewer.poll.return_value = bridge.poll.return_value = None
        received = []

        def write(chunk):
            if chunk == b"first":
                blocked.set()
                release.wait(2)
            if not chunk.startswith(b"{"):
                received.append(chunk)
                if chunk == b"latest":
                    delivered.set()

        bridge.stdin.write.side_effect = write
        ros = Mock()
        key = ("left", "color")
        with TemporaryDirectory() as tmp, patch.dict("sys.modules", rospy=ros), \
                patch.dict("os.environ", DISPLAY=":1"), patch.object(live_preview, "LOG", Path(tmp) / "log"), \
                patch.object(live_preview, "topics", return_value=[("/color", object, key)]), \
                patch.object(live_preview, "stop"), \
                patch.object(live_preview.subprocess, "Popen", side_effect=[viewer, bridge]):
            with live_preview.preview({"type": "multi_pika"}):
                receive = ros.Subscriber.call_args.args[2]

                def publish(data):
                    receive(SimpleNamespace(header=SimpleNamespace(stamp=SimpleNamespace(to_nsec=lambda: 1)),
                                            data=data, height=1, width=len(data), step=len(data),
                                            encoding="mono8", is_bigendian=0), key)

                publish(b"first")
                self.assertTrue(blocked.wait(1))
                publish(b"old")
                publish(b"latest")
                release.set()
                self.assertTrue(delivered.wait(1))
        self.assertEqual(received, [b"first", b"latest"])
        ros.Subscriber.return_value.unregister.assert_called_once()

    def test_image_packet_preserves_timestamp_encoding_and_padding(self):
        msg = SimpleNamespace(header=SimpleNamespace(stamp=SimpleNamespace(to_nsec=lambda: 523)),
                              data=b"1234", height=1, width=1, step=4, encoding="bgr8", is_bigendian=0)
        head, raw = live_preview.packet(("left", "color"), msg)
        self.assertEqual(raw, msg.data)
        self.assertEqual(json.loads(head), dict(time=523, size=4, step=4, height=1, width=1,
                                               side="left", kind="color", encoding="bgr8", bigendian=0))

    def test_tools_do_not_inherit_ros_libraries(self):
        with patch.dict("os.environ", PYTHONPATH="/ros", LD_LIBRARY_PATH="/ros/lib"):
            env = tools_env.environment()
        self.assertNotIn("PYTHONPATH", env)
        self.assertNotIn("LD_LIBRARY_PATH", env)
