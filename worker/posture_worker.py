#!/usr/bin/env python3
"""Local ONNX posture & turtle-neck vision worker for better.posture.

Communicates over newline-delimited JSON (NDJSON) on stdin/stdout with
Service.qml inside the Omarchy Quickshell process. Zero frames are ever written
to disk and zero network requests are ever made.
"""

from __future__ import annotations

import base64
import json
import math
import os
import queue
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

# Keep OpenMP / OpenCV / ONNX Runtime strictly single-threaded so the background
# daemon never spawns dozens of spin-waiting threads on high-core-count CPUs.
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TILT_CHECK_MIN_DY = 0.015  # background shifts below this aren't cross-checked against the user


def tilt_followed(user_dy: Optional[float], background_dy: float) -> bool:
    """A lid tilt moves the user in the image as much as the background; a
    camera that moved with the user (a desk raised) shifts only the background."""
    if abs(background_dy) < TILT_CHECK_MIN_DY:
        return True
    if user_dy is None or user_dy * background_dy <= 0:
        return False
    # Same direction and roughly the same size (a rotation moves everything
    # alike); far more or far less user motion points to camera translation.
    return 0.5 * abs(background_dy) <= abs(user_dy) <= 2.0 * abs(background_dy) + TILT_CHECK_MIN_DY
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import camera
import tilt
import metrics

DEFAULT_MODEL_PATH = os.path.normpath(
    os.path.join(SCRIPT_DIR, "..", "models", "movenet_singlepose_lightning.onnx")
)


def _windows_tick_seconds() -> Optional[float]:
    """GetTickCount64 (ms since boot, includes time spent asleep) in seconds."""
    try:
        import ctypes

        fn = ctypes.windll.kernel32.GetTickCount64
        fn.restype = ctypes.c_ulonglong
        return fn() / 1000.0
    except Exception:
        return None


def boottime() -> float:
    """Monotonic seconds that keep advancing while the system is suspended."""
    if sys.platform == "win32":
        ticks = _windows_tick_seconds()
        if ticks is not None:
            return ticks
        return time.monotonic()
    try:
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    except (AttributeError, OSError):
        return time.monotonic()


class _Emitter:
    """Non-blocking NDJSON output.

    The capture loop never waits on stdout: lines are queued and written by a
    dedicated thread. If the shell stops reading, frame messages are dropped
    (keeping at most `max_pending_frames`), so the loop keeps running and can
    still enforce the capture lease and release the camera. Control messages
    (status, calibration results, ...) are never dropped.
    """

    def __init__(self, write_line=None, max_pending_frames: int = 2) -> None:
        self._write_line = write_line or self._stdout_write
        self._max_frames = max_pending_frames
        self._pending: "List[Tuple[bool, str]]" = []
        self._cond = threading.Condition()
        self._busy = False
        self._thread: Optional[threading.Thread] = None
        self.dropped_frames = 0

    @staticmethod
    def _stdout_write(line: str) -> None:
        sys.stdout.write(line)
        sys.stdout.flush()

    def put(self, payload: Dict[str, Any]) -> None:
        is_frame = payload.get("type") == "frame"
        line = json.dumps(payload, separators=(",", ":")) + "\n"
        with self._cond:
            if is_frame:
                frames = [i for i, (f, _) in enumerate(self._pending) if f]
                while len(frames) >= self._max_frames:
                    del self._pending[frames.pop(0)]
                    frames = [i for i, (f, _) in enumerate(self._pending) if f]
                    self.dropped_frames += 1
            self._pending.append((is_frame, line))
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()
            self._cond.notify()

    def _run(self) -> None:
        while True:
            with self._cond:
                while not self._pending:
                    self._cond.wait()
                _, line = self._pending.pop(0)
                self._busy = True
            try:
                self._write_line(line)
            except BrokenPipeError:
                os._exit(0)
            except OSError as exc:
                # Windows reports a closed pipe as EINVAL rather than EPIPE.
                if sys.platform == "win32" and exc.errno == 22:
                    os._exit(0)
            except Exception:
                pass
            finally:
                with self._cond:
                    self._busy = False
                    self._cond.notify_all()

    def drain(self, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._pending or self._busy:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                self._cond.wait(remaining)


_emitter = _Emitter()


def emit(payload: Dict[str, Any]) -> None:
    _emitter.put(payload)


# Package names to install, per platform: Arch packages on Linux, pip elsewhere.
_DEP_PACKAGES = {
    "cv2": ("python-opencv", "opencv-python-headless"),
    "onnxruntime": ("python-onnxruntime-cpu", "onnxruntime"),
    "numpy": ("python-numpy", "numpy"),
}


# First ONNX Runtime verified to honour ORT_DISABLE_TELEMETRY set before import.
ORT_MIN_WINDOWS = (1, 32)


def _installed_onnxruntime_version() -> Optional[str]:
    """The version of the onnxruntime package Python would import, without
    importing it: read from that package's own __init__.py (so a second wheel
    providing the same package, e.g. onnxruntime-gpu, can't mislead it), or
    from metadata in the frozen app only, whose single bundled runtime has no
    source file (the spec checks it at build time)."""
    import importlib.util
    import re

    try:
        spec = importlib.util.find_spec("onnxruntime")
    except (ImportError, ValueError):
        return None
    if spec is None:
        return None
    origin = getattr(spec, "origin", None)
    if origin and os.path.isfile(origin) and origin.endswith(".py"):
        def literal(path: str) -> Optional[str]:
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    m = re.search(r"^__version__\s*=\s*[\"']([^\"']+)[\"']", f.read(), re.M)
            except OSError:
                return None
            return m.group(1) if m else None

        # The package replaces its __init__ literal with the build's version
        # (capi/build_and_package_info.py) when that exists; any disagreement
        # between the two is unverifiable, so fail closed.
        initial = literal(origin)
        build_info = os.path.join(os.path.dirname(origin), "capi", "build_and_package_info.py")
        if os.path.exists(build_info):
            built = literal(build_info)
            return built if built and built == initial else None
        return initial
    if not getattr(sys, "frozen", False):
        return None  # bytecode-only or zipped package from source: unverifiable
    try:
        # Frozen: the build verified this metadata belongs to the one bundled runtime.
        from importlib import metadata

        return metadata.version("onnxruntime")
    except Exception:
        return None


def _onnxruntime_honours_env_opt_out() -> bool:
    import re

    version = _installed_onnxruntime_version()
    if not version:
        return False

    m = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?(.*)$", version.strip())
    if not m:
        return False
    release = (int(m.group(1)), int(m.group(2)))
    if release != ORT_MIN_WINDOWS:
        return release > ORT_MIN_WINDOWS
    # Exactly the floor: its pre-releases (1.32.0rc1, 1.32.dev1) sort below it.
    prerelease = re.match(r"[.\-_]?(a|b|c|rc|alpha|beta|pre|preview|dev)", m.group(4).lower())
    return not (prerelease and int(m.group(3) or 0) == 0)


def import_onnxruntime() -> Any:
    """Import ONNX Runtime with its telemetry off.

    The official Windows wheels emit usage telemetry events by default
    (ONNX Runtime's Privacy.md); nothing here may leave the machine. The
    environment switch must be set before the first import, since native
    initialization can already send an event; the API call covers older
    builds that only have that.
    """
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    if sys.platform == "win32" and not _onnxruntime_honours_env_opt_out():
        # An older runtime could send its initialization event on import.
        raise ImportError("onnxruntime >= %s required" % ".".join(map(str, ORT_MIN_WINDOWS)))
    import onnxruntime as ort

    disable = getattr(ort, "disable_telemetry_events", None)
    if callable(disable):
        disable()
    elif sys.platform == "win32":
        # Windows builds are the ones that send it: no switch, no runtime.
        raise ImportError("onnxruntime without disable_telemetry_events")
    return ort


def check_dependencies() -> Tuple[bool, List[str]]:
    missing: List[str] = []
    pick = 0 if sys.platform.startswith("linux") else 1
    for module, names in _DEP_PACKAGES.items():
        try:
            if module == "onnxruntime":
                import_onnxruntime()
            else:
                __import__(module)
        except Exception:
            missing.append(names[pick])
    return len(missing) == 0, missing


class PoseEngine:
    """Wraps MoveNet SinglePose ONNX inference with aspect-preserving letterboxing."""

    def __init__(self, model_path: str) -> None:
        import cv2

        ort = import_onnxruntime()  # before any session exists
        cv2.setNumThreads(1)

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        opts.add_session_config_entry("session.inter_op.allow_spinning", "0")
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        self.session = ort.InferenceSession(
            model_path,
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        self.input_type = inp.type
        shape = inp.shape
        # Handle NHWC [1, H, W, 3] or NCHW [1, 3, H, W]
        if len(shape) == 4 and shape[1] == 3 and shape[3] != 3:
            self.nchw = True
            self.input_size = int(shape[2]) if isinstance(shape[2], int) else 256
        else:
            self.nchw = False
            self.input_size = int(shape[1]) if isinstance(shape[1], int) else 256
        self.output_name = self.session.get_outputs()[0].name

    def infer(self, bgr_frame: Any) -> Tuple[List[List[float]], Tuple[int, int, int, int]]:
        """Run MoveNet inference on a BGR OpenCV image.

        Returns:
            keypoints: 17 x [y, x, score] in isotropic square padded [0..1] coords
            pad_info: (pad_top, pad_left, orig_h, orig_w) for drawing back onto the frame
        """
        import cv2
        import numpy as np

        h, w = bgr_frame.shape[:2]
        side = max(h, w)
        pad_top = (side - h) // 2
        pad_bottom = side - h - pad_top
        pad_left = (side - w) // 2
        pad_right = side - w - pad_left

        square = cv2.copyMakeBorder(
            bgr_frame,
            pad_top,
            pad_bottom,
            pad_left,
            pad_right,
            cv2.BORDER_CONSTANT,
            value=(0, 0, 0),
        )
        rgb = cv2.cvtColor(square, cv2.COLOR_BGR2RGB)
        resized = cv2.resize(rgb, (self.input_size, self.input_size), interpolation=cv2.INTER_LINEAR)

        if "float" in self.input_type:
            tensor = resized.astype(np.float32)
        elif "uint8" in self.input_type:
            tensor = resized.astype(np.uint8)
        else:
            tensor = resized.astype(np.int32)

        if self.nchw:
            tensor = np.transpose(tensor, (2, 0, 1))
        tensor = np.expand_dims(tensor, axis=0)

        out = self.session.run([self.output_name], {self.input_name: tensor})[0]
        # Reshape cleanly to (17, 3) regardless of [1, 1, 17, 3] vs [1, 17, 3]
        kps = out.reshape((-1, 3)).tolist()
        return kps, (pad_top, pad_left, h, w)


def render_calibration_preview(
    bgr_frame: Any,
    keypoints: Optional[List[List[float]]],
    pad_info: Tuple[int, int, int, int],
    framing_ok: bool,
) -> str:
    """Draw mirrored framing guide + upper-body skeleton in memory -> base64 JPEG data URL."""
    import cv2

    pad_top, pad_left, orig_h, orig_w = pad_info
    side = max(orig_h, orig_w)

    # Mirror horizontally so calibration feels like looking in a mirror
    vis = cv2.flip(bgr_frame, 1)
    target_w = 360
    target_h = max(120, int(round(orig_h * (target_w / float(orig_w)))))
    vis = cv2.resize(vis, (target_w, target_h), interpolation=cv2.INTER_AREA)

    # Framing guide box
    guide_color = (120, 220, 130) if framing_ok else (80, 175, 255)
    gx1, gy1 = int(target_w * 0.16), int(target_h * 0.10)
    gx2, gy2 = int(target_w * 0.84), int(target_h * 0.92)
    corner = 18
    for (cx, cy, dx, dy) in (
        (gx1, gy1, 1, 1),
        (gx2, gy1, -1, 1),
        (gx1, gy2, 1, -1),
        (gx2, gy2, -1, -1),
    ):
        cv2.line(vis, (cx, cy), (cx + dx * corner, cy), guide_color, 2, cv2.LINE_AA)
        cv2.line(vis, (cx, cy), (cx, cy + dy * corner), guide_color, 2, cv2.LINE_AA)

    if keypoints and len(keypoints) >= 7:
        pts: Dict[int, Tuple[int, int]] = {}
        for idx in range(7):
            ky, kx, conf = keypoints[idx]
            if conf < 0.25:
                continue
            # Convert square-padded normalized coords -> unpadded original frame -> mirrored preview
            ox = kx * side - pad_left
            oy = ky * side - pad_top
            mx = orig_w - ox
            px = int(round((mx / float(orig_w)) * target_w))
            py = int(round((oy / float(orig_h)) * target_h))
            pts[idx] = (px, py)

        # Draw subtle upper-body skeleton
        edges = ((1, 2), (1, 0), (2, 0), (3, 1), (4, 2), (5, 6))
        for a, b in edges:
            if a in pts and b in pts:
                cv2.line(vis, pts[a], pts[b], guide_color, 2, cv2.LINE_AA)

        # Spine alignment line from shoulder midpoint to nose
        if 5 in pts and 6 in pts and 0 in pts:
            sh_mid = ((pts[5][0] + pts[6][0]) // 2, (pts[5][1] + pts[6][1]) // 2)
            cv2.line(vis, sh_mid, pts[0], (255, 225, 110), 2, cv2.LINE_AA)
            cv2.circle(vis, sh_mid, 4, (255, 225, 110), -1, cv2.LINE_AA)

        for idx, pt in pts.items():
            color = (255, 255, 255) if idx == 0 else guide_color
            cv2.circle(vis, pt, 4, color, -1, cv2.LINE_AA)

    ok, encoded = cv2.imencode(".jpg", vis, [int(cv2.IMWRITE_JPEG_QUALITY), 72])
    if not ok:
        return ""
    b64 = base64.b64encode(encoded.tobytes()).decode("ascii")
    return "data:image/jpeg;base64," + b64


def _capture_id(value: Any) -> Optional[int]:
    """A service-chosen capture id: a plain non-negative int, else None."""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 2**53:
        return None
    return value


class PostureWorker:
    def __init__(self, model_path: str) -> None:
        self.model_path = model_path
        self.cmd_queue: "queue.Queue[Dict[str, Any]]" = queue.Queue()
        self.running = True

        # Fail closed: never touch the camera until the service has sent a
        # configure message that explicitly permits capture.
        self.paused = True
        self.configured = False
        # Hard gate from the service (screen locked / context probe unhealthy).
        # Unlike `paused`, preview and calibration can never override it.
        self.capture_allowed = False
        # Lease: permission expires unless the service renews it after each
        # successful unlocked probe, so a stalled shell cannot leave capture on.
        # Two bounds must both hold: the service's grant expiry (wall-clock ms,
        # anchored at the probe that verified the unlock) and a local cap from
        # receipt on CLOCK_BOOTTIME, which keeps counting across suspend.
        self.capture_lease_sec = 15.0
        self.capture_deadline = 0.0
        self.capture_until_ms = 0.0
        # Set while a (possibly blocking) camera open/grab/read is in progress;
        # the watchdog thread kills the process if one outlives the lease.
        self._acquiring_since: Optional[float] = None
        self.watchdog_grace_sec = 3.0
        # Stops the watchdog only after final camera teardown (not on quit).
        self._watchdog_stop = False
        # Revocations are counted as soon as the stdin thread reads them, so a
        # lock is honoured even while the main loop is blocked in a camera call.
        self._revocations_seen = 0
        self._revocations_applied = 0
        self.camera_device = "auto"
        self.active_device: Optional[str] = None
        self.sensitivity = "balanced"
        self.mode = "seated"
        self.auto_stand_detect = True
        self.camera_fov_deg = metrics.DISTANCE["defaultHfovDeg"]
        self.last_pad_info: Optional[Any] = None
        self.dark_frames = 0
        self.tilt = tilt.TiltTracker()
        # Lid offset (tracker rows) at which each baseline of this session was
        # captured; a baseline from before this session counts as offset 0.
        self.baseline_tilt: Dict[str, float] = {}
        # Warned captures awaiting keep/retake: (candidate baseline, its angle).
        self.pending_tilt: Dict[str, Tuple[Dict[str, Any], float]] = {}
        self.last_tilt_rows: Optional[float] = None
        self.tilt_generation = 0
        self.smoothed_ref: Optional[Dict[str, Any]] = None  # average in tilt-reference coordinates
        self.baselines: Dict[str, Dict[str, float]] = {}
        self.saved_setups: list = []  # earlier calibrations' setups, for recognition
        # Lid angles of baselines replaced this session (by content), so a
        # saved setup restored later keeps its tilt reference: key -> (generation, rows).
        self.setup_tilt: Dict[str, Tuple[int, float]] = {}

        self.preview_enabled = False
        self.fast_capture = False
        self.calibrating_mode: Optional[str] = None
        # The service's id for the capture in progress, echoed on every
        # calibration message so late messages of a cancelled capture can't be
        # taken for a newer one.
        self.calibration_id: Optional[int] = None
        self.calibration_samples: List[Dict[str, Any]] = []
        self.calibration_tilts: List[Tuple[int, Optional[float]]] = []
        self.calibration_deadline: float = 0.0

        self.smoothed: Optional[Dict[str, Any]] = None
        self.cap: Any = None
        self.engine: Optional[PoseEngine] = None
        self.consecutive_read_failures = 0
        self.last_busy_check = 0.0
        self.last_status: str = ""

    def _stdin_loop(self) -> None:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
                if isinstance(msg, dict):
                    self._note_incoming(msg)
                    self.cmd_queue.put(msg)
            except json.JSONDecodeError:
                continue
        # Parent closed stdin -> exit cleanly
        eof_quit = {"cmd": "quit"}
        self._note_incoming(eof_quit)
        self.cmd_queue.put(eof_quit)

    def _note_incoming(self, msg: Dict[str, Any]) -> None:
        """Runs on the stdin thread, before the command is queued."""
        cmd = msg.get("cmd")
        if cmd == "quit" or (
            cmd == "configure" and "captureAllowed" in msg and msg["captureAllowed"] is not True
        ):
            self._revocations_seen += 1

    def _release_camera(self) -> None:
        if self.cap is not None:
            try:
                self.cap.release()
            except Exception:
                pass
            self.cap = None
        self.consecutive_read_failures = 0
        self.dark_frames = 0

    def _emit_status(self, status: str, detail: str = "") -> None:
        key = f"{status}:{detail}"
        if key == self.last_status:
            return
        self.last_status = key
        emit({"type": "status", "status": status, "detail": detail})

    def _handle_command(self, msg: Dict[str, Any]) -> None:
        cmd = str(msg.get("cmd", ""))
        if cmd == "quit":
            self.running = False
            self._release_camera()
            # Only now is the quit "applied": while release() may block, the
            # watchdog still sees it as a pending revocation.
            self._revocations_applied += 1
            return

        if cmd == "configure":
            new_dev = str(msg.get("cameraDevice", self.camera_device))
            if new_dev != self.camera_device:
                self.camera_device = new_dev
                self._release_camera()
                self.smoothed = None
                self.smoothed_ref = None
                self.tilt.reset()
                self.baseline_tilt = {}
                self.pending_tilt = {}

            if "sensitivity" in msg:
                self.sensitivity = str(msg["sensitivity"])
            if "mode" in msg and msg["mode"] in ("seated", "standing"):
                if msg["mode"] != self.mode:
                    self.mode = str(msg["mode"])
                    self.smoothed = None
                    self.smoothed_ref = None
            if "autoStandDetect" in msg:
                self.auto_stand_detect = bool(msg["autoStandDetect"])
            if "cameraFovDeg" in msg:
                try:
                    fov = float(msg["cameraFovDeg"])
                except (TypeError, ValueError):
                    fov = float("nan")
                if math.isfinite(fov):
                    self.camera_fov_deg = min(metrics.DISTANCE["maxHfovDeg"], max(metrics.DISTANCE["minHfovDeg"], fov))
            if "baselines" in msg and isinstance(msg["baselines"], dict):
                # A damaged stored baseline would crash evaluation on every
                # frame; such a mode is treated as uncalibrated instead.
                new_bases = {
                    m: b
                    for m, b in msg["baselines"].items()
                    if m in ("seated", "standing") and metrics.valid_baseline(b)
                }
                for m in ("seated", "standing"):
                    if new_bases.get(m) != self.baselines.get(m):
                        self._remember_tilt(m)
                        # A reviewed capture that was kept takes its capture
                        # angle; a baseline from earlier this session (a saved
                        # setup restored) gets its own back; any other change
                        # has no known angle.
                        cand = self.pending_tilt.pop(m, None)
                        recalled = self._recall_tilt(new_bases.get(m))
                        if cand is not None and cand[0] == new_bases.get(m):
                            self.baseline_tilt[m] = cand[1]
                        elif recalled is not None:
                            self.baseline_tilt[m] = recalled
                        else:
                            self.baseline_tilt.pop(m, None)
                self.baselines = new_bases
            if "setups" in msg:
                self.saved_setups = metrics.valid_saved_setups(msg["setups"])
                # Forgotten or evicted calibrations leave the tilt memory too.
                keep = {self._baseline_key(s["baseline"]) for s in self.saved_setups}
                keep |= {self._baseline_key(b) for b in self.baselines.values()}
                self.setup_tilt = {k: v for k, v in self.setup_tilt.items() if k in keep}
            first_config = not self.configured
            self.configured = True
            if "captureAllowed" in msg:
                # Only a literal JSON true authorizes capture; anything else denies.
                allowed = msg["captureAllowed"] is True
                if not allowed:
                    self._revocations_applied += 1
                if allowed:
                    self._grant_lease(msg.get("captureUntilMs"))
                if allowed != self.capture_allowed:
                    self.capture_allowed = allowed
                    if not allowed:
                        # Revocation invalidates any outstanding grant; re-enabling
                        # requires a fresh, valid captureUntilMs.
                        self.capture_deadline = 0.0
                        self.capture_until_ms = 0.0
                        # Keep the requested preview state so it resumes when allowed
                        # again, but stop any capture and abort a running calibration.
                        self._release_camera()
                        self._abort_calibration("Paused: screen locked or context unavailable")
                        self._emit_status("paused")
                    else:
                        self.last_status = ""
            if "paused" in msg:
                new_paused = bool(msg["paused"])
                if new_paused != self.paused:
                    self.paused = new_paused
                    if self.paused:
                        self._release_camera()
                        self.preview_enabled = False
                        self._abort_calibration("Paused")
                        self._emit_status("paused")
                    else:
                        self.last_status = ""
            if first_config and not self.capture_permitted():
                self._emit_status("paused")
            return

        if cmd == "renew_capture":
            if self.capture_allowed:
                self._grant_lease(msg.get("captureUntilMs"))
            return

        if cmd == "set_preview":
            self.preview_enabled = bool(msg.get("enabled", False))
            if not self.preview_enabled:
                self.calibrating_mode = None
                self.calibration_samples = []
                self.calibration_tilts = []
            return

        if cmd == "start_calibration":
            capture_id = _capture_id(msg.get("captureId"))
            target_mode = str(msg.get("mode", self.mode))
            if target_mode not in ("seated", "standing"):
                target_mode = "seated"
            duration = max(1.5, min(10.0, float(msg.get("durationSec", 3.0))))
            headless = "preview" in msg and not bool(msg["preview"])
            if headless and self.paused:
                emit(
                    {
                        "type": "calibration_failed",
                        "mode": target_mode,
                        "captureId": capture_id,
                        "reason": "Monitoring is paused",
                    }
                )
                return
            if not (self.configured and self.capture_allowed and self._lease_valid()):
                emit(
                    {
                        "type": "calibration_failed",
                        "mode": target_mode,
                        "captureId": capture_id,
                        "reason": "Camera is paused (screen locked or context unavailable)",
                    }
                )
                return
            self.calibrating_mode = target_mode
            self.calibration_id = capture_id
            self.calibration_samples = []
            self.calibration_tilts = []
            if not self.baseline_tilt and not self.pending_tilt:
                # No stored angle depends on the old background reference
                # (the laptop may be in another room now): start fresh.
                self.tilt.reset()
            self.calibration_deadline = time.monotonic() + duration
            # Support headless quick-calibration (preview=False) as well as interactive preview
            if "preview" in msg:
                self.preview_enabled = bool(msg["preview"])
            else:
                self.preview_enabled = True
            self.fast_capture = True
            emit({"type": "calibration_started", "mode": target_mode, "captureId": capture_id, "durationSec": duration})
            return

        if cmd == "cancel_calibration":
            self.calibrating_mode = None
            self.calibration_id = None
            self.calibration_samples = []
            self.calibration_tilts = []
            self.fast_capture = False
            return

        if cmd == "list_cameras":
            emit({"type": "cameras", "cameras": camera.list_cameras()})
            return

    def _grant_lease(self, until_ms: Any) -> None:
        # If the previous lease already lapsed (suspend/stall) while we hold
        # the camera or are calibrating, end that session before renewing so
        # samples from both sides of the gap are never combined.
        if self.capture_deadline and not self._lease_valid() and (
            self.cap is not None or self.calibrating_mode
        ):
            self._gate_lost()
        # Reject grants without a numeric expiry or whose expiry already passed
        # (e.g. a stale command drained late); never mint a lease on receipt alone.
        if isinstance(until_ms, bool) or not isinstance(until_ms, (int, float)):
            return
        remaining_s = (float(until_ms) - time.time() * 1000.0) / 1000.0
        # Reject expired grants and ones further out than a lease can be
        # (a future-dated observation, e.g. after the wall clock stepped back).
        if remaining_s <= 0 or remaining_s > self.capture_lease_sec + 1.0:
            return
        self.capture_until_ms = float(until_ms)
        # Local deadline never outlives the grant's remaining lifetime.
        self.capture_deadline = boottime() + min(self.capture_lease_sec, remaining_s)

    def _lease_valid(self) -> bool:
        return boottime() < self.capture_deadline and time.time() * 1000.0 < self.capture_until_ms

    def _watchdog_loop(self) -> None:
        """Independent enforcement of the capture lease.

        A driver call (VideoCapture open/grab/read) can block indefinitely, and
        the main loop cannot release the device while it is stuck. If an
        acquisition is in progress after the lease expired (or has been stuck
        for an absurdly long time), terminate the process: the kernel then
        closes the device, and the service restarts us with backoff.
        """
        invalid_since: Optional[float] = None
        while not self._watchdog_stop:
            now = boottime()
            holding = self.cap is not None or self._acquiring_since is not None
            revoke_pending = self._revocations_seen > self._revocations_applied
            if holding and (not self._lease_valid() or revoke_pending):
                # The main loop releases within ~1s of expiry; if it hasn't
                # after the grace period it is stuck (set/scan/infer/read).
                if invalid_since is None:
                    invalid_since = now
                expired_too_long = now - invalid_since > self.watchdog_grace_sec
            else:
                invalid_since = None
                expired_too_long = False
            # Stuck-call detection uses monotonic time so a suspend in the
            # middle of a driver call isn't mistaken for a hang.
            started = self._acquiring_since
            stuck_call = started is not None and time.monotonic() - started > 20.0
            if expired_too_long or stuck_call:
                # No diagnostic write: stderr may be a full pipe and block.
                # The exit code (75) is the signal the service reports.
                os._exit(75)
            time.sleep(0.5)

    def _acquire(self, fn):
        self._acquiring_since = time.monotonic()
        try:
            return fn()
        finally:
            self._acquiring_since = None

    def _check_calibration_deadline(
        self, reason: str = "No camera frames — check that the webcam is connected and free"
    ) -> None:
        """Fail a calibration whose deadline passed without enough frames.

        Covers the no-frame paths (camera busy/unplugged/read failures), where
        the normal per-frame deadline check never runs.
        """
        if self.calibrating_mode and time.monotonic() > self.calibration_deadline + 2.0:
            self._abort_calibration(reason)

    def _collect_calibration_sample(self, feats: Optional[Dict[str, Any]], remaining: float) -> None:
        # Collect only well-framed samples during the steady hold window;
        # too few -> calibration_failed (and the service may auto-retry).
        if feats and feats.get("framingOk") and remaining <= 2.2:
            self.calibration_samples.append(feats)
            # The lid angle each accepted sample was taken at (with its
            # reference generation, so angles from different references are
            # never mixed).
            # Only an angle confirmed on this very frame counts (a held estimate
            # could predate a lid movement).
            self.calibration_tilts.append(
                (self.tilt.generation, self.tilt.raw_rows if self.tilt.matched_now else None))

    def _gate_lost(self) -> None:
        """Permission ended mid-iteration (lease expiry, lock, suspend).

        Release the device and abort any calibration in progress, so samples
        from before and after the interruption are never combined.
        """
        self._release_camera()
        if self.calibrating_mode:
            self._abort_calibration("Paused: camera permission expired or revoked")
        self._emit_status("paused")

    def _abort_calibration(self, reason: str) -> None:
        mode, capture_id = self.calibrating_mode, self.calibration_id
        self.calibrating_mode = None
        self.calibration_id = None
        self.calibration_samples = []
        self.calibration_tilts = []
        self.fast_capture = False
        if mode:
            emit({"type": "calibration_failed", "mode": mode, "captureId": capture_id, "reason": reason})

    def capture_permitted(self) -> bool:
        """Single gate for opening/reading the camera.

        Requires an explicit configure from the service, the hard
        capture_allowed flag, and an unexpired capture lease; the soft `paused` flag may be overridden only by
        an active preview (interactive calibration).
        """
        if not self.configured or not self.capture_allowed:
            return False
        if self._revocations_seen > self._revocations_applied:
            return False  # a lock/quit was received but not yet processed
        if not self._lease_valid():
            return False
        return not self.paused or self.preview_enabled

    def _ensure_camera(self) -> bool:
        import cv2

        dev = camera.resolve_camera_device(self.camera_device)
        if not dev:
            self._release_camera()
            self._emit_status("error", "No webcam device found")
            return False

        # Check if another app holds the camera BEFORE opening (avoids LED blink)
        if self.cap is None:
            holder = camera.other_process_using_device(dev)
            if holder:
                self._emit_status("camera_busy", holder)
                return False

            # Re-check right before opening: the scan above can block/suspend.
            if not self.capture_permitted():
                return False

            # Watchdog covers the whole open + setup, until ownership moves to self.cap.
            def _open_and_setup():
                c = camera.open_capture(dev)
                if not c.isOpened():
                    c.release()
                    return None
                c.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                c.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                c.set(cv2.CAP_PROP_FPS, 15)
                c.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                return c

            self._acquiring_since = time.monotonic()
            try:
                cap = _open_and_setup()
                if cap is None:
                    self._emit_status("camera_busy", "device unavailable")
                    return False
                self.cap = cap
            finally:
                self._acquiring_since = None
            self.active_device = dev
            self.consecutive_read_failures = 0
            self.last_status = ""
            emit({"type": "status", "status": "running", "device": dev})
            return True

        # While open, periodically check if another app also opened it (yield politely!)
        now = time.monotonic()
        if now - self.last_busy_check >= 3.0:
            self.last_busy_check = now
            holder = camera.other_process_using_device(dev, self_holds=True)
            if holder:
                self._release_camera()
                self._emit_status("camera_busy", holder)
                return False
        return True

    @staticmethod
    def _baseline_key(baseline: Any) -> Optional[str]:
        try:
            return json.dumps(baseline, sort_keys=True)
        except (TypeError, ValueError):
            return None

    def _remember_tilt(self, mode: str) -> None:
        """Keep the lid angle of mode's baseline before it's replaced."""
        if mode not in self.baseline_tilt or mode not in self.baselines:
            return
        key = self._baseline_key(self.baselines[mode])
        if key is None:
            return
        self.setup_tilt.pop(key, None)
        self.setup_tilt[key] = (self.tilt.generation, self.baseline_tilt[mode])
        while len(self.setup_tilt) > 24:
            self.setup_tilt.pop(next(iter(self.setup_tilt)))

    def _recall_tilt(self, baseline: Any) -> Optional[float]:
        """A remembered lid angle, while it's in the current tilt reference."""
        if not baseline:
            return None
        entry = self.setup_tilt.get(self._baseline_key(baseline) or "")
        if entry is None or entry[0] != self.tilt.generation:
            return None
        return entry[1]

    def _saved_setup_match(self, active_base: Optional[Dict[str, Any]],
                           level: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """The saved setup the user is clearly back at (and clearly not at the
        active baseline's position). Saved setups were captured raw, like the
        baselines: the uncorrected position is compared. A lid tilt can move
        the raw position onto a saved one, so the tilt-corrected position
        (level) must be away from the active baseline too. Without automatic
        sit/stand detection only the current mode's setups are eligible."""
        if not self.saved_setups or not self.smoothed:
            return None
        cands = self.saved_setups if self.auto_stand_detect else [
            s for s in self.saved_setups if s["mode"] == self.mode]
        match = metrics.match_saved_setup(self.smoothed, cands)
        if match is None:
            return None
        d_active = metrics.setup_distance(self.smoothed, active_base)
        d_saved = next((metrics.setup_distance(self.smoothed, s["baseline"]) for s in cands
                        if s["id"] == match["id"] and s["mode"] == match["mode"]), None)
        if d_active is None or d_saved is None:
            return None
        if d_active <= 1.0 or d_active < 2.0 * d_saved:
            return None  # still at (or about as near) the active setup
        if level is not None and level is not self.smoothed:
            d_level = metrics.setup_distance(level, active_base)
            if d_level is not None and d_level <= 1.0:
                return None  # the lid moved, the user didn't
        if self.auto_stand_detect:
            # The other mode's current baseline at this position too: sitting
            # and standing can't be told apart here (sit/stand detection decides).
            for m, b in self.baselines.items():
                if m != self.mode:
                    d = metrics.setup_distance(self.smoothed, b)
                    if d is not None and d <= 1.0:
                        return None
        return match

    def _finish_calibration(self) -> None:
        target_mode = self.calibrating_mode or "seated"
        capture_id = self.calibration_id
        baseline = metrics.build_baseline(self.calibration_samples)
        sample_tilts = list(self.calibration_tilts)
        self.calibrating_mode = None
        self.calibration_id = None
        self.calibration_samples = []
        self.calibration_tilts = []
        self.fast_capture = False

        if not baseline:
            emit(
                {
                    "type": "calibration_failed",
                    "mode": target_mode,
                    "captureId": capture_id,
                    "reason": "Not enough clear frames with face and shoulders visible",
                }
            )
            return

        dist = (
            metrics.estimate_distance_cm(baseline.get("eyeWidth"), self.last_pad_info, self.camera_fov_deg)
            if metrics.frontal_for_distance(baseline) else None
        )
        if dist is not None:
            baseline["distanceCm"] = dist
        # Remember the lid angle this capture was taken at; it applies once the
        # baseline is accepted (now, or after the service's keep/retake review).
        capture_tilt = tilt.capture_offset(sample_tilts, self.tilt.generation)  # None: unknown
        # Compare with the previous baseline at the same lid angle: a tilt in
        # between isn't "head lower than before". (The stored baseline stays raw.)
        previous = self.baselines.get(target_mode)
        if previous and capture_tilt is not None and target_mode in self.baseline_tilt:
            dy = tilt.rows_to_norm_dy(capture_tilt - self.baseline_tilt[target_mode], self.last_pad_info)
            try:
                user_dy = float(baseline["shoulderMidY"]) - float(previous["shoulderMidY"])
            except (KeyError, TypeError, ValueError):
                user_dy = None
            # Only a shift the user followed is a lid tilt (see the live check).
            if dy is not None and tilt_followed(user_dy, dy):
                previous = metrics.untilt_features(previous, -dy)
        warnings = metrics.assess_baseline(baseline, previous)
        if not warnings:
            self._remember_tilt(target_mode)
            if capture_tilt is not None:
                self.baseline_tilt[target_mode] = capture_tilt
            else:
                self.baseline_tilt.pop(target_mode, None)
            self.pending_tilt.pop(target_mode, None)
            self.baselines[target_mode] = baseline
            self.mode = target_mode
            self.smoothed = None
            self.smoothed_ref = None
        elif capture_tilt is not None:
            self.pending_tilt[target_mode] = (baseline, capture_tilt)
        else:
            self.pending_tilt.pop(target_mode, None)
        # A warned baseline stays inactive here: the service reviews it
        # (keep/retake) and, if kept, sends it back via configure.
        emit({"type": "calibration_saved", "mode": target_mode, "captureId": capture_id, "baseline": baseline,
              "warnings": warnings})

    def run(self) -> None:
        ok, missing = check_dependencies()
        if not ok:
            emit({"type": "missing_deps", "missing": missing})
            # Stay alive only long enough to flush stdout, then exit cleanly
            return

        if not os.path.isfile(self.model_path):
            emit({"type": "status", "status": "error", "detail": f"Model missing: {self.model_path}"})
            return

        try:
            self.engine = PoseEngine(self.model_path)
        except Exception as exc:
            emit({"type": "status", "status": "error", "detail": f"Model load failed: {exc}"})
            return

        reader = threading.Thread(target=self._stdin_loop, daemon=True)
        reader.start()
        threading.Thread(target=self._watchdog_loop, daemon=True).start()

        emit(
            {
                "type": "ready",
                "cameras": camera.list_cameras(),
                "model": os.path.basename(self.model_path),
            }
        )

        while self.running:
            # Drain all pending commands without blocking
            while True:
                try:
                    msg = self.cmd_queue.get_nowait()
                    self._handle_command(msg)
                except queue.Empty:
                    break

            if not self.running:
                break

            if not self.capture_permitted():
                self._release_camera()
                if self.calibrating_mode:
                    self._abort_calibration("Paused: camera permission expired or revoked")
                self._emit_status("paused")  # deduplicated
                time.sleep(0.25)
                continue

            if not self._ensure_camera():
                self._check_calibration_deadline()
                time.sleep(2.5 if self.preview_enabled else 4.0)
                continue

            loop_start = time.monotonic()

            # Re-check immediately before every acquisition: opening the device
            # or the holder scan may have blocked past lease expiry.
            if not self.capture_permitted():
                self._gate_lost()
                continue

            # Flush 1 stale buffered frame on low-FPS monitoring so we analyze the latest posture
            if not self.preview_enabled:
                self._acquire(self.cap.grab)
                if not self.capture_permitted():
                    self._gate_lost()
                    continue

            ok_read, frame = self._acquire(self.cap.read)
            captured_at = time.time()  # acquisition time, carried through inference
            # A blocking read may straddle expiry/suspend: discard and release.
            if not self.capture_permitted():
                frame = None
                self._gate_lost()
                continue
            if not ok_read or frame is None:
                self.dark_frames = 0  # shutter confirmation needs one uninterrupted stream
                self.consecutive_read_failures += 1
                self._check_calibration_deadline()
                if self.consecutive_read_failures >= 3:
                    self._release_camera()
                    self._emit_status("camera_busy", "read interrupted")
                    time.sleep(3.0)
                else:
                    time.sleep(0.2)
                continue

            self.consecutive_read_failures = 0

            # A closed privacy shutter delivers black frames: report it instead
            # of running inference and calling the user "away".
            # The first dark frame is only unobserved (no frame is published, so
            # it can't count as absence); a second in a row confirms the shutter.
            self.dark_frames = self.dark_frames + 1 if metrics.frame_is_dark(frame) else 0
            if self.dark_frames:
                frame = None
                self.smoothed = None
                self.smoothed_ref = None
                self._check_calibration_deadline("Camera shutter is closed — calibration aborted")
                # Same gate as any other observation: the check above may have
                # spanned a lease expiry, lock or suspend.
                if not self.capture_permitted():
                    self._gate_lost()
                    continue
                if self.dark_frames >= 2 and self.calibrating_mode:
                    self._abort_calibration("Camera shutter is closed — open it and try again")
                if self.dark_frames >= 2:
                    emit({"type": "frame", "ts": captured_at, "present": False, "cameraBlocked": True,
                          "framingOk": False, "mode": self.mode, "sentAt": time.time()})
                time.sleep(0.90)
                continue

            try:
                kps, pad_info = self.engine.infer(frame)
            except Exception as exc:
                self._emit_status("error", f"Inference error: {exc}")
                self._check_calibration_deadline("Pose inference kept failing — calibration aborted")
                time.sleep(1.0)
                continue

            # Re-check right after inference (which can span a lock or lease
            # expiry): before collecting samples, committing a calibration or
            # publishing anything from this frame.
            if not self.capture_permitted():
                self._gate_lost()
                continue

            self.last_pad_info = pad_info
            # Camera pitch (laptop lid) change since the reference, from the
            # background around the user.
            # Background matching only runs while something can use it: a
            # calibration in progress, or a baseline with a known lid angle.
            # (A warned capture awaiting review keeps its angle until Keep or
            # a new reference; matching only runs while the review is open.)
            if self.calibrating_mode or self.baseline_tilt or (self.pending_tilt and self.preview_enabled):
                tilt_rows = self.tilt.update(
                    frame, tilt.person_x_range(kps, pad_info),
                    # Monitoring keeps the calibrated reference through any
                    # mismatch (offset unknown meanwhile); only a calibration
                    # may take a new one.
                    rekey_after=tilt.REKEY_CALIBRATING if self.calibrating_mode else None)
            else:
                self.tilt.skip()
                tilt_rows = None
            # The background search takes time too: re-check the gate before
            # this frame is collected, committed or published.
            if not self.capture_permitted():
                self._gate_lost()
                continue
            if self.tilt.generation != self.tilt_generation:
                # A new reference: angles measured against the old one no
                # longer apply. A baseline's angle is only known when it was
                # captured against the current reference (stored baselines
                # from an earlier session get none until recalibrated, which
                # the boot/wake prompt offers).
                self.tilt_generation = self.tilt.generation
                self.baseline_tilt = {}
                self.pending_tilt = {}
                self.smoothed_ref = None  # its coordinates belonged to the old reference
            self.last_tilt_rows = tilt_rows

            def tilt_since(mode: str) -> Optional[float]:
                """Lid change since that mode's baseline, in tracker rows;
                None when the baseline's angle isn't known in this reference."""
                if tilt_rows is None or mode not in self.baseline_tilt:
                    return None
                return tilt_rows - self.baseline_tilt[mode]

            active_rows = tilt_since(self.mode)
            tilt_deg = (tilt.rows_to_degrees(active_rows, pad_info, self.camera_fov_deg)
                        if active_rows is not None else None)
            feats = metrics.extract_features(kps)
            # Shoulders at or below the picture's bottom edge are guessed by
            # the model: no posture can be read from them (and a calibration
            # mustn't learn them). With full features that's a plain geometric
            # gate; without them (a cut-off shoulder too unsure for features),
            # a clear face looking at this camera stands in for the user.
            x_bounds = metrics.image_x_bounds(pad_info)
            if self.auto_stand_detect:
                refs = [b for b in self.baselines.values() if b] or [None]
            else:
                refs = [self.baselines.get(self.mode)]
            bottom_clipped = (
                metrics.shoulders_cropped(kps, pad_info, x_bounds=x_bounds, baselines=refs) if feats is None
                else not metrics.shoulders_in_view(kps, pad_info)
            )
            if feats and bottom_clipped:
                feats = dict(feats, framingOk=False)
            framing_ok = bool(feats and feats.get("framingOk"))
            # At the desk but facing another screen: no posture verdict, and
            # not "away" either. Calibration still sees the raw frame.
            # With sit/stand detection on, a pose that matches any calibrated
            # mode (e.g. standing while in seated mode) is not "elsewhere", so
            # detection can see it. Otherwise only the active baseline counts.
            # Full features get the usual attention check first, clipped or not.
            looking_away = not self.calibrating_mode and (
                (feats is None and not bottom_clipped and metrics.partially_visible(kps))
                or (feats is not None and all(
                    metrics.facing_elsewhere(feats, ref, x_bounds) for ref in refs
                ))
            )

            # Also during a capture: a cut-off frame is neither sampled nor
            # smoothed or evaluated.
            out_of_frame = bottom_clipped and not looking_away

            payload: Dict[str, Any] = {
                "type": "frame",
                "ts": captured_at,
                "present": bool(feats) or looking_away or out_of_frame,
                "framingOk": framing_ok,
                "mode": self.mode,
            }

            if self.calibrating_mode:
                remaining = max(0.0, self.calibration_deadline - time.monotonic())
                self._collect_calibration_sample(feats, remaining)
                payload["calibrating"] = {
                    "mode": self.calibrating_mode,
                    "captureId": self.calibration_id,
                    "remainingSec": round(remaining, 2),
                    "samples": len(self.calibration_samples),
                }
                if remaining <= 0.0:
                    self._finish_calibration()
                    # Tilt above was measured against the previous baseline.
                    tilt_deg = None
                    # Capture is over; don't let this frame re-mark it as running.
                    payload.pop("calibrating", None)

            # The tilt is only published for a frame whose own pose check ran
            # and agreed (the user followed the background shift).
            tilt_consistent = True
            tilt_verified = False
            if looking_away:
                # Don't blend a turned-head view into the smoothed posture.
                self.smoothed = None
                self.smoothed_ref = None
                payload["lookingAway"] = True
                payload["calibrated"] = self.mode in self.baselines
            elif out_of_frame:
                # At the desk, head in view, shoulders cut off by the bottom
                # edge (e.g. standing at a raised laptop): no verdict.
                self.smoothed = None
                self.smoothed_ref = None
                payload["outOfFrame"] = True
                payload["calibrated"] = self.mode in self.baselines
                # Distance comes from the eyes, not the shoulders: still valid.
                face = metrics.face_features(kps)
                if metrics.frontal_for_distance(face):
                    dist = metrics.estimate_distance_cm(face.get("eyeWidth"), pad_info, self.camera_fov_deg)
                    if dist is not None:
                        payload["distanceCm"] = dist
            elif feats:
                # Raw average: used as-is for a baseline whose lid angle isn't
                # known (and for distance).
                self.smoothed = metrics.smooth_features(feats, self.smoothed, alpha=0.28)
                # A second average in the tilt tracker's reference frame: each
                # observation is corrected by its own frame's confirmed lid
                # offset (or one from the last few seconds) first, so after a
                # lid move no old-angle positions are blended in. Without a
                # recent confirmed offset it restarts.
                frame_rows = self.tilt.frame_offset()
                frame_dy = tilt.rows_to_norm_dy(frame_rows, pad_info) if frame_rows is not None else None
                if frame_dy is None:
                    self.smoothed_ref = None
                else:
                    self.smoothed_ref = metrics.smooth_features(
                        metrics.untilt_features(feats, frame_dy), self.smoothed_ref, alpha=0.28)
                # Compare with each baseline in its own capture coordinates.
                level_by_mode = {}
                in_ref_modes = set()
                for m in ("seated", "standing"):
                    back = (tilt.rows_to_norm_dy(self.baseline_tilt[m], pad_info)
                            if m in self.baseline_tilt and self.smoothed_ref is not None else None)
                    level_by_mode[m] = (metrics.untilt_features(self.smoothed_ref, -back)
                                        if back is not None else self.smoothed)
                    if back is not None:
                        in_ref_modes.add(m)
                # A lid tilt moves the user in the image as much as the
                # background. If the background moved but the user didn't
                # follow (e.g. a desk raised with the laptop on it: the camera
                # translated, nearer things shift less), the shift isn't a lid
                # tilt: don't correct with it or report it.
                # Sit/stand selection keeps the common reference (when both
                # capture angles are known); this check only decides the
                # posture verdict and the reported tilt for the active mode.
                mode_features = dict(level_by_mode)
                mode_ref_modes = set(in_ref_modes)
                # Checked per baseline: standing up while tilting the lid can
                # cancel out against one baseline but not the other. Same-frame
                # signals: the current shoulders against this frame's shift.
                for m in list(in_ref_modes):
                    base_m = self.baselines.get(m)
                    since_dy = frame_dy - (tilt.rows_to_norm_dy(self.baseline_tilt[m], pad_info) or 0.0)
                    try:
                        user_dy = float(feats["shoulderMidY"]) - float(base_m["shoulderMidY"])
                    except (KeyError, TypeError, ValueError):
                        user_dy = None
                    if not tilt_followed(user_dy, since_dy):
                        level_by_mode[m] = self.smoothed
                        in_ref_modes.discard(m)
                        if m == self.mode:
                            tilt_consistent = False
                tilt_verified = self.mode in in_ref_modes
                if not tilt_consistent:
                    # The corrected average now holds a rejected shift: restart
                    # it so it can't bias a later verified frame.
                    self.smoothed_ref = None
                active_base = self.baselines.get(self.mode)
                level = level_by_mode.get(self.mode, self.smoothed)
                if self.auto_stand_detect and not self.calibrating_mode:
                    # The baselines' capture angles, when both are known: their
                    # separation in a common lid reference.
                    known = {}
                    if "seated" in self.baseline_tilt and "standing" in self.baseline_tilt:
                        for m, rows in self.baseline_tilt.items():
                            dy = tilt.rows_to_norm_dy(rows, pad_info)
                            if dy is not None:
                                known[m] = dy
                    if not tilt_consistent:
                        # Background moved but the user didn't follow: lid tilt
                        # and camera translation (or standing up while tilting)
                        # can't be told apart here. Compare raw, as without tilt
                        # tracking, rather than switch on an ambiguous correction.
                        live = None
                    else:
                        live = mode_features
                    if len(mode_ref_modes) == 2 and live is not None:
                        suggested = metrics.suggest_posture_mode(level, self.baselines, self.mode,
                                                                 features_by_mode=live,
                                                                 baseline_shift_by_mode=known)
                    else:
                        # At least one mode is compared raw: switch only when
                        # the baselines are distinct both as captured and in a
                        # common reference (when known).
                        feats_raw = self.smoothed if live is None else level
                        suggested = metrics.suggest_posture_mode(feats_raw, self.baselines, self.mode,
                                                                 features_by_mode=live)
                        if known and suggested != self.mode:
                            common = metrics.suggest_posture_mode(feats_raw, self.baselines, self.mode,
                                                                  features_by_mode=live,
                                                                  baseline_shift_by_mode=known)
                            if common != suggested:
                                suggested = self.mode
                    payload["suggestedMode"] = suggested
                dist = (
                    metrics.estimate_distance_cm(self.smoothed.get("eyeWidth"), pad_info, self.camera_fov_deg)
                    if metrics.frontal_for_distance(self.smoothed) else None
                )
                if dist is not None:
                    payload["distanceCm"] = dist
                if active_base:
                    payload["calibrated"] = True
                    payload["eval"] = metrics.evaluate_posture(
                        level, active_base, sensitivity=self.sensitivity, distance_cm=dist
                    )
                    payload["setupShifted"] = metrics.setup_shifted(level, active_base)
                    match = self._saved_setup_match(active_base, level)
                    if match is not None:
                        payload["setupMatch"] = match
                else:
                    payload["calibrated"] = False
            else:
                self.smoothed = None
                self.smoothed_ref = None
                payload["calibrated"] = self.mode in self.baselines

            if tilt_deg is not None and tilt_verified:
                payload["cameraTiltDeg"] = round(float(tilt_deg), 1)
                # Only this frame's own confirmed match counts toward the prompt
                # (the smoothed estimate lags a lid moved back).
                raw_since = (self.tilt.raw_rows - self.baseline_tilt[self.mode]
                             if self.tilt.matched_now and self.tilt.raw_rows is not None
                             and self.mode in self.baseline_tilt else None)
                raw_deg = (tilt.rows_to_degrees(raw_since, pad_info, self.camera_fov_deg)
                           if raw_since is not None else None)
                # true/false only for a confirmed measurement; absent = unknown.
                if raw_deg is not None:
                    payload["cameraTilted"] = bool(abs(raw_deg) >= metrics.TILT_PROMPT_DEG)

            if self.preview_enabled:
                payload["preview"] = render_calibration_preview(frame, kps, pad_info, framing_ok)

            # Delivery timestamp: lets the service tell queued (stale) frames
            # apart from frames that were merely slow to process.
            payload["sentAt"] = time.time()
            emit(payload)

            target_period = 0.12 if (self.preview_enabled or self.fast_capture) else 0.90
            elapsed = time.monotonic() - loop_start
            sleep_s = max(0.02, target_period - elapsed)
            time.sleep(sleep_s)

        self._release_camera()
        self._watchdog_stop = True


def _windows_std_stream(handle_id: int, mode: str) -> Any:
    """Text stream over an inherited Win32 std handle, or None.

    A GUI-subsystem parent (pythonw.exe, the windowed frozen app) can start
    Python without CRT-level stdio even though valid pipe handles were passed.
    """
    try:
        import ctypes
        import msvcrt

        get_std = ctypes.windll.kernel32.GetStdHandle
        get_std.restype = ctypes.c_void_p
        handle = get_std(handle_id)
        if not handle or handle == ctypes.c_void_p(-1).value:
            return None
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY if mode == "r" else os.O_WRONLY)
        return open(fd, mode, encoding="utf-8", newline="\n" if mode == "w" else None, buffering=1 if mode == "w" else -1)
    except Exception:
        return None


def _configure_stdio() -> None:
    """NDJSON must be UTF-8 with bare \n line endings on every platform."""
    if sys.platform != "win32":
        return
    if sys.stdin is None:
        sys.stdin = _windows_std_stream(-10, "r")  # STD_INPUT_HANDLE
    if sys.stdout is None:
        sys.stdout = _windows_std_stream(-11, "w")  # STD_OUTPUT_HANDLE
    if sys.stderr is None:
        sys.stderr = _windows_std_stream(-12, "w")  # STD_ERROR_HANDLE: tracebacks to the log
    for stream, kw in ((sys.stdout, {"newline": "\n"}), (sys.stdin, {})):
        if stream is None:
            continue
        try:
            stream.reconfigure(encoding="utf-8", **kw)
        except (AttributeError, ValueError):
            pass


def _require_streams(*names: str) -> None:
    """Exit non-zero if a required std stream is missing, so the host's
    restart policy sees it instead of a worker idling unreachable."""
    missing = [n for n in names if getattr(sys, n) is None]
    if missing:
        if sys.stderr is not None:
            sys.stderr.write("posture_worker: %s unavailable\n" % "/".join(missing))
        sys.exit(3)


def main() -> None:
    _configure_stdio()
    _require_streams("stdout")
    if "--check-deps" in sys.argv:
        ok, missing = check_dependencies()
        emit({"ok": ok, "missing": missing})
        _emitter.drain(2.0)
        sys.exit(0 if ok else 2)

    if "--list-cameras" in sys.argv:
        emit({"cameras": camera.list_cameras()})
        _emitter.drain(2.0)
        sys.exit(0)

    _require_streams("stdin")
    model_path = DEFAULT_MODEL_PATH
    for i, arg in enumerate(sys.argv[1:], start=1):
        if arg == "--model" and i + 1 < len(sys.argv):
            model_path = sys.argv[i + 1]

    worker = PostureWorker(model_path=model_path)
    try:
        worker.run()
    finally:
        _emitter.drain(2.0)


if __name__ == "__main__":
    main()
