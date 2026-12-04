import math
import os
import sys
import unittest

WORKER_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
if WORKER_DIR not in sys.path:
    sys.path.insert(0, WORKER_DIR)

import metrics

LANDSCAPE = (80, 0, 480, 640)   # 640x480 padded to a 640 square
PORTRAIT = (0, 80, 640, 480)    # 480x640 padded left/right


def eye_width_at(cm, pad_info, fov=70.0):
    """Eye span (square space) a 63 mm IPD has at the given distance."""
    _pt, _pl, h, w = pad_info
    focal = (w / 2.0) / math.tan(math.radians(fov) / 2.0)
    return focal * 63.0 / (cm * 10.0) / max(h, w)


try:
    import numpy as np
except ImportError:  # pragma: no cover - numpy ships with the worker deps
    np = None


class DistanceTests(unittest.TestCase):
    def test_round_trip(self):
        for cm in (35, 55, 80):
            for pad in (LANDSCAPE, PORTRAIT):
                self.assertAlmostEqual(metrics.estimate_distance_cm(eye_width_at(cm, pad), pad), cm, delta=0.2)

    def test_wider_fov_reads_closer(self):
        ew = eye_width_at(60, LANDSCAPE)
        self.assertLess(metrics.estimate_distance_cm(ew, LANDSCAPE, 90), 60)
        self.assertGreater(metrics.estimate_distance_cm(ew, LANDSCAPE, 55), 60)

    def test_fov_is_clamped(self):
        ew = eye_width_at(60, LANDSCAPE, fov=120)
        self.assertAlmostEqual(metrics.estimate_distance_cm(ew, LANDSCAPE, 500), 60, delta=0.2)

    def test_invalid_input(self):
        for args in ((0.0, LANDSCAPE), (float("nan"), LANDSCAPE), (0.08, None), (0.08, (0, 0, 0, 0)), ("x", LANDSCAPE)):
            self.assertIsNone(metrics.estimate_distance_cm(*args))
        self.assertIsNone(metrics.estimate_distance_cm(0.9, LANDSCAPE), "implausibly close")

    def test_too_close_raises_proximity(self):
        feats = {"shoulderWidth": 0.47, "headToShoulderRatio": 0.40, "neckLengthNorm": 0.55, "noseY": 0.40,
                 "shoulderMidY": 0.80, "eyeRollDeg": 0.0, "shoulderTiltDeg": 0.0}
        base = dict(feats)
        ok = metrics.evaluate_posture(feats, base, distance_cm=60)
        self.assertNotIn("proximity", ok["issues"])
        self.assertEqual(ok["meters"]["proximity"]["cm"], 60)
        close = metrics.evaluate_posture(feats, base, distance_cm=38)
        self.assertIn("proximity", close["issues"])
        none = metrics.evaluate_posture(feats, base)
        self.assertNotIn("cm", none["meters"]["proximity"])

    def test_baseline_too_close_warning(self):
        base = {"shoulderWidth": 0.5, "neckLengthNorm": 0.55, "distanceCm": 38.0}
        self.assertIn({"code": "tooCloseCm", "value": 38}, metrics.assess_baseline(base))
        base["distanceCm"] = 58.0
        self.assertEqual(metrics.assess_baseline(base), [])


@unittest.skipIf(np is None, "numpy not installed")
class FrontalTests(unittest.TestCase):
    def test_frontal_and_turned(self):
        face = {"eyeWidth": 0.08, "noseX": 0.50, "eyeMidX": 0.50, "noseY": 0.38, "eyeMidY": 0.33, "eyeRollDeg": 0.0}
        self.assertTrue(metrics.frontal_for_distance(face))
        self.assertFalse(metrics.frontal_for_distance(dict(face, noseX=0.53)))  # nose 0.375 eye widths off
        self.assertFalse(metrics.frontal_for_distance(None))
        self.assertFalse(metrics.frontal_for_distance({"eyeWidth": 0.08}))


@unittest.skipIf(np is None, "numpy not installed")
class DarkFrameTests(unittest.TestCase):
    def test_black_frame(self):
        self.assertTrue(metrics.frame_is_dark(np.zeros((480, 640, 3), np.uint8)))

    def test_hot_pixels_still_dark(self):
        f = np.zeros((480, 640, 3), np.uint8)
        f[0:8:4, 0:8:4] = 255  # a few stuck pixels, also on the sampled grid
        self.assertTrue(metrics.frame_is_dark(f))

    def test_dim_room_is_not_dark(self):
        rng = np.random.default_rng(1)
        dim = rng.integers(0, 12, (480, 640, 3), dtype=np.uint8)  # mean ~5.5
        self.assertFalse(metrics.frame_is_dark(dim))
        lamp = np.zeros((480, 640, 3), np.uint8)
        lamp[200:260, 300:380] = 200  # a dark room with one lit area
        self.assertFalse(metrics.frame_is_dark(lamp))

    def test_bad_input(self):
        self.assertFalse(metrics.frame_is_dark(None))


if __name__ == "__main__":
    unittest.main()
