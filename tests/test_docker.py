"""Exercise Docker routing without a daemon, devices or sudo."""
import os
import shlex
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from pika_data_collection.common import docker, host
from pika_data_collection.capture import live_preview


class DockerAccess(TestCase):
    def setUp(self):
        env = patch.dict(os.environ, DOCKER_HOST="", DOCKER_CONTEXT="")
        env.start()
        self.addCleanup(env.stop)
        for target, attr, result in (
            (docker.shutil, "which", "/usr/bin/docker"),
            (docker.os, "getgroups", []),
            (docker.os, "getgid", 1000),
            (docker.pwd, "getpwuid", SimpleNamespace(pw_name="alice")),
            (docker.os, "access", False),
        ):
            mock = patch.object(target, attr, return_value=result)
            mock.start()
            self.addCleanup(mock.stop)
        self.group = SimpleNamespace(gr_gid=998, gr_mem=[])
        group = patch.object(docker, "_docker_group", return_value=self.group)
        group.start()
        self.addCleanup(group.stop)
        sock = patch.object(docker, "SOCKET")
        sock.start().stat.return_value.st_gid = 998
        self.addCleanup(sock.stop)
        run = patch.object(docker.subprocess, "run")
        self.run = run.start()
        self.addCleanup(run.stop)
        self.ready = subprocess.CompletedProcess([], 0)
        self.denied = subprocess.CompletedProcess([], 1, stderr="unix:///var/run/docker.sock: permission denied")

    def test_ready_never_prompts(self):
        self.run.return_value = self.ready
        with patch.object(docker, "confirm") as confirm:
            self.assertTrue(docker.ensure_access(installing=True))
            confirm.assert_not_called()
        self.run.assert_called_once()

    def test_decline_never_runs_sudo(self):
        self.run.return_value = self.denied
        for answer in ("N", "", EOFError()):
            with self.subTest(answer=answer), patch("builtins.input", side_effect=[answer]):
                self.run.reset_mock()
                self.assertFalse(docker.ensure_access(installing=True))
                self.run.assert_called_once()
                self.assertEqual(self.run.call_args.args[0][:2], ["docker", "info"])

    def test_grant_rechecks_with_new_membership(self):
        def run(cmd, **kwargs):
            if cmd[0] == "sudo":
                self.assertEqual(cmd, ["sudo", "usermod", "-aG", "docker", "alice"])
                self.group.gr_mem.append("alice")
                return self.ready
            return self.ready if cmd[0] == "sg" else self.denied
        self.run.side_effect = run
        with patch("builtins.input", return_value="Y") as prompt:
            self.assertTrue(docker.ensure_access(installing=True))
            prompt.assert_called_once()
        self.assertEqual(self.run.call_count, 3)
        args = ["run", "a b", "x'; $HOME"]
        cmd = docker.client(*args)
        self.assertEqual(cmd[:3], ["sg", "docker", "-c"])
        self.assertEqual(shlex.split(cmd[3]), ["exec", "docker", *args])

    def test_service_start_needs_no_group_change_if_access_works(self):
        stopped = subprocess.CompletedProcess([], 1, stderr="Cannot connect to unix:///var/run/docker.sock")
        self.run.side_effect = [stopped, self.ready, self.ready]
        with patch("builtins.input", return_value="y"):
            self.assertTrue(docker.ensure_access())
        self.assertEqual(self.run.call_args_list[1].args[0], ["sudo", "systemctl", "start", "docker"])

    def test_unrelated_failure_does_not_change_permissions(self):
        self.run.return_value = subprocess.CompletedProcess([], 1, stderr="permission denied: remote host")
        with patch.object(docker, "confirm") as confirm, self.assertRaises(OSError):
            docker.ensure_access()
        confirm.assert_not_called()
        self.run.assert_called_once()

    @patch.dict(os.environ, DOCKER_HOST="ssh://other-host")
    def test_remote_socket_error_does_not_trigger_local_setup(self):
        self.run.return_value = self.denied
        with patch.object(docker, "confirm") as confirm, self.assertRaises(OSError):
            docker.ensure_access()
        confirm.assert_not_called()


class DockerRuntime(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / "libsurvive"
        for name in ("native/opt/ros/noetic", "install"):
            folder = self.root / ".venv" / name
            folder.mkdir(parents=True)
            (folder / "local_setup.bash").touch()
        paths = patch.multiple(docker, ROOT=self.root, ROS=self.root / ".ros", ENV=self.root / ".venv")
        paths.start()
        self.addCleanup(paths.stop)

    @patch.object(docker.shutil, "which", return_value="/usr/bin/docker")
    def test_no_native_fallback_on_focal(self, which):
        dataset = self.root / "data"
        cmd = docker.command("roslaunch", "data_tools", config=self.config, dataset=dataset,
                             hardware=False, interactive=False)
        self.assertEqual(cmd[:3], ["docker", "run", "--rm"])
        self.assertIn(docker.image(), cmd)
        self.assertIn(f"{os.getuid()}:{os.getgid()}", cmd)
        self.assertNotIn("--privileged", cmd)
        self.assertNotIn("--device-cgroup-rule", cmd)
        self.assertIn(f"type=bind,src={dataset},dst={dataset}", cmd)
        self.assertIn(f"type=bind,src={docker.ENV}/install,dst={docker.ENV}/install,readonly", cmd)
        self.assertEqual(cmd[-2:], ["roslaunch", "data_tools"])

    @patch.object(docker.shutil, "which", return_value=None)
    def test_docker_required_even_with_existing_ros(self, which):
        with self.assertRaisesRegex(SystemExit, "pika install"):
            docker.command("roscore")

    def test_install_requests_docker_only_when_missing(self):
        for executable in (None, "/usr/bin/docker"):
            with patch.object(host.shutil, "which", return_value=executable), \
                    patch.object(host, "missing_packages", return_value=[]) as check:
                host.install_packages()
                packages = check.call_args.args[0]
                self.assertEqual("docker.io" in packages, executable is None)
                self.assertNotIn("libboost-python1.71.0", packages)
                self.assertNotIn("build-essential", packages)

    def test_disabled_preview_never_opens_a_socket(self):
        with patch.object(live_preview.socket, "socket") as create:
            with live_preview.host_viewer({"visualize": False}) as channel:
                self.assertIsNone(channel)
            create.assert_not_called()
