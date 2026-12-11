"""Single-instance guard and CLI command channel over a local socket.

On Windows QLocalServer is a named pipe restricted to the current user;
elsewhere it is a Unix socket. One request per connection: the client sends
a JSON line {"cmd": ..., "arg": ...} and gets {"ok": bool, "result": str}.
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Callable, Optional, Tuple

# Commands the running app accepts (mirrors the Omarchy plugin's IPC target).
COMMANDS = {
    "toggle": "Pause / resume monitoring",
    "pause": "Pause monitoring",
    "resume": "Resume monitoring",
    "snooze": "Snooze for N minutes (default 15) or 'tomorrow'",
    "mode": "Switch baseline: seated | standing",
    "show": "Open the dashboard",
    "calibrate": "Open guided calibration: seated | standing (default: current mode)",
    "quickCalibrate": "Hands-free 2-second recalibration",
    "markBreak": "Mark a sitting break as taken",
    "forgetSetups": "Forget saved earlier calibrations (the current ones stay)",
    "stretch": "Start a 30-second stretch",
    "retry": "Restart the posture detector",
    "testGlow": "Preview the edge glow: amber | red | break_cyan | stretch_green",
    "testEye": "Preview the 20-20-20 eye break reminder",
    "testWakePrompt": "Preview the recalibration prompt",
    "status": "JSON status and today's stats",
    "quit": "Quit better.posture",
}

# (min, max) arguments per command; anything not listed takes none.
COMMAND_ARITY = {"snooze": (0, 1), "mode": (1, 1), "quickCalibrate": (0, 1), "calibrate": (0, 1), "testGlow": (0, 1)}


def valid_arity(cmd: str, nargs: int) -> bool:
    lo, hi = COMMAND_ARITY.get(cmd, (0, 0))
    return lo <= nargs <= hi


MAX_ARG_LEN = 32
MAX_LINE_LEN = 512
REQUEST_TIMEOUT_MS = 3000


def server_name(state_dir: Optional[str] = None) -> str:
    """Per-account channel name.

    Derived from the per-profile state directory (as is the instance lock),
    so two accounts with the same user name (local vs domain "alex") never
    share a pipe, and client and server always agree.
    """
    if state_dir is None:
        from . import paths

        state_dir = paths.state_dir()
    key = os.path.normcase(os.path.abspath(state_dir))
    return "better.posture-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]


def encode_request(cmd: str, arg: str = "") -> bytes:
    return (json.dumps({"cmd": cmd, "arg": arg}) + "\n").encode("utf-8")


def parse_request(raw: bytes) -> Optional[Tuple[str, str]]:
    """Validated (cmd, arg) from one request line, or None."""
    if len(raw) > MAX_LINE_LEN:
        return None
    try:
        msg = json.loads(raw.decode("utf-8").strip())
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(msg, dict):
        return None
    cmd, arg = msg.get("cmd"), msg.get("arg", "")
    if not isinstance(cmd, str) or cmd not in COMMANDS:
        return None
    if not isinstance(arg, str) or len(arg) > MAX_ARG_LEN:
        return None
    if not valid_arity(cmd, 1 if arg else 0):
        return None
    return cmd, arg


def encode_reply(ok: bool, result: str) -> bytes:
    return (json.dumps({"ok": ok, "result": result}) + "\n").encode("utf-8")


def parse_reply(raw: bytes) -> Tuple[bool, str]:
    try:
        msg = json.loads(raw.decode("utf-8").strip())
        return bool(msg.get("ok")), str(msg.get("result", ""))
    except (UnicodeDecodeError, ValueError, AttributeError):
        return False, "invalid reply"


# ---------------------------------------------------------------- Qt parts


def send_command(cmd: str, arg: str = "", timeout_ms: int = 5000, name: Optional[str] = None) -> Tuple[bool, str]:
    """Send one command to the running app (blocking)."""
    from PySide6.QtNetwork import QLocalSocket

    sock = QLocalSocket()
    sock.connectToServer(name or server_name())
    if not sock.waitForConnected(1000):
        return False, "better.posture is not running"
    sock.write(encode_request(cmd, arg))
    sock.waitForBytesWritten(1000)
    data = b""
    while len(data) < 1 << 20:
        # Drain what is already buffered first: the reply may have arrived
        # (and the server disconnected) while we waited for the write.
        data += bytes(sock.readAll())
        if b"\n" in data:
            break
        if sock.state() != QLocalSocket.LocalSocketState.ConnectedState and sock.bytesAvailable() == 0:
            break
        if not sock.waitForReadyRead(timeout_ms) and sock.bytesAvailable() == 0:
            break
    sock.disconnectFromServer()
    if not data:
        return False, "no reply from better.posture"
    return parse_reply(data.split(b"\n", 1)[0])


def instance_running() -> bool:
    from PySide6.QtNetwork import QLocalSocket

    sock = QLocalSocket()
    sock.connectToServer(server_name())
    ok = sock.waitForConnected(500)
    if ok:
        sock.disconnectFromServer()
    return ok


class IpcServer:
    """Accepts command connections and answers them via `handler`.

    handler(cmd, arg, reply) must call reply(ok, result) exactly once.
    """

    def __init__(self, handler: Callable[[str, str, Callable[[bool, str], None]], None]) -> None:
        from PySide6.QtNetwork import QLocalServer

        self._handler = handler
        self._server = QLocalServer()
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._on_connection)

    def start(self) -> bool:
        from PySide6.QtNetwork import QLocalServer

        name = server_name()
        if self._server.listen(name):
            return True
        # A crashed instance can leave a stale Unix socket behind; the caller
        # has already verified that no live instance answers on it.
        QLocalServer.removeServer(name)
        return self._server.listen(name)

    def _on_connection(self) -> None:
        from PySide6.QtCore import QTimer

        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            # Qt buffers at most one request line; we read within that budget.
            sock.setReadBufferSize(MAX_LINE_LEN + 1)
            # A client that never completes its request line is dropped.
            deadline = QTimer(sock)
            deadline.setSingleShot(True)
            deadline.timeout.connect(lambda s=sock: s.abort())
            deadline.start(REQUEST_TIMEOUT_MS)
            buf = bytearray()

            def on_ready(sock=sock, buf=buf, deadline=deadline) -> None:
                buf.extend(bytes(sock.read(MAX_LINE_LEN + 1 - len(buf))))
                if b"\n" not in buf:
                    if len(buf) > MAX_LINE_LEN:
                        sock.abort()
                    return
                sock.readyRead.disconnect()
                deadline.stop()
                line = bytes(buf).split(b"\n", 1)[0]
                parsed = parse_request(line)

                def reply(ok: bool, result: str, sock=sock) -> None:
                    sock.write(encode_reply(ok, result))
                    sock.flush()
                    sock.disconnectFromServer()

                if parsed is None:
                    reply(False, "unknown command")
                    return
                self._handler(parsed[0], parsed[1], reply)

            sock.readyRead.connect(on_ready)
            sock.disconnected.connect(sock.deleteLater)
            if sock.bytesAvailable():
                on_ready()  # arrived before readyRead was connected: not re-signalled
