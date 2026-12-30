from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase
from unittest.mock import Mock, patch

from pika_data_collection.devices import tracking

LEFT = "LHR-ABCDEF12"
RIGHT = "LHR-12345678"
CENTERS = {RIGHT: (1, 0, 0), LEFT: (0, 0, 0)}


def stream(*moving):
    for i in range(60):
        for key, (x, y, z) in CENTERS.items():
            yield i / 50, key, (x, y, 0.20 if key in moving and i > 10 else z)


class TrackingTests(TestCase):
    def test_assign_independent_of_id_order(self):
        samples = Mock(side_effect=[stream(), stream(LEFT), stream(), stream(RIGHT)])
        with patch("builtins.input", return_value=""), redirect_stdout(StringIO()):
            self.assertEqual(tracking.assign(samples), {"left": LEFT, "right": RIGHT})

    def test_duplicate_movement_is_not_saved(self):
        samples = Mock(side_effect=[stream(), stream(LEFT), stream(), stream(LEFT)])
        with patch("builtins.input", return_value=""), redirect_stdout(StringIO()) as log:
            self.assertIsNone(tracking.assign(samples))
            self.assertIn("同一台定位器", log.getvalue())

    def test_ambiguous_or_no_movement(self):
        for events in (stream(), stream(LEFT, RIGHT), [(0, "LHR-00000000", (0, 0, 0))],
                       [*stream(), (2, LEFT, (1, 0, 0))]):
            with self.assertRaises(ValueError):
                tracking.moving_tracker(lambda _: events, CENTERS)

    def test_missing_or_changed_stream(self):
        with self.assertRaisesRegex(ValueError, "两台定位器稳定"):
            tracking.baseline(lambda _: (e for e in stream() if e[1] == LEFT))
        with self.assertRaisesRegex(ValueError, "其他定位器"):
            tracking.baseline(lambda _: stream(), {LEFT, "LHR-00000000"})

    def test_isolated_spike_does_not_assign(self):
        events = list(stream())
        events[12] = (0.12, RIGHT, (3, 2, 1))
        with self.assertRaisesRegex(ValueError, "未检测到明显移动"):
            tracking.moving_tracker(lambda _: events, CENTERS)
