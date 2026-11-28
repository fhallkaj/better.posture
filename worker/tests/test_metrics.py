import math
import os
import sys
import unittest

WORKER_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
if WORKER_DIR not in sys.path:
    sys.path.insert(0, WORKER_DIR)

import metrics


def make_keypoints(
    nose=(0.50, 0.34),
    eye_half_w=0.045,
    eye_y=0.31,
    eye_tilt_deg=0.0,
    ear_half_w=0.095,
    ear_conf=0.85,
    sh_half_w=0.22,
    sh_y=0.60,
    sh_tilt_deg=0.0,
    conf=0.90,
):
    """Synthesize MoveNet 17-keypoint array [y, x, conf] for deterministic unit tests."""
    kps = [[0.0, 0.0, 0.0] for _ in range(17)]

    eye_rad = math.radians(eye_tilt_deg)
    sh_rad = math.radians(sh_tilt_deg)

    # Left/right from camera perspective: right_eye on smaller x, left_eye on larger x
    r_eye_x = nose[0] - eye_half_w * math.cos(eye_rad)
    r_eye_y = eye_y - eye_half_w * math.sin(eye_rad)
    l_eye_x = nose[0] + eye_half_w * math.cos(eye_rad)
    l_eye_y = eye_y + eye_half_w * math.sin(eye_rad)

    r_ear_x = nose[0] - ear_half_w * math.cos(eye_rad)
    r_ear_y = eye_y + 0.01 - ear_half_w * math.sin(eye_rad)
    l_ear_x = nose[0] + ear_half_w * math.cos(eye_rad)
    l_ear_y = eye_y + 0.01 + ear_half_w * math.sin(eye_rad)

    r_sh_x = nose[0] - sh_half_w * math.cos(sh_rad)
    r_sh_y = sh_y - sh_half_w * math.sin(sh_rad)
    l_sh_x = nose[0] + sh_half_w * math.cos(sh_rad)
    l_sh_y = sh_y + sh_half_w * math.sin(sh_rad)

    kps[metrics.KP_NOSE] = [nose[1], nose[0], conf]
    kps[metrics.KP_LEFT_EYE] = [l_eye_y, l_eye_x, conf]
    kps[metrics.KP_RIGHT_EYE] = [r_eye_y, r_eye_x, conf]
    kps[metrics.KP_LEFT_EAR] = [l_ear_y, l_ear_x, ear_conf]
    kps[metrics.KP_RIGHT_EAR] = [r_ear_y, r_ear_x, ear_conf]
    kps[metrics.KP_LEFT_SHOULDER] = [l_sh_y, l_sh_x, conf]
    kps[metrics.KP_RIGHT_SHOULDER] = [r_sh_y, r_sh_x, conf]
    return kps


class PostureMetricsTests(unittest.TestCase):
    def setUp(self):
        upright_kps = make_keypoints()
        samples = [metrics.extract_features(upright_kps) for _ in range(10)]
        self.baseline = metrics.build_baseline(samples)
        self.assertIsNotNone(self.baseline)

    def test_upright_is_good(self):
        feats = metrics.extract_features(make_keypoints())
        res = metrics.evaluate_posture(feats, self.baseline, "balanced")
        self.assertFalse(res["isBad"])
        self.assertEqual(res["primaryIssue"], "none")
        self.assertEqual(res["issues"], [])

    def test_turtle_neck_forward_head_detected(self):
        # Head juts forward -> ears/eyes enlarge ~22% while shoulders stay same width,
        # and nose drops slightly closer to shoulders.
        turtle_kps = make_keypoints(
            nose=(0.50, 0.39),
            eye_half_w=0.055,
            eye_y=0.36,
            ear_half_w=0.118,
            sh_half_w=0.22,
            sh_y=0.60,
        )
        feats = metrics.extract_features(turtle_kps)
        res = metrics.evaluate_posture(feats, self.baseline, "balanced")
        self.assertTrue(res["isBad"])
        self.assertEqual(res["primaryIssue"], "turtleNeck")
        self.assertGreaterEqual(res["meters"]["turtleNeck"]["score"], 1.0)

    def test_turtle_neck_works_without_visible_ears(self):
        # Headphones or hair hide ears -> falls back cleanly to inter-ocular span
        turtle_kps = make_keypoints(
            nose=(0.50, 0.39),
            eye_half_w=0.056,
            eye_y=0.36,
            ear_conf=0.05,
            sh_half_w=0.22,
            sh_y=0.60,
        )
        feats = metrics.extract_features(turtle_kps)
        self.assertIsNone(feats["earWidth"])
        res = metrics.evaluate_posture(feats, self.baseline, "balanced")
        self.assertTrue(res["isBad"])
        self.assertIn("turtleNeck", res["issues"])

    def test_slouch_vertical_drop_detected(self):
        # Both head and shoulders sink down into the chair
        slouch_kps = make_keypoints(
            nose=(0.50, 0.44),
            eye_y=0.41,
            sh_y=0.69,
        )
        feats = metrics.extract_features(slouch_kps)
        res = metrics.evaluate_posture(feats, self.baseline, "balanced")
        self.assertTrue(res["isBad"])
        self.assertIn("slouch", res["issues"])

    def test_head_tilt_detected(self):
        tilt_kps = make_keypoints(eye_tilt_deg=14.0)
        feats = metrics.extract_features(tilt_kps)
        res = metrics.evaluate_posture(feats, self.baseline, "balanced")
        self.assertTrue(res["isBad"])
        self.assertEqual(res["primaryIssue"], "tilt")
        self.assertGreater(res["meters"]["tilt"]["value"], 12.0)

    def test_screen_proximity_detected(self):
        # Whole torso + head lean 24% closer to monitor (ratio stays constant, scale grows)
        close_kps = make_keypoints(
            eye_half_w=0.045 * 1.24,
            ear_half_w=0.095 * 1.24,
            sh_half_w=0.22 * 1.24,
            nose=(0.50, 0.28),
            eye_y=0.25,
            sh_y=0.60,
        )
        feats = metrics.extract_features(close_kps)
        res = metrics.evaluate_posture(feats, self.baseline, "balanced")
        self.assertTrue(res["isBad"])
        self.assertIn("proximity", res["issues"])

    def test_absent_user_returns_none(self):
        empty_kps = make_keypoints(conf=0.05, ear_conf=0.05)
        self.assertIsNone(metrics.extract_features(empty_kps))

    def test_sit_stand_mode_suggestion(self):
        seated_base = self.baseline
        standing_kps = make_keypoints(nose=(0.50, 0.22), eye_y=0.19, sh_y=0.45, sh_half_w=0.17)
        standing_base = metrics.build_baseline([metrics.extract_features(standing_kps) for _ in range(8)])
        baselines = {"seated": seated_base, "standing": standing_base}

        standing_live = metrics.extract_features(standing_kps)
        self.assertEqual(
            metrics.suggest_posture_mode(standing_live, baselines, "seated"),
            "standing",
        )
        seated_live = metrics.extract_features(make_keypoints())
        self.assertEqual(
            metrics.suggest_posture_mode(seated_live, baselines, "standing"),
            "seated",
        )


if __name__ == "__main__":
    unittest.main()
