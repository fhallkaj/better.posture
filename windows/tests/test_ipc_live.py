"""Live QLocalServer round trips: the server runs here, each client in its
own process (as the CLI does)."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import _util

if _util.HAVE_QT:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from better_posture_win import ipc, paths

CLIENT = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from PySide6.QtCore import QCoreApplication
from PySide6.QtNetwork import QLocalSocket
from better_posture_win import ipc
app = QCoreApplication([])
name, mode = sys.argv[2], sys.argv[3]
if mode == "stall":
    sock = QLocalSocket()
    sock.connectToServer(name)
    sock.waitForConnected(1000)
    sock.write(b'{"cmd": "sta')
    sock.waitForBytesWritten(1000)
    print(json.dumps({"disconnected": bool(sock.waitForDisconnected(8000))}))
elif mode == "flood":
    sock = QLocalSocket()
    sock.connectToServer(name)
    sock.waitForConnected(1000)
    sock.write(b"x" * 100000 + b"\n")
    sock.waitForBytesWritten(2000)
    gone = sock.state() != QLocalSocket.LocalSocketState.ConnectedState or sock.waitForDisconnected(3000)
    print(json.dumps({"disconnected": bool(gone), "reply": bytes(sock.readAll()).decode()}))
else:
    print(json.dumps(ipc.send_command(sys.argv[4], sys.argv[5], name=name)))
"""


@unittest.skipUnless(_util.HAVE_QT, "PySide6 not installed")
class IpcLiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _util.qt_app()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(paths, "state_dir", return_value=os.path.join(self.tmp.name, "s"))
        p.start()
        self.addCleanup(p.stop)
        self.calls = []

        def handler(cmd, arg, reply):
            self.calls.append((cmd, arg))
            reply(True, "did " + cmd)

        self.server = ipc.IpcServer(handler)
        self.assertTrue(self.server.start())

    def client(self, *args):
        proc = subprocess.Popen(
            [sys.executable, "-c", CLIENT, _util.WINDOWS_DIR, ipc.server_name(), *args],
            stdout=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + 10
        while proc.poll() is None and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        if proc.poll() is None:
            proc.kill()
        return json.loads(proc.communicate()[0])

    def test_command_round_trip(self):
        self.assertEqual(self.client("send", "snooze", "5"), [True, "did snooze"])
        self.assertEqual(self.calls, [("snooze", "5")])

    def test_request_buffered_before_the_server_accepts(self):
        # The whole line is written before the server's event loop runs. (On
        # Linux Qt still signals readyRead afterwards; the explicit drain in
        # IpcServer guards Windows named pipes, which this cannot reproduce.)
        proc = subprocess.Popen(
            [sys.executable, "-c", CLIENT, _util.WINDOWS_DIR, ipc.server_name(), "send", "status", ""],
            stdout=subprocess.PIPE,
            text=True,
        )
        time.sleep(1.5)  # no event processing: the request sits in the pipe
        deadline = time.monotonic() + 10
        while proc.poll() is None and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertEqual(json.loads(proc.communicate()[0]), [True, "did status"])

    def test_invalid_request_is_rejected_without_dispatch(self):
        self.assertEqual(self.client("send", "quit", "--help"), [False, "unknown command"])
        self.assertEqual(self.calls, [])

    def test_stalled_request_is_dropped(self):
        with mock.patch.object(ipc, "REQUEST_TIMEOUT_MS", 300):
            out = self.client("stall")
        self.assertTrue(out["disconnected"])
        self.assertEqual(self.calls, [])

    def test_oversized_request_is_dropped(self):
        out = self.client("flood")
        self.assertTrue(out["disconnected"])
        self.assertEqual(out["reply"], "")
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
