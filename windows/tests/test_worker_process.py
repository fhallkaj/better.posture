"""WorkerProcess helpers that don't need a running worker."""

import unittest
from unittest import mock

import _util

if _util.HAVE_QT:
    from better_posture_win import backend


@unittest.skipUnless(_util.HAVE_QT, "PySide6 not installed")
class KillTreeTests(unittest.TestCase):
    def test_windows_kills_the_whole_tree(self):
        proc = mock.Mock()
        proc.processId.return_value = 4242
        with mock.patch.object(backend.sys, "platform", "win32"), mock.patch.object(backend.subprocess, "run") as run, \
                mock.patch.dict(backend.os.environ, {"SystemRoot": "C:\\Windows"}):
            backend._kill_tree(proc)
        argv = run.call_args[0][0]
        self.assertTrue(argv[0].endswith("taskkill.exe") and argv[0].startswith("C:\\Windows"), argv[0])
        self.assertEqual(argv[1:], ["/T", "/F", "/PID", "4242"])
        proc.kill.assert_called_once()

    def test_failing_taskkill_still_kills_the_child(self):
        proc = mock.Mock()
        proc.processId.return_value = 7
        with mock.patch.object(backend.sys, "platform", "win32"), \
                mock.patch.object(backend.subprocess, "run", side_effect=OSError("no taskkill")):
            backend._kill_tree(proc)
        proc.kill.assert_called_once()

    def test_elsewhere_kills_the_child_only(self):
        proc = mock.Mock()
        proc.processId.return_value = 7
        with mock.patch.object(backend.sys, "platform", "linux"), mock.patch.object(backend.subprocess, "run") as run:
            backend._kill_tree(proc)
        run.assert_not_called()
        proc.kill.assert_called_once()


if __name__ == "__main__":
    unittest.main()
