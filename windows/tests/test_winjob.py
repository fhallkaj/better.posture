import os
import signal
import subprocess
import sys
import time
import unittest

import _util

from better_posture_win import winjob

WIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Stands in for the tray app: joins its job, starts a long-lived child (as a
# venv redirector would) and reports its own and the child's PID. Both as
# seen by the processes themselves: from a venv, sys.executable can be a
# redirector, and the PID Popen knows would be the redirector's.
APP = (
    "import subprocess, sys, time; sys.path.insert(0, sys.argv[1]); "
    "from better_posture_win import winjob; "
    "assert winjob.adopt_current_process(); "
    "c = subprocess.Popen([sys.executable, '-c', "
    "'import os, time; print(os.getpid(), flush=True); time.sleep(60)'], stdout=subprocess.PIPE, text=True); "
    "import os; print(os.getpid(), c.stdout.readline().strip(), flush=True); time.sleep(60)"
)


def _read_line(proc, timeout):
    """proc's first stdout line, failing (not hanging) on a stalled start."""
    import threading

    got = []
    reader = threading.Thread(target=lambda: got.append(proc.stdout.readline()), daemon=True)
    reader.start()
    reader.join(timeout)
    if not got or not got[0].strip():
        proc.kill()
        raise AssertionError("helper did not report its PIDs within %ss" % timeout)
    return got[0]


def _alive(pid):
    r = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("tasklist failed: %s" % (r.stderr or r.stdout))
    return str(pid) in r.stdout


class JobTests(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "the inert path is for other platforms")
    def test_inert_elsewhere(self):
        self.assertFalse(winjob.adopt_current_process())

    @unittest.skipUnless(sys.platform == "win32", "Windows job objects")
    def test_children_die_with_a_killed_app(self):
        app = subprocess.Popen([sys.executable, "-c", APP, WIN_DIR], stdout=subprocess.PIPE, text=True)
        self.addCleanup(app.kill)
        owner, child = map(int, _read_line(app, 30).split())
        self.assertTrue(_alive(child))
        # TerminateProcess on the job owner itself: like a crash, no cleanup runs.
        os.kill(owner, signal.SIGTERM)
        deadline = time.monotonic() + 10
        while _alive(owner) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(_alive(owner))
        deadline = time.monotonic() + 10
        while _alive(child) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(_alive(child))


if __name__ == "__main__":
    unittest.main()
