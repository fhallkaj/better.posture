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


def _base(**kw):
    b = {"shoulderWidth": 0.47, "headToShoulderRatio": 0.4, "neckLengthNorm": 0.5,
         "noseY": 0.5, "shoulderMidY": 0.78, "shoulderMidX": 0.50}
    b.update(kw)
    return b


class SavedSetupTests(unittest.TestCase):
    def setUp(self):
        self.home = {"mode": "seated", "id": 1, "baseline": _base()}
        self.office = {"mode": "seated", "id": 2, "baseline": _base(shoulderMidX=0.30, shoulderMidY=0.60, shoulderWidth=0.35)}
        self.stand = {"mode": "standing", "id": 3, "baseline": _base(shoulderMidY=0.55, shoulderWidth=0.33, shoulderMidX=0.30)}

    def test_matches_the_saved_position(self):
        feats = dict(_base(), shoulderMidX=0.52, shoulderMidY=0.80, shoulderWidth=0.49)
        self.assertEqual(metrics.match_saved_setup(feats, [self.home, self.office]), {"mode": "seated", "id": 1})

    def test_slightly_off_doesnt_match(self):
        feats = dict(_base(), shoulderMidY=0.70)  # 8% of frame height away
        self.assertIsNone(metrics.match_saved_setup(feats, [self.home]))
        feats = dict(_base(), shoulderWidth=0.56)  # ~19% closer
        self.assertIsNone(metrics.match_saved_setup(feats, [self.home]))

    def test_closest_of_one_mode_wins(self):
        near = {"mode": "seated", "id": 9, "baseline": _base(shoulderMidX=0.53)}
        feats = dict(_base(), shoulderMidX=0.535)
        self.assertEqual(metrics.match_saved_setup(feats, [self.home, near])["id"], 9)

    def test_sitting_and_standing_both_matching_is_ambiguous(self):
        feats = dict(self.office["baseline"])
        twin = {"mode": "standing", "id": 4, "baseline": dict(self.office["baseline"])}
        self.assertIsNone(metrics.match_saved_setup(feats, [self.office, twin]))

    def test_old_baseline_without_position_never_matches(self):
        old = {"mode": "seated", "id": 5, "baseline": {k: v for k, v in _base().items() if k != "shoulderMidX"}}
        self.assertIsNone(metrics.match_saved_setup(_base(), [old]))
        self.assertIsNone(metrics.match_saved_setup(None, [self.home]))

    def test_valid_saved_setups_filters_junk(self):
        raw = [self.home, {"mode": "lying", "id": 2, "baseline": _base()},
               {"mode": "seated", "id": True, "baseline": _base()},
               {"mode": "seated", "id": 7, "baseline": {"shoulderWidth": 1}},
               {"mode": "standing", "id": float("nan"), "baseline": _base()}, "x", self.stand]
        self.assertEqual([s["id"] for s in metrics.valid_saved_setups(raw)], [1, 3])
        self.assertEqual(metrics.valid_saved_setups({"a": 1}), [])
        many = [dict(self.home, id=i) for i in range(50)]
        self.assertEqual(len(metrics.valid_saved_setups(many)), metrics.MAX_SAVED_SETUPS)


if __name__ == "__main__":
    unittest.main()
