import math
import os
import sys
import unittest

WORKER_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
if WORKER_DIR not in sys.path:
    sys.path.insert(0, WORKER_DIR)

import metrics
import tilt

try:
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover - both ship with the worker deps
    cv2 = np = None

H, W = 480, 640
PAD = (80, 0, H, W)
MARGIN = 180  # scene rows above/below the view, for shifting it


def scene(seed=0):
    """A background with irregular horizontal structures (shelves, frames)."""
    rng = np.random.default_rng(seed)
    big = np.zeros((H + 2 * MARGIN, W), np.uint8)
    y = 0
    while y < H + 2 * MARGIN:
        x0, x1 = int(rng.integers(0, 200)), int(rng.integers(400, W))
        big[y:y + int(rng.integers(2, 6)), x0:x1] = rng.integers(60, 255)
        y += int(rng.integers(8, 45))
    noisy = big.astype(np.float32) + rng.normal(0, 4, big.shape)
    return cv2.GaussianBlur(noisy.clip(0, 255).astype(np.uint8), (3, 3), 0)


def frame(big, shift, person_x=220, seed=1):
    """Camera view: the scene shifted down by `shift` px, a user in front."""
    f = big[MARGIN - shift:MARGIN - shift + H].copy()
    rng = np.random.default_rng(seed)
    f[120:, person_x:person_x + 200] = rng.integers(0, 255, (H - 120, 200))
    return cv2.cvtColor(f, cv2.COLOR_GRAY2BGR)


def person(person_x=220):
    return (person_x / W - tilt.PERSON_PAD, (person_x + 200) / W + tilt.PERSON_PAD)


@unittest.skipIf(np is None, "opencv/numpy not installed")
class TiltTrackerTests(unittest.TestCase):
    def setUp(self):
        self.big = scene()
        self.t = tilt.TiltTracker()
        self.t.update(frame(self.big, 0), person())

    def settle(self, shift, **kw):
        r = None
        for i in range(tilt.HISTORY):
            r = self.t.update(frame(self.big, shift, seed=i, **kw), person(kw.get("person_x", 220)))
        return r

    def test_measures_lid_tilt(self):
        for px in (8, 20, -30, 40):
            rows = self.settle(px)
            self.assertAlmostEqual(rows * H / tilt.ROWS, px, delta=2.0)

    def test_large_lid_movement(self):
        # ~16 deg in one go: beyond the normal search window.
        rows = self.settle(150)
        self.assertAlmostEqual(rows * H / tilt.ROWS, 150, delta=3.0)

    def test_stale_estimate_is_not_used(self):
        t = tilt.TiltTracker()
        t.update(frame(self.big, 0), person(), now=100.0)
        for i in range(tilt.HISTORY):
            t.update(frame(self.big, 40, seed=i), person(), now=101.0 + i)
        self.assertIsNotNone(t.fresh_offset(now=106.0))
        other = scene(seed=7)  # the background no longer matches
        self.assertIsNone(t.update(frame(other, 0), person(), now=106.0 + tilt.FRESH_SEC + 1))

    def test_user_moving_is_not_tilt(self):
        for dx in (-40, 40):
            self.assertAlmostEqual(self.settle(0, person_x=220 + dx), 0.0, delta=0.3)

    def test_plain_python_numbers(self):
        # The worker publishes these as JSON: numpy scalars would crash it.
        import json
        rows = self.settle(20)
        self.assertIs(type(rows), float)
        deg = tilt.rows_to_degrees(rows, PAD, 70)
        json.dumps({"deg": round(float(deg), 1), "tilted": bool(abs(deg) >= metrics.TILT_PROMPT_DEG)})

    def test_degrees_and_norm(self):
        rows = self.settle(40)
        deg = tilt.rows_to_degrees(rows, PAD, 70)
        focal = (W / 2) / math.tan(math.radians(35))  # 70 deg HFOV
        self.assertAlmostEqual(deg, math.degrees(math.atan(40 / focal)), delta=0.2)
        self.assertAlmostEqual(tilt.rows_to_norm_dy(rows, PAD), 40 / 640, delta=0.004)

    def test_unrelated_view_holds_offset(self):
        self.settle(20)
        before = self.t.offset_rows
        other = scene(seed=7)
        self.t.update(frame(other, 0), person())
        self.assertEqual(self.t.offset_rows, before, "a mismatch keeps the last estimate")

    def test_featureless_background_gives_nothing(self):
        t = tilt.TiltTracker()
        flat = np.full((H, W, 3), 128, np.uint8)
        self.assertIsNone(t.update(flat, person()))

    def test_unmatched_view_rekeys_without_carrying_the_offset(self):
        self.settle(20)
        gen = self.t.generation
        other = scene(seed=7)
        for i in range(tilt.REKEY_AFTER):
            self.t.update(frame(other, 0, seed=i), person())
        self.assertNotEqual(self.t.generation, gen, "offsets from before aren't comparable")
        self.assertEqual(self.t.offset_rows, 0.0)

    def test_calibration_rekeys_quickly(self):
        self.settle(20)
        gen = self.t.generation
        other = scene(seed=7)
        for i in range(tilt.REKEY_CALIBRATING):
            self.t.update(frame(other, 0, seed=i), person(), rekey_after=tilt.REKEY_CALIBRATING)
        self.assertNotEqual(self.t.generation, gen)

    def test_monitoring_keeps_the_reference(self):
        self.settle(20)
        gen = self.t.generation
        other = scene(seed=7)
        for i in range(tilt.REKEY_AFTER + 5):
            self.t.update(frame(other, 0, seed=i), person(), rekey_after=None)
        self.assertEqual(self.t.generation, gen)
        self.assertAlmostEqual(self.settle(20) * H / tilt.ROWS, 20, delta=2.0, msg="recovers when the view returns")

    def test_matched_now_only_on_confirmed_frames(self):
        self.t.update(frame(self.big, 0), person())
        self.assertTrue(self.t.matched_now)
        self.t.update(frame(scene(seed=7), 0), person())
        self.assertFalse(self.t.matched_now)

    def test_repeating_pattern_is_not_measured(self):
        stripes = np.zeros((H + 2 * MARGIN, W), np.uint8)
        stripes[::24] = 220  # blinds: evenly spaced lines
        t = tilt.TiltTracker()
        t.update(frame(stripes, 0), person())
        t.update(frame(stripes, 0), person())
        self.assertFalse(t.matched_now, "several equal peaks: no measurement")

    def test_periodic_background_with_large_move(self):
        stripes = np.zeros((H + 2 * MARGIN, W), np.uint8)
        stripes[::120] = 220  # period 30 profile rows
        t = tilt.TiltTracker()
        t.update(frame(stripes, 0), person())
        t.update(frame(stripes, 140), person())  # 35 rows
        self.assertFalse(t.matched_now, "a peak inside the narrow window competes with one outside it")

    def test_frame_offset_holds_briefly(self):
        t = tilt.TiltTracker()
        t.update(frame(self.big, 0), person(), now=0.0)
        t.update(frame(self.big, 40), person(), now=1.0)
        self.assertAlmostEqual(t.frame_offset(now=1.0) * H / tilt.ROWS, 40, delta=2)
        other = scene(seed=7)
        t.update(frame(other, 0), person(), now=2.0)  # no match on this frame
        self.assertIsNotNone(t.frame_offset(now=2.0), "a recent match is held")
        t.update(frame(other, 0), person(), now=1.0 + tilt.HOLD_SEC + 1)
        self.assertIsNone(t.frame_offset(now=1.0 + tilt.HOLD_SEC + 1))
        t.skip()
        self.assertFalse(t.matched_now)

    def test_history_expires_across_a_gap(self):
        t = tilt.TiltTracker()
        t.update(frame(self.big, 0), person(), now=0.0)
        for i in range(tilt.HISTORY):
            t.update(frame(self.big, 40, seed=i), person(), now=1.0 + i)
        # Paused past FRESH_SEC; the lid went back level meanwhile.
        rows = t.update(frame(self.big, 0), person(), now=30.0)
        self.assertAlmostEqual(rows, 0.0, delta=0.3)

    def test_reset(self):
        self.settle(20)
        self.t.reset()
        self.assertIsNone(self.t.offset_rows)


class TiltFollowedTests(unittest.TestCase):
    def test_bounds(self):
        import posture_worker as pw
        self.assertTrue(pw.tilt_followed(0.05, 0.05))
        self.assertTrue(pw.tilt_followed(0.0, 0.005), "below the check threshold")
        self.assertFalse(pw.tilt_followed(-0.05, 0.05), "opposite direction")
        self.assertFalse(pw.tilt_followed(0.01, 0.05), "user barely moved")
        self.assertFalse(pw.tilt_followed(0.20, 0.02), "user moved far more: not a rotation")


class CaptureOffsetTests(unittest.TestCase):
    def test_median_of_samples(self):
        self.assertEqual(tilt.capture_offset([(1, 4.0), (1, 5.0), (1, 4.5)], 1), 4.5)

    def test_unknown_cases(self):
        self.assertIsNone(tilt.capture_offset([], 1))
        self.assertIsNone(tilt.capture_offset([(1, 4.0), (1, None)], 1))
        self.assertIsNone(tilt.capture_offset([(1, 4.0), (2, 4.0)], 2), "half from the old reference")
        self.assertEqual(tilt.capture_offset([(1, None), (2, 3.0), (2, 3.0)], 2), 3.0, "re-keyed early on")
        self.assertIsNone(tilt.capture_offset([(1, 0.0), (1, 6.0)], 1), "lid moved during capture")


class SuggestModeTests(unittest.TestCase):
    def test_separation_uses_capture_angles(self):
        seated = {"shoulderMidY": 0.80, "shoulderWidth": 0.50, "noseY": 0.50}
        # Standing was captured with the lid tilted so the raw positions look
        # the same as seated; in a common reference it's 0.15 higher.
        standing = dict(seated)
        feats = {"shoulderMidY": 0.65, "shoulderWidth": 0.50, "noseY": 0.35}
        by_mode = {"seated": feats, "standing": dict(feats, shoulderMidY=0.80, noseY=0.50)}
        self.assertEqual(metrics.suggest_posture_mode(feats, {"seated": seated, "standing": standing}, "seated",
                                                      features_by_mode=by_mode), "seated", "raw: looks identical")
        self.assertEqual(metrics.suggest_posture_mode(feats, {"seated": seated, "standing": standing}, "seated",
                                                      features_by_mode=by_mode,
                                                      baseline_shift_by_mode={"seated": 0.0, "standing": 0.15}),
                         "standing")


class UntiltTests(unittest.TestCase):
    def test_subtracts_vertical_shift(self):
        f = {"noseY": 0.50, "eyeMidY": 0.45, "shoulderMidY": 0.80, "shoulderWidth": 0.5}
        out = metrics.untilt_features(f, 0.05)
        self.assertAlmostEqual(out["noseY"], 0.45)
        self.assertAlmostEqual(out["shoulderMidY"], 0.75)
        self.assertEqual(out["shoulderWidth"], 0.5)
        self.assertEqual(f["noseY"], 0.50, "input untouched")
        self.assertIs(metrics.untilt_features(f, None), f)

    def test_tilt_back_no_longer_reads_as_slouch(self):
        base = {"shoulderWidth": 0.5, "headToShoulderRatio": 0.4, "neckLengthNorm": 0.6, "noseY": 0.5,
                "shoulderMidY": 0.8, "eyeRollDeg": 0.0, "shoulderTiltDeg": 0.0}
        # Lid tilted back ~6 deg: the whole view (user included) moves down 0.08.
        seen = dict(base, noseY=0.58, shoulderMidY=0.88)
        self.assertIn("slouch", metrics.evaluate_posture(seen, base)["issues"])
        fixed = metrics.untilt_features(seen, 0.08)
        self.assertNotIn("slouch", metrics.evaluate_posture(fixed, base)["issues"])


if __name__ == "__main__":
    unittest.main()
