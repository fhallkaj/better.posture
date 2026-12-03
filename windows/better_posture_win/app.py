"""Entry point: tray app, CLI client, or (internally) the posture worker.

  better-posture                 start the tray app (single instance)
  better-posture <command> [arg] send a command to the running app
  better-posture --worker ...    run the vision worker (used by the app itself)
"""

from __future__ import annotations

import os
import sys
from typing import List, Optional

from . import paths


def run_worker(args: List[str]) -> int:
    sys.path.insert(0, paths.worker_dir())
    import posture_worker  # type: ignore[import-not-found]

    sys.argv = [sys.argv[0]] + args
    posture_worker.main()
    return 0


def _ensure_cli_stdout() -> None:
    """Give a windowed (GUI-subsystem) build a usable stdout for CLI replies.

    Prefer the inherited stdout handle (a redirect to a file or pipe); only
    without one, attach to the parent terminal's console.
    """
    if sys.platform != "win32" or sys.stdout is not None:
        return
    try:
        import ctypes
        import msvcrt

        get_std = ctypes.windll.kernel32.GetStdHandle
        get_std.restype = ctypes.c_void_p
        handle = get_std(-11)  # STD_OUTPUT_HANDLE
        if handle and handle != ctypes.c_void_p(-1).value:
            sys.stdout = open(msvcrt.open_osfhandle(handle, os.O_WRONLY), "w", encoding="utf-8")
            sys.stderr = sys.stdout
            return
        if ctypes.windll.kernel32.AttachConsole(-1):  # ATTACH_PARENT_PROCESS
            sys.stdout = open("CONOUT$", "w", encoding="utf-8")
            sys.stderr = sys.stdout
    except Exception:
        pass


def usage() -> str:
    from . import ipc

    lines = ["usage: better-posture [command [arg]]", "", "Commands for the running app:"]
    width = max(len(c) for c in ipc.COMMANDS)
    lines += ["  %s  %s" % (c.ljust(width), d) for c, d in ipc.COMMANDS.items()]
    return "\n".join(lines)


def run_client(args: List[str]) -> int:
    from . import ipc

    _ensure_cli_stdout()
    if sys.platform == "win32" and sys.stdout is not None:
        try:
            sys.stdout.reconfigure(encoding="utf-8")  # redirected: not the console code page
        except (AttributeError, ValueError):
            pass
    out = sys.stdout or sys.stderr
    if args[0] in ("help", "-h", "--help"):
        print(usage(), file=out)
        return 0
    cmd, arg = args[0], (args[1] if len(args) > 1 else "")
    if cmd not in ipc.COMMANDS or not ipc.valid_arity(cmd, len(args) - 1):
        print(usage(), file=out)
        return 2
    from PySide6.QtCore import QCoreApplication

    _app = QCoreApplication(sys.argv[:1])  # noqa: F841 (Qt objects need an app instance)
    ok, result = ipc.send_command(cmd, arg)
    print(result, file=out)
    return 0 if ok else 1


def run_gui() -> int:
    from PySide6.QtCore import QLockFile, QMetaObject, QUrl
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtWidgets import QApplication, QMessageBox

    from . import ipc
    from .backend import ContextProbe, Host, WorkerProcess, worker_command
    from .tray import Tray

    app = QApplication(sys.argv[:1])
    app.setApplicationName("better.posture")
    app.setOrganizationName("better.posture")
    app.setQuitOnLastWindowClosed(False)

    # Exclusive per-user guard, taken before anything starts a worker. A lock
    # left by a crashed instance is detected (dead PID) and taken over.
    from . import store

    try:
        store.ensure_private_dir(paths.state_dir())
    except OSError:
        pass
    lock = QLockFile(os.path.join(paths.state_dir(), "app.lock"))
    if not lock.tryLock(200):
        if lock.error() == QLockFile.LockError.LockFailedError:
            print("better.posture is already running", file=sys.stderr)
            return 0
        msg = "Cannot create the instance lock in %s (%s)" % (paths.state_dir(), lock.error().name)
        print("better.posture: " + msg, file=sys.stderr)
        QMessageBox.critical(None, "Posture", msg)
        return 1

    # Before any child starts: the worker tree then dies with the app, even
    # on a crash (Windows; a no-op elsewhere). Without a job (a Windows that
    # refuses one) the worker still exits on its own once the app is gone:
    # its stdin pipe closes and it quits on EOF.
    from . import winjob

    if not winjob.adopt_current_process() and sys.platform == "win32":
        print("better.posture: no job object; relying on the worker's stdin EOF", file=sys.stderr)

    host = Host(app)
    worker = WorkerProcess(worker_command(), os.path.join(paths.state_dir(), "worker-stderr.log"), app)
    context = ContextProbe(app)

    engine = QQmlApplicationEngine()
    ctx = engine.rootContext()
    ctx.setContextProperty("host", host)
    ctx.setContextProperty("worker", worker)
    ctx.setContextProperty("context", context)
    engine.load(QUrl.fromLocalFile(os.path.join(paths.qml_dir(), "Service.qml")))
    roots = engine.rootObjects()
    if not roots:
        QMessageBox.critical(None, "Posture", "Failed to load the posture service (see console output).")
        return 1
    root = roots[0]

    def handle_ipc(cmd: str, arg: str, reply) -> None:
        if cmd == "quit":
            reply(True, "quitting")
            app.quit()
            return
        host.dispatch(cmd, arg, lambda result: reply(not result.startswith(("error:", "rejected:")), result))

    server = ipc.IpcServer(handle_ipc)
    cli_ok = server.start()
    if not cli_ok:
        print("better.posture: CLI channel unavailable", file=sys.stderr)

    if not Tray.available():
        if not cli_ok:
            # No way to pause or quit a running camera monitor: refuse to run.
            QMetaObject.invokeMethod(root, "shutdown")
            worker.stopNow()
            msg = "No system tray and no command channel are available, so better.posture cannot be controlled. Not starting."
            print("better.posture: " + msg, file=sys.stderr)
            QMessageBox.critical(None, "Posture", msg)
            del server, engine
            lock.unlock()
            return 1
        print("better.posture: no system tray available; use the CLI to control the app", file=sys.stderr)
    tray = Tray(root, host)
    host.attach_notice_receiver(tray.notify)

    def shutdown() -> None:
        QMetaObject.invokeMethod(root, "shutdown")
        worker.stopNow()

    app.aboutToQuit.connect(shutdown)
    rc = app.exec()
    del tray, server, engine
    lock.unlock()
    return rc


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["--worker"]:
        return run_worker(args[1:])
    if not args:
        return run_gui()
    if args[0] in ("-h", "--help", "help"):
        return run_client(["help"])
    if args[0].startswith("-"):
        _ensure_cli_stdout()
        print(usage(), file=sys.stdout or sys.stderr)
        return 2
    return run_client(args)
