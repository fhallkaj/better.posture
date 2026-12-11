"""Pure-geometry posture feature extraction, baseline calibration, and scoring.

Operates on MoveNet 17-keypoint COCO outputs in isotropic normalized coordinates
(square padded space [0, 1] x [0, 1]) so angles and ratios are undistorted by
webcam aspect ratio.
"""

from __future__ import annotations

import math
import statistics
from typing import Any, Dict, List, Optional, Sequence, Tuple

# MoveNet SinglePose COCO keypoint indices
KP_NOSE = 0
KP_LEFT_EYE = 1
KP_RIGHT_EYE = 2
KP_LEFT_EAR = 3
KP_RIGHT_EAR = 4
KP_LEFT_SHOULDER = 5
KP_RIGHT_SHOULDER = 6

# Anatomical average ratio between ear-to-ear span and inter-pupillary distance
EAR_TO_EYE_RATIO = 2.15

SENSITIVITY_THRESHOLDS: Dict[str, Dict[str, float]] = {
    "low": {
        "turtle_forward": 0.19,      # +19% head/shoulder ratio growth
        "turtle_compress": 0.24,     # -24% neck vertical compression
        "turtle_score": 1.0,
        "slouch_drop": 0.20,         # 20% of shoulder width downward drop
        "tilt_deg": 14.0,            # 14 deg head roll or shoulder tilt
        "proximity_growth": 0.25,    # +25% overall shoulder width growth
    },
    "balanced": {
        "turtle_forward": 0.13,      # +13% head/shoulder ratio growth
        "turtle_compress": 0.17,     # -17% neck vertical compression
        "turtle_score": 1.0,
        "slouch_drop": 0.14,         # 14% of shoulder width downward drop
        "tilt_deg": 10.0,            # 10 deg head roll or shoulder tilt
        "proximity_growth": 0.18,    # +18% overall shoulder width growth
    },
    "strict": {
        "turtle_forward": 0.09,      # +9% head/shoulder ratio growth
        "turtle_compress": 0.12,     # -12% neck vertical compression
        "turtle_score": 1.0,
        "slouch_drop": 0.10,         # 10% of shoulder width downward drop
        "tilt_deg": 7.0,             # 7 deg head roll or shoulder tilt
        "proximity_growth": 0.12,    # +12% overall shoulder width growth
    },
}


def _dist(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _horizontal_angle_deg(p1: Tuple[float, float], p2: Tuple[float, float]) -> float:
    """Return signed tilt angle in [-90, 90] relative to horizontal.

    Always orders left-to-right by x so mirrored or unmirrored camera frames
    produce an angle near 0 degrees when level.
    """
    if p1[0] <= p2[0]:
        dx = p2[0] - p1[0]
        dy = p2[1] - p1[1]
    else:
        dx = p1[0] - p2[0]
        dy = p1[1] - p2[1]
    if dx < 1e-6:
        return 0.0
    return math.degrees(math.atan2(dy, dx))


def extract_features(
    keypoints: Sequence[Sequence[float]],
    min_conf: float = 0.26,
    shoulder_min_conf: float = 0.20,
) -> Optional[Dict[str, Any]]:
    """Extract scale-invariant upper-body posture features from 17 keypoints.

    Each keypoint is [y, x, confidence] in isotropic square [0..1] space.
    Returns None when the user is absent or framing is too incomplete.
    """
    if len(keypoints) < 7:
        return None

    nose = keypoints[KP_NOSE]
    l_eye = keypoints[KP_LEFT_EYE]
    r_eye = keypoints[KP_RIGHT_EYE]
    l_ear = keypoints[KP_LEFT_EAR]
    r_ear = keypoints[KP_RIGHT_EAR]
    l_sh = keypoints[KP_LEFT_SHOULDER]
    r_sh = keypoints[KP_RIGHT_SHOULDER]

    face_required = (nose, l_eye, r_eye)
    shoulder_required = (l_sh, r_sh)
    if any(float(kp[2]) < min_conf for kp in face_required):
        return None
    if any(float(kp[2]) < shoulder_min_conf for kp in shoulder_required):
        return None
    required = face_required + shoulder_required

    nose_xy = (float(nose[1]), float(nose[0]))
    l_eye_xy = (float(l_eye[1]), float(l_eye[0]))
    r_eye_xy = (float(r_eye[1]), float(r_eye[0]))
    l_sh_xy = (float(l_sh[1]), float(l_sh[0]))
    r_sh_xy = (float(r_sh[1]), float(r_sh[0]))

    shoulder_width = _dist(l_sh_xy, r_sh_xy)
    eye_width = _dist(l_eye_xy, r_eye_xy)

    if shoulder_width < 0.05 or eye_width < 0.01:
        return None

    ear_reliable = float(l_ear[2]) >= 0.25 and float(r_ear[2]) >= 0.25
    if ear_reliable:
        l_ear_xy = (float(l_ear[1]), float(l_ear[0]))
        r_ear_xy = (float(r_ear[1]), float(r_ear[0]))
        ear_width = _dist(l_ear_xy, r_ear_xy)
        # Blend ear span with eye-derived estimate to reduce occlusion noise
        head_span = 0.65 * ear_width + 0.35 * (eye_width * EAR_TO_EYE_RATIO)
    else:
        ear_width = None
        head_span = eye_width * EAR_TO_EYE_RATIO

    sh_mid_x = 0.5 * (l_sh_xy[0] + r_sh_xy[0])
    sh_mid_y = 0.5 * (l_sh_xy[1] + r_sh_xy[1])
    eye_mid_x = 0.5 * (l_eye_xy[0] + r_eye_xy[0])
    eye_mid_y = 0.5 * (l_eye_xy[1] + r_eye_xy[1])

    # Positive when nose sits above shoulders (normal upright posture)
    neck_height = sh_mid_y - nose_xy[1]
    neck_length_norm = neck_height / shoulder_width
    head_to_shoulder_ratio = head_span / shoulder_width

    eye_roll_deg = _horizontal_angle_deg(l_eye_xy, r_eye_xy)
    shoulder_tilt_deg = _horizontal_angle_deg(l_sh_xy, r_sh_xy)

    # Framing check for calibration guidance: head and shoulders comfortably inside frame
    framing_ok = (
        0.10 <= eye_mid_y <= 0.62
        and 0.20 <= sh_mid_x <= 0.80
        and 0.14 <= shoulder_width <= 0.82
        and neck_length_norm > 0.12
    )

    confidence = min(float(kp[2]) for kp in required)

    return {
        "present": True,
        "confidence": round(confidence, 3),
        "framingOk": framing_ok,
        "shoulderWidth": shoulder_width,
        "eyeWidth": eye_width,
        "earWidth": ear_width,
        "headSpan": head_span,
        "headToShoulderRatio": head_to_shoulder_ratio,
        "neckLengthNorm": neck_length_norm,
        "noseX": nose_xy[0],
        "noseY": nose_xy[1],
        "eyeMidX": eye_mid_x,
        "eyeMidY": eye_mid_y,
        "shoulderMidX": sh_mid_x,
        "shoulderMidY": sh_mid_y,
        "eyeRollDeg": eye_roll_deg,
        "shoulderTiltDeg": shoulder_tilt_deg,
    }


def build_baseline(samples: Sequence[Dict[str, Any]]) -> Optional[Dict[str, float]]:
    """Compute a robust median baseline from a sequence of valid feature dicts."""
    valid = [s for s in samples if s and s.get("present")]
    if len(valid) < 5:
        return None

    keys = (
        "shoulderWidth",
        "eyeWidth",
        "headSpan",
        "headToShoulderRatio",
        "neckLengthNorm",
        "noseX",
        "noseY",
        "eyeMidX",
        "eyeMidY",
        "shoulderMidX",
        "shoulderMidY",
        "eyeRollDeg",
        "shoulderTiltDeg",
    )
    baseline: Dict[str, float] = {}
    for k in keys:
        vals = [float(s[k]) for s in valid if s.get(k) is not None]
        if not vals:
            return None
        baseline[k] = round(float(statistics.median(vals)), 6)
    baseline["sampleCount"] = float(len(valid))
    return baseline


# Calibration quality limits. Angles are absolute (level = 0 deg regardless of
# camera placement). Height/size limits are camera-dependent, so they only catch
# clearly extreme captures. Comparisons with the previous baseline of the same
# mode catch "calibrated while slouching" relative to an earlier good capture.
BASELINE_QUALITY = {
    "head_tilt_deg": 8.0,
    "shoulder_tilt_deg": 7.0,
    "min_neck_norm": 0.30,
    "max_shoulder_width": 0.72,
    "max_drop_vs_prev": 0.10,      # nose drop, fraction of shoulder width
    "max_compress_vs_prev": 0.15,  # neck height compression vs previous
    "max_forward_vs_prev": 0.10,   # head/shoulder ratio growth vs previous
}


def assess_baseline(
    baseline: Dict[str, Any], previous: Optional[Dict[str, Any]] = None
) -> List[Dict[str, Any]]:
    """Return warnings for a baseline that looks like it was taken in bad posture.

    Each warning is {"code": str, "value": number}. Empty list = looks fine.
    """
    q = BASELINE_QUALITY
    warnings: List[Dict[str, Any]] = []

    def f(d: Optional[Dict[str, Any]], k: str) -> Optional[float]:
        try:
            v = d.get(k) if d else None
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    roll = f(baseline, "eyeRollDeg")
    if roll is not None and abs(roll) > q["head_tilt_deg"]:
        warnings.append({"code": "headTilt", "value": round(abs(roll))})
    sh_tilt = f(baseline, "shoulderTiltDeg")
    if sh_tilt is not None and abs(sh_tilt) > q["shoulder_tilt_deg"]:
        warnings.append({"code": "shoulderTilt", "value": round(abs(sh_tilt))})

    neck = f(baseline, "neckLengthNorm")
    sh_w = f(baseline, "shoulderWidth")
    ratio = f(baseline, "headToShoulderRatio")
    nose_y = f(baseline, "noseY")

    prev_neck = f(previous, "neckLengthNorm")
    prev_sh_w = f(previous, "shoulderWidth")
    prev_ratio = f(previous, "headToShoulderRatio")
    prev_nose_y = f(previous, "noseY")

    slouched_vs_prev = False
    if previous and None not in (neck, nose_y, prev_neck, prev_nose_y, prev_sh_w) and prev_neck > 0 and prev_sh_w > 0:
        drop = (nose_y - prev_nose_y) / prev_sh_w
        compress = (prev_neck - neck) / prev_neck
        if drop > q["max_drop_vs_prev"] or compress > q["max_compress_vs_prev"]:
            slouched_vs_prev = True
            warnings.append({"code": "lowerThanBefore", "value": round(max(drop, compress) * 100)})
    if previous and ratio is not None and prev_ratio and prev_ratio > 0:
        growth = ratio / prev_ratio - 1.0
        if growth > q["max_forward_vs_prev"]:
            warnings.append({"code": "headForwardVsBefore", "value": round(growth * 100)})

    if not slouched_vs_prev and neck is not None and neck < q["min_neck_norm"]:
        warnings.append({"code": "headLow", "value": round(neck, 2)})
    if sh_w is not None and sh_w > q["max_shoulder_width"]:
        warnings.append({"code": "tooClose", "value": round(sh_w * 100)})
    else:
        dist = f(baseline, "distanceCm")
        if dist is not None and 0 < dist < DISTANCE["baselineWarnCm"]:
            warnings.append({"code": "tooCloseCm", "value": round(dist)})
    return warnings


def smooth_features(
    current: Dict[str, Any],
    previous: Optional[Dict[str, Any]],
    alpha: float = 0.28,
) -> Dict[str, Any]:
    """Exponential moving average across continuous numeric feature fields."""
    if not previous:
        return dict(current)

    smoothed = dict(current)
    numeric_keys = (
        "shoulderWidth",
        "eyeWidth",
        "headSpan",
        "headToShoulderRatio",
        "neckLengthNorm",
        "noseX",
        "noseY",
        "eyeMidX",
        "eyeMidY",
        "shoulderMidX",
        "shoulderMidY",
        "eyeRollDeg",
        "shoulderTiltDeg",
    )
    inv = 1.0 - alpha
    for k in numeric_keys:
        if k in current and k in previous and current[k] is not None and previous[k] is not None:
            smoothed[k] = alpha * float(current[k]) + inv * float(previous[k])
    return smoothed


# Fields evaluate_posture() reads unconditionally from a baseline.
REQUIRED_BASELINE_KEYS = ("shoulderWidth", "headToShoulderRatio", "neckLengthNorm", "noseY", "shoulderMidY")
# Read with a default when absent, but must be numbers when present.
OPTIONAL_BASELINE_KEYS = ("eyeRollDeg", "shoulderTiltDeg")


def valid_baseline(baseline: Any) -> bool:
    """True when a stored baseline has every required field as a finite number."""
    if not isinstance(baseline, dict):
        return False
    for k in REQUIRED_BASELINE_KEYS + OPTIONAL_BASELINE_KEYS:
        if k not in baseline and k in OPTIONAL_BASELINE_KEYS:
            continue  # older baselines predate these
        v = baseline.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return False
        try:
            if not math.isfinite(v):
                return False
        except OverflowError:  # an int too large for a float
            return False
    return True


# Absolute screen distance from one webcam. Adult interpupillary distance is
# about 63 mm (SD ~4 mm), and MoveNet's eye points sit close to the pupils
# when facing the camera, so the eye span in pixels plus the camera's
# horizontal field of view gives the distance. The FOV isn't reported by
# webcams; a wrong guess scales every reading by the same factor (roughly
# +/-15-20% across typical laptop cameras), which is why it is a setting.
DISTANCE = {
    "ipdMm": 63.0,
    "defaultHfovDeg": 70.0,
    "minHfovDeg": 40.0,
    "maxHfovDeg": 120.0,
    "recommendedMinCm": 50.0,   # about an arm's length
    "recommendedMaxCm": 75.0,
    "tooCloseSpanCm": 10.0,     # proximity score reaches 1.0 at 40 cm
    "baselineWarnCm": 45.0,     # a baseline captured closer than this is flagged
    # The eye span assumes a frontal view; turning the head (or a camera off
    # to the side) shortens it and would read as farther away.
    "maxNoseOffset": 0.20,      # eye widths, along the eye line
}


# Beyond this lid tilt the correction is only approximate (and near the
# tracker's range), so a quick recalibration is offered instead.
TILT_PROMPT_DEG = 8.0
_VERTICAL_KEYS = ("noseY", "eyeMidY", "shoulderMidY")


def untilt_features(features: Dict[str, Any], dy: Optional[float]) -> Dict[str, Any]:
    """Features with a camera-pitch shift removed from the vertical positions.

    dy is the background's downward shift in square keypoint space. Ratios
    (neck length, head/shoulder size) are unaffected by a small pitch.
    """
    if dy is None or not math.isfinite(dy) or dy == 0:
        return features
    out = dict(features)
    for k in _VERTICAL_KEYS:
        v = out.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
            out[k] = float(v) - dy
    return out


def frontal_for_distance(features: Optional[Dict[str, Any]]) -> bool:
    """True when the face is square-on enough for the eye-span estimate."""
    if not features:
        return False
    off = _nose_offset_along_eyes(features)
    return off is not None and abs(off) <= DISTANCE["maxNoseOffset"]


def estimate_distance_cm(
    eye_width: Any, pad_info: Optional[Sequence[int]], hfov_deg: Any = DISTANCE["defaultHfovDeg"]
) -> Optional[float]:
    """Eye-to-camera distance in cm, or None when it can't be estimated.

    eye_width is in the square padded keypoint space (1.0 = the longer image
    side); pad_info is (pad_top, pad_left, height, width) of the real image.
    """
    try:
        _pad_top, _pad_left, h, w = (int(v) for v in pad_info)  # type: ignore[union-attr]
        ew = float(eye_width)
        fov = float(hfov_deg)
    except (TypeError, ValueError):
        return None
    side = float(max(h, w))
    if side <= 0 or w <= 0 or not math.isfinite(ew) or ew <= 0 or not math.isfinite(fov):
        return None
    fov = min(DISTANCE["maxHfovDeg"], max(DISTANCE["minHfovDeg"], fov))
    focal_px = (w / 2.0) / math.tan(math.radians(fov) / 2.0)
    cm = focal_px * DISTANCE["ipdMm"] / (ew * side) / 10.0
    return round(cm, 1) if 10.0 <= cm <= 400.0 else None


def frame_is_dark(frame: Any) -> bool:
    """True for an (almost) all-black image: a closed privacy shutter or a
    camera kill switch. A few hot pixels are tolerated; a dim room still has
    a real share of brighter pixels."""
    try:
        sample = frame[::4, ::4]  # every 16th pixel is plenty for this
        if float(sample.mean()) >= 2.0:
            return False
        return float((sample > 32).mean()) < 0.002
    except (AttributeError, IndexError, TypeError, ValueError):
        return False


def evaluate_posture(
    features: Dict[str, Any],
    baseline: Dict[str, float],
    sensitivity: str = "balanced",
    distance_cm: Optional[float] = None,
) -> Dict[str, Any]:
    """Compare smoothed live features against the active calibrated baseline."""
    cfg = SENSITIVITY_THRESHOLDS.get(sensitivity, SENSITIVITY_THRESHOLDS["balanced"])

    base_sh_w = max(1e-4, float(baseline["shoulderWidth"]))
    base_ratio = max(1e-4, float(baseline["headToShoulderRatio"]))
    base_neck = max(1e-4, float(baseline["neckLengthNorm"]))
    base_nose_y = float(baseline["noseY"])
    base_sh_y = float(baseline["shoulderMidY"])
    base_eye_roll = float(baseline.get("eyeRollDeg", 0.0))
    base_sh_tilt = float(baseline.get("shoulderTiltDeg", 0.0))

    # 1. Turtle neck (forward head posture):
    #    - Face/ear span grows relative to shoulder width (head moving toward lens)
    #    - Vertical nose-to-shoulder distance compresses
    forward_growth = (float(features["headToShoulderRatio"]) / base_ratio) - 1.0
    neck_compression = (base_neck - float(features["neckLengthNorm"])) / base_neck

    forward_norm = max(0.0, forward_growth) / cfg["turtle_forward"]
    compress_norm = max(0.0, neck_compression) / cfg["turtle_compress"]
    # Either strong chin-jutting OR combined forward+compression flags turtle neck
    turtle_score = max(
        0.60 * forward_norm + 0.45 * compress_norm,
        0.92 * forward_norm,
        0.85 * compress_norm,
    )

    # 2. Slouching (vertical sinking of head and/or shoulders)
    nose_drop = (float(features["noseY"]) - base_nose_y) / base_sh_w
    sh_drop = (float(features["shoulderMidY"]) - base_sh_y) / base_sh_w
    combined_drop = 0.65 * max(0.0, nose_drop) + 0.35 * max(0.0, sh_drop)
    slouch_score = combined_drop / cfg["slouch_drop"]

    # 3. Head tilt & uneven shoulders
    head_roll_delta = abs(float(features["eyeRollDeg"]) - base_eye_roll)
    shoulder_tilt_delta = abs(float(features["shoulderTiltDeg"]) - base_sh_tilt)
    tilt_deg = max(head_roll_delta, shoulder_tilt_delta)
    tilt_score = tilt_deg / cfg["tilt_deg"]

    # 4. Screen proximity (whole upper body leaning too close to screen)
    proximity_growth = (float(features["shoulderWidth"]) / base_sh_w) - 1.0
    proximity_score = max(0.0, proximity_growth) / cfg["proximity_growth"]
    # ...or simply closer than the recommended minimum, even when the
    # baseline itself was captured too close.
    if distance_cm is not None and math.isfinite(distance_cm) and distance_cm > 0:
        close_score = max(0.0, DISTANCE["recommendedMinCm"] - distance_cm) / DISTANCE["tooCloseSpanCm"]
        proximity_score = max(proximity_score, close_score)

    scores = {
        "turtleNeck": turtle_score,
        "slouch": slouch_score,
        "tilt": tilt_score,
        "proximity": proximity_score,
    }

    issues = [name for name, sc in scores.items() if sc >= 1.0]
    issues.sort(key=lambda name: scores[name], reverse=True)
    primary_issue = issues[0] if issues else "none"
    severity = max(scores.values()) if scores else 0.0

    # Human-friendly coaching values
    turtle_pct = max(0.0, max(forward_growth, neck_compression) * 100.0)
    slouch_pct = max(0.0, combined_drop * 100.0)
    proximity_pct = max(0.0, proximity_growth * 100.0)

    return {
        "isBad": len(issues) > 0,
        "primaryIssue": primary_issue,
        "issues": issues,
        "severity": round(min(2.5, severity), 3),
        "meters": {
            "turtleNeck": {
                "score": round(min(2.0, turtle_score), 3),
                "value": round(turtle_pct, 1),
                "unit": "%",
            },
            "slouch": {
                "score": round(min(2.0, slouch_score), 3),
                "value": round(slouch_pct, 1),
                "unit": "%",
            },
            "tilt": {
                "score": round(min(2.0, tilt_score), 3),
                "value": round(tilt_deg, 1),
                "unit": "deg",
            },
            "proximity": {
                "score": round(min(2.0, proximity_score), 3),
                "value": round(proximity_pct, 1),
                "unit": "%",
                **({"cm": round(distance_cm)} if distance_cm is not None and math.isfinite(distance_cm) else {}),
            },
        },
    }


def shoulders_in_view(
    keypoints: Sequence[Sequence[float]], pad_info: Any, margin: float = 0.04
) -> bool:
    """Both shoulders inside the real picture, clear of its bottom edge.

    Keypoints live in a letterboxed square, so the picture's bottom edge is at
    (pad_top + h) / side, not 1.0. A shoulder at (or past) that edge is the
    model's guess for a body part it can't see: shoulder width and height,
    and every posture ratio built on them, are meaningless then.
    """
    try:
        pad_top, _pl, h, w = (int(v) for v in pad_info)
        side = float(max(h, w))
        bottom = (pad_top + h) / side - margin * (h / side)
        ys = [float(keypoints[i][0]) for i in (KP_LEFT_SHOULDER, KP_RIGHT_SHOULDER)]
    except (TypeError, ValueError, ZeroDivisionError, IndexError):
        return True  # unknown geometry: don't block on it
    return max(ys) <= bottom


def shoulders_cropped(keypoints: Sequence[Sequence[float]], pad_info: Any,
                      face_min_conf: float = 0.26,
                      x_bounds: Tuple[float, float] = (0.0, 1.0),
                      baselines: Optional[Sequence[Optional[Dict[str, Any]]]] = None) -> bool:
    """Facing the camera (nose and both eyes clear) with the shoulders at or
    past the picture's bottom edge, whether or not the model was confident
    about them: the user should tilt the screen down or step back."""
    face = face_features(keypoints, face_min_conf)
    if face is None:
        return False
    # Facing this camera: a head turned to another screen is "elsewhere".
    # Judged as facing_elsewhere() does, against each applicable calibration:
    # head turn relative to the calibrated angle (skipped for an old
    # baseline without the geometry; absolute without a calibration), and an
    # edge position only counts as "off to the side" away from the
    # calibrated spot.
    off = _nose_offset_along_eyes(face)
    if off is None:
        return False
    x0, x1 = x_bounds
    m = ATTENTION["edgeMargin"] * max(1e-4, x1 - x0)
    at_edge = not (x0 + m <= face["eyeMidX"] <= x1 - m)
    refs = [b for b in (baselines or []) if b] or [None]
    facing = False
    for ref in refs:
        base_off = _nose_offset_along_eyes(ref) if ref else 0.0
        turn_ok = base_off is None or abs(off - base_off) <= ATTENTION["maxNoseOffset"]
        edge_ok = not at_edge
        if at_edge and ref:
            try:
                edge_ok = abs(face["eyeMidX"] - float(ref["eyeMidX"])) < ATTENTION["sameSpotX"]
            except (KeyError, TypeError, ValueError):
                edge_ok = False
        if turn_ok and edge_ok:
            facing = True
    if not facing:
        return False
    return not shoulders_in_view(keypoints, pad_info)


def face_features(keypoints: Sequence[Sequence[float]], min_conf: float = 0.26) -> Optional[Dict[str, Any]]:
    """Eye and nose geometry alone (no shoulders needed), for the frontal
    check and the eye-span distance estimate."""
    try:
        nose, l_eye, r_eye = (keypoints[i] for i in (KP_NOSE, KP_LEFT_EYE, KP_RIGHT_EYE))
        if any(float(kp[2]) < min_conf for kp in (nose, l_eye, r_eye)):
            return None
        l_xy = (float(l_eye[1]), float(l_eye[0]))
        r_xy = (float(r_eye[1]), float(r_eye[0]))
        eye_width = _dist(l_xy, r_xy)
        if eye_width < 0.01:
            return None
        return {
            "eyeWidth": eye_width,
            "eyeMidX": 0.5 * (l_xy[0] + r_xy[0]),
            "eyeMidY": 0.5 * (l_xy[1] + r_xy[1]),
            "noseX": float(nose[1]),
            "noseY": float(nose[0]),
            "eyeRollDeg": _horizontal_angle_deg(l_xy, r_xy),
        }
    except (IndexError, TypeError, ValueError):
        return None


def suggest_posture_mode(
    features: Dict[str, Any],
    baselines: Dict[str, Dict[str, float]],
    current_mode: str,
    features_by_mode: Optional[Dict[str, Dict[str, Any]]] = None,
    baseline_shift_by_mode: Optional[Dict[str, float]] = None,
) -> str:
    """Suggest 'seated' or 'standing' when both baselines exist and geometry
    unambiguously matches the other baseline (used for sit-stand desk detection).
    """
    seated = baselines.get("seated")
    standing = baselines.get("standing")
    if not seated or not standing:
        return current_mode

    # Each baseline may have been captured at a different lid angle: compare
    # against it in its own (tilt-corrected) coordinates.
    def _dist_to(base: Dict[str, float], mode: str) -> float:
        f = (features_by_mode or {}).get(mode, features)
        dy = abs(float(f["shoulderMidY"]) - float(base["shoulderMidY"]))
        dw = abs(float(f["shoulderWidth"]) - float(base["shoulderWidth"]))
        dny = abs(float(f["noseY"]) - float(base["noseY"]))
        return 1.2 * dy + 0.8 * dny + 1.0 * dw

    d_seated = _dist_to(seated, "seated")
    d_standing = _dist_to(standing, "standing")
    # Separation in a common lid reference when both capture angles are known
    # (each baseline minus the vertical shift its lid angle caused).
    shifts = baseline_shift_by_mode or {}
    s_off = shifts.get("seated", 0.0) if "standing" in shifts else 0.0
    t_off = shifts.get("standing", 0.0) if "seated" in shifts else 0.0
    sep = abs((float(seated["shoulderMidY"]) - s_off) - (float(standing["shoulderMidY"]) - t_off)) + abs(
        float(seated["shoulderWidth"]) - float(standing["shoulderWidth"])
    )
    if sep < 0.04:
        return current_mode

    # Require a clear margin before suggesting a switch to avoid oscillation
    if current_mode == "seated" and d_standing < d_seated * 0.62:
        return "standing"
    if current_mode == "standing" and d_seated < d_standing * 0.62:
        return "seated"
    return current_mode


# Camera-setup drift: where the shoulders sit in the frame and how wide they
# appear depend on where the camera is relative to the user, and barely move
# with posture. A large, sustained change means the laptop/desk moved and the
# baseline no longer fits. Posture changes (slouch, head forward) mostly move
# the head, so they stay well inside these limits.
SETUP_DRIFT = {
    "maxCenterShiftX": 0.18,   # shoulder midpoint, fraction of frame width
    "maxCenterShiftY": 0.16,   # shoulder midpoint, fraction of frame height
    "minWidthRatio": 0.72,     # apparent shoulder width vs baseline (farther)
    "maxWidthRatio": 1.40,     # (closer)
}


def setup_shifted(features: Optional[Dict[str, Any]], baseline: Optional[Dict[str, Any]]) -> bool:
    """True when the user's position in frame is far from the baseline's."""
    if not features or not baseline:
        return False
    try:
        bw = float(baseline["shoulderWidth"])
        w = float(features["shoulderWidth"])
        dx = abs(float(features["shoulderMidX"]) - float(baseline["shoulderMidX"]))
        dy = abs(float(features["shoulderMidY"]) - float(baseline["shoulderMidY"]))
    except (KeyError, TypeError, ValueError):
        return False
    if not all(math.isfinite(v) for v in (bw, w, dx, dy)) or bw <= 0:
        return False
    ratio = w / bw
    lim = SETUP_DRIFT
    return (
        dx > lim["maxCenterShiftX"]
        or dy > lim["maxCenterShiftY"]
        or ratio < lim["minWidthRatio"]
        or ratio > lim["maxWidthRatio"]
    )


# Recognising a saved setup (an earlier calibration's desk/screen position):
# much tighter than SETUP_DRIFT, so only a clearly matching position counts.
SETUP_MATCH = {
    "maxCenterShiftX": 0.06,   # shoulder midpoint, fraction of frame width
    "maxCenterShiftY": 0.05,   # fraction of frame height
    "maxWidthDev": 0.12,       # |log(width ratio)| up to about +-12%
}
MAX_SAVED_SETUPS = 20          # entries accepted from the service


def setup_distance(features: Optional[Dict[str, Any]], baseline: Optional[Dict[str, Any]]) -> Optional[float]:
    """How far the user's position in frame is from a baseline's, scaled so
    1.0 is the edge of SETUP_MATCH (None when it can't be measured)."""
    if not features or not baseline:
        return None
    try:
        bw = float(baseline["shoulderWidth"])
        w = float(features["shoulderWidth"])
        dx = abs(float(features["shoulderMidX"]) - float(baseline["shoulderMidX"]))
        dy = abs(float(features["shoulderMidY"]) - float(baseline["shoulderMidY"]))
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (bw, w, dx, dy)) or bw <= 0 or w <= 0:
        return None
    lim = SETUP_MATCH
    return max(
        dx / lim["maxCenterShiftX"],
        dy / lim["maxCenterShiftY"],
        abs(math.log(w / bw)) / math.log1p(lim["maxWidthDev"]),
    )


def match_saved_setup(features: Optional[Dict[str, Any]],
                      setups: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The saved setup ({"mode", "id"}) the user is clearly at, or None.
    Ambiguous when saved setups of both modes match (sitting and standing
    can't be told apart by position alone)."""
    hits = []
    for s in setups or []:
        d = setup_distance(features, s.get("baseline"))
        if d is not None and d <= 1.0:
            hits.append((d, s))
    if not hits:
        return None
    if len({s["mode"] for _d, s in hits}) > 1:
        return None
    hits.sort(key=lambda t: t[0])
    best = hits[0][1]
    return {"mode": best["mode"], "id": best["id"]}


def valid_saved_setups(raw: Any) -> list:
    """Saved setups from the service: [{"mode", "id", "baseline"}], checked."""
    out = []
    if not isinstance(raw, list):
        return out
    for s in raw[:MAX_SAVED_SETUPS]:
        if not isinstance(s, dict) or s.get("mode") not in ("seated", "standing"):
            continue
        sid = s.get("id")
        if isinstance(sid, bool) or not isinstance(sid, (int, float)) or not math.isfinite(sid):
            continue
        if not valid_baseline(s.get("baseline")):
            continue
        out.append({"mode": s["mode"], "id": sid, "baseline": s["baseline"]})
    return out


# "Working elsewhere": the user is at the desk but not facing this camera
# (e.g. working on a second screen, so only half the face is in view). Posture
# can't be judged from that view, and it must not count as being away (which
# would credit a break) or as bad posture.
ATTENTION = {
    "minPointConf": 0.30,      # a keypoint counts as seen above this
    "minSeenPoints": 3,        # of nose, eyes, ears, shoulders
    "maxNoseOffset": 0.45,     # |noseX - eyeMidX| / eyeWidth (0 = facing camera)
    "minEyeSpanRatio": 0.62,   # (eyeWidth/shoulderWidth) vs the baseline's
    "edgeMargin": 0.15,        # eyes this close to the left/right frame edge
    "shoulderEdge": 0.03,      # a shoulder at (or past) the frame edge
    "sameSpotX": 0.12,         # ...unless the baseline was taken there too
}


def partially_visible(keypoints: Sequence[Sequence[float]]) -> bool:
    """Someone is in view but face/shoulders are too incomplete for features."""
    try:
        upper = [keypoints[i] for i in (KP_NOSE, KP_LEFT_EYE, KP_RIGHT_EYE, KP_LEFT_EAR,
                                        KP_RIGHT_EAR, KP_LEFT_SHOULDER, KP_RIGHT_SHOULDER)]
        seen = sum(1 for kp in upper if float(kp[2]) >= ATTENTION["minPointConf"])
    except (IndexError, TypeError, ValueError):
        return False
    return seen >= ATTENTION["minSeenPoints"]


def image_x_bounds(pad_info: Optional[Sequence[int]]) -> Tuple[float, float]:
    """Horizontal extent of the real camera image inside the square padded
    keypoint space (portrait feeds are padded left and right)."""
    try:
        _pad_top, pad_left, h, w = (int(v) for v in pad_info)  # type: ignore[union-attr]
        side = float(max(h, w))
        if side <= 0:
            raise ValueError
        return pad_left / side, (pad_left + w) / side
    except (TypeError, ValueError):
        return 0.0, 1.0


def _nose_offset_along_eyes(f: Dict[str, Any]) -> Optional[float]:
    """Nose displacement from the eye midpoint along the eye line, in eye
    widths. Measured along the eye line (not the image x axis) so rolling the
    head while still facing the camera doesn't read as turning away."""
    try:
        dx = float(f["noseX"]) - float(f["eyeMidX"])
        dy = float(f["noseY"]) - float(f["eyeMidY"])
        roll = math.radians(float(f.get("eyeRollDeg", 0.0)))
        val = (dx * math.cos(roll) + dy * math.sin(roll)) / float(f["eyeWidth"])
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None
    return val if math.isfinite(val) else None


def facing_elsewhere(
    features: Optional[Dict[str, Any]],
    baseline: Optional[Dict[str, Any]] = None,
    x_bounds: Tuple[float, float] = (0.0, 1.0),
) -> bool:
    """At the desk but not in front of this camera: head turned well away, or
    sitting off to the side so the face/shoulders are cut off at the frame edge
    (e.g. working on a second screen)."""
    if not features:
        return False
    try:
        eye_w = float(features["eyeWidth"])
        sh_w = float(features["shoulderWidth"])
        eye_x = float(features["eyeMidX"])
        sh_x = float(features["shoulderMidX"])
    except (KeyError, TypeError, ValueError):
        return False
    if not all(math.isfinite(v) for v in (eye_w, sh_w, eye_x, sh_x)) or eye_w <= 0:
        return False
    offset = _nose_offset_along_eyes(features)
    lim = ATTENTION

    # Clipped at the left/right edge of the real camera image (not the
    # padding), unless that is where the baseline was taken. Margins are
    # fractions of the image width.
    x0, x1 = x_bounds
    span = max(1e-4, x1 - x0)
    m = lim["edgeMargin"] * span
    se = lim["shoulderEdge"] * span
    # Horizontal half-span of the shoulders (shoulderWidth is the Euclidean
    # distance, so project it using the shoulder tilt).
    try:
        half_dx = abs(sh_w * math.cos(math.radians(float(features.get("shoulderTiltDeg", 0.0))))) / 2.0
    except (TypeError, ValueError):
        half_dx = sh_w / 2.0
    clipped = (
        eye_x < x0 + m or eye_x > x1 - m
        or sh_x - half_dx < x0 + se or sh_x + half_dx > x1 - se
    )
    if clipped:
        try:
            usual_spot = abs(sh_x - float(baseline["shoulderMidX"])) < lim["sameSpotX"] if baseline else False
        except (KeyError, TypeError, ValueError):
            usual_spot = False
        if not usual_spot:
            return True

    # Head turn relative to the calibrated pose, so a camera mounted to one
    # side (a permanently angled face) isn't read as looking away. Without a
    # baseline the absolute angle is used; a baseline from before eyeMidX was
    # stored has no reference angle, so this check is skipped for it.
    base_offset: Optional[float] = _nose_offset_along_eyes(baseline) if baseline else 0.0
    if offset is not None and base_offset is not None and abs(offset - base_offset) > lim["maxNoseOffset"]:
        return True
    if baseline:
        try:
            base_span = float(baseline["eyeWidth"]) / float(baseline["shoulderWidth"])
            span = eye_w / max(1e-4, sh_w)
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            return False
        if math.isfinite(base_span) and base_span > 0 and span / base_span < lim["minEyeSpanRatio"]:
            return True
    return False
