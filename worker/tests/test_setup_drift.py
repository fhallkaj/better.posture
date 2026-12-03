import os
import sys
import unittest

WORKER_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
if WORKER_DIR not in sys.path:
    sys.path.insert(0, WORKER_DIR)

import metrics

BASE = {"shoulderWidth": 0.47, "shoulderMidX": 0.50, "shoulderMidY": 0.78}


class SetupDriftTests(unittest.TestCase):
    def test_same_spot_is_not_shifted(self):
        self.assertFalse(metrics.setup_shifted(dict(BASE), BASE))

    def test_posture_changes_stay_inside_limits(self):
        slouch = dict(BASE, shoulderMidY=0.84, shoulderWidth=0.43)   # rounded, a bit lower
        lean_in = dict(BASE, shoulderWidth=0.58)                      # leaning toward screen
        self.assertFalse(metrics.setup_shifted(slouch, BASE))
        self.assertFalse(metrics.setup_shifted(lean_in, BASE))

    def test_moved_camera_is_shifted(self):
        self.assertTrue(metrics.setup_shifted(dict(BASE, shoulderMidX=0.72), BASE))
        self.assertTrue(metrics.setup_shifted(dict(BASE, shoulderMidY=0.58), BASE))
        self.assertTrue(metrics.setup_shifted(dict(BASE, shoulderWidth=0.30), BASE))
        self.assertTrue(metrics.setup_shifted(dict(BASE, shoulderWidth=0.70), BASE))

    def test_missing_data_is_not_shifted(self):
        self.assertFalse(metrics.setup_shifted(None, BASE))
        self.assertFalse(metrics.setup_shifted(dict(BASE), None))
        self.assertFalse(metrics.setup_shifted({"shoulderWidth": 0.4}, BASE))
        self.assertFalse(metrics.setup_shifted(dict(BASE), dict(BASE, shoulderWidth=0)))


if __name__ == "__main__":
    unittest.main()
