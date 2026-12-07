import os
import unittest
from unittest import mock

import _util  # noqa: F401

from better_posture_win import ipc, platform_win


class IpcProtocolTests(unittest.TestCase):
    def test_round_trip(self):
        self.assertEqual(ipc.parse_request(ipc.encode_request("snooze", "15")), ("snooze", "15"))
        self.assertEqual(ipc.parse_reply(ipc.encode_reply(True, "ok")), (True, "ok"))

    def test_rejects_unknown_or_malformed_requests(self):
        for raw in (
            b"",
            b"not json",
            b"[]",
            b'{"cmd": "rm -rf"}',
            b'{"cmd": 1}',
            b'{"cmd": "mode", "arg": 5}',
            ipc.encode_request("mode", "x" * (ipc.MAX_ARG_LEN + 1)),
            b'{"cmd": "status", "pad": "' + b"x" * ipc.MAX_LINE_LEN + b'"}',
            ipc.encode_request("quit", "--help"),
            ipc.encode_request("mode", ""),
        ):
            self.assertIsNone(ipc.parse_request(raw), raw[:40])

    def test_server_name_is_per_profile_and_safe(self):
        a = ipc.server_name(os.path.join("profiles", "alex", "better.posture"))
        b = ipc.server_name(os.path.join("profiles", "alex.CORP", "better.posture"))
        self.assertNotEqual(a, b)
        self.assertEqual(a, ipc.server_name(os.path.join("profiles", "alex", "better.posture")))
        self.assertRegex(a, r"^better\.posture-[0-9a-f]{20}$")


@unittest.skipIf(platform_win.IS_WINDOWS, "non-Windows fallbacks")
class PlatformFallbackTests(unittest.TestCase):
    def test_lock_state_unknown_unless_dev_override(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(platform_win.lock_state())
        with mock.patch.dict(os.environ, {"BETTER_POSTURE_DEV_UNLOCKED": "1"}):
            self.assertFalse(platform_win.lock_state())

    def test_sensors_report_nothing(self):
        self.assertIsNone(platform_win.session_active())
        self.assertIsNone(platform_win.idle_seconds())
        self.assertFalse(platform_win.fullscreen_active())
        self.assertIsNone(platform_win.recording_active())  # no process list: unknown


class RecordingHeuristicTests(unittest.TestCase):
    def test_matches_known_recorders_only(self):
        self.assertTrue(platform_win.recording_active(frozenset({"explorer.exe", "obs64.exe"})))
        self.assertFalse(platform_win.recording_active(frozenset({"explorer.exe"})))
        self.assertFalse(platform_win.recording_active(frozenset()))


if __name__ == "__main__":
    unittest.main()
