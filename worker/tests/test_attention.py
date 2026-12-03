import math
import os
import sys
import unittest

WORKER_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
if WORKER_DIR not in sys.path:
    sys.path.insert(0, WORKER_DIR)

import metrics

FACING = {"eyeWidth": 0.08, "shoulderWidth": 0.47, "noseX": 0.50, "eyeMidX": 0.505, "shoulderMidX": 0.50,
          "noseY": 0.38, "eyeMidY": 0.30, "eyeRollDeg": 0.0}
BASE = {"eyeWidth": 0.08, "shoulderWidth": 0.47, "shoulderMidX": 0.50}
# Measured live: sitting at the left edge working on another screen, half the
# face and one shoulder outside the frame (it read as turtle neck + tilt).
AT_LEFT_EDGE = {"eyeWidth": 0.11, "shoulderWidth": 0.399, "noseX": 0.064, "eyeMidX": 0.081, "shoulderMidX": 0.204,
                "noseY": 0.40, "eyeMidY": 0.32, "eyeRollDeg": 0.0}


def kps(confs):
    # 17 MoveNet keypoints; only the first 7 (face + shoulders) matter here.
    pts = [[0.5, 0.5, c] for c in confs]
    return pts + [[0.5, 0.5, 0.0]] * (17 - len(pts))


class AttentionTests(unittest.TestCase):
    def test_facing_camera(self):
        self.assertFalse(metrics.facing_elsewhere(FACING, BASE))
        self.assertFalse(metrics.facing_elsewhere(dict(FACING, noseX=0.52), BASE))  # small glance

    def test_head_turned_by_nose_offset(self):
        self.assertTrue(metrics.facing_elsewhere(dict(FACING, noseX=0.55)))

    def test_head_turned_by_narrow_eye_span(self):
        turned = dict(FACING, eyeWidth=0.045, eyeMidX=0.50)
        self.assertTrue(metrics.facing_elsewhere(turned, BASE))
        self.assertFalse(metrics.facing_elsewhere(turned))  # no baseline: offset only

    def test_clipped_at_frame_edge(self):
        self.assertTrue(metrics.facing_elsewhere(AT_LEFT_EDGE, BASE))
        mirrored = dict(AT_LEFT_EDGE, noseX=1 - 0.064, eyeMidX=1 - 0.081, shoulderMidX=1 - 0.204)
        self.assertTrue(metrics.facing_elsewhere(mirrored, BASE))

    def test_edge_is_fine_when_baseline_was_taken_there(self):
        self.assertFalse(metrics.facing_elsewhere(AT_LEFT_EDGE, dict(BASE, shoulderMidX=0.24, eyeWidth=0.11, shoulderWidth=0.40)))

    def test_portrait_camera_edges_use_the_image_not_the_padding(self):
        # 9:16 portrait feed: the image spans x 0.219..0.781 of the padded square.
        bounds = metrics.image_x_bounds((0, 140, 1280, 720))
        self.assertAlmostEqual(bounds[0], 140 / 1280)
        at_image_edge = dict(FACING, noseX=0.14, eyeMidX=0.15, shoulderMidX=0.30)
        self.assertTrue(metrics.facing_elsewhere(at_image_edge, BASE, (0.219, 0.781)))
        centred = dict(FACING)
        self.assertFalse(metrics.facing_elsewhere(centred, BASE, (0.219, 0.781)))
        self.assertEqual(metrics.image_x_bounds(None), (0.0, 1.0))

    def test_side_mounted_camera_pose_is_not_looking_away(self):
        # Calibrated with the face permanently angled (camera beside the monitor).
        angled = dict(FACING, noseX=0.545, eyeMidX=0.50)                 # offset 0.56
        base = dict(BASE, noseX=0.545, eyeMidX=0.50, noseY=0.38, eyeMidY=0.30, eyeRollDeg=0.0)
        self.assertFalse(metrics.facing_elsewhere(angled, base))
        self.assertTrue(metrics.facing_elsewhere(dict(angled, noseX=0.46), base))  # turned the other way
        self.assertFalse(metrics.facing_elsewhere(angled, BASE))          # old baseline: no reference angle
        self.assertTrue(metrics.facing_elsewhere(angled))                 # no baseline: absolute angle

    def test_tilted_shoulders_near_edge_use_horizontal_span(self):
        # Shoulders 0.40 apart at 40 deg tilt: horizontal span ~0.31, both inside.
        tilted = dict(FACING, eyeMidX=0.30, noseX=0.30, shoulderMidX=0.21,
                      shoulderWidth=0.40, shoulderTiltDeg=40.0)
        far_base = dict(BASE, shoulderMidX=0.50)            # outside the same-spot exemption
        self.assertFalse(metrics.facing_elsewhere(tilted, far_base))
        self.assertTrue(metrics.facing_elsewhere(dict(tilted, shoulderTiltDeg=0.0), far_base))

    def test_head_roll_facing_camera_is_not_looking_away(self):
        # Nose one eye-width below the eye midpoint, head rolled 30 deg: the
        # image-x offset is 0.5 eye widths, but along the eye line it's 0.
        r = math.radians(30)
        rolled = dict(FACING, eyeMidX=0.50, eyeMidY=0.30, eyeRollDeg=30.0,
                      noseX=0.50 - 0.08 * math.sin(r), noseY=0.30 + 0.08 * math.cos(r))
        self.assertFalse(metrics.facing_elsewhere(rolled, dict(BASE, noseX=0.50, eyeMidX=0.50,
                                                              noseY=0.38, eyeMidY=0.30, eyeRollDeg=0.0)))
        self.assertFalse(metrics.facing_elsewhere(rolled))

    def test_bad_input(self):
        self.assertFalse(metrics.facing_elsewhere(None, BASE))
        self.assertFalse(metrics.facing_elsewhere({"eyeWidth": 0.08}, BASE))
        self.assertFalse(metrics.facing_elsewhere(FACING, {"eyeWidth": "x"}))

    def test_partially_visible(self):
        half_face = kps([0.6, 0.1, 0.7, 0.05, 0.6, 0.2, 0.8])   # nose, one eye/ear, a shoulder
        empty_chair = kps([0.1, 0.12, 0.08, 0.05, 0.31, 0.1, 0.2])
        self.assertTrue(metrics.partially_visible(half_face))
        self.assertFalse(metrics.partially_visible(empty_chair))
        self.assertFalse(metrics.partially_visible([]))
        self.assertIsNone(metrics.extract_features(half_face))


if __name__ == "__main__":
    unittest.main()
