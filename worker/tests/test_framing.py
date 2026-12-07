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

    def test_unknown_geometry_does_not_block(self):
        self.assertTrue(metrics.shoulders_in_view(kps(0.9), None))


if __name__ == "__main__":
    unittest.main()
