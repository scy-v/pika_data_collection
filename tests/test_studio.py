"""Local studio assets, playback defaults and calibration decisions."""
from html.parser import HTMLParser
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from pika_data_collection.visualization import studio


class StudioTests(unittest.TestCase):
    def test_preview_confirms_only_same_live_devices_once(self):
        session = studio.Studio("calibration")
        session.server = SimpleNamespace()
        controls = session.controls
        preview = dict(phase="preview", angle=0.0,
                       senses=[dict(serial="LHR-ABCDEF12", reference=True)],
                       stations=[dict(id="0000000e", reference=True)])
        session.publish(preview)
        first = json.loads(session.server.snapshot)
        self.assertTrue(first["canConfirm"])
        self.assertTrue(controls.submit(first["previewId"], "y"))
        self.assertFalse(controls.submit(first["previewId"], "n"))
        # The station changed between the browser click and the next pose.
        preview["stations"][0]["id"] = "0000000f"
        self.assertIsNone(session.publish(preview))
        token = json.loads(session.server.snapshot)["previewId"]
        self.assertFalse(controls.submit(first["previewId"], "y"))
        self.assertTrue(controls.submit(token, "y"))
        self.assertIsNone(session.publish(dict(preview, senses=[], angle=None)))
        self.assertFalse(controls.submit(token, "y"))
        session.publish(preview)
        token = json.loads(session.server.snapshot)["previewId"]
        self.assertTrue(controls.submit(token, "y"))
        self.assertEqual(session.publish(dict(preview, angle=44.8)), "y")
        self.assertFalse(controls.submit(token, "y"))
        session.publish({"phase": "calibrating"})
        self.assertFalse(controls.submit(token, "n"))
        self.assertNotIn("previewId", json.loads(session.server.snapshot))

    def test_browser_stop_is_scoped_to_formal_calibration(self):
        controls = studio.PreviewControls()
        preview, _ = controls.update({"phase": "preview"})
        self.assertFalse(controls.submit(preview["previewId"], "stop"))
        started, _ = controls.update({"phase": "calibrating"})
        solved, _ = controls.update({"phase": "solved"})
        self.assertEqual(started["stopId"], solved["stopId"])
        self.assertFalse(controls.submit(preview["previewId"], "stop"))
        self.assertTrue(controls.submit(solved["stopId"], "stop"))
        self.assertTrue(controls.stop.is_set())
        self.assertFalse(controls.submit(solved["stopId"], "stop"))

    def test_waiting_preview_can_cancel_but_not_start(self):
        controls = studio.PreviewControls()
        state, _ = controls.update({"phase": "preview"})
        token = state["previewId"]
        self.assertFalse(state["canConfirm"])
        self.assertFalse(controls.submit(token, "y"))
        self.assertFalse(controls.submit(token, "other"))
        self.assertTrue(controls.submit(token, "n"))
        self.assertEqual(controls.update(state)[1], "n")

    def test_decision_requires_calibration_and_same_origin(self):
        session = studio.Studio("calibration")
        host = "127.0.0.1:9999"
        session.server = SimpleNamespace(hosts={host}, live=True, closing=False,
                                         controls=session.controls, changed=session.changed)
        session.publish({"phase": "preview"})
        headers = {"Host": host, "Origin": "https://example.org", "X-Decision": "n",
                   "X-Preview-Id": json.loads(session.server.snapshot)["previewId"]}
        handler = Mock(path="/decision", headers=headers, server=session.server)
        studio._Handler.do_POST(handler)
        handler.send_error.assert_called_once_with(403)
        headers["Origin"] = "http://" + host
        session.server.live = False
        studio._Handler.do_POST(handler)
        handler.send_error.assert_called_with(404)
        self.assertIsNone(session.controls.pending)
        session.server.live = True
        studio._Handler.do_POST(handler)
        handler.send_response.assert_called_once_with(202)
        studio._Handler.do_POST(handler)
        handler.send_response.assert_called_with(409)

    def test_viewer_defaults(self):
        checked = {}

        class Controls(HTMLParser):
            def handle_starttag(self, tag, attrs):
                props = dict(attrs)
                if tag == "input" and props.get("type") == "checkbox":
                    checked[props["id"]] = "checked" in props

        Controls().feed((studio.WEB / "kinematics.html").read_text())
        self.assertTrue(checked["loop"])
        self.assertTrue(checked["paths"])
        for name in ("axes", "origin-world", "origin-anchor", "origin-base", "origin-tcp"):
            self.assertFalse(checked[name], name)
        Controls().feed((studio.WEB / "calibration.html").read_text())
        self.assertTrue(checked["tcp"])

    def test_slow_live_viewer_gets_latest_pose_and_stops_on_close(self):
        session = studio.Studio("calibration")
        session.server = SimpleNamespace(changed=session.changed, closing=False)
        session.publish({"frame": 1})
        handler = Mock(server=session.server)
        packets = []

        def write(packet):
            packets.append(packet)
            if len(packets) == 1:
                # Two poses arrive while the viewer is still reading the first.
                session.publish({"frame": 2})
                session.publish({"frame": 3})
            else:
                session.server.closing = True

        handler.wfile.write.side_effect = write
        studio._Handler.stream(handler)
        handler.send_header.assert_any_call("Content-Type", "text/event-stream")
        self.assertEqual(packets, [b'data: {"frame":1}\n\n', b'data: {"frame":3}\n\n'])

    def test_independent_pages_and_local_assets(self):
        def translate(url):
            return studio._Handler.translate_path(None, url)

        missing = str(studio.WEB / ".missing")
        for name in ("calibration", "kinematics"):
            page = studio.WEB / (name + ".html")
            self.assertEqual(translate(f"/{name}.html"), str(page))
            self.assertIn(f'{name}.js', page.read_text())
            self.assertNotEqual(translate(f"/{name}.js"), missing)
        for asset in ("/studio.css", "/kinematics.css", "/calibration.css", "/vendor/URDFLoader.js",
                      "/urdf/lighthouse_2_0/lighthouse_2_0.urdf"):
            self.assertNotEqual(translate(asset), missing)
        for path in ("/index.html", "/%2e%2e/web/index.html", "/urdf/../configs/devices.yaml",
                     "/vendor/../../web/index.html", "/../ik_check.py", "//etc/passwd"):
            self.assertEqual(translate(path), missing, path)

    def test_snapshot_is_immutable_and_valid_json(self):
        session = studio.Studio("calibration")
        session.server = SimpleNamespace()
        scene = {"phase": "preview", "labels": ["左手"]}
        session.publish(scene)
        scene["labels"].clear()
        self.assertEqual(json.loads(session.server.snapshot)["labels"], ["左手"])
        with self.assertRaises(ValueError):
            session.publish({"angle": float("nan")})
