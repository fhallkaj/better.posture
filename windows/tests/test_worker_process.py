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


# A worker that ignores stdin EOF and has a child; the PID it prints is the
# one the child reports itself (from a venv, Popen's would be a redirector's).
SPAWNER = (
    "import subprocess, sys, time; "
    "c = subprocess.Popen([sys.executable, '-c', "
    "'import os, time; print(os.getpid(), flush=True); time.sleep(60)'], stdout=subprocess.PIPE, text=True); "
    "print(c.stdout.readline().strip(), flush=True); sys.stdin.read(); time.sleep(60)"
)


@unittest.skipUnless(_util.HAVE_QT, "PySide6 not installed")
class WorkerProcessLiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _util.qt_app()

    def spin_until(self, cond, timeout=10.0):
        import time

        from PySide6.QtCore import QCoreApplication

        deadline = time.monotonic() + timeout
        while not cond() and time.monotonic() < deadline:
            QCoreApplication.processEvents()
            time.sleep(0.01)
        return cond()

    def test_stop_now_ends_a_worker_that_ignores_eof_with_its_children(self):
        import os
        import subprocess
        import sys

        lines, exits = [], []
        w = backend.WorkerProcess([sys.executable, "-c", SPAWNER])
        w.lineRead.connect(lines.append)
        w.exited.connect(exits.append)
        w.start()
        self.assertTrue(self.spin_until(lambda: lines))
        child = int(lines[0])

        gone = []

        def kill_child():
            if gone:
                return  # confirmed exited; its PID may already be reused
            try:
                os.kill(child, 9)
            except OSError:
                pass  # already gone

        self.addCleanup(kill_child)
        w.stopNow()
        self.assertTrue(self.spin_until(lambda: exits))

        def child_alive():
            if sys.platform == "win32":
                r = subprocess.run(["tasklist", "/FI", "PID eq %d" % child, "/NH"], capture_output=True, text=True)
                if r.returncode != 0:
                    raise RuntimeError("tasklist failed: %s" % (r.stderr or r.stdout))
                return str(child) in r.stdout
            try:
                os.kill(child, 0)
            except OSError:
                return False
            return True

        if sys.platform == "win32":
            self.assertTrue(self.spin_until(lambda: not child_alive()))
            gone.append(True)
        # Elsewhere only the direct child is killed; the cleanup ends the rest.


if __name__ == "__main__":
    unittest.main()
