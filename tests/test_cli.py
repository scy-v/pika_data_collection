"""Check command routing without starting hardware or writing system rules."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from pika_data_collection import cli
from pika_data_collection.capture import recording


class PikaCommands(TestCase):
    def setUp(self):
        self.runner = CliRunner()
        viewer = patch.object(cli.tools_env, "VIEWER")
        viewer.start().is_file.return_value = True
        self.addCleanup(viewer.stop)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = self.root / "capture.yaml"
        self.defaults = dict(project="data_tools", type="single_pika", useService=False,
                             episodeIndex=7, datasetDir=str(self.root), instructions=["测试", "put down"],
                             hz=10, timeout=3, cropTime=0.5)
        self.config.write_text(json.dumps(self.defaults))
        config = patch.object(cli.capture_config, "CONFIG", self.config)
        config.start()
        self.addCleanup(config.stop)
        launch = patch.object(cli, "_ros")
        self.ros = launch.start()
        self.addCleanup(launch.stop)

        build = patch.object(cli.docker, "build")
        self.build = build.start()
        self.addCleanup(build.stop)
        command = patch.object(cli, "_ros_command")
        self.command = command.start()
        self.addCleanup(command.stop)
        capture = patch.object(cli.docker, "run_capture", return_value=0)
        self.run_capture = capture.start()
        self.addCleanup(capture.stop)

    @patch("pika_data_collection.devices.calibration.main", return_value=0)
    def test_calibration_modes(self, calibrate):
        for options, args in [([], []), (["--force"], ["--force-calibrate"])]:
            with self.subTest(options=options):
                result = self.runner.invoke(cli.app, ["calibrate", *options])
                self.assertEqual(result.exit_code, 0, result.output)
                calibrate.assert_called_once_with(args)
                calibrate.reset_mock()

    @patch.object(cli.binding, "wait_for_trackers")
    def test_automatic_tracker_binding(self, wait):
        result = self.runner.invoke(cli.app, ["trackers"])
        self.assertEqual(result.exit_code, 0, result.output)
        wait.assert_called_once_with()
        self.ros.assert_called_once_with("python", "-m", "pika_data_collection.devices.tracking")

    def test_motion_and_view_are_exclusive(self):
        self.assertEqual(self.runner.invoke(cli.app, ["trackers", "--motion", "--view"]).exit_code, 2)
        self.ros.assert_not_called()
        self.assertEqual(self.runner.invoke(cli.app, ["trackers", "--motion"]).exit_code, 0)
        self.ros.assert_called_once_with("python", "-m", "pika_data_collection.devices.tracking", "--motion")

    def test_tracker_lookup(self):
        with patch.object(cli.view, "launch_file", return_value="view.launch") as launch:
            result = self.runner.invoke(cli.app, ["trackers", "--view"])
            launch.assert_called_once_with("pika_locator", "get_code.launch")
        self.assertEqual(result.exit_code, 0, result.output)
        self.ros.assert_called_once_with("roslaunch", "view.launch")

    @patch.object(cli.docker, "ensure_access", return_value=True)
    def test_install_without_sdk_prompt(self, access):
        with patch.object(cli, "host") as host, patch("builtins.input") as prompt, \
                patch.object(cli.subprocess, "run") as run, \
                patch.object(cli.tools_env, "install") as install_tools, \
                patch.object(cli.tools_env, "install_kinematics") as install_ik:
            result = self.runner.invoke(cli.app, ["install"])
            self.assertEqual(result.exit_code, 0, result.output)
            prompt.assert_not_called()
            host.check_host.assert_called_once()
            host.install_packages.assert_called_once_with()
            access.assert_called_once_with(installing=True)
            self.build.assert_called_once_with()
            run.assert_called_once_with(
                [cli.sys.executable, "-I", cli.SCRIPTS / "install/install_native.py"], check=True)
            install_tools.assert_called_once_with()
            install_ik.assert_called_once_with()
            self.ros.assert_called_once_with("python", cli.SCRIPTS / "install/check.py", hardware=False)

    def test_deferred_docker_finishes_other_dependencies_first(self):
        for error in (None, OSError("sudo failed")):
            with self.subTest(error=error), patch.object(cli, "host"), \
                    patch.object(cli.docker, "ensure_access", return_value=False, side_effect=error), \
                    patch.object(cli.subprocess, "run") as stage, patch.object(cli, "tools_env") as tools:
                result = self.runner.invoke(cli.app, ["install"])
                self.assertEqual(result.exit_code, 1 if error else 0, result.output)
                stage.assert_called_once()
                tools.install.assert_called_once_with()
                tools.install_kinematics.assert_called_once_with()
                self.assertTrue(result.output.rstrip().endswith("uv run pika docker-setup"))
                self.build.assert_not_called()
                self.ros.assert_not_called()

    def test_docker_setup_only_finishes_docker(self):
        with patch.object(cli, "host") as host, patch.object(cli, "tools_env") as tools, \
                patch.object(cli.docker, "ensure_access", side_effect=[False, True]):
            result = self.runner.invoke(cli.app, ["docker-setup"])
            self.assertEqual(result.exit_code, 0, result.output)
            self.build.assert_not_called()
            self.ros.assert_not_called()
            result = self.runner.invoke(cli.app, ["docker-setup"])
            self.assertEqual(result.exit_code, 0, result.output)
            self.build.assert_called_once_with()
            self.ros.assert_called_once_with("python", cli.SCRIPTS / "install/check.py", hardware=False)
            host.install_packages.assert_not_called()
            tools.install.assert_not_called()
            tools.install_kinematics.assert_not_called()

    def test_kinematics_is_independent_of_ros(self):
        with patch.object(cli.tools_env, "execute_kinematics") as run:
            result = self.runner.invoke(cli.app, ["kinematics"])
        self.assertEqual(result.exit_code, 0, result.output)
        run.assert_called_once_with()
        self.ros.assert_not_called()

    def test_failed_host_install_is_not_reported_as_success(self):
        with patch.object(cli, "host") as host:
            host.install_packages.side_effect = cli.subprocess.CalledProcessError(1, "apt-get")
            result = self.runner.invoke(cli.app, ["install"])
        self.assertEqual(result.exit_code, 1)
        self.build.assert_not_called()
        self.ros.assert_not_called()

    @patch.dict("os.environ", DISPLAY="", WAYLAND_DISPLAY="")
    def test_capture_forms(self):
        for args, mode in [(["--episode", "0"], "single"), (["0"], "single"), (["-e", "0", "--multi"], "multi")]:
            with self.subTest(args=args):
                result = self.runner.invoke(cli.app, ["capture", *args, "--dir", str(self.root)])
                self.assertEqual(result.exit_code, 0, result.output)
                self.assertEqual(json.loads(self.command.call_args.args[-1]),
                                 dict(self.defaults, type=f"{mode}_pika", episodeIndex=0, visualize=False))

    def test_capture_yaml_only(self):
        cfg = dict(self.defaults, type="multi_pika", useService=True, camera_fps=30, visualize=False)
        self.config.write_text(json.dumps(cfg))
        result = self.runner.invoke(cli.app, ["capture"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.command.assert_called_once_with("python", "-m", "pika_data_collection.capture.recording",
                                             json.dumps(cfg, ensure_ascii=False), dataset=str(self.root))
        args = cli.capture_config.launch_args(json.loads(self.command.call_args.args[-1]))
        self.assertIn("useService:=true", args)
        self.assertIn("instructions:=[测试,put down]", args)
        self.assertEqual(len(args), 9)

    def test_resume_null_creates_new_session(self):
        for value in ("null", "Null", "None", "~"):
            self.config.write_text(cli.yaml.safe_dump(self.defaults) + f"resume: {value}\n")
            cfg = cli.capture_config.load()
            self.assertNotIn("resume", cfg)
            self.assertEqual(cfg["episodeIndex"], 7)
            self.assertTrue(cli.capture_config.create_session(cfg).is_dir())

    def test_resume_reuses_task_and_rescans_after_sensor_start(self):
        session = self.root / "data/task"
        for n in (0, 9, 29):
            (session / f"episode{n}").mkdir(parents=True)
        self.config.write_text(json.dumps(dict(self.defaults, resume="data/task", useService=True)))
        with patch.object(cli.capture_config, "ROOT", self.root):
            result = self.runner.invoke(cli.app, ["capture"])
        self.assertEqual(result.exit_code, 0, result.output)
        cfg = json.loads(self.command.call_args.args[-1])
        self.assertEqual(cfg["episodeIndex"], 30)
        self.assertEqual(cfg["datasetDir"], str(session))
        (session / "episode30").mkdir()
        with patch.dict("sys.modules", rosgraph=MagicMock()), patch.object(recording.subprocess, "Popen") as launch:
            recording.record(cfg)
            args = launch.call_args.args[0]
            self.assertIn("episodeIndex:=31", args)
            self.assertIn(f"datasetDir:={session}", args)
            self.assertFalse(any(arg.startswith("resume:=") for arg in args))
        self.assertEqual(len(list(session.iterdir())), 4)

    def test_invalid_resume_fails_before_starting_ros(self):
        task = self.root / "task"
        task.mkdir()
        for value in (str(self.root / "missing"), str(self.config), str(task), True, False, ""):
            self.config.write_text(json.dumps(dict(self.defaults, resume=value)))
            self.assertEqual(self.runner.invoke(cli.app, ["capture"]).exit_code, 2)
        self.assertFalse((self.root / "missing").exists())
        (task / "episode0").mkdir()
        (task / "episode1").symlink_to(self.root / "missing")
        self.config.write_text(json.dumps(dict(self.defaults, resume=str(task))))
        self.assertEqual(self.runner.invoke(cli.app, ["capture"]).exit_code, 2)
        self.ros.assert_not_called()

    def test_capture_invalid_config(self):
        for key, value in [("type", "other"), ("useService", "false"), ("episodeIndex", True),
                           ("visualize", "false"), ("camera_fps", 0), ("hz", -2), ("timeout", 1.5), ("cropTime", -1),
                           ("instructions", ["x,y"]), ("datasetDir", "/tmp/a b"), ("typo", 2)]:
            with self.subTest(key=key):
                self.config.write_text(json.dumps(dict(self.defaults, **{key: value})))
                with self.assertRaises(ValueError):
                    cli.capture_config.load()

    def test_capture_foreground_launch_for_both_modes(self):
        for continuous in (False, True):
            cfg = dict(cli.capture_config.load(), useService=continuous)
            with self.subTest(continuous=continuous), patch("builtins.input") as keyboard, \
                    patch.dict("sys.modules", rosgraph=MagicMock()), patch.object(recording.subprocess, "Popen") as launch:
                launch.return_value.__enter__.return_value.wait.return_value = 0
                self.assertEqual(recording.record(cfg), 0)
                session = next(self.root.glob("测试_*"))
                launch.assert_called_once_with(["roslaunch", "data_tools", "run_data_capture.launch",
                                               *cli.capture_config.launch_args(dict(cfg, datasetDir=str(session)))],
                                               stdout=recording.subprocess.PIPE, text=True, errors="replace")
                keyboard.assert_not_called()
                session.rmdir()

    def test_capture_labels_follow_official_refreshes(self):
        from io import StringIO
        from rich.console import Console
        output = StringIO()
        lines = []
        for n in (0, 0, 30):
            lines.extend([f"\033[2Jpath: {self.root}/episode{n}\n", "total time: 1\n",
                          "config topic: total frame\n", "camera: 1\n", "\n", "\n"])
        with patch.object(recording, "console", Console(file=output, force_terminal=True, color_system="standard", no_color=False, highlight=False)), \
                patch("sys.stdout", new_callable=StringIO) as raw:
            recording.display_capture(lines, self.root)
            self.assertEqual(raw.getvalue(), "".join(lines))
        banner = output.getvalue()
        self.assertIn("按 Enter 结束", banner)
        self.assertIn("正在采集第 1 条（episode0）", banner)
        self.assertIn("正在采集第 31 条（episode30）", banner)
        self.assertEqual(banner.count("正在采集第"), 3)
        self.assertIn("\033[", banner)

    def test_continuous_prompts_follow_service_and_publisher(self):
        master = MagicMock()
        idle = ([], [], [(recording.SERVICE, ["node"])])
        active = ([("/data_tools_dataCapture/status", ["node"])], [], idle[2])
        offline = ([], [], [])
        master.getSystemState.side_effect = [offline, idle, idle, active, active, idle, idle, active, offline]
        (self.root / "episode5").mkdir()

        def events():
            yield from [None] * 3
            (self.root / "episode6").mkdir()
            yield None
            yield f"path: {self.root}/episode6\n"
            yield "config topic: total frame\n"
            yield "\n"
            yield from [None] * 3
            (self.root / "episode7").mkdir()
            yield from [None] * 2

        from io import StringIO
        from rich.console import Console
        output = StringIO()
        ui = Console(file=output, width=40, highlight=False)
        with patch.object(recording, "console", ui), patch("sys.stdout"):
            recording.display_capture(events(), self.root, master)
        start = "双击任意一只 Pika Sense 夹爪开始采集"
        stop = "双击任意一只 Pika Sense 夹爪结束采集"
        self.assertEqual(output.getvalue().splitlines(), [
            "等待采集，当前任务共 1 条", start, "按 Ctrl+C 退出",
            "正在采集第 7 条（episode6）", stop,
            "正在采集第 7 条（episode6）", stop,
            "episode6 已结束，当前任务共 2 条", start, "按 Ctrl+C 退出",
            "正在采集第 8 条（episode7）", stop,
        ])

    def test_session_names_and_collisions(self):
        cfg = dict(cli.capture_config.load(), instructions=["Pick up the cup.", "Other"])
        (self.root / "episode7").mkdir()
        with patch.object(cli.capture_config, "datetime") as clock:
            clock.now.return_value.strftime.return_value = "20261229_083015"
            first = cli.capture_config.create_session(cfg)
            (first / "episode7").mkdir()
            second = cli.capture_config.create_session(cfg)
        self.assertEqual(first, self.root / "pick_up_the_cup_20261229_083015")
        self.assertEqual(second.name, first.name + "_1")
        self.assertTrue(second.is_dir())
        self.assertTrue((first / "episode7").is_dir())
        self.assertTrue((self.root / "episode7").is_dir())
        for items in ([], ["../../"]):
            path = cli.capture_config.create_session(dict(cfg, instructions=items))
            self.assertEqual(path.parent, self.root)
            self.assertTrue(path.name.startswith("untitled_"))

    def test_capture_reuses_sensors_and_rejects_other_mode(self):
        required = {"/pika_pose_l", "/pika_pose_r"}
        self.assertFalse(recording.reuse_sensors(required, {}))
        self.assertTrue(recording.reuse_sensors(required, {"/pika_pose_l": ["/locator"]}))
        with self.assertRaises(RuntimeError):
            recording.reuse_sensors(required, {"/pika_pose": ["/locator"]})
        with self.assertRaises(RuntimeError):
            recording.reuse_sensors(required, {"/status": ["/data_tools_dataCapture"]})

    def test_capture_attaches_without_starting_or_stopping_sensors(self):
        rosgraph = MagicMock()
        rosgraph.Master.return_value.getSystemState.return_value = [[("/pika_pose", ["/locator"])], [], []]
        with patch.dict("sys.modules", rosgraph=rosgraph), patch.object(recording.subprocess, "Popen") as launch:
            with recording.sensors("single_pika", {"/pika_pose"}) as process:
                self.assertIsNone(process)
            launch.assert_not_called()

    def test_auto_sensors_live_until_recorder_exits(self):
        rosgraph = MagicMock()
        rosgraph.is_master_online.side_effect = [False, True]
        with patch.dict("sys.modules", rosgraph=rosgraph), \
                patch.object(recording, "LOG", self.root / "sensors.log"), \
                patch.object(cli, "sensor_launch", return_value=("multi.launch", [])), \
                patch.object(recording.view, "launch_file", return_value="multi.launch"), \
                patch.object(recording.subprocess, "Popen") as launch:
            launch.return_value.poll.return_value = None
            with recording.sensors("multi_pika", set(), 30) as process:
                self.assertIn("camera_fps:=30", launch.call_args.args[0])
                process.send_signal.assert_not_called()
            process.send_signal.assert_called_once_with(recording.signal.SIGINT)

    def test_capture_rejects_idle_service(self):
        rosgraph = MagicMock()
        rosgraph.Master.return_value.getSystemState.return_value = [
            [], [], [(recording.SERVICE, ["/data_tools_dataCapture"])]
        ]
        with patch.dict("sys.modules", rosgraph=rosgraph), self.assertRaisesRegex(RuntimeError, "已有采集服务"):
            with recording.sensors("multi_pika", set()):
                self.fail("unexpected second recorder")

    def test_capture_waits_for_sensor_data(self):
        with patch.dict("sys.modules", rospy=MagicMock()), patch.object(recording, "topics", return_value={"/pika_pose"}), \
                patch.object(recording, "sensors") as sensors, \
                patch.object(recording, "wait_ready", side_effect=RuntimeError("timeout")), \
                patch.object(recording.subprocess, "Popen") as recorder:
            with self.assertRaisesRegex(RuntimeError, "timeout"):
                recording.run(cli.capture_config.load())
            recorder.assert_not_called()
            sensors.return_value.__exit__.assert_called_once()

    def test_reject_ambiguous_or_invalid_input(self):
        for args in (["--episode", "-1"], ["2", "-e", "4"], ["-e", "2147483648"]):
            with self.subTest(args=args):
                result = self.runner.invoke(cli.app, ["capture", *args, "--dir", str(self.root)])
                self.assertEqual(result.exit_code, 2, result.output)
        self.ros.assert_not_called()

    def test_exec_preserves_child_options(self):
        result = self.runner.invoke(cli.app, ["exec", "rostopic", "--help"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.ros.assert_called_once_with("rostopic", "--help", readonly=())
