"""System tray icon and menu, driven by the Service.qml root object."""

from __future__ import annotations

from typing import Any, Callable, Dict

from PySide6.QtCore import QObject, QRectF, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from .backend import Host

STATUS_COLORS = {
    "good": "#34D399",
    "stretching": "#86EFAC",
    "grace": "#FCD34D",
    "amber": "#F59E0B",
    "red": "#EF4444",
    "away": "#94A3B8",
    "uncalibrated": "#60A5FA",
}
MUTED = "#9CA3AF"
PROBLEM = "#6B7280"
PROBLEM_STATES = {"missingDeps", "workerStopped", "error", "cameraBusy", "contextUnknown"}


def status_color(status: str) -> str:
    if status in STATUS_COLORS:
        return STATUS_COLORS[status]
    return PROBLEM if status in PROBLEM_STATES else MUTED


def make_icon(color: str, problem: bool) -> QIcon:
    size = 64
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(QRectF(4, 4, size - 8, size - 8))
    # A simple upright "spine": head dot + straight line.
    p.setBrush(QColor("white"))
    p.drawEllipse(QRectF(size / 2 - 6, 13, 12, 12))
    pen = QPen(QColor("white"), 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.drawLine(int(size / 2), 30, int(size / 2), 50)
    if problem:
        p.setPen(QPen(QColor("#111827"), 5))
        p.drawLine(14, 50, 50, 14)
    p.end()
    return QIcon(pm)


class Tray(QObject):
    def __init__(self, root: QObject, host: Host) -> None:
        super().__init__()
        self._root = root
        self._host = host
        self._icons: Dict[str, QIcon] = {}
        self._last_status = ""

        self.tray = QSystemTrayIcon()
        self.tray.setToolTip("Posture")
        self.menu = QMenu()
        self._build_menu()
        self.tray.setContextMenu(self.menu)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()
        self.tray.show()

    @staticmethod
    def available() -> bool:
        return QSystemTrayIcon.isSystemTrayAvailable()

    # ---- helpers

    def _prop(self, name: str, default: Any = None) -> Any:
        value = self._root.property(name)
        return default if value is None else value

    def _show_failure(self, result: str) -> None:
        if result.startswith(("error:", "rejected:")):
            reason = result.split(":", 1)[1].strip()
            self.tray.showMessage("Posture", reason or result, QSystemTrayIcon.MessageIcon.Warning, 5000)

    def _cmd(self, cmd: str, arg: str = "") -> Callable[[], None]:
        return lambda: self._host.dispatch(cmd, arg, self._show_failure)

    def _action(self, menu: QMenu, text: str, cmd: str, arg: str = "") -> QAction:
        act = menu.addAction(text)
        act.triggered.connect(self._cmd(cmd, arg))
        return act

    # ---- menu

    def _build_menu(self) -> None:
        m = self.menu
        self.status_action = m.addAction("Posture")
        self.status_action.setEnabled(False)
        m.addSeparator()
        self.pause_action = self._action(m, "Pause", "toggle")

        snooze = m.addMenu("Snooze")
        self._action(snooze, "15 minutes", "snooze", "15")
        self._action(snooze, "1 hour", "snooze", "60")
        self._action(snooze, "Until tomorrow", "snooze", "tomorrow")

        mode = m.addMenu("Mode")
        group = QActionGroup(self)
        self.mode_actions = {}
        for key, label in (("seated", "Seated"), ("standing", "Standing")):
            act = mode.addAction(label)
            act.setCheckable(True)
            group.addAction(act)
            act.triggered.connect(self._cmd("mode", key))
            self.mode_actions[key] = act

        calibrate = m.addAction("Calibrate now…")
        calibrate.triggered.connect(self._calibrate)
        self._action(m, "Mark break taken", "markBreak")
        m.addSeparator()
        self.retry_action = self._action(m, "Restart detector", "retry")
        m.addSeparator()
        quit_action = m.addAction("Quit")
        quit_action.triggered.connect(self._host.quitApp)

    def notify(self, ok: bool, message: str) -> None:
        icon = QSystemTrayIcon.MessageIcon.Information if ok else QSystemTrayIcon.MessageIcon.Warning
        self.tray.showMessage("Posture", message, icon, 5000)

    def _calibrate(self) -> None:
        mode = str(self._prop("postureMode", "seated"))

        def done(result: str) -> None:
            if result.startswith("quickCalibrating:"):
                posture = "standing" if result.endswith(":standing") else "seated"
                self.tray.showMessage(
                    "Posture",
                    "Hold your upright %s posture for 2 seconds…" % posture,
                    QSystemTrayIcon.MessageIcon.Information,
                    3000,
                )
            else:
                reason = result.split(":", 1)[1].strip() if ":" in result else result
                self.tray.showMessage("Posture", reason or "Calibration could not start", QSystemTrayIcon.MessageIcon.Warning, 5000)

        self._host.dispatch("quickCalibrate", mode, done)

    # ---- state

    def refresh(self) -> None:
        status = str(self._prop("effectiveStatus", ""))
        label = str(self._prop("statusLabel", status))
        sitting_min = int(round(float(self._prop("sittingStreakSec", 0)) / 60))
        # Same condition togglePaused() uses to decide it should resume.
        paused = (
            bool(self._prop("manualPaused", False))
            or bool(self._prop("isSnoozed", False))
            or bool(self._prop("_settingsRecoveryPending", False))
        )
        mode = str(self._prop("postureMode", "seated"))

        if status != self._last_status:
            self._last_status = status
            key = status_color(status) + ("!" if status in PROBLEM_STATES else "")
            if key not in self._icons:
                self._icons[key] = make_icon(status_color(status), status in PROBLEM_STATES)
            self.tray.setIcon(self._icons[key])

        detail = str(self._prop("workerDetail", ""))
        missing = str(self._prop("missingPackagesText", ""))
        if missing:
            detail = "Missing: " + missing
            label = "%s (missing %s)" % (label, missing)
        tip = "Posture: %s" % label
        if status not in PROBLEM_STATES:
            tip += "\nSitting %d min" % sitting_min
        elif detail:
            tip += "\n" + detail
        self.tray.setToolTip(tip[:120])
        self.status_action.setText(label)
        self.pause_action.setText("Resume" if paused else "Pause")
        for key, act in self.mode_actions.items():
            act.setChecked(key == mode)
        self.retry_action.setVisible(status in PROBLEM_STATES)
