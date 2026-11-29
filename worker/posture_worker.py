#!/usr/bin/env python3
"""Local ONNX posture & turtle-neck vision worker for better.posture.

Communicates over newline-delimited JSON (NDJSON) on stdin/stdout with
Service.qml inside the Omarchy Quickshell process. Zero frames are ever written
to disk and zero network requests are ever made.
"""

from __future__ import annotations

import base64
import json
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
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import camera
import metrics

DEFAULT_MODEL_PATH = os.path.normpath(
    os.path.join(SCRIPT_DIR, "..", "models", "movenet_singlepose_lightning.onnx")
)


def emit(payload: Dict[str, Any]) -> None:
    try:
        sys.stdout.write(json.dumps(payload, separators=(",", ":")) + "\n")
        sys.stdout.flush()
    except BrokenPipeError:
        os._exit(0)


def check_dependencies() -> Tuple[bool, List[str]]:
    missing: List[str] = []
    try:
        import cv2  # noqa: F401
    except Exception:
        missing.append("python-opencv")
    try:
        import onnxruntime  # noqa: F401
    except Exception:
        missing.append("python-onnxruntime-cpu")
    try:
        import numpy  # noqa: F401
    except Exception:
        missing.append("python-numpy")
    return len(missing) == 0, missing


class PoseEngine:
    """Wraps MoveNet SinglePose ONNX inference with aspect-preserving letterboxing."""

    def __init__(self, model_path: str) -> None:
        import cv2
        import onnxruntime as ort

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


class PostureWorker:
    def __init__(self, model_path: str) -> None:
        self.model_path = model_path
        self.cmd_queue: "queue.Queue[Dict[str, Any]]" = queue.Queue()
        self.running = True

        self.paused = False
        self.camera_device = "auto"
        self.active_device: Optional[str] = None
        self.sensitivity = "balanced"
        self.mode = "seated"
        self.auto_stand_detect = True
        self.baselines: Dict[str, Dict[str, float]] = {}

        self.preview_enabled = False
        self.fast_capture = False
        self.calibrating_mode: Optional[str] = None
        self.calibration_samples: List[Dict[str, Any]] = []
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
                    self.cmd_queue.put(msg)
            except json.JSONDecodeError:
                continue
        # Parent closed stdin -> exit cleanly
        self.cmd_queue.put({"cmd": "quit"})

    def _release_camera(self) -> None:
        if self.cap is not None:
            try:
                self.cap.release()
            except Exception:
                pass
            self.cap = None
        self.consecutive_read_failures = 0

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
            return

        if cmd == "configure":
            new_dev = str(msg.get("cameraDevice", self.camera_device))
            if new_dev != self.camera_device:
                self.camera_device = new_dev
                self._release_camera()
                self.smoothed = None

            if "sensitivity" in msg:
                self.sensitivity = str(msg["sensitivity"])
            if "mode" in msg and msg["mode"] in ("seated", "standing"):
                if msg["mode"] != self.mode:
                    self.mode = str(msg["mode"])
                    self.smoothed = None
            if "autoStandDetect" in msg:
                self.auto_stand_detect = bool(msg["autoStandDetect"])
            if "baselines" in msg and isinstance(msg["baselines"], dict):
                self.baselines = msg["baselines"]
            if "paused" in msg:
                new_paused = bool(msg["paused"])
                if new_paused != self.paused:
                    self.paused = new_paused
                    if self.paused:
                        self._release_camera()
                        self.preview_enabled = False
                        self.calibrating_mode = None
                        self._emit_status("paused")
                    else:
                        self.last_status = ""
            return

        if cmd == "set_preview":
            self.preview_enabled = bool(msg.get("enabled", False))
            if not self.preview_enabled:
                self.calibrating_mode = None
                self.calibration_samples = []
            return

        if cmd == "start_calibration":
            target_mode = str(msg.get("mode", self.mode))
            if target_mode not in ("seated", "standing"):
                target_mode = "seated"
            duration = max(1.5, min(10.0, float(msg.get("durationSec", 3.0))))
            self.calibrating_mode = target_mode
            self.calibration_samples = []
            self.calibration_deadline = time.monotonic() + duration
            # Support headless quick-calibration (preview=False) as well as interactive preview
            if "preview" in msg:
                self.preview_enabled = bool(msg["preview"])
            else:
                self.preview_enabled = True
            self.fast_capture = True
            emit({"type": "calibration_started", "mode": target_mode, "durationSec": duration})
            return

        if cmd == "cancel_calibration":
            self.calibrating_mode = None
            self.calibration_samples = []
            self.fast_capture = False
            return

        if cmd == "list_cameras":
            emit({"type": "cameras", "cameras": camera.list_cameras()})
            return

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

            cap = cv2.VideoCapture(dev, cv2.CAP_V4L2)
            if not cap.isOpened():
                cap.release()
                self._emit_status("camera_busy", "device unavailable")
                return False

            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            cap.set(cv2.CAP_PROP_FPS, 15)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            self.cap = cap
            self.active_device = dev
            self.consecutive_read_failures = 0
            self.last_status = ""
            emit({"type": "status", "status": "running", "device": dev})
            return True

        # While open, periodically check if another app also opened it (yield politely!)
        now = time.monotonic()
        if now - self.last_busy_check >= 3.0:
            self.last_busy_check = now
            holder = camera.other_process_using_device(dev)
            if holder:
                self._release_camera()
                self._emit_status("camera_busy", holder)
                return False
        return True

    def _finish_calibration(self) -> None:
        target_mode = self.calibrating_mode or "seated"
        baseline = metrics.build_baseline(self.calibration_samples)
        self.calibrating_mode = None
        self.calibration_samples = []
        self.fast_capture = False

        if not baseline:
            emit(
                {
                    "type": "calibration_failed",
                    "mode": target_mode,
                    "reason": "Not enough clear frames with face and shoulders visible",
                }
            )
            return

        self.baselines[target_mode] = baseline
        self.mode = target_mode
        self.smoothed = None
        emit({"type": "calibration_saved", "mode": target_mode, "baseline": baseline})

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

            if self.paused and not self.preview_enabled:
                time.sleep(0.25)
                continue

            if not self._ensure_camera():
                time.sleep(2.5 if self.preview_enabled else 4.0)
                continue

            loop_start = time.monotonic()

            # Flush 1 stale buffered frame on low-FPS monitoring so we analyze the latest posture
            if not self.preview_enabled:
                self.cap.grab()

            ok_read, frame = self.cap.read()
            if not ok_read or frame is None:
                self.consecutive_read_failures += 1
                if self.consecutive_read_failures >= 3:
                    self._release_camera()
                    self._emit_status("camera_busy", "read interrupted")
                    time.sleep(3.0)
                else:
                    time.sleep(0.2)
                continue

            self.consecutive_read_failures = 0

            try:
                kps, pad_info = self.engine.infer(frame)
            except Exception as exc:
                self._emit_status("error", f"Inference error: {exc}")
                time.sleep(1.0)
                continue

            feats = metrics.extract_features(kps)
            framing_ok = bool(feats and feats.get("framingOk"))

            payload: Dict[str, Any] = {
                "type": "frame",
                "ts": time.time(),
                "present": bool(feats),
                "framingOk": framing_ok,
                "mode": self.mode,
            }

            if self.calibrating_mode:
                remaining = max(0.0, self.calibration_deadline - time.monotonic())
                if feats and remaining <= 2.2:
                    # Collect samples during the steady hold window
                    self.calibration_samples.append(feats)
                payload["calibrating"] = {
                    "mode": self.calibrating_mode,
                    "remainingSec": round(remaining, 2),
                    "samples": len(self.calibration_samples),
                }
                if remaining <= 0.0:
                    self._finish_calibration()

            if feats:
                self.smoothed = metrics.smooth_features(feats, self.smoothed, alpha=0.28)
                if self.auto_stand_detect and not self.calibrating_mode:
                    suggested = metrics.suggest_posture_mode(self.smoothed, self.baselines, self.mode)
                    payload["suggestedMode"] = suggested
                active_base = self.baselines.get(self.mode)
                if active_base:
                    payload["calibrated"] = True
                    payload["eval"] = metrics.evaluate_posture(
                        self.smoothed, active_base, sensitivity=self.sensitivity
                    )
                else:
                    payload["calibrated"] = False
            else:
                self.smoothed = None
                payload["calibrated"] = self.mode in self.baselines

            if self.preview_enabled:
                payload["preview"] = render_calibration_preview(frame, kps, pad_info, framing_ok)

            emit(payload)

            target_period = 0.12 if (self.preview_enabled or self.fast_capture) else 0.90
            elapsed = time.monotonic() - loop_start
            sleep_s = max(0.02, target_period - elapsed)
            time.sleep(sleep_s)

        self._release_camera()


def main() -> None:
    if "--check-deps" in sys.argv:
        ok, missing = check_dependencies()
        emit({"ok": ok, "missing": missing})
        sys.exit(0 if ok else 2)

    if "--list-cameras" in sys.argv:
        emit({"cameras": camera.list_cameras()})
        sys.exit(0)

    model_path = DEFAULT_MODEL_PATH
    for i, arg in enumerate(sys.argv[1:], start=1):
        if arg == "--model" and i + 1 < len(sys.argv):
            model_path = sys.argv[i + 1]

    worker = PostureWorker(model_path=model_path)
    worker.run()


if __name__ == "__main__":
    main()
