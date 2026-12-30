"""Read-only frame checks, capture annotations and export configuration."""
import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

import yaml
from typer.testing import CliRunner

from pika_data_collection import cli
from pika_data_collection.dataset import export_config
from pika_data_collection.capture import frame_check, recording


class DataWorkflow(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.session = self.root / "data/cup"
        self.ep = self.session / "episode0"
        self.ep.mkdir(parents=True)

    def test_capture_reader_stops_when_stdout_closes(self):
        stream = StringIO()
        stream.close()
        with patch("threading.excepthook") as failure:
            self.assertEqual(list(recording.capture_events(stream)), [])
            failure.assert_not_called()

    def test_capture_reader_reports_unexpected_io_errors(self):
        stream = MagicMock(closed=False)
        stream.__iter__.side_effect = OSError("read failed")
        with self.assertRaisesRegex(OSError, "read failed"):
            list(recording.capture_events(stream))

    def test_capture_replaces_placeholder_before_end_and_leaves_existing_files_alone(self):
        old = self.ep / "instructions.json"
        old.write_text('{"instructions":["null"]}')
        cfg = dict(project="data_tools", type="multi_pika", datasetDir=str(self.session),
                   episodeIndex=0, useService=True, resume=str(self.session), hz=20,
                   instructions=["Pick up the cup.", "放下杯子"], timeout=2, cropTime=1)
        new = self.session / "episode1"
        path = new / "instructions.json"

        def events(stream):
            new.mkdir()
            path.write_text('{"instructions":["null"],"extra":1}')
            yield f"path: {new}\n"
            self.assertEqual(json.loads(path.read_text()), dict(instructions=cfg["instructions"], extra=1))
            path.write_text('{"instructions":["manual"]}')
            yield f"path: {new}\n"

        with patch.dict("sys.modules", rosgraph=MagicMock()), patch.object(recording, "capture_events", events), \
                patch.object(recording.subprocess, "Popen"):
            recording.record(cfg)
        self.assertEqual(old.read_text(), '{"instructions":["null"]}')
        self.assertEqual(path.read_text(), '{"instructions":["manual"]}')

    def test_annotation_preserves_valid_tasks_and_invalid_json(self):
        path = self.ep / "instructions.json"
        path.write_text('{"instructions":["other"]}')
        recording.fill_instructions(self.ep, ["new"])
        self.assertEqual(path.read_text(), '{"instructions":["other"]}')
        path.write_text("{")
        with self.assertRaises(ValueError):
            recording.fill_instructions(self.ep, ["new"])
        self.assertEqual(path.read_text(), "{")

    def test_check_dir_is_independent_of_resume_and_instructions(self):
        config = self.root / "capture.yaml"
        (self.root / "data/cup_other/episode0").mkdir(parents=True)
        cfg = dict(checkDir="data/cup", resume="data/cup_other", instructions=["Other"])
        config.write_text(yaml.safe_dump(cfg))
        with patch.multiple(cli.capture_config, ROOT=self.root, CONFIG=config), \
                patch.object(frame_check, "check_episode", return_value=True) as check:
            result = CliRunner().invoke(cli.app, ["check-data"])
            self.assertEqual(result.exit_code, 0, result.output)
            check.assert_called_once_with(self.ep)
            check.reset_mock()
            for invalid in (None, "", "data/missing", "data"):
                config.write_text(yaml.safe_dump(dict(cfg, checkDir=invalid)))
                self.assertEqual(CliRunner().invoke(cli.app, ["check-data"]).exit_code, 2)
            check.assert_not_called()

    def test_frame_check_ignores_sync_and_identifies_long_gap(self):
        for prefix, extensions, _ in frame_check.STREAMS:
            for side in ("_l", "_r"):
                stream = self.ep / (prefix + side)
                stream.mkdir(parents=True)
                for timestamp in ("1.000", "1.010"):
                    (stream / (timestamp + extensions[0])).touch()
                (stream / "sync.txt").write_text("untouched")
        runner = CliRunner()
        result = runner.invoke(cli.app, ["check-data", str(self.session)])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("10 路全部通过", result.output)
        (stream / "1.035.json").touch()
        result = runner.invoke(cli.app, ["check-data", str(self.ep)])
        self.assertEqual(result.exit_code, 1)
        self.assertIn("疑似缺 2 帧", result.output)
        self.assertEqual((stream / "sync.txt").read_text(), "untouched")

    def test_export_defaults_and_invalid_output(self):
        config = self.root / "lerobot.yaml"
        cfg = dict(datasetDir="data/cup", outputDir=None, task=None, rgbCamera="depth", fps=30)
        config.write_text(yaml.safe_dump(cfg))
        with patch.multiple(export_config, CONFIG=config, ROOT=self.root):
            result = export_config.load()
            self.assertEqual(result["datasetDir"], str(self.session))
            self.assertEqual(result["outputDir"], str(self.root / "data/lerobot/cup_depth"))
            (self.ep / "localization/pose").mkdir(parents=True)
            config.write_text(yaml.safe_dump(dict(cfg, datasetDir=str(self.ep), rgbCamera="fisheye")))
            self.assertEqual(export_config.load()["outputDir"], str(self.root / "data/lerobot/cup_fisheye"))
            config.write_text(yaml.safe_dump(dict(cfg, outputDir="data/custom")))
            self.assertEqual(export_config.load()["outputDir"], str(self.root / "data/custom"))
            (self.root / "sync.yaml").write_text("datasetDir: data/cup")
            for invalid in (None, "", "data/missing"):
                config.write_text(yaml.safe_dump(dict(cfg, datasetDir=invalid)))
                with self.assertRaisesRegex(ValueError, "datasetDir"):
                    export_config.load()
            for bad in ({"outputDir": "data/cup"}, {"fps": 0}, {"rgbCamera": "other"}):
                config.write_text(yaml.safe_dump(dict(cfg, **bad)))
                with self.assertRaises(ValueError):
                    export_config.load()
