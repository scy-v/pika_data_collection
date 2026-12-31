"""Verify the official launch receives the selected task and scope."""
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import yaml
from rich.console import Console
from typer.testing import CliRunner

from pika_data_collection import cli
from pika_data_collection.dataset import sync_config, sync_output


class SyncCommand(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.session = self.root / "data/task"
        for number in (0, 3):
            (self.session / f"episode{number}").mkdir(parents=True)
        self.config = self.root / "sync.yaml"
        self.settings = dict(project="data_tools", type="multi_pika", datasetDir="data/task",
                             episodeIndex=-1, timeDiffLimit=0.03)

    def invoke(self, **overrides):
        self.config.write_text(yaml.safe_dump(dict(self.settings, **overrides)))
        with patch.multiple(sync_config, ROOT=self.root, CONFIG=self.config), \
                patch.object(cli, "_ros_command") as ros, \
                patch.object(sync_output, "run", return_value=0):
            result = CliRunner().invoke(cli.app, ["sync"])
        return result, ros

    def test_launch_once_for_whole_task_or_one_episode(self):
        for mode, index in (("multi_pika", -1), ("multi_pika", 0), ("single_pika", 3)):
            with self.subTest(mode=mode, index=index):
                result, ros = self.invoke(type=mode, episodeIndex=index)
                self.assertEqual(result.exit_code, 0, result.output)
                ros.assert_called_once_with("roslaunch", "data_tools", "run_data_sync.launch",
                                            "project:=data_tools", f"type:={mode}",
                                            f"datasetDir:={self.session}", f"episodeIndex:={index}",
                                            "timeDiffLimit:=0.03", hardware=False, interactive=False,
                                            dataset=str(self.session))

    def test_invalid_settings_do_not_launch(self):
        for key, value in (("project", "other"), ("type", "aloha"), ("datasetDir", "data"),
                           ("datasetDir", "missing"), ("episodeIndex", 1), ("episodeIndex", -2),
                           ("episodeIndex", False), ("timeDiffLimit", -1), ("timeDiffLimit", float("nan")),
                           ("timeDiffLimit", True), ("typo", 1)):
            with self.subTest(key=key, value=value):
                result, ros = self.invoke(**{key: value})
                self.assertEqual(result.exit_code, 2, result.output)
                ros.assert_not_called()
        self.assertFalse((self.root / "missing").exists())

    def test_clean_required_node_exit_is_only_in_log(self):
        log = self.root / "sync.log"
        output = StringIO()
        lines = ("PARAMETERS\nepisode3 processing\nallTimeSeries:5391\nsync frame num:195\n3 done\n"
                 "Done\n\033[31m====REQUIRED process [data_tools_dataSync-2] has died!\n"
                 "process has finished cleanly\nInitiating shutdown!\n====\033[0m\n")
        with patch.object(sync_output, "LOG", log), \
                patch.object(sync_output, "console", Console(file=output)), \
                patch.object(sync_output.subprocess, "Popen") as launch:
            proc = launch.return_value.__enter__.return_value
            proc.stdout = StringIO(lines)
            proc.wait.return_value = 0
            self.assertEqual(sync_output.run(["roslaunch"], self.settings), 0)
        self.assertEqual(log.read_text(), lines)
        self.assertNotIn("has died", output.getvalue())
        self.assertNotIn("PARAMETERS", output.getvalue())
        self.assertIn("同步完成，共 1 条", output.getvalue())
        self.assertIn("195 帧", output.getvalue())

    def test_crash_missing_completion_and_zero_frames_are_errors(self):
        with patch.object(sync_output, "console"):
            for output, expected in (
                ("process has died [pid 123, exit code -11]", "exit code -11"),
                ("allTimeSeries:2\nsync frame num:1\nDone", "未确认"),
                ("allTimeSeries:2\nsync frame num:0\nDone\nprocess has finished cleanly", "未匹配"),
            ):
                _, errors = sync_output.summarize(output.splitlines(), 3)
                self.assertIn(expected, " ".join(errors))
