import os
import sys
import types
import unittest
from unittest import mock

TESTS_DIR = os.path.dirname(__file__)
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)
WORKER_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
if WORKER_DIR not in sys.path:
    sys.path.insert(0, WORKER_DIR)

import posture_worker


class WorkerCaptureGateTests(unittest.TestCase):
    def setUp(self):
        self.emitted = []
        patcher = mock.patch.object(posture_worker, "emit", side_effect=self.emitted.append)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.w = posture_worker.PostureWorker(model_path="unused.onnx")

    def configure(self, **kw):
        msg = {"cmd": "configure"}
        if kw.get("captureAllowed") is True and "captureUntilMs" not in kw:
            kw["captureUntilMs"] = posture_worker.time.time() * 1000.0 + 15000
        msg.update(kw)
        # Mirror production order: stdin thread notes it, then main loop applies.
        self.w._note_incoming(msg)
        self.w._handle_command(msg)

    def failures(self):
        return [m for m in self.emitted if m.get("type") == "calibration_failed"]

    def test_damaged_baselines_are_ignored(self):
        good = {"shoulderWidth": 0.3, "headToShoulderRatio": 0.5, "neckLengthNorm": 0.4, "noseY": 0.3, "shoulderMidY": 0.5}
        self.configure(baselines={
            "seated": {"shoulderWidth": 1},
            "standing": good,
            "lying": good,
        })
        self.assertEqual(self.w.baselines, {"standing": good})
        self.configure(baselines={"seated": dict(good, noseY="0.3"), "standing": dict(good, noseY=True)})
        self.assertEqual(self.w.baselines, {})
        self.configure(baselines={"seated": dict(good, noseY=10 ** 400), "standing": good})
        self.assertEqual(self.w.baselines, {"standing": good})
        self.configure(baselines={"seated": dict(good, eyeRollDeg=None), "standing": dict(good, shoulderTiltDeg=2.0)})
        self.assertEqual(self.w.baselines, {"standing": dict(good, shoulderTiltDeg=2.0)})

    def test_starts_paused_until_configured(self):
        self.assertFalse(self.w.capture_permitted())
        self.w._handle_command({"cmd": "set_preview", "enabled": True})
        self.assertFalse(self.w.capture_permitted())

    def test_configure_without_capture_allowed_stays_closed(self):
        self.configure(paused=False)
        self.assertFalse(self.w.capture_permitted())

    def test_capture_allowed_and_unpaused_permits(self):
        self.configure(paused=False, captureAllowed=True)
        self.assertTrue(self.w.capture_permitted())

    def _clocks(self, boot, wall_s):
        return (
            mock.patch.object(posture_worker, "boottime", return_value=boot),
            mock.patch.object(posture_worker.time, "time", return_value=wall_s),
        )

    def test_capture_lease_expires_without_renewal(self):
        a, b = self._clocks(100.0, 1000.0)
        with a, b:
            self.configure(paused=False, captureAllowed=True, captureUntilMs=1015000.0)
            self.assertTrue(self.w.capture_permitted())
        a, b = self._clocks(114.0, 1014.0)
        with a, b:
            self.assertTrue(self.w.capture_permitted())
            self.w._handle_command({"cmd": "renew_capture", "captureUntilMs": 1029000.0})
        a, b = self._clocks(128.0, 1028.0)
        with a, b:
            self.assertTrue(self.w.capture_permitted())
        a, b = self._clocks(130.0, 1030.0)
        with a, b:
            self.assertFalse(self.w.capture_permitted())

    def test_suspend_time_expires_lease(self):
        a, b = self._clocks(100.0, 1000.0)
        with a, b:
            self.configure(paused=False, captureAllowed=True, captureUntilMs=1015000.0)
            self.assertTrue(self.w.capture_permitted())
        # Boottime advanced 20s (suspend) while wall time is still inside the grant.
        a, b = self._clocks(120.0, 1005.0)
        with a, b:
            self.assertFalse(self.w.capture_permitted())

    def test_stale_or_missing_grant_rejected(self):
        a, b = self._clocks(100.0, 1000.0)
        with a, b:
            self.configure(paused=False, captureAllowed=True, captureUntilMs=999000.0)
            self.assertFalse(self.w.capture_permitted())
            self.configure(captureAllowed=False)
            self.w._handle_command({"cmd": "configure", "captureAllowed": True, "paused": False})
            self.assertFalse(self.w.capture_permitted())

    def test_revocation_clears_previous_grant(self):
        a, b = self._clocks(100.0, 1000.0)
        with a, b:
            self.configure(paused=False, captureAllowed=True, captureUntilMs=1015000.0)
            self.assertTrue(self.w.capture_permitted())
            self.configure(captureAllowed=False)
            self.configure(captureAllowed=True, captureUntilMs=999000.0)  # expired grant
            self.assertFalse(self.w.capture_permitted())
            missing = {"cmd": "configure", "captureAllowed": True}  # missing grant
            self.w._note_incoming(missing)
            self.w._handle_command(missing)
            self.assertFalse(self.w.capture_permitted())

    def test_renew_ignored_when_not_allowed(self):
        a, b = self._clocks(100.0, 1000.0)
        with a, b:
            self.configure(paused=False, captureAllowed=False)
            # A valid-looking renewal while revoked must not be stored for later.
            self.w._handle_command({"cmd": "renew_capture", "captureUntilMs": 1015000.0})
            self.w._handle_command({"cmd": "configure", "captureAllowed": True})
            self.assertFalse(self.w.capture_permitted())

    def test_malformed_capture_allowed_denies(self):
        for bad in ("false", "true", 1, None, [True]):
            self.configure(paused=False, captureAllowed=True)
            self.configure(captureAllowed=bad)
            self.assertFalse(self.w.capture_permitted(), repr(bad))

    def test_preview_cannot_override_hard_gate(self):
        self.configure(paused=True, captureAllowed=False)
        self.w._handle_command({"cmd": "set_preview", "enabled": True})
        self.assertFalse(self.w.capture_permitted())

    def test_preview_overrides_soft_pause_only(self):
        self.configure(paused=True, captureAllowed=True)
        self.assertFalse(self.w.capture_permitted())
        self.w._handle_command({"cmd": "set_preview", "enabled": True})
        self.assertTrue(self.w.capture_permitted())

    def test_start_calibration_rejected_when_gated(self):
        self.configure(paused=False, captureAllowed=False)
        self.w._handle_command({"cmd": "start_calibration", "mode": "seated"})
        self.assertIsNone(self.w.calibrating_mode)
        self.assertEqual(len(self.failures()), 1)

    def test_hard_pause_aborts_running_calibration_and_keeps_preview(self):
        self.configure(paused=False, captureAllowed=True)
        self.w._handle_command({"cmd": "start_calibration", "mode": "standing", "preview": True})
        self.assertEqual(self.w.calibrating_mode, "standing")
        self.configure(captureAllowed=False)
        self.assertIsNone(self.w.calibrating_mode)
        self.assertFalse(self.w.capture_permitted())
        self.assertEqual(self.failures()[-1]["mode"], "standing")
        self.assertTrue(self.w.preview_enabled)
        self.configure(captureAllowed=True)
        self.assertTrue(self.w.capture_permitted())

    def test_calibration_messages_carry_the_capture_id(self):
        self.configure(paused=False, captureAllowed=True)
        self.w._handle_command({"cmd": "start_calibration", "mode": "seated", "preview": True, "captureId": 7})
        started = [m for m in self.emitted if m.get("type") == "calibration_started"]
        self.assertEqual(started[-1]["captureId"], 7)
        self.w._abort_calibration("x")
        self.assertEqual(self.failures()[-1]["captureId"], 7)
        self.w._handle_command({"cmd": "start_calibration", "mode": "seated", "preview": True, "captureId": 8})
        self.w._handle_command({"cmd": "cancel_calibration"})
        self.assertIsNone(self.w.calibration_id)
        for bad in (True, "9", -1, 2.5):
            self.w._handle_command({"cmd": "start_calibration", "mode": "seated", "preview": True, "captureId": bad})
            self.assertIsNone(self.w.calibration_id, bad)
        self.configure(captureAllowed=False)
        self.w._handle_command({"cmd": "start_calibration", "mode": "seated", "captureId": 9})
        self.assertEqual(self.failures()[-1]["captureId"], 9)  # refused at start

    def test_headless_calibration_rejected_under_soft_pause(self):
        self.configure(paused=True, captureAllowed=True)
        self.w._handle_command({"cmd": "start_calibration", "mode": "seated", "preview": False})
        self.assertIsNone(self.w.calibrating_mode)
        self.assertEqual(len(self.failures()), 1)

    def test_calibration_deadline_fails_without_frames(self):
        self.configure(paused=False, captureAllowed=True)
        self.w._handle_command({"cmd": "start_calibration", "mode": "seated", "preview": True, "durationSec": 2})
        self.w._check_calibration_deadline()
        self.assertEqual(self.w.calibrating_mode, "seated")  # not yet expired
        self.w.calibration_deadline = posture_worker.time.monotonic() - 3.0
        self.w._check_calibration_deadline()
        self.assertIsNone(self.w.calibrating_mode)
        self.assertEqual(len(self.failures()), 1)

    def _run_watchdog(self, boot_values):
        exits = []
        it = iter(boot_values)
        last = [0.0]

        def fake_boot():
            try:
                last[0] = next(it)
            except StopIteration:
                self.w._watchdog_stop = True
            return last[0]

        def fake_exit(code):
            exits.append(code)
            self.w._watchdog_stop = True
            raise SystemExit

        self.w._watchdog_stop = False
        with mock.patch.object(posture_worker.os, "_exit", side_effect=fake_exit), \
             mock.patch.object(posture_worker, "boottime", side_effect=fake_boot), \
             mock.patch.object(posture_worker.time, "sleep"):
            try:
                self.w._watchdog_loop()
            except SystemExit:
                pass
        return exits

    def test_watchdog_kills_when_camera_held_past_lease(self):
        self.w.cap = object()          # holding the device (e.g. stuck in infer)
        exits = self._run_watchdog([10.0, 11.0, 12.0, 13.5, 14.0])
        self.assertEqual(exits, [75])

    def test_watchdog_tolerates_brief_expiry_and_idle(self):
        self.w.cap = None              # not holding the camera: never kill
        self.assertEqual(self._run_watchdog([10.0, 20.0, 30.0]), [])
        self.w.cap = object()          # holding, but within the grace period
        self.assertEqual(self._run_watchdog([10.0, 11.0, 12.0]), [])

    def test_watchdog_kills_stuck_driver_call(self):
        a, b = self._clocks(0.0, 1000.0)
        with a, b:
            self.configure(paused=False, captureAllowed=True, captureUntilMs=1010000.0)
        self.w.capture_deadline = 1e9  # lease valid on boottime
        self.w.capture_until_ms = 1e12
        self.w._acquiring_since = 0.0
        with mock.patch.object(posture_worker.time, "time", return_value=1000.0), \
             mock.patch.object(posture_worker.time, "monotonic", return_value=25.0):
            self.assertEqual(self._run_watchdog([1.0, 2.0]), [75])

    def test_watchdog_ignores_suspend_during_driver_call(self):
        # Boottime jumps (suspend) but monotonic shows the call is fresh.
        self.w.capture_deadline = 1e9
        self.w.capture_until_ms = 1e12
        self.w._acquiring_since = 100.0
        with mock.patch.object(posture_worker.time, "time", return_value=1000.0), \
             mock.patch.object(posture_worker.time, "monotonic", return_value=101.0):
            self.assertEqual(self._run_watchdog([1.0, 5000.0]), [])

    def test_future_dated_grant_rejected_and_deadline_capped(self):
        a, b = self._clocks(100.0, 1000.0)
        with a, b:
            self.configure(paused=False, captureAllowed=True, captureUntilMs=1000000.0 + 60000)
            self.assertFalse(self.w.capture_permitted())
            self.configure(captureAllowed=False)
            self.configure(captureAllowed=True, captureUntilMs=1000000.0 + 5000)
            self.assertTrue(self.w.capture_permitted())
            self.assertAlmostEqual(self.w.capture_deadline, 105.0)

    def test_watchdog_acts_on_pending_revocation(self):
        self.w.capture_deadline = 1e9      # lease still valid
        self.w.capture_until_ms = 1e12
        self.w.cap = object()
        self.w._note_incoming({"cmd": "configure", "captureAllowed": False})
        with mock.patch.object(posture_worker.time, "time", return_value=1000.0):
            exits = self._run_watchdog([10.0, 11.0, 12.0, 13.5, 14.0])
        self.assertEqual(exits, [75])

    def test_quit_stays_pending_until_release_returns(self):
        seen_pending = []

        class SlowCap:
            def release(inner):
                seen_pending.append(self.w._revocations_seen > self.w._revocations_applied)

        self.w.cap = SlowCap()
        quit_msg = {"cmd": "quit"}
        self.w._note_incoming(quit_msg)
        self.w._handle_command(quit_msg)
        self.assertEqual(seen_pending, [True])
        self.assertEqual(self.w._revocations_seen, self.w._revocations_applied)

    def test_watchdog_survives_quit_until_teardown(self):
        # quit flips running=False but a blocked release() must still be policed.
        self.w.cap = object()
        self.w.running = False
        exits = self._run_watchdog([10.0, 11.0, 12.0, 13.5, 14.0])
        self.assertEqual(exits, [75])

    def test_queued_revocation_blocks_capture_immediately(self):
        self.configure(paused=False, captureAllowed=True)
        self.assertTrue(self.w.capture_permitted())
        revoke = {"cmd": "configure", "captureAllowed": False}
        self.w._note_incoming(revoke)          # seen by stdin thread, still queued
        self.assertFalse(self.w.capture_permitted())
        self.w._handle_command(revoke)         # main loop applies it
        self.assertFalse(self.w.capture_permitted())
        grant = {"cmd": "configure", "captureAllowed": True,
                 "captureUntilMs": posture_worker.time.time() * 1000.0 + 15000}
        self.w._note_incoming(grant)
        self.w._handle_command(grant)
        self.assertTrue(self.w.capture_permitted())

    def test_gate_lost_aborts_calibration(self):
        self.configure(paused=False, captureAllowed=True)
        self.w._handle_command({"cmd": "start_calibration", "mode": "seated", "preview": True})
        self.w.calibration_samples = [{"x": 1}]
        self.w._gate_lost()
        self.assertIsNone(self.w.calibrating_mode)
        self.assertEqual(self.w.calibration_samples, [])
        self.assertEqual(len(self.failures()), 1)

    def test_new_denial_blocks_after_revoke_regrant_cycle(self):
        self.configure(paused=False, captureAllowed=True)
        self.configure(captureAllowed=False)
        self.configure(captureAllowed=True)
        self.assertTrue(self.w.capture_permitted())
        self.w._note_incoming({"cmd": "configure", "captureAllowed": False})
        self.assertFalse(self.w.capture_permitted())

    def test_renewal_after_lapse_aborts_calibration(self):
        a, b = self._clocks(100.0, 1000.0)
        with a, b:
            self.configure(paused=False, captureAllowed=True, captureUntilMs=1015000.0)
            self.w._handle_command({"cmd": "start_calibration", "mode": "seated", "preview": True})
        a, b = self._clocks(5000.0, 1100.0)   # resumed from suspend; lease lapsed
        with a, b:
            self.w._handle_command({"cmd": "renew_capture", "captureUntilMs": 1110000.0})
            self.assertIsNone(self.w.calibrating_mode)
            self.assertEqual(len(self.failures()), 1)
            self.assertTrue(self.w.capture_permitted())  # fresh lease is fine after abort

    def test_badly_framed_samples_do_not_build_baseline(self):
        self.configure(paused=False, captureAllowed=True)
        self.w._handle_command({"cmd": "start_calibration", "mode": "seated", "preview": True})
        import test_metrics
        feats = posture_worker.metrics.extract_features(test_metrics.make_keypoints())
        self.assertTrue(feats and feats.get("present"))
        bad = dict(feats, framingOk=False)
        for _ in range(8):
            self.w._collect_calibration_sample(bad, 1.0)
        self.w._finish_calibration()
        self.assertEqual(self.failures()[-1]["mode"], "seated")
        self.assertNotIn("seated", self.w.baselines)

    def test_warned_baseline_not_activated(self):
        self.configure(paused=False, captureAllowed=True)
        self.w.baselines = {"seated": {"marker": 1}}
        self.w._handle_command({"cmd": "start_calibration", "mode": "standing", "preview": True})
        self.w.calibration_samples = [{"present": True}] * 6
        with mock.patch.object(posture_worker.metrics, "build_baseline", return_value={"x": 1}), \
             mock.patch.object(posture_worker.metrics, "assess_baseline", return_value=[{"code": "headTilt", "value": 12}]):
            self.w._finish_calibration()
        saved = [m for m in self.emitted if m.get("type") == "calibration_saved"][-1]
        self.assertEqual(saved["warnings"][0]["code"], "headTilt")
        self.assertNotIn("standing", self.w.baselines)
        self.assertEqual(self.w.mode, "seated")

    def test_well_framed_samples_build_baseline(self):
        self.configure(paused=False, captureAllowed=True)
        self.w._handle_command({"cmd": "start_calibration", "mode": "seated", "preview": True})
        import test_metrics
        feats = posture_worker.metrics.extract_features(test_metrics.make_keypoints())
        good = dict(feats, framingOk=True)
        for _ in range(8):
            self.w._collect_calibration_sample(good, 1.0)
        self.w._finish_calibration()
        self.assertIn("seated", self.w.baselines)

    def test_soft_pause_aborts_running_calibration(self):
        self.configure(paused=False, captureAllowed=True)
        self.w._handle_command({"cmd": "start_calibration", "mode": "seated", "preview": False})
        self.configure(paused=True)
        self.assertIsNone(self.w.calibrating_mode)
        self.assertEqual(len(self.failures()), 1)



class WorkerStdioTests(unittest.TestCase):
    def test_exits_nonzero_without_a_protocol_channel(self):
        with mock.patch.object(posture_worker, "_configure_stdio"), \
             mock.patch.object(posture_worker.sys, "stdin", None), \
             mock.patch.object(posture_worker.sys, "argv", ["w", "--model", "m.onnx"]), \
             mock.patch.object(posture_worker, "PostureWorker") as worker:
            with self.assertRaises(SystemExit) as cm:
                posture_worker.main()
        self.assertEqual(cm.exception.code, 3)
        worker.assert_not_called()

    def test_output_only_commands_need_no_stdin(self):
        with mock.patch.object(posture_worker, "_configure_stdio"), \
             mock.patch.object(posture_worker.sys, "stdin", None), \
             mock.patch.object(posture_worker.sys, "argv", ["w", "--list-cameras"]), \
             mock.patch.object(posture_worker.camera, "list_cameras", return_value=[]), \
             mock.patch.object(posture_worker, "emit") as emitted:
            with self.assertRaises(SystemExit) as cm:
                posture_worker.main()
        self.assertEqual(cm.exception.code, 0)
        emitted.assert_called_once_with({"cameras": []})


class WorkerCameraOpenTests(unittest.TestCase):
    """The real _ensure_camera open path, with the backend faked."""

    def setUp(self):
        # No native OpenCV needed: _ensure_camera only uses capture constants.
        fake_cv2 = types.SimpleNamespace(
            CAP_PROP_FRAME_WIDTH=3, CAP_PROP_FRAME_HEIGHT=4, CAP_PROP_FPS=5, CAP_PROP_BUFFERSIZE=38
        )
        patcher = mock.patch.dict(sys.modules, {"cv2": fake_cv2})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_successful_open_configures_capture_and_reports_running(self):
        emitted = []
        cap = mock.Mock()
        cap.isOpened.return_value = True
        w = posture_worker.PostureWorker(model_path="unused.onnx")
        with mock.patch.object(posture_worker, "emit", side_effect=emitted.append), \
             mock.patch.object(posture_worker.camera, "resolve_camera_device", return_value="cam0"), \
             mock.patch.object(posture_worker.camera, "other_process_using_device", return_value=None), \
             mock.patch.object(posture_worker.camera, "open_capture", return_value=cap) as opener, \
             mock.patch.object(w, "capture_permitted", return_value=True):
            self.assertTrue(w._ensure_camera())
        opener.assert_called_once_with("cam0")
        self.assertIs(w.cap, cap)
        self.assertTrue(cap.set.called)
        self.assertIn({"type": "status", "status": "running", "device": "cam0"}, emitted)

    def test_periodic_busy_check_tells_backend_we_hold_the_camera(self):
        w = posture_worker.PostureWorker(model_path="unused.onnx")
        w.cap = mock.Mock()
        with mock.patch.object(posture_worker, "emit"), \
             mock.patch.object(posture_worker.camera, "resolve_camera_device", return_value="cam0"), \
             mock.patch.object(posture_worker.camera, "other_process_using_device", return_value=None) as busy:
            self.assertTrue(w._ensure_camera())
        busy.assert_called_once_with("cam0", self_holds=True)


if __name__ == "__main__":
    unittest.main()
