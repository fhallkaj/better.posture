"""Loads the real windows/qml/Service.qml headless with a fake worker.

Covers the Windows-specific wiring around the shared logic: worker
lifecycle, capture gating from the Win32 context probe, persistence through
host, and tray/CLI commands.
"""

import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

import _util

GOOD_BASELINE = {"shoulderWidth": 0.3, "headToShoulderRatio": 0.5, "neckLengthNorm": 0.4, "noseY": 0.3, "shoulderMidY": 0.5}

if _util.HAVE_QT:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import (
        Property,
        QCoreApplication,
        QEvent,
        QEventLoop,
        QObject,
        QTimer,
        QUrl,
        Signal,
        Slot,
        qInstallMessageHandler,
    )
    from PySide6.QtQml import QQmlApplicationEngine

    from better_posture_win import paths, platform_win
    from better_posture_win.backend import ContextProbe, Host

    class FakeWorker(QObject):
        lineRead = Signal(str)
        exited = Signal(int)
        runningChanged = Signal()

        def __init__(self):
            super().__init__()
            self._running = False
            self.starts = 0
            self.sent = []

        def _get_running(self):
            return self._running

        running = Property(bool, _get_running, notify=runningChanged)

        @Slot()
        def start(self):
            self.starts += 1
            self._running = True
            self.runningChanged.emit()

        @Slot(str)
        def write(self, line):
            self.sent.append(json.loads(line))

        @Slot()
        def stop(self):
            self.crash(0)

        def crash(self, code):
            self._running = False
            self.runningChanged.emit()
            self.exited.emit(code)

        def emit_msg(self, msg):
            self.lineRead.emit(json.dumps(msg))

        def last(self, cmd):
            for m in reversed(self.sent):
                if m.get("cmd") == cmd:
                    return m
            return None


@unittest.skipUnless(_util.HAVE_QT, "PySide6 not installed")
class ServiceQmlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _util.qt_app()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        state = os.path.join(self.tmp.name, "state")
        config = os.path.join(self.tmp.name, "config")
        # Never touch the user's real data (on Windows: %LOCALAPPDATA%, %APPDATA%),
        # and don't depend on the real desktop: sensors are stubbed, while the
        # real ContextProbe -> Service.qml wiring is exercised.
        self.locked = False
        for patcher in (
            mock.patch.object(paths, "state_dir", return_value=state),
            mock.patch.object(paths, "config_dir", return_value=config),
            mock.patch.object(platform_win, "lock_state", side_effect=lambda: self.locked),
            mock.patch.object(platform_win, "idle_seconds", return_value=0.0),
            mock.patch.object(platform_win, "fullscreen_active", return_value=False),
            mock.patch.object(platform_win, "recording_active", return_value=False),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        self.qml_messages = []

        def handler(mode, context, message):
            self.qml_messages.append(message)

        qInstallMessageHandler(handler)
        self.addCleanup(qInstallMessageHandler, None)

        self.host = Host()
        self.worker = FakeWorker()
        self.context = ContextProbe()

    def load(self):
        self.engine = QQmlApplicationEngine()
        ctx = self.engine.rootContext()
        ctx.setContextProperty("host", self.host)
        ctx.setContextProperty("worker", self.worker)
        ctx.setContextProperty("context", self.context)
        self.engine.load(QUrl.fromLocalFile(os.path.join(paths.qml_dir(), "Service.qml")))
        roots = self.engine.rootObjects()
        self.assertTrue(roots, "Service.qml failed to load: %s" % self.qml_messages)
        self.root = roots[0]
        self.addCleanup(self.destroy_engine)
        self.spin(50)
        return self.root

    def destroy_engine(self):
        # Before the context objects go away, so no binding sees them as null.
        if getattr(self, "engine", None) is None:
            return
        self.root = None
        self.engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.engine = None

    def spin(self, ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def command(self, cmd, arg=""):
        out = []
        self.host.dispatch(cmd, arg, out.append)
        return out[0]

    def probe(self):
        """Run one context probe (background thread) and deliver its results."""
        self.root.startContextProbe()
        deadline = time.monotonic() + 5
        while self.context.busy() and time.monotonic() < deadline:
            self.spin(5)
        self.spin(20)

    def ready(self):
        self.worker.emit_msg({"type": "ready", "cameras": [{"device": "dshow:0", "name": "Cam"}], "model": "m"})

    # ---- tests

    def test_loads_cleanly_and_starts_worker(self):
        self.load()
        errors = [m for m in self.qml_messages if "rror" in m or "TypeError" in m or "ReferenceError" in m]
        self.assertEqual(errors, [])
        self.assertEqual(self.worker.starts, 1)

    def test_unlocked_probe_grants_capture_lease(self):
        self.load()
        self.ready()
        self.probe()
        cfg = self.worker.last("configure")
        self.assertIsNotNone(cfg)
        self.assertIs(cfg["captureAllowed"], True)
        self.assertGreater(cfg["captureUntilMs"], time.time() * 1000)
        self.assertIsNotNone(self.worker.last("renew_capture"))

    def test_unknown_lock_state_fails_closed(self):
        self.locked = None
        self.load()
        self.ready()
        self.probe()
        cfg = self.worker.last("configure")
        self.assertIs(cfg["captureAllowed"], False)
        self.assertEqual(self.root.property("effectiveStatus"), "contextUnknown")

    def test_lock_is_applied_before_the_slow_checks(self):
        self.load()
        self.ready()
        self.probe()
        seen = []

        def recording_check():  # runs on the probe thread
            # The UI thread is free meanwhile, so the revocation lands while
            # this slow check is still running.
            deadline = time.monotonic() + 3
            while self.worker.last("configure")["captureAllowed"] and time.monotonic() < deadline:
                time.sleep(0.01)
            seen.append(self.worker.last("configure")["captureAllowed"])
            return False

        self.locked = True
        with mock.patch.object(platform_win, "recording_active", side_effect=recording_check):
            self.probe()
        self.assertEqual(seen, [False])  # revocation already sent when the scan runs

    def test_locking_revokes_capture(self):
        self.load()
        self.ready()
        self.probe()
        self.assertIs(self.worker.last("configure")["captureAllowed"], True)
        self.locked = True
        self.probe()
        cfg = self.worker.last("configure")
        self.assertIs(cfg["captureAllowed"], False)
        self.assertEqual(self.root.property("effectiveStatus"), "locked")

    def test_quick_calibrate_uses_the_requested_mode(self):
        self.load()
        self.ready()
        self.probe()
        self.worker.emit_msg({"type": "status", "status": "running"})
        self.assertEqual(self.command("quickCalibrate", "standing"), "quickCalibrating:standing")
        self.assertEqual(self.worker.last("start_calibration")["mode"], "standing")
        self.assertTrue(self.command("quickCalibrate", "seated").startswith("rejected:"))  # one at a time
        self.assertTrue(self.command("quickCalibrate", "standng").startswith("error"))

    def test_quick_calibrate_outcome_is_reported_to_the_user(self):
        notices = []
        self.host.attach_notice_receiver(lambda ok, msg: notices.append((ok, msg)))
        self.load()
        self.ready()
        self.probe()
        self.worker.emit_msg({"type": "status", "status": "running"})
        def last_calibration():
            return json.loads(self.command("status"))["context"]["lastCalibration"]

        overlay = self.root.findChild(QObject, "wakeOverlay")
        self.command("quickCalibrate", "seated")
        self.assertEqual(last_calibration()["state"], "capturing")
        self.assertEqual((overlay.property("opened"), overlay.property("stage")), (True, "capturing"))
        self.worker.emit_msg({"type": "calibration_failed", "captureId": self.root.property("_calibrationId"), "mode": "seated", "reason": "Not enough clear frames"})
        self.assertEqual((overlay.property("stage"), overlay.property("statusMessage")), ("error", "Not enough clear frames"))
        self.assertEqual((last_calibration()["state"], last_calibration()["message"]), ("failed", "Not enough clear frames"))
        self.command("quickCalibrate", "seated")
        self.worker.emit_msg({"type": "calibration_saved", "captureId": self.root.property("_calibrationId"), "mode": "seated", "baseline": GOOD_BASELINE, "warnings": []})
        self.spin(20)
        self.assertEqual(overlay.property("stage"), "saved")
        self.assertEqual((last_calibration()["state"], last_calibration()["mode"]), ("saved", "seated"))
        self.assertEqual(notices, [])  # shown on the overlay, not as tray balloons

    def test_reminders_show_the_break_pill(self):
        self.load()
        self.probe()
        self.worker.emit_msg({"type": "status", "status": "running"})
        self.root.triggerPill({"type": "pill", "kind": "hydration", "durationSec": 6})
        pill = self.root.findChild(QObject, "breakPill")
        self.assertIs(pill.property("opened"), True)
        self.assertEqual((pill.property("kind"), pill.property("remainingSeconds")), ("hydration", 6))
        self.command("pause")
        pill.dismiss()
        self.root.triggerPill({"type": "pill", "kind": "eye", "durationSec": 20})
        self.assertIs(pill.property("opened"), False)  # suppressed while paused

    def test_resume_reports_the_effective_status(self):
        self.locked = True
        self.load()
        self.probe()
        self.assertEqual(self.command("resume"), "locked")

    def test_idle_session_is_known_before_the_worker_starts(self):
        with mock.patch.object(platform_win, "idle_seconds", return_value=10_000.0):
            self.load()
        self.assertIs(self.root.property("isUserIdle"), True)

    def test_wake_prompt_reaches_the_user(self):
        notices = []
        self.host.attach_notice_receiver(lambda ok, msg: notices.append(msg))
        self.load()
        self.root.findChild  # noqa: B018 (root exists)
        self.root.setProperty("pendingWakePrompt", True)
        self.root.setProperty("baselines", {"seated": GOOD_BASELINE})
        self.probe()
        self.ready()
        now = time.time()
        self.worker.emit_msg({"type": "status", "status": "running"})
        self.worker.emit_msg({"type": "frame", "ts": now, "sentAt": now, "present": True, "framingOk": True,
                              "mode": "seated", "calibrated": True})
        self.root.maybeShowWakePrompt()
        overlay = self.root.findChild(QObject, "wakeOverlay")
        self.assertEqual((overlay.property("opened"), overlay.property("stage"), overlay.property("reason")),
                         (True, "prompt", "wake"))
        self.assertEqual(notices, [])

    def test_stretch_rejected_while_suppressed(self):
        self.load()
        self.command("pause")
        self.assertTrue(self.command("stretch").startswith("rejected:"))

    def test_quick_calibrate_rejected_when_detector_not_ready(self):
        self.load()
        self.assertTrue(self.command("quickCalibrate").startswith("rejected:"))

    def test_ui_commands(self):
        self.load()
        dashboard = self.root.findChild(QObject, "dashboard")
        self.assertIsNotNone(dashboard)
        self.assertEqual(self.command("show"), "shown")
        self.assertIs(dashboard.property("visible"), True)
        self.assertEqual(self.command("calibrate", "standing"), "calibrating:standing")
        self.assertIs(self.root.property("calibrationOpen"), True)
        self.assertEqual(self.root.property("calibrationMode"), "standing")
        self.assertTrue(self.command("calibrate", "lying").startswith("error"))
        # Hiding the dashboard ends calibration, as closing the Omarchy panel does.
        dashboard.setProperty("visible", False)
        self.spin(10)
        self.assertIs(self.root.property("calibrationOpen"), False)
        self.assertEqual(self.command("testGlow", "red"), "testing:red")
        glow = self.root.findChild(QObject, "edgeGlow")
        self.assertEqual(glow.property("glowMode"), "red")
        self.assertIs(glow.property("active"), True)
        self.assertEqual(self.command("testGlow", "bogus"), "testing:amber")
        self.assertEqual(self.command("testWakePrompt"), "ok")
        self.assertIs(self.root.findChild(QObject, "wakeOverlay").property("opened"), True)
        self.probe()
        self.assertEqual(self.command("testEye"), "ok")
        pill = self.root.findChild(QObject, "breakPill")
        self.assertEqual(pill.property("kind"), "eye")
        self.command("pause")  # suppression starts: the reminder goes away
        self.assertIs(pill.property("opened"), False)

    def windows_named(self, name):
        from PySide6.QtGui import QGuiApplication

        return [w for w in QGuiApplication.topLevelWindows() if w.objectName() == name]

    def test_install_command_targets_the_worker_interpreter(self):
        import sys

        self.assertIn(sys.executable, self.host.installCommand())
        with mock.patch.object(paths, "is_frozen", return_value=True):
            self.assertEqual(self.host.installCommand(), "")
        with mock.patch.object(sys, "executable", r"C:\Users\A&B's $x\python.exe"):
            self.assertTrue(self.host.installCommand().startswith("& 'C:\\Users\\A&B''s $x\\python.exe' -m pip"))

    def test_overlay_windows_really_appear(self):
        self.load()
        self.probe()
        self.worker.emit_msg({"type": "status", "status": "running"})
        self.root.triggerPill({"type": "pill", "kind": "eye", "durationSec": 20})
        self.command("testWakePrompt")
        self.command("testGlow", "amber")
        self.spin(50)
        for name, count in (("pillWindow", 1), ("wakeWindow", 1), ("glowEdge", 4)):
            shown = [w for w in self.windows_named(name) if w.isVisible()]
            self.assertEqual(len(shown), count, name)
            for w in shown:
                self.assertGreater(w.width() * w.height(), 0, name)
        # Reminder and glow windows never take focus or (glow) mouse input.
        from PySide6.QtCore import Qt

        for w in self.windows_named("glowEdge"):
            self.assertTrue(w.flags() & Qt.WindowType.WindowTransparentForInput)
            self.assertTrue(w.flags() & Qt.WindowType.WindowDoesNotAcceptFocus)
        self.assertTrue(self.windows_named("pillWindow")[0].flags() & Qt.WindowType.WindowDoesNotAcceptFocus)

    def test_pause_or_snooze_ends_guided_calibration(self):
        self.load()
        self.ready()
        self.probe()
        for cmd, arg in (("pause", ""), ("toggle", ""), ("snooze", "15"), ("snooze", "tomorrow")):
            self.command("resume")
            self.assertTrue(self.command("calibrate").startswith("calibrating:"))
            self.command(cmd, arg)
            self.assertIs(self.root.property("calibrationOpen"), False, cmd + arg)
            self.assertIs(self.worker.last("set_preview")["enabled"], False, cmd + arg)
            self.assertIs(self.worker.last("configure")["paused"], True, cmd + arg)

    def test_guided_calibration_does_not_switch_a_running_capture(self):
        self.load()
        self.ready()
        self.probe()
        self.worker.emit_msg({"type": "status", "status": "running"})
        self.command("calibrate", "seated")
        self.root.startCalibrationCapture("seated")
        self.assertTrue(self.command("calibrate", "standing").startswith("rejected:"))
        self.assertEqual(self.root.property("calibrationMode"), "seated")

    def test_quick_capture_cannot_replace_a_running_or_guided_one(self):
        self.load()
        self.ready()
        self.probe()
        self.worker.emit_msg({"type": "status", "status": "running"})
        overlay = self.root.findChild(QObject, "wakeOverlay")
        self.command("quickCalibrate", "seated")
        self.assertTrue(self.command("testWakePrompt").startswith("rejected:"))
        self.assertTrue(self.command("quickCalibrate", "seated").startswith("rejected:"))
        overlay.startQuickCapture("")  # e.g. a stale prompt button
        self.assertIs(self.root.property("calibrationRunning"), True)  # still the first capture
        self.assertEqual(overlay.property("stage"), "capturing")
        self.worker.emit_msg({"type": "calibration_failed", "captureId": self.root.property("_calibrationId"), "mode": "seated", "reason": "x"})
        self.command("calibrate", "seated")
        self.assertTrue(self.command("quickCalibrate", "seated").startswith("rejected:"))  # guided session open

    def test_glow_follows_screen_changes(self):
        self.load()
        self.command("testGlow", "red")
        glow = self.root.findChild(QObject, "edgeGlow")
        real = self.host.screenGeometry(False)
        glow.setProperty("geo", {"x": 0, "y": 0, "width": 10, "height": 10})  # stale rectangle
        self.host.screenChanged.emit()
        self.spin(10)
        geo = glow.property("geo")
        geo = geo.toVariant() if hasattr(geo, "toVariant") else geo
        self.assertEqual(geo["width"], real["width"])

    def test_dashboard_hides_after_calibration_ends_without_focus(self):
        self.load()
        dashboard = self.root.findChild(QObject, "dashboard")
        self.command("calibrate")
        self.assertIs(dashboard.property("visible"), True)
        self.assertIs(dashboard.isActive(), False)  # offscreen: never focused
        self.root.closeCalibration()
        self.spin(10)
        self.assertIs(dashboard.property("visible"), False)

    def test_dashboard_status_uses_the_service_label(self):
        self.load()
        self.command("show")
        label = self.root.findChild(QObject, "dashboardStatus")
        self.assertEqual(label.property("text"), self.root.property("statusLabel"))
        self.assertNotIn("state.", label.property("text"))

    def test_late_messages_of_a_cancelled_capture_are_ignored(self):
        self.load()
        self.ready()
        self.probe()
        self.worker.emit_msg({"type": "status", "status": "running"})
        self.command("calibrate", "seated")
        self.root.startCalibrationCapture("seated")
        self.command("pause")  # cancels the capture
        now = time.time()
        self.worker.emit_msg({"type": "calibration_started", "captureId": self.root.property("_calibrationId"), "mode": "seated", "durationSec": 3})
        self.worker.emit_msg({"type": "frame", "ts": now, "sentAt": now, "present": True, "framingOk": True,
                              "mode": "seated", "calibrated": False, "calibrating": {"remainingSec": 2, "samples": 3,
                                                                          "captureId": self.root.property("_calibrationId")}})
        self.worker.emit_msg({"type": "calibration_saved", "captureId": self.root.property("_calibrationId"), "mode": "seated", "baseline": GOOD_BASELINE, "warnings": []})
        self.spin(20)
        self.assertIs(self.root.property("calibrationRunning"), False)
        self.assertIs(self.root.property("hasSeatedBaseline"), False)  # not committed
        self.command("resume")
        self.assertTrue(self.command("calibrate", "seated").startswith("calibrating:"))  # not blocked

    def test_result_of_a_cancelled_capture_is_not_taken_for_the_next(self):
        self.load()
        self.ready()
        self.probe()
        self.worker.emit_msg({"type": "status", "status": "running"})
        self.command("calibrate", "seated")
        self.root.startCalibrationCapture("seated")
        first = self.root.property("_calibrationId")
        self.root.closeCalibration()  # cancel A
        self.command("calibrate", "standing")
        self.root.startCalibrationCapture("standing")  # B
        self.worker.emit_msg({"type": "calibration_saved", "captureId": first, "mode": "seated",
                              "baseline": GOOD_BASELINE, "warnings": []})
        self.spin(20)
        self.assertIs(self.root.property("hasSeatedBaseline"), False)  # A's late result ignored
        self.assertIs(self.root.property("calibrationRunning"), True)  # B still running
        self.worker.emit_msg({"type": "calibration_saved", "captureId": self.root.property("_calibrationId"),
                              "mode": "standing", "baseline": GOOD_BASELINE, "warnings": []})
        self.spin(20)
        self.assertIs(self.root.property("hasStandingBaseline"), True)

    def test_preference_changes_do_not_replace_unreadable_settings(self):
        path = os.path.join(paths.config_dir(), "settings.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write("not json")
        self.load()
        self.root.updateSetting("sensitivity", "strict")
        with open(path) as fh:
            self.assertEqual(fh.read(), "not json")  # still paused on the next launch
        self.assertEqual(self.root.property("settings").toVariant()["sensitivity"], "strict")

    def test_reviewed_capture_keeps_its_mode(self):
        self.load()
        self.ready()
        self.probe()
        self.worker.emit_msg({"type": "status", "status": "running"})
        self.command("calibrate", "seated")
        self.root.startCalibrationCapture("seated")
        self.worker.emit_msg({"type": "calibration_saved", "captureId": self.root.property("_calibrationId"), "mode": "seated", "baseline": GOOD_BASELINE,
                              "warnings": [{"code": "headLow"}]})
        self.assertIsNotNone(self.root.property("pendingBaseline"))
        self.assertEqual(self.command("calibrate", "standing"), "calibrating:seated")  # reopening keeps the review
        self.assertIsNotNone(self.root.property("pendingBaseline"))
        self.assertEqual(self.root.property("calibrationMode"), "seated")
        self.root.closeCalibration()
        self.command("calibrate", "standing")  # a new session starts clean
        self.assertIsNone(self.root.property("pendingBaseline"))
        self.assertEqual(self.root.property("calibrationMode"), "standing")

    def test_open_windows_follow_screen_changes(self):
        self.load()
        self.command("show")
        self.command("testWakePrompt")
        dashboard = self.root.findChild(QObject, "dashboard")
        overlay = self.root.findChild(QObject, "wakeOverlay")
        stale = {"x": 0, "y": 0, "width": 10, "height": 10}
        dashboard.setProperty("area", stale)
        overlay.setProperty("area", stale)
        self.host.screenChanged.emit()
        self.spin(10)
        real = self.host.screenGeometry(True)
        for obj in (dashboard, overlay):
            area = obj.property("area")
            area = area.toVariant() if hasattr(area, "toVariant") else area
            self.assertEqual(area["width"], real["width"])

    def test_suppression_dismisses_an_unanswered_wake_prompt(self):
        self.load()
        overlay = self.root.findChild(QObject, "wakeOverlay")
        self.command("testWakePrompt")
        self.command("pause")
        self.assertIs(overlay.property("opened"), False)

    def test_wake_prompt_button_starts_a_quick_capture(self):
        self.load()
        self.ready()
        self.probe()
        self.worker.emit_msg({"type": "status", "status": "running"})
        overlay = self.root.findChild(QObject, "wakeOverlay")
        self.command("testWakePrompt")
        overlay.startQuickCapture("")
        self.assertEqual(overlay.property("stage"), "capturing")
        self.assertEqual(self.worker.last("start_calibration")["durationSec"], 2.0)

    def test_wake_prompt_asks_which_baseline_when_both_exist(self):
        self.load()
        self.ready()
        self.probe()
        self.worker.emit_msg({"type": "status", "status": "running"})
        overlay = self.root.findChild(QObject, "wakeOverlay")
        self.root.setProperty("baselines", {"seated": GOOD_BASELINE})
        self.assertIs(overlay.property("pickMode"), False)
        self.root.setProperty("baselines", {"seated": GOOD_BASELINE, "standing": GOOD_BASELINE})
        self.assertIs(overlay.property("pickMode"), True)
        self.assertEqual(self.root.property("postureMode"), "seated")
        self.command("testWakePrompt")
        self.spin(20)
        # Click the visible "Standing" button (Sitting is the active mode).
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtTest import QTest

        window = [w for w in self.windows_named("wakeWindow") if w.isVisible()][0]
        from PySide6.QtQuick import QQuickItem

        def find_item(item, name):
            if item.objectName() == name:
                return item
            for child in item.childItems():
                found = find_item(child, name)
                if found is not None:
                    return found
            return None

        top = window.findChild(QQuickItem)
        while top.parentItem() is not None:
            top = top.parentItem()
        button = find_item(top, "wakePick_standing")
        self.assertIsNotNone(button)
        self.assertTrue(button.isVisible())
        center = button.mapToScene(QPointF(button.width() / 2, button.height() / 2))
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(int(center.x()), int(center.y())))
        self.assertEqual(self.worker.last("start_calibration")["mode"], "standing")
        self.worker.emit_msg({"type": "calibration_saved", "captureId": self.root.property("_calibrationId"),
                              "mode": "standing", "baseline": GOOD_BASELINE, "warnings": []})
        self.spin(20)
        self.assertEqual(self.root.property("postureMode"), "standing")

    def test_wake_prompt_shows_a_rejected_capture(self):
        self.load()   # detector not ready: the capture is refused
        overlay = self.root.findChild(QObject, "wakeOverlay")
        self.command("testWakePrompt")
        overlay.startQuickCapture("")
        self.assertEqual(overlay.property("stage"), "error")
        self.assertNotEqual(overlay.property("statusMessage"), "")

    def test_status_and_pause_commands(self):
        self.load()
        self.ready()
        status = json.loads(self.command("status"))
        self.assertIn("status", status)
        self.assertEqual(status["context"]["workerStatus"], "starting")
        self.assertEqual(self.command("pause"), "paused")
        self.assertIs(self.worker.last("configure")["paused"], True)
        self.assertEqual(self.command("snooze", "tomorrow"), "snoozed:tomorrow")
        self.assertEqual(self.command("mode", "standing"), "standing")
        self.assertTrue(self.command("bogus").startswith("error"))
        for bad in ("standng", ""):
            self.assertTrue(self.command("mode", bad).startswith("error"), bad)
        self.assertEqual(self.root.property("postureMode"), "standing")
        for bad in ("1e309", "-5", "abc", "20000", "0.5"):
            self.assertTrue(self.command("snooze", bad).startswith("error"), bad)
        self.assertEqual(self.command("snooze"), "snoozed:15m")

    def test_saved_baseline_is_persisted(self):
        self.load()
        self.ready()
        self.root.setProperty("_calibrationRequested", True)  # a capture was started
        self.worker.emit_msg({"type": "calibration_saved", "captureId": self.root.property("_calibrationId"), "mode": "seated", "baseline": GOOD_BASELINE, "warnings": []})
        self.spin(20)
        path = os.path.join(paths.state_dir(), "baselines.json")
        with open(path) as fh:
            self.assertEqual(json.load(fh), {"seated": GOOD_BASELINE})
        self.assertIs(self.root.property("hasSeatedBaseline"), True)
        # ...and it survives a restart as a usable calibration.
        self.destroy_engine()
        self.load()
        self.assertIs(self.root.property("hasSeatedBaseline"), True)
        self.ready()
        self.probe()
        self.assertEqual(self.worker.last("configure")["baselines"], {"seated": GOOD_BASELINE})

    def test_persisted_state_and_settings_load_on_start(self):
        from better_posture_win import store

        store.write_json_atomic(os.path.join(paths.state_dir(), "baselines.json"), json.dumps({"seated": GOOD_BASELINE}))
        store.write_json_atomic(os.path.join(paths.config_dir(), "settings.json"), '{"sensitivity": "strict"}')
        self.load()
        self.assertIs(self.root.property("hasSeatedBaseline"), True)
        self.ready()
        self.assertEqual(self.worker.last("configure")["sensitivity"], "strict")

    def test_unreadable_stats_are_never_overwritten(self):
        from better_posture_win import store

        path = os.path.join(paths.state_dir(), "stats.json")
        store.write_json_atomic(path, '{"days": {"2026-01-01": {"seatedSec": 1}}}')
        real_checked = store.read_json_checked
        with mock.patch.object(store, "read_json_checked",
                               side_effect=lambda p: ("error", None) if p == path else real_checked(p)):
            self.load()
        self.root.saveStats()
        with open(path) as fh:
            self.assertIn("2026-01-01", fh.read())

    def test_one_undecodable_file_does_not_discard_the_other(self):
        from better_posture_win import store

        today = time.strftime("%Y-%m-%d")  # stats keep the last 7 days only
        store.write_json_atomic(os.path.join(paths.state_dir(), "stats.json"), json.dumps({"days": {today: {"seatedSec": 60}}}))
        with open(os.path.join(paths.state_dir(), "baselines.json"), "wb") as fh:
            fh.write(b"\xff\xfe garbage")
        self.load()
        self.root.saveStats()
        with open(os.path.join(paths.state_dir(), "stats.json")) as fh:
            self.assertIn(today, fh.read())
        self.assertTrue(os.path.exists(os.path.join(paths.state_dir(), "baselines.json.corrupt")))

    def test_corrupt_stats_are_set_aside(self):
        path = os.path.join(paths.state_dir(), "stats.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write("{truncated")
        self.load()
        self.assertTrue(os.path.exists(path + ".corrupt"))
        self.root.saveStats()
        self.assertTrue(os.path.exists(path))

    def test_unreadable_settings_start_paused_and_are_kept(self):
        from better_posture_win import store

        path = os.path.join(paths.config_dir(), "settings.json")
        store.write_json_atomic(path, '{"enabled": false}')
        notices = []
        self.host.attach_notice_receiver(lambda ok, msg: notices.append((ok, msg)))
        real_checked = store.read_json_checked
        with mock.patch.object(store, "read_json_checked",
                               side_effect=lambda p: ("error", None) if p == path else real_checked(p)):
            self.load()
        self.ready()
        self.probe()
        self.assertIs(self.worker.last("configure")["paused"], True)
        self.assertEqual(self.root.property("effectiveStatus"), "paused")
        self.assertFalse(notices[0][0])
        self.assertFalse(self.host.saveSettings('{"enabled": true}'))
        with open(path) as fh:
            self.assertIn("false", fh.read())

    def test_corrupt_settings_stay_paused_across_launches_until_resumed(self):
        path = os.path.join(paths.config_dir(), "settings.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write('{"enabled": fal')
        for _launch in range(2):
            self.load()
            self.assertEqual(self.root.property("effectiveStatus"), "paused")
            self.destroy_engine()
        self.assertTrue(os.path.exists(path + ".corrupt"))
        self.load()
        self.assertEqual(self.command("resume"), self.root.property("effectiveStatus"))
        with open(path) as fh:
            self.assertIn('"enabled"', fh.read())  # rewritten with valid settings
        self.destroy_engine()
        self.load()
        self.assertFalse(self.root.property("manualPaused"))

    def test_snooze_does_not_end_the_settings_recovery_pause(self):
        path = os.path.join(paths.config_dir(), "settings.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write("not json")
        self.load()
        self.ready()
        self.probe()
        self.command("snooze", "1")
        self.root.setProperty("snoozeUntilMs", 1)  # snooze expired
        self.spin(20)
        self.assertEqual(self.root.property("effectiveStatus"), "paused")
        self.assertIs(self.worker.last("configure")["paused"], True)
        self.command("toggle")  # explicit resume
        self.assertIs(self.worker.last("configure")["paused"], False)

    def test_non_boolean_enabled_is_treated_as_unreadable(self):
        from better_posture_win import store

        store.write_json_atomic(os.path.join(paths.config_dir(), "settings.json"), '{"enabled": "false"}')
        self.load()
        self.ready()
        self.probe()
        self.assertEqual(self.root.property("effectiveStatus"), "paused")
        self.assertIs(self.worker.last("configure")["paused"], True)

    def test_quick_calibration_rejected_while_settings_recovery_pending(self):
        path = os.path.join(paths.config_dir(), "settings.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write("not json")
        self.load()
        self.ready()
        self.probe()
        self.worker.emit_msg({"type": "status", "status": "running"})
        self.assertTrue(self.command("quickCalibrate").startswith("rejected:"))
        self.assertEqual(self.root.property("effectiveStatus"), "paused")

    def test_guided_calibration_rejected_while_settings_recovery_pending(self):
        path = os.path.join(paths.config_dir(), "settings.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write("not json")
        self.load()
        self.ready()
        self.probe()
        self.assertTrue(self.command("calibrate").startswith("rejected:"))
        self.assertNotEqual(self.root.openCalibration("seated"), "")  # dashboard button / shortcut
        self.assertIs(self.root.property("calibrationOpen"), False)
        self.assertIs(self.worker.last("configure")["paused"], True)
        self.assertEqual(self.root.property("effectiveStatus"), "paused")

    def test_failed_settings_save_is_reported(self):
        notices = []
        self.host.attach_notice_receiver(lambda ok, msg: notices.append(msg))
        self.load()
        self.host._write_blocked.add("settings")  # the next settings write fails
        self.root.updateSetting("sensitivity", "strict")
        self.assertTrue(any("could not be saved" in n for n in notices), notices)

    def test_resume_rereads_settings_once_readable_again(self):
        from better_posture_win import store

        path = os.path.join(paths.config_dir(), "settings.json")
        store.write_json_atomic(path, '{"enabled": true, "idlePauseSeconds": 777}')
        notices = []
        self.host.attach_notice_receiver(lambda ok, msg: notices.append(msg))
        real_checked = store.read_json_checked
        unreadable = [True]
        with mock.patch.object(store, "read_json_checked",
                               side_effect=lambda p: ("error", None) if (p == path and unreadable[0]) else real_checked(p)):
            self.load()
            self.ready()
            self.probe()
            # still unreadable: stays paused, CLI gets an error, user told why
            self.assertTrue(self.command("resume").startswith("error:"))
            self.assertTrue(self.command("toggle").startswith("error:"))
            self.assertEqual(self.root.property("effectiveStatus"), "paused")
            self.assertIn("still cannot be read", notices[-1])
            unreadable[0] = False
            self.command("resume")
        self.assertIs(self.worker.last("configure")["paused"], False)
        self.assertEqual(self.root.property("settings").toVariant().get("idlePauseSeconds"), 777)
        with open(path) as fh:
            self.assertIn("777", fh.read())

    def test_failed_stats_save_is_reported_once_and_fails_mark_break(self):
        notices = []
        self.host.attach_notice_receiver(lambda ok, msg: notices.append(msg))
        self.load()
        self.host._write_blocked.add("stats")  # every stats write now fails
        self.assertTrue(self.command("markBreak").startswith("error:"))
        self.root.saveStats()
        self.assertEqual(sum("could not be saved" in n for n in notices), 1)
        self.host._write_blocked.discard("stats")
        self.assertEqual(self.command("markBreak"), "ok")

    def test_snoozing_from_pause_never_unpauses_the_camera(self):
        self.load()
        self.ready()
        self.probe()
        self.command("pause")
        for arg in ("5", "tomorrow"):
            self.command("pause")
            before = len(self.worker.sent)
            self.command("snooze", arg)
            configs = [m for m in self.worker.sent[before:] if m.get("cmd") == "configure"]
            self.assertTrue(configs)
            self.assertTrue(all(c["paused"] for c in configs), configs)

    def test_startup_notices_wait_for_the_tray(self):
        path = os.path.join(paths.config_dir(), "settings.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write("not json")
        self.load()  # notice raised during load, before any receiver
        notices = []
        self.host.attach_notice_receiver(lambda ok, msg: notices.append(msg))
        self.assertEqual(len(notices), 1)
        self.assertIn("paused", notices[0])

    def test_missing_settings_use_defaults(self):
        self.load()
        self.ready()
        self.probe()
        self.assertIs(self.worker.last("configure")["paused"], False)

    def test_crashing_worker_is_restarted_with_backoff(self):
        self.load()
        self.ready()
        self.worker.crash(75)
        self.assertEqual(self.root.property("workerStatus"), "error")
        self.assertIn("retrying", self.root.property("workerDetail"))
        self.spin(2300)
        self.assertEqual(self.worker.starts, 2)

    def test_missing_dependencies_are_reported(self):
        self.load()
        self.worker.emit_msg({"type": "missing_deps", "missing": ["onnxruntime"]})
        self.assertEqual(self.root.property("effectiveStatus"), "missingDeps")
        self.assertEqual(self.root.property("statusLabel"), "Setup required")

    def test_reports_starting_until_the_detector_reports(self):
        from better_posture_win import store

        store.write_json_atomic(os.path.join(paths.state_dir(), "baselines.json"), json.dumps({"seated": GOOD_BASELINE}))
        self.load()
        self.ready()
        self.probe()
        self.assertEqual(self.root.property("effectiveStatus"), "starting")
        self.worker.emit_msg({"type": "status", "status": "running"})  # camera open, no frame yet
        self.assertEqual(self.root.property("effectiveStatus"), "starting")
        now = time.time()
        self.worker.emit_msg({"type": "frame", "ts": now, "sentAt": now, "present": True, "framingOk": True,
                              "mode": "seated", "calibrated": True})
        # Now the frame-derived posture stage is reported.
        self.assertEqual(self.root.property("effectiveStatus"), self.root.property("postureStage"))
        self.assertNotEqual(self.root.property("effectiveStatus"), "starting")
        # Frames stop: the posture expires instead of lingering.
        self.root.setProperty("_lastFrameMs", time.time() * 1000 - 60000)
        self.spin(1200)
        self.assertEqual(self.root.property("effectiveStatus"), "starting")

    def test_stale_frame_does_not_restore_monitoring(self):
        self.load()
        self.ready()
        self.worker.emit_msg({"type": "status", "status": "camera_busy", "detail": "Zoom"})
        old = time.time() - 30
        self.worker.emit_msg({"type": "frame", "ts": old, "sentAt": old, "present": True, "framingOk": True,
                              "mode": "seated", "calibrated": False})
        self.assertEqual(self.root.property("workerStatus"), "camera_busy")

    def test_calibration_rejected_while_detector_restarts(self):
        self.load()
        self.ready()
        self.probe()
        self.worker.emit_msg({"type": "status", "status": "running"})
        self.root.setProperty("_workerStopRequested", True)  # retry sent, exit not delivered yet
        self.assertTrue(self.command("quickCalibrate").startswith("rejected:"))

    def test_saved_calibration_clears_the_wake_prompt(self):
        self.load()
        self.assertIs(self.root.property("pendingWakePrompt"), True)
        self.ready()
        self.root.setProperty("_calibrationRequested", True)  # a capture was started
        self.worker.emit_msg({"type": "calibration_saved", "captureId": self.root.property("_calibrationId"), "mode": "seated", "baseline": GOOD_BASELINE, "warnings": []})
        self.spin(20)
        self.assertIs(self.root.property("pendingWakePrompt"), False)

    def test_worker_pause_is_not_reported_as_good_posture(self):
        from better_posture_win import store

        store.write_json_atomic(os.path.join(paths.state_dir(), "baselines.json"), json.dumps({"seated": GOOD_BASELINE}))
        self.load()
        self.ready()
        self.probe()
        self.worker.emit_msg({"type": "status", "status": "paused"})
        self.assertEqual(self.root.property("effectiveStatus"), "starting")

    def test_failed_idle_probe_keeps_an_idle_pause(self):
        from better_posture_win import platform_win

        with mock.patch.object(platform_win, "idle_seconds", return_value=3600):
            self.load()
            self.root.updateIdle()
        self.assertTrue(self.root.property("isUserIdle"))
        with mock.patch.object(platform_win, "idle_seconds", return_value=None):
            self.root.updateIdle()
        self.assertTrue(self.root.property("isUserIdle"))
        with mock.patch.object(platform_win, "idle_seconds", return_value=1):
            self.root.updateIdle()
        self.assertFalse(self.root.property("isUserIdle"))

    def test_missing_packages_are_reported(self):
        self.load()
        self.worker.emit_msg({"type": "missing_deps", "missing": ["onnxruntime"]})
        self.assertEqual(self.root.property("missingPackagesText"), "onnxruntime")
        status = json.loads(self.command("status"))
        self.assertEqual(status["context"]["missingPackages"], ["onnxruntime"])

    def test_stale_observation_stops_crediting_sitting_time(self):
        self.load()
        self.ready()
        self.probe()
        now = time.time()
        self.worker.emit_msg({"type": "status", "status": "running"})
        self.worker.emit_msg({"type": "frame", "ts": now, "sentAt": now, "present": True, "framingOk": True,
                              "mode": "seated", "calibrated": False})
        self.root.setProperty("_lastFrameMs", time.time() * 1000 - 60000)  # worker stalled a minute ago
        before = self.root.property("sittingStreakSec")
        self.spin(2300)
        self.assertEqual(self.root.property("sittingStreakSec"), before)

    def test_damaged_baseline_reads_as_uncalibrated(self):
        from better_posture_win import store

        store.write_json_atomic(os.path.join(paths.state_dir(), "baselines.json"),
                                json.dumps({"seated": dict(GOOD_BASELINE, eyeRollDeg=None), "standing": GOOD_BASELINE}))
        self.load()
        self.assertFalse(self.root.property("hasSeatedBaseline"))
        self.assertTrue(self.root.property("hasStandingBaseline"))

    def test_failed_recorder_scan_keeps_recording_suppression(self):
        self.load()
        self.assertTrue(self.root.property("settings").toVariant().get("suppressRecording"))  # default on
        answers = iter([True, None, False])
        with mock.patch.object(platform_win, "recording_active", side_effect=lambda: next(answers)):
            self.probe()
            self.assertTrue(self.root.property("isRecording"))
            self.probe()  # scan failed: still recording
            self.assertTrue(self.root.property("isRecording"))
            self.probe()  # successful scan, no recorder
            self.assertFalse(self.root.property("isRecording"))

    def test_stalled_probe_does_not_block_commands(self):
        self.load()
        self.ready()
        self.probe()
        release = threading.Event()
        with mock.patch.object(platform_win, "lock_state", side_effect=lambda: release.wait(5) and False):
            self.root.startContextProbe()
            started = time.monotonic()
            self.assertEqual(self.command("pause"), "paused")  # answered while the probe hangs
            self.assertLess(time.monotonic() - started, 1)
            release.set()
            while self.context.busy():
                self.spin(5)

    def test_hung_lock_probe_revokes_at_the_deadline(self):
        self.load()
        self.ready()
        self.probe()
        self.assertIs(self.worker.last("configure")["captureAllowed"], True)
        self.root.setProperty("contextProbeDeadlineMs", 300)
        release = threading.Event()
        with mock.patch.object(platform_win, "lock_state", side_effect=lambda: release.wait(5) and False):
            self.root.startContextProbe()
            self.spin(600)
            # Revoked before the 12 s staleness check or the lease could expire.
            self.assertIs(self.worker.last("configure")["captureAllowed"], False)
            self.assertEqual(self.root.property("effectiveStatus"), "contextUnknown")
            # A poll while the thread is still stuck grants nothing.
            self.root.startContextProbe()
            self.spin(20)
            self.assertIs(self.root.property("contextHealthy"), False)
            release.set()
            while self.context.busy():
                self.spin(5)
            self.spin(20)
        # The late "unlocked" answer of the abandoned run grants nothing.
        self.assertIs(self.root.property("contextHealthy"), False)
        self.probe()
        self.assertIs(self.worker.last("configure")["captureAllowed"], True)

    def test_slow_lock_answer_is_not_cut_off_by_the_next_poll(self):
        self.load()
        self.ready()
        self.probe()
        first = self.worker.last("renew_capture")["captureUntilMs"]
        before = len(self.worker.sent)

        def slow_lock():
            time.sleep(1.0)
            return False

        with mock.patch.object(platform_win, "lock_state", side_effect=slow_lock):
            self.root.startContextProbe()
            self.spin(300)
            self.root.startContextProbe()  # the next poll arrives mid-query
            while self.context.busy():
                self.spin(5)
            self.spin(20)
        self.assertIs(self.root.property("contextHealthy"), True)
        revoked = [m for m in self.worker.sent[before:] if m.get("cmd") == "configure" and not m["captureAllowed"]]
        self.assertEqual(revoked, [])
        # The slow answer itself was accepted: it renewed the lease.
        self.assertGreater(self.worker.last("renew_capture")["captureUntilMs"], first)

    def test_late_answer_of_an_abandoned_run_is_ignored(self):
        self.load()
        self.ready()
        self.probe()
        # The deadline already failed run 1; its answer arrives during run 2.
        self.root.setProperty("_contextProbeInFlight", True)
        self.root.setProperty("_contextProbeId", 2)
        self.root.setProperty("contextHealthy", False)
        late = "LOCK 0 %d" % int(time.time() * 1000)
        self.context.lockReady.emit(1, late)
        self.spin(10)
        self.assertIs(self.root.property("contextHealthy"), False)
        self.assertIs(self.root.property("_contextProbeInFlight"), True)  # run 2 still pending
        self.context.lockReady.emit(2, late)
        self.spin(10)
        self.assertIs(self.root.property("contextHealthy"), True)

    def test_slow_reminder_scan_does_not_revoke_capture(self):
        self.load()
        self.ready()
        self.probe()
        before = len(self.worker.sent)
        release = threading.Event()
        with mock.patch.object(platform_win, "recording_active", side_effect=lambda: release.wait(5) and False):
            self.root.startContextProbe()
            self.spin(100)  # lock result applied; recorder scan still running
            self.root.startContextProbe()  # poll while the probe thread is busy
            self.spin(20)
            self.assertIs(self.root.property("contextHealthy"), True)
            release.set()
            while self.context.busy():
                self.spin(5)
        revoked = [m for m in self.worker.sent[before:] if m.get("cmd") == "configure" and not m["captureAllowed"]]
        self.assertEqual(revoked, [])

    def test_only_a_strict_lock_line_grants_capture(self):
        self.load()
        self.ready()
        now = int(time.time() * 1000)
        for bad in ("LOCK 0 %d extra" % now, "LOCK 0 %d.5" % now, "LOCK 0 1e12", "LOCK FAIL", "",
                    "CTX 0 0", "LOCK 0 %d" % (now - 10000), "LOCK 1 %d" % (now - 10000), "LOCK 1"):
            self.probe()
            self.assertIs(self.root.property("contextHealthy"), True)
            with mock.patch.object(ContextProbe, "lockLine", return_value=bad):
                self.probe()
            self.assertIs(self.root.property("contextHealthy"), False, bad)
            self.assertEqual(self.root.property("effectiveStatus"), "contextUnknown", bad)
            self.assertIs(self.worker.last("configure")["captureAllowed"], False, bad)

    def test_overlay_results_cannot_grant_capture(self):
        self.locked = None
        self.load()
        self.ready()
        with mock.patch.object(ContextProbe, "contextLine", return_value="LOCK 0 %d" % int(time.time() * 1000)):
            self.probe()
        self.assertIs(self.root.property("contextHealthy"), False)
        self.assertIs(self.worker.last("configure")["captureAllowed"], False)

    def test_frames_drive_the_posture_state(self):
        self.load()
        self.ready()
        self.probe()
        now = time.time()
        self.worker.emit_msg({"type": "status", "status": "running", "device": "dshow:0"})
        self.worker.emit_msg({"type": "frame", "ts": now, "sentAt": now, "present": True, "framingOk": True,
                              "mode": "seated", "calibrated": False})
        self.assertEqual(self.root.property("workerStatus"), "running")
        self.assertIs(self.root.property("userPresent"), True)


if __name__ == "__main__":
    unittest.main()
