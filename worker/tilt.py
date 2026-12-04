"""Laptop lid (camera pitch) tilt from the background, in memory only.

Tilting a laptop screen rotates the webcam: everything in view, near or far,
moves up or down by the same amount. Slouching moves only the user. So the
vertical shift of the background, with the user masked out, measures the
camera's pitch change and can be subtracted from the posture features.

No image is kept: the reference is a coarse profile of horizontal-edge
strength per row in a few vertical bands (BANDS x ROWS numbers). It can
locate a shelf edge or a ceiling line, but can't show a face or a scene.
"""

from __future__ import annotations

import math
import time
from collections import deque
from typing import Any, Optional, Sequence, Tuple

ROWS = 120            # vertical resolution of the profile
BANDS = 16            # vertical strips across the image
BAND_PX = 10          # downscaled pixels per band
MAX_SHIFT = 24        # rows searched each way (about 10-11 deg)
WIDE_SHIFT = 60       # fallback search for a large lid movement
MIN_CORR = 0.55       # correlation needed to trust a match
MIN_PEAK_MARGIN = 0.15  # over the best competing peak (repeating patterns, blinds)
WIDE_MIN_CORR = 0.65  # stricter for the wide search (more chance matches)
FRESH_SEC = 10.0      # an estimate older than this isn't used
HOLD_SEC = 3.0        # a frame without its own match may use a match this recent
MIN_BANDS = 3         # background bands needed for a match
MIN_TEXTURE = 0.8     # edge-strength spread a band needs (flat walls don't count)
PERSON_PAD = 0.08     # image-width fraction added around the user
REKEY_AFTER = 60      # failed matches in a row before taking a new reference
REKEY_CALIBRATING = 6  # ...while a calibration needs one (e.g. the laptop moved rooms)
HISTORY = 5           # median over this many accepted estimates


def _clock() -> float:
    """Seconds on a clock that keeps running during suspend (Linux), so held
    estimates from before a sleep count as old."""
    boot = getattr(time, "CLOCK_BOOTTIME", None)
    if boot is not None:
        try:
            return time.clock_gettime(boot)
        except OSError:
            pass
    return time.monotonic()


def person_x_range(keypoints: Sequence[Sequence[float]], pad_info: Any,
                   min_conf: float = 0.2) -> Optional[Tuple[float, float]]:
    """Horizontal extent of the user in real-image fractions, padded."""
    try:
        _pt, pad_left, h, w = (int(v) for v in pad_info)
        side = float(max(h, w))
        xs = [(float(k[1]) * side - pad_left) / w for k in keypoints if float(k[2]) >= min_conf]
    except (TypeError, ValueError, ZeroDivisionError, IndexError):
        return None
    if not xs:
        return None
    return max(0.0, min(xs) - PERSON_PAD), min(1.0, max(xs) + PERSON_PAD)


class TiltTracker:
    def __init__(self) -> None:
        # Bumped whenever earlier offsets stop being comparable (reset or a
        # re-key onto an unmatched view).
        self.generation = 0
        self.reset()

    def reset(self) -> None:
        self.generation += 1
        self.matched_now = False   # the last update was a confirmed match
        self.raw_rows: Optional[float] = None  # that match's own (unfiltered) offset
        self.last_raw_rows: Optional[float] = None  # the latest match's own offset
        self.ref = None            # (ROWS-1, BANDS) z-scored edge profiles
        self.ref_valid = None      # bands usable in the reference
        self.base_rows = 0.0       # offset carried over a re-keyed reference
        self.history: deque = deque(maxlen=HISTORY)
        self.offset_rows: Optional[float] = None
        self.failures = 0
        self.last_match = 0.0      # monotonic time of the last accepted match

    # -- profile ---------------------------------------------------------
    @staticmethod
    def _profile(frame: Any, person: Optional[Tuple[float, float]]):
        import cv2
        import numpy as np

        gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        small = cv2.resize(gray, (BANDS * BAND_PX, ROWS), interpolation=cv2.INTER_AREA).astype(np.float32)
        grad = np.abs(np.diff(small, axis=0))                       # horizontal edges
        # Light smoothing along rows so a shift by a fraction of a row (thin
        # edges falling between rows) still matches well.
        grad = cv2.GaussianBlur(grad, (1, 5), 0, sigmaY=1.0)
        bands = grad.reshape(ROWS - 1, BANDS, BAND_PX).mean(axis=2)  # (ROWS-1, BANDS)
        std = bands.std(axis=0)
        valid = std >= MIN_TEXTURE
        if person is not None:
            lo, hi = person
            for b in range(BANDS):
                b_lo, b_hi = b / BANDS, (b + 1) / BANDS
                if b_hi > lo and b_lo < hi:
                    valid[b] = False
        safe = np.where(std > 1e-6, std, 1.0)
        return (bands - bands.mean(axis=0)) / safe, valid

    @staticmethod
    def _match(ref, cur, valid, max_shift: int = MAX_SHIFT) -> Tuple[float, float]:
        """Shift (rows, positive = scene moved down) and its correlation."""
        import numpy as np

        a, b = ref[:, valid], cur[:, valid]
        n = a.shape[0]
        scores = np.full(2 * max_shift + 1, -1.0)
        for i, s in enumerate(range(-max_shift, max_shift + 1)):
            if s >= 0:
                x, y = a[: n - s], b[s:]
            else:
                x, y = a[-s:], b[: n + s]
            if len(x) < n // 2:
                continue
            # Pearson correlation per band over the overlapping rows, averaged.
            xc = x - x.mean(axis=0)
            yc = y - y.mean(axis=0)
            den = np.sqrt((xc * xc).sum(axis=0) * (yc * yc).sum(axis=0))
            ok = den > 1e-9
            if int(ok.sum()) < MIN_BANDS:  # one strip alone can't speak for the camera
                continue
            scores[i] = float(((xc * yc).sum(axis=0)[ok] / den[ok]).mean())
        i = int(scores.argmax())
        best = float(scores[i])
        # A repeating background (blinds, evenly spaced shelves) matches at
        # several shifts: only a clearly unique peak is a measurement.
        others = [float(v) for j, v in enumerate(scores) if abs(j - i) > 3]
        if others and best - max(others) < MIN_PEAK_MARGIN:
            return float(i - max_shift), -1.0
        shift = float(i - max_shift)
        if 0 < i < len(scores) - 1:  # sub-row refinement
            l, r = scores[i - 1], scores[i + 1]
            den = l - 2 * best + r
            if den < 0:
                shift += 0.5 * (l - r) / den
        if i in (0, len(scores) - 1):
            best = -1.0  # at the search edge: not a real peak
        return shift, best

    # -- public ------------------------------------------------------------
    def frame_offset(self, now: Optional[float] = None) -> Optional[float]:
        """Offset to correct the current frame with: this frame's own match,
        or one from the last HOLD_SEC (a hand briefly covering the background)."""
        if self.matched_now:
            return self.raw_rows
        now = _clock() if now is None else now
        if self.last_raw_rows is not None and self.last_match and now - self.last_match <= HOLD_SEC:
            return self.last_raw_rows
        return None

    def skip(self) -> None:
        """No update this frame (tracking not needed): nothing is current."""
        self.matched_now = False
        self.raw_rows = None

    def fresh_offset(self, now: Optional[float] = None) -> Optional[float]:
        """The offset, only while recent matches confirm it."""
        if self.offset_rows is None or not self.last_match:
            return None
        now = _clock() if now is None else now
        return self.offset_rows if now - self.last_match <= FRESH_SEC else None

    def update(self, frame: Any, person: Optional[Tuple[float, float]],
               now: Optional[float] = None, rekey_after: Optional[int] = REKEY_AFTER) -> Optional[float]:
        """Feed one frame; returns the fresh offset in profile rows (or None)."""
        now = _clock() if now is None else now
        self.matched_now = False
        self.raw_rows = None
        try:
            cur, valid = self._profile(frame, person)
        except Exception:
            return self.fresh_offset(now)
        if self.ref is None:
            if int(valid.sum()) >= MIN_BANDS:
                self.ref, self.ref_valid = cur, valid
                self.offset_rows = self.base_rows
                self.last_match = now
                self.matched_now = True
                self.raw_rows = self.last_raw_rows = float(self.base_rows)
            return self.fresh_offset(now)
        both = valid & self.ref_valid
        if int(both.sum()) >= MIN_BANDS:
            # One search over the whole supported range, so a repeating
            # background can't hide a competing peak outside a narrower window.
            # Large movements need a stronger match (more chance alignments).
            shift, corr = self._match(self.ref, cur, both, WIDE_SHIFT)
            if abs(shift) > MAX_SHIFT and corr < WIDE_MIN_CORR:
                corr = -1.0
            if corr >= MIN_CORR:
                if now - self.last_match > FRESH_SEC:
                    self.history.clear()  # estimates from before a gap are stale
                self.failures = 0
                self.last_match = now
                self.matched_now = True
                self.raw_rows = self.last_raw_rows = float(self.base_rows + shift)
                self.history.append(self.raw_rows)
                ordered = sorted(self.history)
                self.offset_rows = float(ordered[len(ordered) // 2])
                return self.offset_rows
        self.failures += 1
        if rekey_after is not None and self.failures >= rekey_after and int(valid.sum()) >= MIN_BANDS:
            # The background changed (lights, a door) and the old view can't
            # be matched: the lid may have moved meanwhile, so offsets from
            # before can't be carried over. Start a new, unanchored reference.
            self.generation += 1
            self.base_rows = 0.0
            self.ref, self.ref_valid = cur, valid
            self.offset_rows = 0.0
            self.history.clear()
            self.failures = 0
            self.last_match = now
            self.matched_now = True
            self.raw_rows = self.last_raw_rows = 0.0
        return self.fresh_offset(now)


CAPTURE_MAX_SPREAD = 2.0  # rows (~1 deg): more lid movement during a capture = unknown angle


def capture_offset(samples: Sequence[Tuple[int, Optional[float]]], generation: int) -> Optional[float]:
    """The lid offset a calibration was captured at: the median over its
    accepted samples, or None when the angle is unknown or the lid moved
    noticeably during the capture. Samples from before a re-key onto a new
    reference (early in the capture) are skipped, if most of the capture
    came after it; after it, every sample needs its own match."""
    if not samples:
        return None
    current = [r for gen, r in samples if gen == generation]
    if len(current) * 2 <= len(samples):  # needs a strict majority
        return None
    rows = []
    for r in current:
        if r is None:
            return None
        rows.append(float(r))
    if not rows:
        return None
    if max(rows) - min(rows) > CAPTURE_MAX_SPREAD:
        return None
    rows.sort()
    return rows[len(rows) // 2]


def rows_to_norm_dy(rows: float, pad_info: Any) -> Optional[float]:
    """Profile rows -> vertical shift in the square keypoint space."""
    try:
        _pt, _pl, h, w = (int(v) for v in pad_info)
        side = float(max(h, w))
        return rows * (h / ROWS) / side
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def rows_to_degrees(rows: float, pad_info: Any, hfov_deg: float) -> Optional[float]:
    """Profile rows -> camera pitch change (positive = tilted back/up)."""
    try:
        _pt, _pl, h, w = (int(v) for v in pad_info)
        # Rectilinear lens: a point near the image centre moves by
        # focal * tan(pitch) pixels.
        focal_px = (w / 2.0) / math.tan(math.radians(float(hfov_deg)) / 2.0)
        return math.degrees(math.atan((rows * h / ROWS) / focal_px))
    except (TypeError, ValueError, ZeroDivisionError):
        return None
