import QtQuick
import QtQuick.Layouts
import QtQuick.Window
import "Theme.js" as Theme
import "../../PostureModel.js" as Model
import "../.." as Shared

// Dashboard popup opened from the tray icon: status, quick controls, live
// coaching meters, today & 7-day stats, camera and preferences, and the
// guided calibration view. Port of the Omarchy panel (Panel.qml).
// It sits above the taskbar's notification area and hides when it loses
// focus (except during calibration, which ends with Cancel, Esc or a save).
Window {
  id: win
  objectName: "dashboard"

  required property var svc

  Translations { id: strings }

  // Top-level, not transient for the (windowless) service item, so it

  // shows as soon as it is made visible.

  transientParent: null

  flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
  color: "transparent"
  title: "Posture"
  width: 420
  height: Math.min(760, Math.max(200, contentColumn.implicitHeight + 28), area.height > 0 ? area.height - 24 : 760)

  property var area: ({ x: 0, y: 0, width: 0, height: 0 })
  property double _hiddenAtMs: 0

  function openPanel() {
    place()
    if (svc) svc.requestCameraList()
    show()
    raise()
    requestActivate()
  }

  function place() {
    area = host.screenGeometry(true)
    x = area.x + area.width - width - 12
    y = area.y + area.height - height - 12
  }
  Connections {
    target: host
    function onScreenChanged() { if (win.visible) win.place() }
  }

  function closePanel() {
    if (visible) hide()
  }

  // A tray click right after a focus-loss hide should not reopen at once.
  function togglePanel() {
    if (visible) closePanel()
    else if (Date.now() - _hiddenAtMs > 300) openPanel()
  }

  onActiveChanged: if (!active && visible && !(svc && svc.calibrationOpen)) hide()
  // Kept open without focus during calibration: hide once it ends unless the
  // user came back to the window meanwhile.
  Connections {
    target: win.svc
    function onCalibrationOpenChanged() {
      if (win.svc && !win.svc.calibrationOpen && win.visible && !win.active) win.hide()
    }
  }

  function openCalibration() {
    if (!svc) return
    var refused = svc.openCalibration(postureMode)
    if (refused !== "") host.notify(false, refused)
  }
  onVisibleChanged: {
    if (visible) return
    _hiddenAtMs = Date.now()
    if (svc && svc.calibrationOpen) svc.closeCalibration()
  }
  onHeightChanged: if (visible && area.height > 0) y = area.y + area.height - height - 12

  readonly property color foreground: Theme.text
  readonly property color dim: Qt.darker(Theme.text, 1.55)
  readonly property color surfaceFill: Theme.alpha(Theme.text, 0.06)

  property bool copiedInstallCmd: false
  // For the interpreter that runs the worker; empty for the packaged app,
  // which bundles the runtime (reinstalling repairs it).
  readonly property string installCmd: host.installCommand()
  Timer {
    id: copiedResetTimer
    interval: 2500
    onTriggered: win.copiedInstallCmd = false
  }

  readonly property string effectiveStatus: svc ? svc.effectiveStatus : "paused"
  readonly property string primaryIssue: svc ? svc.primaryIssue : "none"
  readonly property string postureMode: svc ? svc.postureMode : "seated"
  readonly property int sittingStreakMin: svc ? Math.floor(svc.sittingStreakSec / 60) : 0

  readonly property color statusColor: {
    if (effectiveStatus === "stretching") return "#4ADE80"
    if (effectiveStatus === "red") return "#FF3B30"
    if (effectiveStatus === "amber" || effectiveStatus === "grace") return "#FF9F1C"
    if (effectiveStatus === "missingDeps" || effectiveStatus === "error" || effectiveStatus === "workerStopped") return "#FF6B6B"
    if (svc && svc.sitBreakOverdue) return "#38BDF8"
    if (postureMode === "standing" && effectiveStatus === "good") return "#34D399"
    if (effectiveStatus === "good") return foreground
    return Qt.darker(foreground, 1.65)
  }

  function statusLabel(code) { return strings.t("state." + code) }

  // Recommended eye-to-screen range (about an arm's length).
  readonly property string distanceRangeText: svc && svc.settings.distanceUnit === "ft"
    ? strings.t("stats.inchesRange").arg(strings.formatNumber(20)).arg(strings.formatNumber(30))
    : strings.t("stats.cmRange").arg(strings.formatNumber(50)).arg(strings.formatNumber(75))

  function formatDistance(cm) {
    if (svc && svc.settings.distanceUnit === "ft")
      return strings.t("stats.inches").arg(strings.formatNumber(Math.round(cm / 2.54)))
    return strings.t("stats.cm").arg(strings.formatNumber(Math.round(cm)))
  }
  function issueLabel(code) { return strings.t("issue." + (code || "none")) }

  function formatMinutesCompact(mins) {
    var m = Math.max(0, Math.round(Number(mins) || 0))
    if (m >= 60) {
      return strings.t("stats.hoursMinutes").arg(strings.formatNumber(Math.floor(m / 60))).arg(strings.formatNumber(m % 60))
    }
    return strings.t("stats.minutesShort").arg(strings.formatNumber(m))
  }

  Rectangle {
    anchors.fill: parent
    color: Theme.background
    border.color: Theme.border
    border.width: 1
    radius: Theme.radius

    Item {
      anchors.fill: parent
      anchors.margins: 14
      focus: true

      Keys.onPressed: function(event) {
        if (event.key === Qt.Key_Escape) {
          if (win.svc && win.svc.calibrationOpen) win.svc.closeCalibration()
          else win.closePanel()
          event.accepted = true
          return
        }
        if (!win.svc || win.svc.calibrationOpen) return
        var t = event.text
        if (t === "p" || t === "P") win.svc.togglePaused()
        else if (t === "c" || t === "C") win.openCalibration()
        else if (t === "m" || t === "M") win.svc.setMode(win.postureMode === "seated" ? "standing" : "seated")
        else if (t === "b" || t === "B") win.svc.markBreakTaken()
        else return
        event.accepted = true
      }

      Flickable {
        id: flick
        anchors.fill: parent
        contentWidth: width
        contentHeight: contentColumn.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds

        Column {
          id: contentColumn
          width: flick.width
          spacing: 11

          // Stats are only computed while the dashboard is shown: today's
          // figures follow the service ticks, the 7-day trend refreshes on
          // open and every 30 s.
          readonly property int rev: win.svc && win.visible ? win.svc.stateRevision : 0
          property int weekRev: 0
          readonly property var today: {
            var _r = rev
            return win.svc && win.visible ? win.svc.todayStats()
              : { goodPercent: 100, turtleAlerts: 0, seatedMin: 0, standingMin: 0, breaksTaken: 0 }
          }
          readonly property var week: {
            var _r = weekRev
            return win.svc && win.visible ? win.svc.weeklyStats() : []
          }
          Timer {
            interval: 30000
            repeat: true
            running: win.visible
            onTriggered: contentColumn.weekRev++
          }
          Connections {
            target: win
            function onVisibleChanged() { if (win.visible) contentColumn.weekRev++ }
          }

          // 1. Calibration view (replaces the dashboard while active)
          CalibrationView {
            visible: !!win.svc && win.svc.calibrationOpen
            service: win.svc
            panelWidth: contentColumn.width
          }

          // 2. Main dashboard
          Column {
            visible: !win.svc || !win.svc.calibrationOpen
            width: parent.width
            spacing: 11

            // 2a. Missing dependencies
            Rectangle {
              visible: !!win.svc && win.svc.depsMissing
              width: parent.width
              height: depsCol.implicitHeight + 20
              radius: Theme.radius
              color: Theme.alpha("#FF9F1C", 0.14)
              border.width: 1
              border.color: Theme.alpha("#FF9F1C", 0.45)

              Column {
                id: depsCol
                anchors.fill: parent
                anchors.margins: 10
                spacing: 8

                Shared.PlainText {
                  text: strings.t("setup.title")
                  color: "#FF9F1C"
                  font.family: Theme.fontFamily
                  font.bold: true
                  font.pixelSize: Theme.fontBody
                }

                Shared.PlainText {
                  width: parent.width
                  text: strings.t(win.installCmd !== "" ? "setup.bodyWindows" : "setup.reinstallWindows") + (win.svc && win.svc.missingPackagesText !== ""
                    ? " (" + win.svc.missingPackagesText + ")" : "")
                  color: win.foreground
                  font.family: Theme.fontFamily
                  font.pixelSize: Theme.fontBodySmall
                  wrapMode: Text.WordWrap
                }

                Rectangle {
                  visible: win.installCmd !== ""
                  width: parent.width
                  height: cmdText.implicitHeight + 12
                  radius: 4
                  color: Theme.alpha(Theme.surface, 0.7)

                  Shared.PlainText {
                    id: cmdText
                    anchors.fill: parent
                    anchors.margins: 6
                    text: win.installCmd
                    color: Theme.accent
                    font.family: "Consolas"
                    font.pixelSize: Theme.fontCaption
                    wrapMode: Text.WrapAnywhere
                  }
                }

                Row {
                  spacing: 8
                  Btn {
                    visible: win.installCmd !== ""
                    primary: true
                    text: win.copiedInstallCmd ? strings.t("setup.copied") : strings.t("action.copyCommand")
                    onClicked: {
                      host.copyText(win.installCmd)
                      win.copiedInstallCmd = true
                      copiedResetTimer.restart()
                    }
                  }
                  Btn {
                    text: strings.t("action.retry")
                    onClicked: if (win.svc) win.svc.retryWorker()
                  }
                }
              }
            }

            // 2a'. Worker gave up after repeated crashes
            Rectangle {
              visible: !!win.svc && win.svc.workerGaveUp && !win.svc.depsMissing
              width: parent.width
              height: stoppedCol.implicitHeight + 20
              radius: Theme.radius
              color: Theme.alpha("#FF3B30", 0.12)
              border.width: 1
              border.color: Theme.alpha("#FF3B30", 0.40)

              Column {
                id: stoppedCol
                anchors.fill: parent
                anchors.margins: 10
                spacing: 8

                Shared.PlainText {
                  text: strings.t("state.workerStopped")
                  color: "#FF6B6B"
                  font.family: Theme.fontFamily
                  font.bold: true
                  font.pixelSize: Theme.fontBody
                }

                Shared.PlainText {
                  width: parent.width
                  text: strings.t("worker.stoppedBody")
                  color: win.foreground
                  font.family: Theme.fontFamily
                  font.pixelSize: Theme.fontBodySmall
                  wrapMode: Text.WordWrap
                }

                Btn {
                  text: strings.t("action.retry")
                  onClicked: if (win.svc) win.svc.retryWorker()
                }
              }
            }

            // 2b. Status hero (tinted during alerts)
            Rectangle {
              readonly property bool red: win.effectiveStatus === "red"
              readonly property bool warn: win.effectiveStatus === "amber" || win.effectiveStatus === "grace"
              width: parent.width
              height: heroRow.implicitHeight + 16
              radius: Theme.radius
              color: red ? Theme.alpha("#FF3B30", 0.16) : (warn ? Theme.alpha("#FF9F1C", 0.14) : win.surfaceFill)
              border.width: 1
              border.color: red ? Theme.alpha("#FF3B30", 0.45) : (warn ? Theme.alpha("#FF9F1C", 0.40) : Theme.alpha(win.foreground, 0.08))

              RowLayout {
                id: heroRow
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.margins: 10
                spacing: 10

                Shared.PostureIcon {
                  iconSize: 28
                  color: win.statusColor
                  mode: win.postureMode
                  hunched: win.effectiveStatus === "grace" || win.effectiveStatus === "amber" || win.effectiveStatus === "red"
                  paused: win.effectiveStatus === "paused" || win.effectiveStatus === "snoozed"
                    || win.effectiveStatus === "cameraBusy" || win.effectiveStatus === "cameraBlocked"
                    || win.effectiveStatus === "contextUnknown"
                }

                Column {
                  Layout.fillWidth: true
                  spacing: 2

                  Shared.PlainText {
                    objectName: "dashboardStatus"
                    text: win.svc ? win.svc.statusLabel : win.statusLabel(win.effectiveStatus)
                    color: win.foreground
                    font.family: Theme.fontFamily
                    font.bold: true
                    font.pixelSize: Theme.fontTitle
                    width: parent.width
                    elide: Text.ElideRight
                  }

                  Shared.PlainText {
                    text: win.effectiveStatus === "amber" || win.effectiveStatus === "red" || win.effectiveStatus === "grace"
                      ? win.issueLabel(win.primaryIssue)
                      : (win.svc && win.svc.workerDetail !== "" && (win.effectiveStatus === "cameraBusy" || win.effectiveStatus === "error" || win.effectiveStatus === "workerStopped")
                        ? win.svc.workerDetail
                        : (win.postureMode === "standing" ? strings.t("mode.standing") : strings.t("mode.seated")))
                    color: win.effectiveStatus === "red" ? "#FF6B6B"
                      : (win.effectiveStatus === "amber" || win.effectiveStatus === "grace" ? "#FF9F1C" : win.dim)
                    font.family: Theme.fontFamily
                    font.bold: win.effectiveStatus === "amber" || win.effectiveStatus === "red"
                    font.pixelSize: Theme.fontBodySmall
                    elide: Text.ElideRight
                    width: parent.width
                  }
                }

                Column {
                  spacing: 1

                  Shared.PlainText {
                    anchors.right: parent.right
                    text: strings.t("stats.percent").arg(strings.formatNumber(contentColumn.today.goodPercent))
                    color: Theme.accent
                    font.family: Theme.fontFamily
                    font.bold: true
                    font.pixelSize: Theme.fontTitle + 4
                  }

                  Shared.PlainText {
                    anchors.right: parent.right
                    text: strings.t("stats.goodPosture")
                    color: win.dim
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontCaption
                  }
                }
              }
            }

            // 2c. Pause / mode / calibrate
            Row {
              width: parent.width
              spacing: 6

              Btn {
                width: (parent.width - 12) / 3
                height: 32
                bold: true
                text: win.svc && (win.svc.manualPaused || win.svc.isSnoozed || win.svc._settingsRecoveryPending)
                  ? strings.t("action.resume") : strings.t("action.pause")
                onClicked: if (win.svc) win.svc.togglePaused()
              }

              Btn {
                width: (parent.width - 12) / 3
                height: 32
                selected: win.postureMode === "standing"
                text: win.postureMode === "standing" ? strings.t("mode.standing") : strings.t("mode.seated")
                onClicked: if (win.svc) win.svc.setMode(win.postureMode === "seated" ? "standing" : "seated")
              }

              Btn {
                width: (parent.width - 12) / 3
                height: 32
                primary: win.effectiveStatus === "uncalibrated"
                text: win.svc && win.svc.hasActiveBaseline ? strings.t("action.recalibrate") : strings.t("action.calibrate")
                onClicked: win.openCalibration()
              }
            }

            // Snooze row
            RowLayout {
              width: parent.width
              spacing: 6

              Shared.PlainText {
                text: strings.t("section.snooze")
                color: win.dim
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontBodySmall
                Layout.fillWidth: true
              }

              Repeater {
                model: win.svc && win.svc.isSnoozed
                  ? [{ key: "clear", label: strings.t("action.clearSnooze") }]
                  : [
                      { key: "15", label: strings.t("action.snooze15") },
                      { key: "60", label: strings.t("action.snooze60") },
                      { key: "tomorrow", label: strings.t("action.snoozeTomorrow") }
                    ]

                delegate: Btn {
                  required property var modelData
                  height: 24
                  fontSize: Theme.fontCaption
                  text: modelData.label
                  onClicked: {
                    if (!win.svc) return
                    if (modelData.key === "clear") win.svc.clearSnooze()
                    else if (modelData.key === "tomorrow") win.svc.snoozeUntilTomorrow()
                    else win.svc.snoozeMinutes(Number(modelData.key))
                  }
                }
              }
            }

            Rectangle { width: parent.width; height: 1; color: Theme.alpha(win.foreground, 0.1) }

            // 2d. Sitting streak & routines
            Column {
              width: parent.width
              spacing: 8

              RowLayout {
                width: parent.width

                Shared.PlainText {
                  text: strings.t("stats.streak")
                  color: win.dim
                  font.family: Theme.fontFamily
                  font.pixelSize: Theme.fontBodySmall
                  Layout.fillWidth: true
                }

                Shared.PlainText {
                  readonly property int limitMin: win.svc ? win.svc.settings.sittingLimitMinutes : 45
                  text: win.formatMinutesCompact(win.sittingStreakMin) + " / " + win.formatMinutesCompact(limitMin)
                  color: win.svc && win.svc.sitBreakOverdue ? "#38BDF8" : win.foreground
                  font.family: Theme.fontFamily
                  font.bold: true
                  font.pixelSize: Theme.fontBodySmall
                }
              }

              Rectangle {
                width: parent.width
                height: 6
                radius: 3
                color: Theme.alpha(win.foreground, 0.12)

                Rectangle {
                  readonly property real frac: win.svc
                    ? Math.min(1.0, win.svc.sittingStreakSec / Math.max(60, win.svc.settings.sittingLimitMinutes * 60)) : 0
                  width: parent.width * frac
                  height: parent.height
                  radius: 3
                  color: win.svc && win.svc.sitBreakOverdue ? "#38BDF8" : Theme.accent
                  Behavior on width { NumberAnimation { duration: 220; easing.type: Easing.OutCubic } }
                }
              }

              RowLayout {
                width: parent.width
                spacing: 8

                Shared.PlainText {
                  Layout.fillWidth: true
                  text: strings.t("stats.nextEye") + ": "
                    + win.formatMinutesCompact(win.svc ? Math.ceil(win.svc.eyeRemainingSec / 60) : 20)
                    + "  \u00B7  " + strings.t("stats.nextHydration") + ": "
                    + win.formatMinutesCompact(win.svc ? Math.ceil(win.svc.hydrationRemainingSec / 60) : 60)
                  color: win.dim
                  font.family: Theme.fontFamily
                  font.pixelSize: Theme.fontCaption
                  elide: Text.ElideRight
                }

                Btn {
                  visible: !!win.svc && (win.svc.sitBreakOverdue || win.sittingStreakMin >= 15)
                  height: 22
                  fontSize: Theme.fontCaption
                  primary: !!(win.svc && win.svc.sitBreakOverdue)
                  text: strings.t("action.breakDone")
                  onClicked: if (win.svc) win.svc.markBreakTaken()
                }
              }
            }

            Rectangle { width: parent.width; height: 1; color: Theme.alpha(win.foreground, 0.1) }

            // 2e. Live coaching meters
            Column {
              width: parent.width
              spacing: 8

              Shared.PlainText {
                text: strings.t("section.liveMeters")
                color: win.dim
                font.family: Theme.fontFamily
                font.bold: true
                font.pixelSize: Theme.fontBodySmall
              }

              Repeater {
                model: [
                  { key: "turtleNeck", label: strings.t("meter.turtleNeck") },
                  { key: "slouch", label: strings.t("meter.slouch") },
                  { key: "tilt", label: strings.t("meter.tilt") },
                  { key: "proximity", label: strings.t("meter.proximityAim").arg(win.distanceRangeText) }
                ]

                delegate: Column {
                  required property var modelData
                  // Missing meters (e.g. facing another screen) show "—", not 0.
                  readonly property bool available: !!(win.svc && win.svc.liveMeters && win.svc.liveMeters[modelData.key])
                  readonly property var m: available ? win.svc.liveMeters[modelData.key] : { score: 0, value: 0, unit: "%" }
                  readonly property real score: Number(m.score) || 0
                  readonly property real barFrac: Math.min(1.0, score / 1.5)
                  readonly property color barColor: score >= 1.25 ? "#FF3B30" : (score >= 0.95 ? "#FF9F1C" : Theme.accent)

                  width: contentColumn.width
                  spacing: 3

                  RowLayout {
                    width: parent.width

                    Shared.PlainText {
                      text: modelData.label
                      color: win.foreground
                      font.family: Theme.fontFamily
                      font.pixelSize: Theme.fontBodySmall
                      Layout.fillWidth: true
                    }

                    Shared.PlainText {
                      // The distance is measured even before calibration; the
                      // bar stays tied to the baseline-relative score.
                      readonly property real cm: modelData.key === "proximity" && win.svc
                        ? Number(win.svc.distanceCm) || 0 : 0
                      text: cm > 0 ? win.formatDistance(cm) : !available ? "\u2014" : m.unit === "deg"
                        ? strings.t("stats.degrees").arg(strings.formatNumber(m.value, 1))
                        : strings.t("stats.percent").arg(strings.formatNumber(m.value, 0))
                      color: score >= 0.95 ? barColor : win.dim
                      font.family: Theme.fontFamily
                      font.bold: score >= 0.95
                      font.pixelSize: Theme.fontBodySmall
                    }
                  }

                  Item {
                    width: parent.width
                    height: 5

                    Rectangle {
                      anchors.fill: parent
                      radius: height / 2
                      color: Theme.alpha(win.foreground, 0.12)
                    }

                    Rectangle {
                      width: parent.width * barFrac
                      height: parent.height
                      radius: height / 2
                      color: barColor
                      Behavior on width { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                    }

                    // Threshold tick at score == 1.0
                    Rectangle {
                      x: Math.round(parent.width * (1.0 / 1.5))
                      width: 1
                      height: parent.height + 2
                      y: -1
                      color: Theme.alpha(win.foreground, 0.45)
                    }
                  }
                }
              }
            }

            Rectangle { width: parent.width; height: 1; color: Theme.alpha(win.foreground, 0.1) }

            // 2f. Today & 7-day stats
            Column {
              width: parent.width
              spacing: 8

              Shared.PlainText {
                text: strings.t("section.stats")
                color: win.dim
                font.family: Theme.fontFamily
                font.bold: true
                font.pixelSize: Theme.fontBodySmall
              }

              Row {
                width: parent.width
                spacing: 6

                Repeater {
                  model: [
                    { label: strings.t("stats.turtleAlerts"), val: strings.formatNumber(contentColumn.today.turtleAlerts) },
                    { label: strings.t("stats.seatedTime"), val: win.formatMinutesCompact(contentColumn.today.seatedMin) },
                    { label: strings.t("stats.standingTime"), val: win.formatMinutesCompact(contentColumn.today.standingMin) },
                    { label: strings.t("stats.breaksTaken"), val: strings.formatNumber(contentColumn.today.breaksTaken) }
                  ]

                  delegate: Rectangle {
                    required property var modelData
                    width: (contentColumn.width - 18) / 4
                    height: 44
                    radius: 6
                    color: win.surfaceFill

                    Column {
                      anchors.verticalCenter: parent.verticalCenter
                      anchors.left: parent.left
                      anchors.right: parent.right
                      anchors.margins: 4
                      spacing: 1

                      Shared.PlainText {
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        text: modelData.val
                        color: win.foreground
                        font.family: Theme.fontFamily
                        font.bold: true
                        font.pixelSize: Theme.fontBody
                        elide: Text.ElideRight
                      }

                      Shared.PlainText {
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        text: modelData.label
                        color: win.dim
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontCaption
                        elide: Text.ElideRight
                        maximumLineCount: 1
                      }
                    }
                  }
                }
              }

              // 7-day good-posture % bars
              Row {
                width: parent.width
                height: 58
                spacing: 6

                Repeater {
                  model: contentColumn.week

                  delegate: Item {
                    required property var modelData
                    readonly property real trackH: parent.height - 18
                    width: (contentColumn.width - 36) / 7
                    height: parent.height

                    Rectangle {
                      anchors.bottom: dayLbl.top
                      anchors.bottomMargin: 5
                      anchors.horizontalCenter: parent.horizontalCenter
                      width: 14
                      height: parent.trackH
                      radius: 4
                      color: Theme.alpha(win.foreground, 0.10)

                      Rectangle {
                        visible: modelData.percent >= 0
                        anchors.bottom: parent.bottom
                        anchors.left: parent.left
                        anchors.right: parent.right
                        height: modelData.percent < 0 ? 0 : Math.max(6, Math.round(parent.height * (modelData.percent / 100.0)))
                        radius: parent.radius
                        color: modelData.percent >= 80 ? Theme.accent : (modelData.percent >= 60 ? "#FF9F1C" : "#FF3B30")
                      }
                    }

                    Shared.PlainText {
                      id: dayLbl
                      anchors.bottom: parent.bottom
                      anchors.horizontalCenter: parent.horizontalCenter
                      text: modelData.label
                      color: win.dim
                      font.family: Theme.fontFamily
                      font.pixelSize: Theme.fontCaption
                    }
                  }
                }
              }
            }

            Rectangle { width: parent.width; height: 1; color: Theme.alpha(win.foreground, 0.1) }

            // 2g. Camera, sensitivity and preferences
            Column {
              width: parent.width
              spacing: 8

              RowLayout {
                width: parent.width

                Shared.PlainText {
                  text: strings.t("section.camera")
                  color: win.dim
                  font.family: Theme.fontFamily
                  font.bold: true
                  font.pixelSize: Theme.fontBodySmall
                  Layout.fillWidth: true
                }

                Row {
                  spacing: 4
                  Repeater {
                    model: ["low", "balanced", "strict"]
                    delegate: Btn {
                      required property string modelData
                      height: 22
                      fontSize: Theme.fontCaption
                      selected: !!win.svc && win.svc.settings.sensitivity === modelData
                      text: strings.t("sensitivity." + modelData)
                      onClicked: if (win.svc) win.svc.updateSetting("sensitivity", modelData)
                    }
                  }
                }
              }

              // Camera selector (cycles auto + detected webcams)
              Btn {
                objectName: "cameraButton"
                width: parent.width
                height: 30
                text: {
                  var dev = win.svc ? win.svc.settings.cameraDevice : "auto"
                  var cams = win.svc ? (win.svc.availableCameras || []) : []
                  if (!dev || dev === "auto") {
                    var active = ""
                    if (win.svc && win.svc.activeDevice) {
                      active = win.svc.activeDevice
                      for (var i = 0; i < cams.length; i++) {
                        if (cams[i] && cams[i].device === active && cams[i].name) active = cams[i].name
                      }
                      active = " (" + active + ")"
                    }
                    return strings.t("camera.auto") + active + "  \u203A"
                  }
                  for (var j = 0; j < cams.length; j++) {
                    if (cams[j] && cams[j].device === dev && cams[j].name) return cams[j].name + "  \u203A"
                  }
                  return dev + "  \u203A"
                }
                onClicked: {
                  if (!win.svc) return
                  var list = ["auto"]
                  var cams = win.svc.availableCameras || []
                  for (var i = 0; i < cams.length; i++) {
                    if (cams[i] && cams[i].device) list.push(cams[i].device)
                  }
                  var cur = win.svc.settings.cameraDevice || "auto"
                  win.svc.updateSetting("cameraDevice", list[(list.indexOf(cur) + 1) % list.length])
                }
              }

              // Webcam field of view: scales the screen-distance estimate.
              RowLayout {
                width: parent.width
                spacing: 4

                Shared.PlainText {
                  text: strings.t("settings.cameraFov")
                  color: win.dim
                  font.family: Theme.fontFamily
                  font.pixelSize: Theme.fontBodySmall
                  Layout.fillWidth: true
                }

                Btn {
                  objectName: "fovDown"
                  height: 22
                  fontSize: Theme.fontCaption
                  text: "\u2212"
                  onClicked: if (win.svc) win.svc.updateSetting("cameraFovDeg", Math.max(40, win.svc.settings.cameraFovDeg - 5))
                }

                Shared.PlainText {
                  text: strings.t("stats.degrees").arg(strings.formatNumber(win.svc ? win.svc.settings.cameraFovDeg : 70))
                  color: win.foreground
                  font.family: Theme.fontFamily
                  font.pixelSize: Theme.fontBodySmall
                }

                Btn {
                  objectName: "fovUp"
                  height: 22
                  fontSize: Theme.fontCaption
                  text: "+"
                  onClicked: if (win.svc) win.svc.updateSetting("cameraFovDeg", Math.min(120, win.svc.settings.cameraFovDeg + 5))
                }
              }

              RowLayout {
                width: parent.width
                spacing: 6

                Shared.PlainText {
                  text: strings.t("section.preferences")
                  color: win.dim
                  font.family: Theme.fontFamily
                  font.pixelSize: Theme.fontBodySmall
                  Layout.fillWidth: true
                }

                Repeater {
                  model: ["m", "ft"]
                  delegate: Btn {
                    required property string modelData
                    height: 22
                    fontSize: Theme.fontCaption
                    selected: !!win.svc && win.svc.settings.distanceUnit === modelData
                    text: strings.t("unit." + modelData)
                    onClicked: if (win.svc) win.svc.updateSetting("distanceUnit", modelData)
                  }
                }

                Btn {
                  readonly property bool soundOn: !win.svc || win.svc.settings.soundCues !== false
                  height: 22
                  fontSize: Theme.fontCaption
                  selected: soundOn
                  text: soundOn ? strings.t("action.soundOn") : strings.t("action.soundOff")
                  onClicked: if (win.svc) win.svc.updateSetting("soundCues", !soundOn)
                }
              }
            }
          }
        }
      }
    }
  }
}
