import os
import sys
import unittest

WORKER_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
if WORKER_DIR not in sys.path:
    sys.path.insert(0, WORKER_DIR)

import metrics

GOOD = {
    "shoulderWidth": 0.475, "headToShoulderRatio": 0.44, "neckLengthNorm": 0.63,
    "noseY": 0.54, "eyeRollDeg": 3.0, "shoulderTiltDeg": 0.5,
}


def codes(ws):
    return [w["code"] for w in ws]


class BaselineQualityTests(unittest.TestCase):
    def test_good_baseline_has_no_warnings(self):
        self.assertEqual(metrics.assess_baseline(GOOD), [])
        self.assertEqual(metrics.assess_baseline(GOOD, dict(GOOD)), [])

    def test_real_world_slight_roll_is_tolerated(self):
        self.assertEqual(metrics.assess_baseline(dict(GOOD, eyeRollDeg=6.4)), [])

    def test_head_and_shoulder_tilt(self):
        ws = metrics.assess_baseline(dict(GOOD, eyeRollDeg=-12.3, shoulderTiltDeg=9.0))
        self.assertEqual(codes(ws), ["headTilt", "shoulderTilt"])
        self.assertEqual(ws[0]["value"], 12)

    def test_slouched_compared_to_previous(self):
        slouched = dict(GOOD, noseY=GOOD["noseY"] + 0.08, neckLengthNorm=0.45)
        self.assertIn("lowerThanBefore", codes(metrics.assess_baseline(slouched, GOOD)))
        # Without a previous baseline the same capture is within absolute limits.
        self.assertEqual(metrics.assess_baseline(slouched), [])

    def test_head_forward_compared_to_previous(self):
        fwd = dict(GOOD, headToShoulderRatio=GOOD["headToShoulderRatio"] * 1.15)
        self.assertEqual(codes(metrics.assess_baseline(fwd, GOOD)), ["headForwardVsBefore"])

    def test_extreme_absolute_values(self):
        ws = metrics.assess_baseline(dict(GOOD, neckLengthNorm=0.22, shoulderWidth=0.78))
        self.assertEqual(codes(ws), ["headLow", "tooClose"])

    def test_tolerates_missing_or_bad_fields(self):
        self.assertEqual(metrics.assess_baseline({"eyeRollDeg": "x"}, {"noseY": None}), [])


if __name__ == "__main__":
    unittest.main()
