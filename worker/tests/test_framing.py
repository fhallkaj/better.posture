import os
import sys
import unittest

WORKER_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
if WORKER_DIR not in sys.path:
    sys.path.insert(0, WORKER_DIR)

import metrics

PAD = (80, 0, 480, 640)  # 640x480 picture letterboxed into a 640 square


def kps(shoulder_y):
    k = [[0.0, 0.5, 0.0] for _ in range(17)]
    k[metrics.KP_LEFT_SHOULDER] = [shoulder_y, 0.7, 0.4]
    k[metrics.KP_RIGHT_SHOULDER] = [shoulder_y, 0.35, 0.4]
    return k


class ShouldersInViewTests(unittest.TestCase):
    def test_inside_the_picture(self):
        self.assertTrue(metrics.shoulders_in_view(kps(0.80), PAD))

    def test_at_the_bottom_edge(self):
        # Seen live: standing at a raised laptop, shoulders at y=0.877 (the
        # picture ends at 0.875) read as a red turtle neck.
        self.assertFalse(metrics.shoulders_in_view(kps(0.877), PAD))
        self.assertFalse(metrics.shoulders_in_view(kps(0.86), PAD), "within the edge margin")

    def test_cropped_even_without_confident_shoulders(self):
        k = kps(0.877)
        k[metrics.KP_NOSE] = [0.52, 0.50, 0.8]
        k[metrics.KP_LEFT_EYE] = [0.5, 0.55, 0.8]
        k[metrics.KP_RIGHT_EYE] = [0.5, 0.45, 0.8]
        k[metrics.KP_LEFT_SHOULDER][2] = 0.1  # too unsure for features
        self.assertTrue(metrics.shoulders_cropped(k, PAD), "facing the camera")
        k[metrics.KP_NOSE] = [0.52, 0.56, 0.8]
        self.assertFalse(metrics.shoulders_cropped(k, PAD), "head turned: facing elsewhere instead")
        k[metrics.KP_NOSE] = [0.52, 0.015, 0.8]
        k[metrics.KP_LEFT_EYE] = [0.5, 0.03, 0.8]
        k[metrics.KP_RIGHT_EYE] = [0.5, 0.0, 0.8]
        self.assertFalse(metrics.shoulders_cropped(k, PAD), "at the side edge: elsewhere")
        k[metrics.KP_NOSE] = [0.52, 0.56, 0.8]
        k[metrics.KP_LEFT_EYE] = [0.5, 0.55, 0.8]
        k[metrics.KP_RIGHT_EYE] = [0.5, 0.45, 0.8]
        angled = {"noseX": 0.56, "noseY": 0.52, "eyeMidX": 0.50, "eyeMidY": 0.5, "eyeWidth": 0.1}
        self.assertTrue(metrics.shoulders_cropped(k, PAD, baselines=[angled]),
                        "an angled face that matches the calibration still faces this camera")
        k[metrics.KP_NOSE] = [0.52, 0.50, 0.8]
        k[metrics.KP_LEFT_EYE][2] = 0.1  # face not clear: not this case
        self.assertFalse(metrics.shoulders_cropped(k, PAD))

    def test_unknown_geometry_does_not_block(self):
        self.assertTrue(metrics.shoulders_in_view(kps(0.9), None))


if __name__ == "__main__":
    unittest.main()
