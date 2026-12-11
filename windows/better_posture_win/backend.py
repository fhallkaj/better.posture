"""Qt objects exposed to the Windows Service.qml as context properties.

- host:    persistence, settings, translations, sounds, command fan-in
- worker:  the posture worker process (NDJSON over stdin/stdout)
- context: lock / idle / fullscreen / recording sensors
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Callable, Dict, List, Optional, Set

from PySide6.QtCore import QCoreApplication, QIODevice, QObject, QProcess, QProcessEnvironment, QTimer, Property, Signal, Slot

from . import paths, platform_win, store

STATE_FILES = {"baselines": "baselines.json", "stats": "stats.json"}

# Windows system sounds used for cues (first one that exists wins).
_SOUND_FILES = {
    "start": ("Windows Notify System Generic.wav", "notify.wav", "ding.wav"),
    "done": ("Windows Notify Calendar.wav", "chimes.wav", "tada.wav"),
}


class Host(QObject):
    """Persistence, settings, catalogs and the command bus (tray, CLI -> QML)."""

    # (request id, command, argument); QML answers with reply(id, result).
    command = Signal(int, str, str)
    # (ok, message) from QML for the user (e.g. a headless calibration result).
    notice = Signal(bool, str)
    # The primary screen or its (available) geometry changed.
    screenChanged = Signal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._next_id = 1
        self._pending: Dict[int, Callable[[str], None]] = {}
        # State files that exist but could not be read: never overwritten.
        self._write_blocked: Set[str] = set()
        # Notices raised before the tray is listening (e.g. during QML load).
        self._held_notices: List[tuple] = []
        self._notice_receiver_ready = False
        self._watch_screens()

    def _watch_screens(self) -> None:
        from PySide6.QtGui import QGuiApplication

        app = QGuiApplication.instance()
        if not isinstance(app, QGuiApplication):
            return

        def watch(screen) -> None:
            screen.geometryChanged.connect(self.screenChanged)
            screen.availableGeometryChanged.connect(self.screenChanged)

        for screen in app.screens():
            watch(screen)
        app.screenAdded.connect(watch)
        app.primaryScreenChanged.connect(self.screenChanged)

    # ---- commands

    def dispatch(self, cmd: str, arg: str = "", on_reply: Optional[Callable[[str], None]] = None) -> None:
        """Run a command in QML; on_reply gets its result (synchronously)."""
        req = self._next_id
        self._next_id += 1
        if on_reply is not None:
            self._pending[req] = on_reply
        self.command.emit(req, cmd, arg)
        cb = self._pending.pop(req, None)
        if cb is not None:
            cb("error: no handler")

    @Slot(int, str)
    def reply(self, request_id: int, result: str) -> None:
        cb = self._pending.pop(request_id, None)
        if cb is not None:
            cb(result)

    @Slot(bool, str)
    def notify(self, ok: bool, message: str) -> None:
        item = (bool(ok), str(message)[:200])
        if not self._notice_receiver_ready:
            self._held_notices.append(item)
            return
        self.notice.emit(*item)

    def attach_notice_receiver(self, slot: Callable[[bool, str], None]) -> None:
        """Connect the user-facing receiver and deliver notices held so far."""
        self.notice.connect(slot)
        self._notice_receiver_ready = True
        held, self._held_notices = self._held_notices, []
        for item in held:
            self.notice.emit(*item)

    @Slot()
    def quitApp(self) -> None:
        QCoreApplication.quit()

    # ---- desktop

    @Slot(bool, result="QVariantMap")
    def screenGeometry(self, available: bool) -> Dict[str, int]:
        """Primary screen rectangle (available: without the taskbar)."""
        from PySide6.QtGui import QGuiApplication

        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return {"x": 0, "y": 0, "width": 0, "height": 0}
        r = screen.availableGeometry() if available else screen.geometry()
        return {"x": r.x(), "y": r.y(), "width": r.width(), "height": r.height()}

    @Slot(result=str)
    def installCommand(self) -> str:
        """pip command for the interpreter that runs the worker ("" when frozen)."""
        if paths.is_frozen():
            return ""
        exe = sys.executable or "python"
        # Windows terminals default to PowerShell: the call operator with a
        # single-quoted (literal, no $ expansion) path.
        launcher = "& '%s'" % exe.replace("'", "''")
        # The floor makes pip replace an older runtime (Windows rejects
        # onnxruntime < 1.32, see the worker's telemetry opt-out) without
        # upgrading packages that already work.
        packages = "\"onnxruntime>=1.32\" opencv-python-headless numpy"
        if sys.platform == "win32":
            packages += " pygrabber"  # camera names for the camera picker
        return launcher + " -m pip install " + packages

    @Slot(str)
    def copyText(self, text: str) -> None:
        from PySide6.QtGui import QGuiApplication

        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(str(text)[:500])

    # ---- persistence

    @Slot(result=str)
    def stateDir(self) -> str:
        return paths.state_dir()

    @Slot(result=str)
    def loadState(self) -> str:
        d = paths.state_dir()
        try:
            store.ensure_private_dir(d)
        except OSError:
            pass
        out = {}
        defaults = {"baselines": {}, "stats": {"days": {}}}
        for name, fname in STATE_FILES.items():
            path = os.path.join(d, fname)
            status, data = store.read_json_checked(path)
            if status == "corrupt":
                # Keep the damaged file for inspection, start fresh.
                try:
                    os.replace(path, path + ".corrupt")
                except OSError:
                    self._write_blocked.add(name)
            elif status == "error":
                print("better.posture: cannot read %s; it will not be overwritten" % path, file=sys.stderr)
                self._write_blocked.add(name)
            out[name] = data if status == "ok" else defaults[name]
        out["baselines"] = valid_baselines(out["baselines"])
        return json.dumps(out)

    @Slot(str, str, result=bool)
    def writeState(self, name: str, text: str) -> bool:
        fname = STATE_FILES.get(name)
        if not fname or name in self._write_blocked:
            return False
        return store.write_json_atomic(os.path.join(paths.state_dir(), fname), text)

    @Slot(result=str)
    def loadSettings(self) -> str:
        """{"status": ok|missing|corrupt|error, "settings": {...}}.

        Only "missing" (first launch) means defaults; anything unreadable
        makes the service start paused, since the lost file may have
        disabled monitoring.
        """
        path = os.path.join(paths.config_dir(), "settings.json")
        status, data = _read_settings(path)
        if status == "corrupt":
            # Left in place (so every launch stays paused until the user
            # explicitly resumes, which rewrites it); keep a copy for
            # inspection.
            try:
                shutil.copyfile(path, path + ".corrupt")
            except OSError:
                pass
        elif status == "error":
            self._write_blocked.add("settings")
        return json.dumps({"status": status, "settings": data if status == "ok" else {}})

    @Slot(str, result=str)
    def recoverSettings(self, current: str) -> str:
        """The user explicitly resumed after an unreadable settings file.

        Re-reads it: if it is readable and valid now, those settings win; if
        it is still corrupt (or gone), the current settings replace it; if it
        still cannot be read, nothing is written and recovery fails.
        Returns {"ok": bool, "settings": {...} | null, "message": str}.
        """
        path = os.path.join(paths.config_dir(), "settings.json")
        status, data = _read_settings(path)
        if status == "ok":
            self._write_blocked.discard("settings")
            return json.dumps({"ok": True, "settings": data, "message": ""})
        if status == "error":
            self._write_blocked.add("settings")
            return json.dumps({"ok": False, "settings": None,
                               "message": "Settings file still cannot be read (%s) — monitoring stays paused" % path})
        self._write_blocked.discard("settings")
        if store.write_json_atomic(path, current):
            return json.dumps({"ok": True, "settings": None, "message": ""})
        return json.dumps({"ok": False, "settings": None,
                           "message": "Could not write %s — monitoring stays paused" % path})

    @Slot(str, result=bool)
    def saveSettings(self, text: str) -> bool:
        if "settings" in self._write_blocked:
            return False
        return store.write_json_atomic(os.path.join(paths.config_dir(), "settings.json"), text)

    # ---- translations

    @Slot(str, result=str)
    def readCatalog(self, code: str) -> str:
        if not code or not all(c.isalnum() or c == "-" for c in code):
            return ""
        try:
            with open(os.path.join(paths.i18n_dir(), code + ".json"), "r", encoding="utf-8") as fh:
                return fh.read()
        except OSError:
            return ""

    # ---- sounds

    @Slot(str, float)
    def playSound(self, cue: str, volume: float) -> None:
        """Play a short Windows system sound, asynchronously.

        winsound (stdlib) has no volume control, so `volume` is ignored;
        it keeps the slot signature shared with the Linux cue levels.
        """
        if sys.platform != "win32":
            return
        try:
            import winsound
        except ImportError:
            return
        media = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Media")
        for name in _SOUND_FILES.get(cue, ()):
            path = os.path.join(media, name)
            if os.path.isfile(path):
                try:
                    winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
                except RuntimeError:
                    pass
                return


# Mirror worker/metrics.py REQUIRED_/OPTIONAL_BASELINE_KEYS.
_BASELINE_KEYS = ("shoulderWidth", "headToShoulderRatio", "neckLengthNorm", "noseY", "shoulderMidY")
_OPTIONAL_BASELINE_KEYS = ("eyeRollDeg", "shoulderTiltDeg")


def _finite_number(v: object) -> bool:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return math.isfinite(v)
    except OverflowError:  # an int too large for a float
        return False


def valid_baselines(baselines: Dict) -> Dict:
    """Only the posture modes whose stored baseline is usable; a damaged mode
    reads as uncalibrated (and gets recalibrated) instead of breaking the
    worker."""
    out = {}
    for mode in ("seated", "standing"):
        b = baselines.get(mode)
        if (
            isinstance(b, dict)
            and all(_finite_number(b.get(k)) for k in _BASELINE_KEYS)
            and all(_finite_number(b[k]) for k in _OPTIONAL_BASELINE_KEYS if k in b)
        ):
            out[mode] = b
    # Earlier calibrations (saved setups): checked entry by entry in the QML
    # model (PostureModel.validSetupHistory); only the container is checked here.
    if isinstance(baselines.get("setupHistory"), dict):
        out["setupHistory"] = baselines["setupHistory"]
    return out


def _read_settings(path: str) -> "tuple[str, object]":
    """read_json_checked, plus: a non-boolean "enabled" (the camera opt-out)
    makes the file corrupt rather than letting it be coerced."""
    status, data = store.read_json_checked(path)
    if status == "ok" and "enabled" in data and not isinstance(data["enabled"], bool):
        return "corrupt", None
    return status, data


def worker_command() -> List[str]:
    """argv for the posture worker: the frozen app re-executes itself."""
    model = paths.model_path()
    if paths.is_frozen():
        return [sys.executable, "--worker", "--model", model]
    python = sys.executable
    if sys.platform == "win32":
        # pythonw.exe: no console window flashing up for the worker.
        candidate = os.path.join(os.path.dirname(python), "pythonw.exe")
        if os.path.isfile(candidate):
            python = candidate
    return [python, "-u", paths.worker_script(), "--model", model]


def _kill_tree(proc: QProcess) -> None:
    """Kill the worker and its descendants.

    On Windows a venv's pythonw.exe is a redirector that runs the real
    interpreter as a child; QProcess.kill() would only end the redirector
    and could leave the detector holding the camera.
    """
    pid = int(proc.processId() or 0)
    if sys.platform == "win32" and pid > 0:
        try:
            # Absolute path: a bare name could resolve from the current directory.
            taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
            subprocess.run(
                [taskkill, "/T", "/F", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError):
            pass
    proc.kill()


class WorkerProcess(QObject):
    """The posture worker child process, line-oriented."""

    lineRead = Signal(str)
    exited = Signal(int)
    runningChanged = Signal()

    def __init__(self, argv: List[str], stderr_path: Optional[str] = None, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._argv = list(argv)
        self._stderr_path = stderr_path
        self._proc: Optional[QProcess] = None
        self._buf = bytearray()
        self._kill_timer = QTimer(self)
        self._kill_timer.setSingleShot(True)
        self._kill_timer.timeout.connect(self._force_kill)

    def _get_running(self) -> bool:
        return self._proc is not None

    running = Property(bool, _get_running, notify=runningChanged)

    @Slot()
    def start(self) -> None:
        if self._proc is not None:
            return
        proc = QProcess(self)
        proc.setProgram(self._argv[0])
        proc.setArguments(self._argv[1:])
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONUNBUFFERED", "1")
        env.insert("PYTHONIOENCODING", "utf-8")
        # Lets the worker tell its own host apart from other camera users.
        env.insert("BETTER_POSTURE_HOST_PID", str(os.getpid()))
        proc.setProcessEnvironment(env)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        if self._stderr_path:
            try:
                store.ensure_private_dir(os.path.dirname(self._stderr_path))
                # Create owner-only before Qt opens it (Qt would use the umask).
                os.close(os.open(self._stderr_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
                if sys.platform != "win32":
                    os.chmod(self._stderr_path, 0o600)
                proc.setStandardErrorFile(self._stderr_path, QIODevice.OpenModeFlag.Truncate)
            except OSError:
                proc.setStandardErrorFile(QProcess.nullDevice())
        else:
            proc.setStandardErrorFile(QProcess.nullDevice())
        proc.readyReadStandardOutput.connect(self._on_stdout)
        proc.finished.connect(self._on_finished)
        proc.errorOccurred.connect(self._on_error)
        self._proc = proc
        self._buf.clear()
        self.runningChanged.emit()
        proc.start()

    @Slot(str)
    def write(self, line: str) -> None:
        if self._proc is not None and self._proc.state() == QProcess.ProcessState.Running:
            self._proc.write(line.encode("utf-8"))

    @Slot()
    def stop(self) -> None:
        """Ask the worker to quit (stdin EOF); kill it if it lingers."""
        if self._proc is None:
            return
        self._proc.closeWriteChannel()
        self._kill_timer.start(2000)

    @Slot()
    def stopNow(self) -> None:
        """Blocking stop for application shutdown."""
        proc = self._proc
        if proc is None:
            return
        proc.closeWriteChannel()
        if not proc.waitForFinished(1500):
            _kill_tree(proc)
            proc.waitForFinished(1000)

    def _force_kill(self) -> None:
        if self._proc is not None:
            _kill_tree(self._proc)

    def _on_stdout(self) -> None:
        proc = self._proc
        if proc is None:
            return
        self._buf.extend(bytes(proc.readAllStandardOutput()))
        while True:
            idx = self._buf.find(b"\n")
            if idx < 0:
                break
            raw = bytes(self._buf[:idx])
            del self._buf[: idx + 1]
            self.lineRead.emit(raw.decode("utf-8", errors="replace").rstrip("\r"))
        if len(self._buf) > 8 << 20:  # a runaway line; drop it
            self._buf.clear()

    def _finish(self, code: int) -> None:
        proc = self._proc
        if proc is None:
            return
        self._kill_timer.stop()
        self._proc = None
        proc.deleteLater()
        self.runningChanged.emit()
        self.exited.emit(code)

    def _on_finished(self, exit_code: int, status: QProcess.ExitStatus) -> None:
        self._finish(exit_code if status == QProcess.ExitStatus.NormalExit else -1)

    def _on_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._finish(127)


class ContextProbe(QObject):
    """Win32 context checks, in the line format Service.qml parses.

    request() runs them on a background thread so a stalled Win32 query can
    never block the tray, the CLI or worker I/O. The lock result
    (lockReady, camera gating) is delivered before the slower,
    reminder-only fullscreen/recording checks run (contextReady). A probe
    that never answers leaves the capture lease to expire: fail closed.
    Each lockReady carries the id request() returned, so a late answer from
    an abandoned run can't be taken for the current one.
    """

    lockReady = Signal(int, str)
    contextReady = Signal(str)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._busy = False
        self._busy_lock = threading.Lock()
        self._next_id = 0
        # A failed recorder scan keeps the last known answer (so suppression
        # is not lifted mid-recording by one bad poll).
        self._last_recording = False

    @Slot(bool, result=int)
    def request(self, check_recording: bool) -> int:
        """Start a probe and return its id (> 0); 0 if the previous one is still running."""
        with self._busy_lock:
            if self._busy:
                return 0
            self._busy = True
            self._next_id = self._next_id % 2_000_000_000 + 1
            probe_id = self._next_id
        threading.Thread(target=self._run, args=(probe_id, bool(check_recording)), daemon=True,
                         name="context-probe").start()
        return probe_id

    @Slot(result=bool)
    def busy(self) -> bool:
        with self._busy_lock:
            return self._busy

    def _run(self, probe_id: int, check_recording: bool) -> None:
        try:
            try:
                line = self.lockLine()
            except Exception:
                line = "LOCK FAIL"
            self.lockReady.emit(probe_id, line)
            try:
                ctx = self.contextLine(check_recording)
            except Exception:
                ctx = ""
            self.contextReady.emit(ctx)
        finally:
            with self._busy_lock:
                self._busy = False

    @Slot(result=str)
    def lockLine(self) -> str:
        observed = int(time.time() * 1000)  # taken before the query, like the Linux probe
        locked = platform_win.lock_state()
        return "LOCK FAIL" if locked is None else "LOCK %d %d" % (1 if locked else 0, observed)

    @Slot(bool, result=str)
    def contextLine(self, check_recording: bool) -> str:
        fullscreen = platform_win.fullscreen_active()
        if check_recording:
            recording = platform_win.recording_active()
            if recording is None:
                recording = self._last_recording
            self._last_recording = recording
        else:
            recording = False
        return "CTX %d %d" % (1 if fullscreen else 0, 1 if recording else 0)

    @Slot(result=float)
    def idleSeconds(self) -> float:
        v = platform_win.idle_seconds()
        return -1.0 if v is None else float(v)
