import QtQuick
import QtQuick.Layouts
import Quickshell
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "PostureModel.js" as Model
import "PostureBus.js" as Bus

// Bar widget + KeyboardPanel dashboard for better.posture.
Panel {
  id: root
  moduleName: "better.posture"
  ipcTarget: "better.posture.panel"
  manageIpc: true

  Commons.Translations {
    id: strings
    directory: Qt.resolvedUrl("i18n")
  }

  property var svc: Bus.service()
  property var _busHandler: null

  Component.onCompleted: {
    _busHandler = function(s) { root.svc = s }
    Bus.subscribe(_busHandler)
    if (svc) svc.syncSettings(settings)
  }

  Component.onDestruction: {
    if (_busHandler) Bus.unsubscribe(_busHandler)
  }
  readonly property color foreground: bar ? bar.foreground : Commons.Color.foreground
  readonly property color dim: Qt.darker(foreground, 1.55)
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property color surfaceFill: Util.alpha(foreground, 0.06)
  readonly property color hoverFill: bar ? Style.hoverFillFor(bar.foreground, Commons.Color.accent) : Util.alpha(foreground, 0.12)

  // Keep Service.qml in sync with shell.json settings edits
  onSettingsChanged: if (svc) svc.syncSettings(settings)
  onSvcChanged: if (svc) svc.syncSettings(settings)

  Connections {
    target: root.svc
    ignoreUnknownSignals: true
    function onCalibrationRequested(mode) {
      root.open()
    }
  }

  onOpenedChanged: {
    if (!opened && svc && svc.calibrationOpen) {
      svc.closeCalibration()
    }
    if (opened && svc) {
      svc.requestCameraList()
    }
  }

  property bool copiedInstallCmd: false
  Timer {
    id: copiedResetTimer
    interval: 2500
    onTriggered: root.copiedInstallCmd = false
  }

  readonly property string effectiveStatus: svc ? svc.effectiveStatus : "paused"
  readonly property string primaryIssue: svc ? svc.primaryIssue : "none"
  readonly property string postureMode: svc ? svc.postureMode : "seated"
  readonly property bool showBarTimer: Boolean(setting("showBarTimer", true))
  readonly property int sittingStreakMin: svc ? Math.floor(svc.sittingStreakSec / 60) : 0
  readonly property int standingStreakMin: svc ? Math.floor(svc.standingStreakSec / 60) : 0

  readonly property color statusColor: {
    if (effectiveStatus === "stretching") return "#4ADE80"
    if (effectiveStatus === "red") return "#FF3B30"
    if (effectiveStatus === "amber" || effectiveStatus === "grace") return "#FF9F1C"
    if (effectiveStatus === "missingDeps" || effectiveStatus === "error" || effectiveStatus === "workerStopped") return "#FF6B6B"
    if (svc && svc.sitBreakOverdue) return "#38BDF8"
    if (postureMode === "standing" && effectiveStatus === "good") return "#34D399"
    if (effectiveStatus === "good") return barForeground
    return Qt.darker(barForeground, 1.65)
  }

  readonly property string barGlyph: {
    if (effectiveStatus === "missingDeps" || effectiveStatus === "error" || effectiveStatus === "workerStopped") return "󰀪"
    if (effectiveStatus === "paused" || effectiveStatus === "snoozed" || effectiveStatus === "cameraBusy" || effectiveStatus === "cameraBlocked" || effectiveStatus === "contextUnknown") return "󰏤"
    if (postureMode === "standing") return "󰙃"
    return "󰠖"
  }

  readonly property string barIssueText: {
    if (bar && bar.vertical) return ""
    if ((effectiveStatus === "amber" || effectiveStatus === "red") && primaryIssue !== "" && primaryIssue !== "none") {
      return strings.t("issue.short." + primaryIssue)
    }
    return ""
  }

  readonly property string barTimerText: {
    if (!svc || !showBarTimer || (bar && bar.vertical)) return ""
    if (effectiveStatus === "paused" || effectiveStatus === "snoozed" || effectiveStatus === "missingDeps" || effectiveStatus === "uncalibrated" || effectiveStatus === "workerStopped" || effectiveStatus === "contextUnknown") return ""
    if (postureMode === "standing") return strings.t("stats.minutesShort").arg(Commons.I18n.formatNumber(standingStreakMin))
    return strings.t("stats.minutesShort").arg(Commons.I18n.formatNumber(sittingStreakMin))
  }

  // Recommended eye-to-screen range (about an arm's length).
  readonly property string distanceRangeText: svc && svc.settings.distanceUnit === "ft"
    ? strings.t("stats.inchesRange").arg(Commons.I18n.formatNumber(20)).arg(Commons.I18n.formatNumber(30))
    : strings.t("stats.cmRange").arg(Commons.I18n.formatNumber(50)).arg(Commons.I18n.formatNumber(75))

  function formatDistance(cm) {
    if (svc && svc.settings.distanceUnit === "ft")
      return strings.t("stats.inches").arg(Commons.I18n.formatNumber(Math.round(cm / 2.54)))
    return strings.t("stats.cm").arg(Commons.I18n.formatNumber(Math.round(cm)))
  }

  function statusLabel(code) {
    return strings.t("state." + code)
  }

  function issueLabel(code) {
    return strings.t("issue." + (code || "none"))
  }

  function formatMinutesCompact(mins) {
    var m = Math.max(0, Math.round(Number(mins) || 0))
    if (m >= 60) {
      var h = Math.floor(m / 60)
      var rem = m % 60
      return strings.t("stats.hoursMinutes").arg(Commons.I18n.formatNumber(h)).arg(Commons.I18n.formatNumber(rem))
    }
    return strings.t("stats.minutesShort").arg(Commons.I18n.formatNumber(m))
  }

  function tooltipText() {
    var s = statusLabel(effectiveStatus)
    if (!svc || effectiveStatus === "paused" || effectiveStatus === "snoozed" || effectiveStatus === "cameraBusy" || effectiveStatus === "cameraBlocked" || effectiveStatus === "missingDeps" || effectiveStatus === "workerStopped" || effectiveStatus === "contextUnknown") {
      return Model.sanitizeText(strings.t("tooltip.paused").arg(s), 140)
    }
    var modeTxt = postureMode === "standing" ? strings.t("mode.standing") : strings.t("mode.seated")
    return Model.sanitizeText(
      strings.t("tooltip.line")
        .arg(s)
        .arg(modeTxt)
        .arg(Commons.I18n.formatNumber(sittingStreakMin)),
      140
    )
  }

  // Bar button sizing
  implicitWidth: bar && bar.vertical ? bar.barSize : (barRow.implicitWidth + Style.space(14))
  implicitHeight: bar ? bar.barSize : Style.space(28)

  // Subtle warm pill highlight behind icon+timer during amber/red posture alert
  Rectangle {
    anchors.fill: parent
    anchors.topMargin: Style.space(3)
    anchors.bottomMargin: Style.space(3)
    radius: Math.min(Style.space(6), Style.cornerRadius > 0 ? Style.cornerRadius : Style.space(5))
    visible: root.effectiveStatus === "amber" || root.effectiveStatus === "red"
    color: root.effectiveStatus === "red"
      ? Util.alpha("#FF3B30", 0.24)
      : Util.alpha("#FF9F1C", 0.20)
    border.width: 1
    border.color: root.effectiveStatus === "red"
      ? Util.alpha("#FF3B30", 0.55)
      : Util.alpha("#FF9F1C", 0.48)
  }

  Row {
    id: barRow
    anchors.centerIn: parent
    spacing: Style.space(5)

    Item {
      width: Style.space(18)
      height: Style.space(18)
      anchors.verticalCenter: parent.verticalCenter

      PostureIcon {
        anchors.centerIn: parent
        iconSize: Math.max(14, Style.space(15))
        color: root.statusColor
        mode: root.postureMode
        hunched: root.effectiveStatus === "grace" || root.effectiveStatus === "amber" || root.effectiveStatus === "red"
        paused: root.effectiveStatus === "paused" || root.effectiveStatus === "snoozed" || root.effectiveStatus === "cameraBusy" || effectiveStatus === "cameraBlocked" || root.effectiveStatus === "contextUnknown"
      }

      // Small state dot for immediate peripheral cue
      Rectangle {
        width: Style.space(5)
        height: Style.space(5)
        radius: width / 2
        anchors.right: parent.right
        anchors.top: parent.top
        visible: root.effectiveStatus === "amber" || root.effectiveStatus === "red" || root.effectiveStatus === "uncalibrated" || (root.svc && root.svc.sitBreakOverdue)
        color: root.effectiveStatus === "red" ? "#FF3B30"
          : (root.effectiveStatus === "amber" || root.effectiveStatus === "uncalibrated" ? "#FF9F1C" : "#38BDF8")
      }
    }

    PlainText {
      visible: root.barIssueText !== ""
      text: root.barIssueText
      color: root.effectiveStatus === "red" ? "#FF6B6B" : "#FF9F1C"
      font.family: root.fontFamily
      font.bold: true
      font.pixelSize: Style.font.bodySmall
      anchors.verticalCenter: parent.verticalCenter
    }

    PlainText {
      visible: root.barTimerText !== ""
      text: root.barIssueText !== "" ? ("· " + root.barTimerText) : root.barTimerText
      color: root.effectiveStatus === "red" ? "#FF6B6B"
        : (root.effectiveStatus === "amber" ? "#FF9F1C"
          : (root.svc && root.svc.sitBreakOverdue ? "#38BDF8" : root.barForeground))
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      anchors.verticalCenter: parent.verticalCenter
    }
  }

  MouseArea {
    anchors.fill: parent
    hoverEnabled: true
    cursorShape: Qt.PointingHandCursor
    acceptedButtons: Qt.LeftButton | Qt.RightButton

    onClicked: function(mouse) {
      if (mouse.button === Qt.RightButton) {
        if (root.svc) root.svc.togglePaused()
      } else {
        root.toggle()
      }
    }
    onEntered: if (root.bar) root.bar.showTooltip(root, root.tooltipText())
    onExited: if (root.bar) root.bar.hideTooltip(root)
  }

  // ------------------------------------------------------- Popup Dashboard

  KeyboardPanel {
    id: panel
    anchorItem: root
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: panel.loadedContent
    contentWidth: panel.fittedContentWidth(Style.space(396))
    contentHeight: panel.fittedContentHeight(panel.loadedContentHeight, Style.space(720))

    content: PanelKeyCatcher {
      id: keyCatcher
      implicitHeight: Math.min(Style.space(700), contentColumn.implicitHeight)
      anchors.fill: parent

      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onTextKey: function(t) {
        if (!root.svc) return
        if (t === "p" || t === "P") root.svc.togglePaused()
        else if (t === "c" || t === "C") root.svc.openCalibration(root.postureMode)
        else if (t === "m" || t === "M") root.svc.setMode(root.postureMode === "seated" ? "standing" : "seated")
        else if (t === "b" || t === "B") root.svc.markBreakTaken()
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
          spacing: Style.space(11)

          // Reactive helper values recomputed on service ticks
          readonly property int rev: root.svc ? root.svc.stateRevision : 0
          readonly property var today: {
            var _r = rev
            return root.svc ? root.svc.todayStats() : { goodPercent: 100, turtleAlerts: 0, seatedMin: 0, standingMin: 0, breaksTaken: 0 }
          }
          readonly property var week: {
            var _r = rev
            return root.svc ? root.svc.weeklyStats() : []
          }

          // 1. Calibration View (replaces dashboard while active)
          CalibrationView {
            visible: !!root.svc && root.svc.calibrationOpen
            service: root.svc
            foreground: root.foreground
            dim: root.dim
            fontFamily: root.fontFamily
            panelWidth: contentColumn.width
          }

          // 2. Main Dashboard (visible when not calibrating)
          Column {
            visible: !root.svc || !root.svc.calibrationOpen
            width: parent.width
            spacing: Style.space(11)

            // 2a. Missing dependencies onboarding banner
            Rectangle {
              visible: !!root.svc && root.svc.depsMissing
              width: parent.width
              height: depsCol.implicitHeight + Style.space(20)
              radius: Math.min(Style.space(8), Style.cornerRadius)
              color: Util.alpha("#FF9F1C", 0.14)
              border.width: 1
              border.color: Util.alpha("#FF9F1C", 0.45)

              Column {
                id: depsCol
                anchors.fill: parent
                anchors.margins: Style.space(10)
                spacing: Style.space(8)

                PlainText {
                  text: strings.t("setup.title")
                  color: "#FF9F1C"
                  font.family: root.fontFamily
                  font.bold: true
                  font.pixelSize: Style.font.body
                }

                PlainText {
                  width: parent.width
                  text: strings.t("setup.body")
                  color: root.foreground
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.bodySmall
                  wrapMode: Text.WordWrap
                }

                Rectangle {
                  width: parent.width
                  height: cmdText.implicitHeight + Style.space(12)
                  radius: Math.min(Style.space(4), Style.cornerRadius)
                  color: Util.alpha(Commons.Color.background, 0.7)

                  PlainText {
                    id: cmdText
                    anchors.fill: parent
                    anchors.margins: Style.space(6)
                    text: "omarchy pkg add python-onnxruntime-cpu python-opencv"
                    color: Commons.Color.accent
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.caption
                    wrapMode: Text.WrapAnywhere
                  }
                }

                Row {
                  spacing: Style.space(8)

                  Rectangle {
                    width: copyLbl.implicitWidth + Style.space(16)
                    height: Style.space(28)
                    radius: Math.min(Style.space(5), Style.cornerRadius)
                    color: Commons.Color.accent

                    PlainText {
                      id: copyLbl
                      anchors.centerIn: parent
                      text: root.copiedInstallCmd ? strings.t("setup.copied") : strings.t("action.copyCommand")
                      color: Commons.Color.background
                      font.family: root.fontFamily
                      font.bold: true
                      font.pixelSize: Style.font.bodySmall
                    }

                    MouseArea {
                      anchors.fill: parent
                      cursorShape: Qt.PointingHandCursor
                      onClicked: {
                        Quickshell.execDetached(["bash", "-lc", "printf '%s' 'omarchy pkg add python-onnxruntime-cpu python-opencv' | wl-copy"])
                        root.copiedInstallCmd = true
                        copiedResetTimer.restart()
                      }
                    }
                  }

                  Rectangle {
                    width: retryLbl.implicitWidth + Style.space(16)
                    height: Style.space(28)
                    radius: Math.min(Style.space(5), Style.cornerRadius)
                    color: root.surfaceFill

                    PlainText {
                      id: retryLbl
                      anchors.centerIn: parent
                      text: strings.t("action.retry")
                      color: root.foreground
                      font.family: root.fontFamily
                      font.pixelSize: Style.font.bodySmall
                    }

                    MouseArea {
                      anchors.fill: parent
                      cursorShape: Qt.PointingHandCursor
                      onClicked: if (root.svc) root.svc.retryWorker()
                    }
                  }
                }
              }
            }

            // 2a'. Worker gave up after repeated crashes: terminal state, explicit retry
            Rectangle {
              visible: !!root.svc && root.svc.workerGaveUp && !root.svc.depsMissing
              width: parent.width
              height: stoppedCol.implicitHeight + Style.space(20)
              radius: Math.min(Style.space(8), Style.cornerRadius)
              color: Util.alpha("#FF3B30", 0.12)
              border.width: 1
              border.color: Util.alpha("#FF3B30", 0.40)

              Column {
                id: stoppedCol
                anchors.fill: parent
                anchors.margins: Style.space(10)
                spacing: Style.space(8)

                PlainText {
                  text: strings.t("state.workerStopped")
                  color: "#FF6B6B"
                  font.family: root.fontFamily
                  font.bold: true
                  font.pixelSize: Style.font.body
                }

                PlainText {
                  width: parent.width
                  text: strings.t("worker.stoppedBody")
                  color: root.foreground
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.bodySmall
                  wrapMode: Text.WordWrap
                }

                Rectangle {
                  width: stoppedRetryLbl.implicitWidth + Style.space(16)
                  height: Style.space(28)
                  radius: Math.min(Style.space(5), Style.cornerRadius)
                  color: root.surfaceFill

                  PlainText {
                    id: stoppedRetryLbl
                    anchors.centerIn: parent
                    text: strings.t("action.retry")
                    color: root.foreground
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.bodySmall
                  }

                  MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: if (root.svc) root.svc.retryWorker()
                  }
                }
              }
            }

            // 2b. Status Hero Header (tinted card when warning/alert is active)
            Rectangle {
              width: parent.width
              height: heroRow.implicitHeight + Style.space(16)
              radius: Math.min(Style.space(8), Style.cornerRadius)
              color: root.effectiveStatus === "red"
                ? Util.alpha("#FF3B30", 0.16)
                : (root.effectiveStatus === "amber" || root.effectiveStatus === "grace"
                  ? Util.alpha("#FF9F1C", 0.14)
                  : root.surfaceFill)
              border.width: 1
              border.color: root.effectiveStatus === "red"
                ? Util.alpha("#FF3B30", 0.45)
                : (root.effectiveStatus === "amber" || root.effectiveStatus === "grace"
                  ? Util.alpha("#FF9F1C", 0.40)
                  : Util.alpha(root.foreground, 0.08))

              RowLayout {
                id: heroRow
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.margins: Style.space(10)
                spacing: Style.space(10)

                Column {
                  Layout.fillWidth: true
                  spacing: Style.space(2)

                  Row {
                    spacing: Style.space(8)

                    Rectangle {
                      width: Style.space(10)
                      height: Style.space(10)
                      radius: width / 2
                      anchors.verticalCenter: parent.verticalCenter
                      color: root.statusColor
                    }

                    PlainText {
                      text: root.statusLabel(root.effectiveStatus)
                      color: root.foreground
                      font.family: root.fontFamily
                      font.bold: true
                      font.pixelSize: Style.font.title
                    }
                  }

                  PlainText {
                    text: root.effectiveStatus === "amber" || root.effectiveStatus === "red" || root.effectiveStatus === "grace"
                      ? root.issueLabel(root.primaryIssue)
                      : (root.svc && root.svc.workerDetail !== "" && (root.effectiveStatus === "cameraBusy" || effectiveStatus === "cameraBlocked" || root.effectiveStatus === "error" || root.effectiveStatus === "workerStopped")
                        ? root.svc.workerDetail
                        : (root.postureMode === "standing" ? strings.t("mode.standing") : strings.t("mode.seated")))
                    color: root.effectiveStatus === "red" ? "#FF6B6B"
                      : (root.effectiveStatus === "amber" || root.effectiveStatus === "grace" ? "#FF9F1C" : root.dim)
                    font.family: root.fontFamily
                    font.bold: root.effectiveStatus === "amber" || root.effectiveStatus === "red"
                    font.pixelSize: Style.font.bodySmall
                    elide: Text.ElideRight
                    width: parent.width
                  }
                }

                // Today's good posture percentage badge
                Column {
                  spacing: Style.space(1)

                  PlainText {
                    anchors.right: parent.right
                    text: strings.t("stats.percent").arg(Commons.I18n.formatNumber(contentColumn.today.goodPercent))
                    color: Commons.Color.accent
                    font.family: root.fontFamily
                    font.bold: true
                    font.pixelSize: Style.font.title + 4
                  }

                  PlainText {
                    anchors.right: parent.right
                    text: strings.t("stats.goodPosture")
                    color: root.dim
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.caption
                  }
                }
              }
            }

            // 2c. Primary Actions & Seated/Standing Toggle
            Row {
              width: parent.width
              spacing: Style.space(6)

              // Pause / Resume
              Rectangle {
                width: (parent.width - Style.space(12)) / 3
                height: Style.space(32)
                radius: Math.min(Style.space(6), Style.cornerRadius)
                color: pauseMouse.containsMouse ? root.hoverFill : root.surfaceFill

                PlainText {
                  anchors.centerIn: parent
                  text: root.svc && (root.svc.manualPaused || root.svc.isSnoozed)
                    ? strings.t("action.resume")
                    : strings.t("action.pause")
                  color: root.foreground
                  font.family: root.fontFamily
                  font.bold: true
                  font.pixelSize: Style.font.bodySmall
                }

                MouseArea {
                  id: pauseMouse
                  anchors.fill: parent
                  hoverEnabled: true
                  cursorShape: Qt.PointingHandCursor
                  onClicked: if (root.svc) root.svc.togglePaused()
                }
              }

              // Seated <-> Standing mode switcher
              Rectangle {
                width: (parent.width - Style.space(12)) / 3
                height: Style.space(32)
                radius: Math.min(Style.space(6), Style.cornerRadius)
                color: root.postureMode === "standing"
                  ? Util.alpha("#34D399", 0.2)
                  : (modeMouse.containsMouse ? root.hoverFill : root.surfaceFill)

                Row {
                  anchors.centerIn: parent
                  spacing: Style.space(5)

                  PostureIcon {
                    iconSize: Style.space(13)
                    anchors.verticalCenter: parent.verticalCenter
                    color: root.postureMode === "standing" ? "#34D399" : root.foreground
                    mode: root.postureMode
                  }

                  PlainText {
                    anchors.verticalCenter: parent.verticalCenter
                    text: root.postureMode === "standing" ? strings.t("mode.standing") : strings.t("mode.seated")
                    color: root.postureMode === "standing" ? "#34D399" : root.foreground
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.bodySmall
                  }
                }

                MouseArea {
                  id: modeMouse
                  anchors.fill: parent
                  hoverEnabled: true
                  cursorShape: Qt.PointingHandCursor
                  onClicked: if (root.svc) root.svc.setMode(root.postureMode === "seated" ? "standing" : "seated")
                }
              }

              // Calibrate / Recalibrate
              Rectangle {
                width: (parent.width - Style.space(12)) / 3
                height: Style.space(32)
                radius: Math.min(Style.space(6), Style.cornerRadius)
                color: root.effectiveStatus === "uncalibrated"
                  ? Commons.Color.accent
                  : (calMouse.containsMouse ? root.hoverFill : root.surfaceFill)

                PlainText {
                  anchors.centerIn: parent
                  text: root.svc && root.svc.hasActiveBaseline
                    ? strings.t("action.recalibrate")
                    : strings.t("action.calibrate")
                  color: root.effectiveStatus === "uncalibrated" ? Commons.Color.background : root.foreground
                  font.family: root.fontFamily
                  font.bold: root.effectiveStatus === "uncalibrated"
                  font.pixelSize: Style.font.bodySmall
                }

                MouseArea {
                  id: calMouse
                  anchors.fill: parent
                  hoverEnabled: true
                  cursorShape: Qt.PointingHandCursor
                  onClicked: if (root.svc) root.svc.openCalibration(root.postureMode)
                }
              }
            }

            // Snooze row
            RowLayout {
              width: parent.width
              spacing: Style.space(6)

              PlainText {
                text: strings.t("section.snooze")
                color: root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.bodySmall
                Layout.fillWidth: true
              }

              Repeater {
                model: root.svc && root.svc.isSnoozed
                  ? [{ key: "clear", label: strings.t("action.clearSnooze") }]
                  : [
                      { key: "15", label: strings.t("action.snooze15") },
                      { key: "60", label: strings.t("action.snooze60") },
                      { key: "tomorrow", label: strings.t("action.snoozeTomorrow") }
                    ]

                delegate: Rectangle {
                  required property var modelData
                  width: snzLbl.implicitWidth + Style.space(14)
                  height: Style.space(24)
                  radius: Math.min(Style.space(5), Style.cornerRadius)
                  color: snzMouse.containsMouse ? root.hoverFill : root.surfaceFill

                  PlainText {
                    id: snzLbl
                    anchors.centerIn: parent
                    text: modelData.label
                    color: root.foreground
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.caption
                  }

                  MouseArea {
                    id: snzMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: {
                      if (!root.svc) return
                      if (modelData.key === "clear") root.svc.clearSnooze()
                      else if (modelData.key === "tomorrow") root.svc.snoozeUntilTomorrow()
                      else root.svc.snoozeMinutes(Number(modelData.key))
                    }
                  }
                }
              }
            }

            // Divider
            Rectangle { width: parent.width; height: 1; color: Util.alpha(root.foreground, 0.1) }

            // 2d. Ergonomic Streak & Routines Card
            Column {
              width: parent.width
              spacing: Style.space(8)

              RowLayout {
                width: parent.width

                PlainText {
                  text: strings.t("stats.streak")
                  color: root.dim
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.bodySmall
                  Layout.fillWidth: true
                }

                PlainText {
                  readonly property int limitMin: root.svc ? root.svc.settings.sittingLimitMinutes : 45
                  text: root.formatMinutesCompact(root.sittingStreakMin) + " / " + root.formatMinutesCompact(limitMin)
                  color: root.svc && root.svc.sitBreakOverdue ? "#38BDF8" : root.foreground
                  font.family: root.fontFamily
                  font.bold: true
                  font.pixelSize: Style.font.bodySmall
                }
              }

              // Sitting limit progress bar
              Rectangle {
                width: parent.width
                height: Style.space(6)
                radius: height / 2
                color: Util.alpha(root.foreground, 0.12)

                Rectangle {
                  readonly property real frac: root.svc
                    ? Math.min(1.0, root.svc.sittingStreakSec / Math.max(60, root.svc.settings.sittingLimitMinutes * 60))
                    : 0
                  width: parent.width * frac
                  height: parent.height
                  radius: height / 2
                  color: root.svc && root.svc.sitBreakOverdue ? "#38BDF8" : Commons.Color.accent

                  Behavior on width {
                    NumberAnimation { duration: Style.duration(220); easing.type: Easing.OutCubic }
                  }
                }
              }

              // Overdue break CTA or countdown strip
              RowLayout {
                width: parent.width
                spacing: Style.space(8)

                PlainText {
                  Layout.fillWidth: true
                  text: strings.t("stats.nextEye") + ": "
                    + root.formatMinutesCompact(root.svc ? Math.ceil(root.svc.eyeRemainingSec / 60) : 20)
                    + "  ·  "
                    + strings.t("stats.nextHydration") + ": "
                    + root.formatMinutesCompact(root.svc ? Math.ceil(root.svc.hydrationRemainingSec / 60) : 60)
                  color: root.dim
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.caption
                  elide: Text.ElideRight
                }

                Rectangle {
                  visible: !!root.svc && (root.svc.sitBreakOverdue || root.sittingStreakMin >= 15)
                  width: brkLbl.implicitWidth + Style.space(12)
                  height: Style.space(22)
                  radius: Math.min(Style.space(5), Style.cornerRadius)
                  color: root.svc && root.svc.sitBreakOverdue ? "#38BDF8" : root.surfaceFill

                  PlainText {
                    id: brkLbl
                    anchors.centerIn: parent
                    text: strings.t("action.breakDone")
                    color: root.svc && root.svc.sitBreakOverdue ? Commons.Color.background : root.foreground
                    font.family: root.fontFamily
                    font.bold: !!(root.svc && root.svc.sitBreakOverdue)
                    font.pixelSize: Style.font.caption
                  }

                  MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: if (root.svc) root.svc.markBreakTaken()
                  }
                }
              }
            }

            // Divider
            Rectangle { width: parent.width; height: 1; color: Util.alpha(root.foreground, 0.1) }

            // 2e. Live Coaching Meters
            Column {
              width: parent.width
              spacing: Style.space(8)

              PlainText {
                text: strings.t("section.liveMeters")
                color: root.dim
                font.family: root.fontFamily
                font.bold: true
                font.pixelSize: Style.font.bodySmall
              }

              Repeater {
                model: [
                  { key: "turtleNeck", label: strings.t("meter.turtleNeck") },
                  { key: "slouch", label: strings.t("meter.slouch") },
                  { key: "tilt", label: strings.t("meter.tilt") },
                  { key: "proximity", label: strings.t("meter.proximityAim").arg(root.distanceRangeText) }
                ]

                delegate: Column {
                  required property var modelData
                  // Missing meters (e.g. facing another screen) show "—", not 0.
                  readonly property bool available: !!(root.svc && root.svc.liveMeters && root.svc.liveMeters[modelData.key])
                  readonly property var m: available
                    ? root.svc.liveMeters[modelData.key]
                    : { score: 0, value: 0, unit: "%" }
                  readonly property real score: Number(m.score) || 0
                  readonly property real barFrac: Math.min(1.0, score / 1.5)
                  readonly property color barColor: score >= 1.25 ? "#FF3B30"
                    : (score >= 0.95 ? "#FF9F1C" : Commons.Color.accent)

                  width: contentColumn.width
                  spacing: Style.space(3)

                  RowLayout {
                    width: parent.width

                    PlainText {
                      text: modelData.label
                      color: root.foreground
                      font.family: root.fontFamily
                      font.pixelSize: Style.font.bodySmall
                      Layout.fillWidth: true
                    }

                    PlainText {
                      // Screen distance shows the estimated distance when known.
                      // The distance is measured even before calibration; the
                      // bar below stays tied to the baseline-relative score.
                      readonly property real cm: modelData.key === "proximity" && root.svc
                        ? Number(root.svc.distanceCm) || 0 : 0
                      text: cm > 0 ? root.formatDistance(cm) : !available ? "—"
                        : m.unit === "deg"
                        ? strings.t("stats.degrees").arg(Commons.I18n.formatNumber(m.value, 1))
                        : strings.t("stats.percent").arg(Commons.I18n.formatNumber(m.value, 0))
                      color: score >= 0.95 ? barColor : root.dim
                      font.family: root.fontFamily
                      font.bold: score >= 0.95
                      font.pixelSize: Style.font.bodySmall
                    }
                  }

                  Item {
                    width: parent.width
                    height: Style.space(5)

                    Rectangle {
                      anchors.fill: parent
                      radius: height / 2
                      color: Util.alpha(root.foreground, 0.12)
                    }

                    Rectangle {
                      width: parent.width * barFrac
                      height: parent.height
                      radius: height / 2
                      color: barColor
                      Behavior on width {
                        NumberAnimation { duration: Style.duration(180); easing.type: Easing.OutCubic }
                      }
                    }

                    // Threshold tick at score == 1.0 (66.7% of bar)
                    Rectangle {
                      x: Math.round(parent.width * (1.0 / 1.5))
                      width: 1
                      height: parent.height + 2
                      y: -1
                      color: Util.alpha(root.foreground, 0.45)
                    }
                  }
                }
              }
            }

            // Divider
            Rectangle { width: parent.width; height: 1; color: Util.alpha(root.foreground, 0.1) }

            // 2f. Today & 7-Day Local Stats
            Column {
              width: parent.width
              spacing: Style.space(8)

              PlainText {
                text: strings.t("section.stats")
                color: root.dim
                font.family: root.fontFamily
                font.bold: true
                font.pixelSize: Style.font.bodySmall
              }

              // 4 compact KPI tiles
              Row {
                width: parent.width
                spacing: Style.space(6)

                Repeater {
                  model: [
                    { label: strings.t("stats.turtleAlerts"), val: Commons.I18n.formatNumber(contentColumn.today.turtleAlerts) },
                    { label: strings.t("stats.seatedTime"), val: root.formatMinutesCompact(contentColumn.today.seatedMin) },
                    { label: strings.t("stats.standingTime"), val: root.formatMinutesCompact(contentColumn.today.standingMin) },
                    { label: strings.t("stats.breaksTaken"), val: Commons.I18n.formatNumber(contentColumn.today.breaksTaken) }
                  ]

                  delegate: Rectangle {
                    id: kpiTile
                    required property var modelData
                    width: (contentColumn.width - Style.space(18)) / 4
                    height: Style.space(44)
                    radius: Math.min(Style.space(6), Style.cornerRadius)
                    color: root.surfaceFill

                    Column {
                      anchors.verticalCenter: parent.verticalCenter
                      anchors.left: parent.left
                      anchors.right: parent.right
                      anchors.margins: Style.space(4)
                      spacing: Style.space(1)

                      PlainText {
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        text: modelData.val
                        color: root.foreground
                        font.family: root.fontFamily
                        font.bold: true
                        font.pixelSize: Style.font.body
                        elide: Text.ElideRight
                      }

                      PlainText {
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        text: modelData.label
                        color: root.dim
                        font.family: root.fontFamily
                        font.pixelSize: Style.font.caption
                        elide: Text.ElideRight
                        maximumLineCount: 1
                      }
                    }
                  }
                }
              }

              // 7-day good-posture % bar chart with full-height background tracks
              Row {
                width: parent.width
                height: Style.space(58)
                spacing: Style.space(6)

                Repeater {
                  model: contentColumn.week

                  delegate: Item {
                    required property var modelData
                    readonly property real trackH: parent.height - Style.space(18)
                    width: (contentColumn.width - Style.space(36)) / 7
                    height: parent.height

                    // Background track pill
                    Rectangle {
                      id: dayTrack
                      anchors.bottom: dayLbl.top
                      anchors.bottomMargin: Style.space(5)
                      anchors.horizontalCenter: parent.horizontalCenter
                      width: Style.space(14)
                      height: parent.trackH
                      radius: Style.space(4)
                      color: Util.alpha(root.foreground, 0.10)

                      // Filled bar rising from bottom
                      Rectangle {
                        visible: modelData.percent >= 0
                        anchors.bottom: parent.bottom
                        anchors.left: parent.left
                        anchors.right: parent.right
                        height: modelData.percent < 0
                          ? 0
                          : Math.max(Style.space(6), Math.round(parent.height * (modelData.percent / 100.0)))
                        radius: parent.radius
                        color: modelData.percent >= 80 ? Commons.Color.accent
                          : (modelData.percent >= 60 ? "#FF9F1C" : "#FF3B30")
                      }
                    }

                    PlainText {
                      id: dayLbl
                      anchors.bottom: parent.bottom
                      anchors.horizontalCenter: parent.horizontalCenter
                      text: modelData.label
                      color: root.dim
                      font.family: root.fontFamily
                      font.pixelSize: Style.font.caption
                    }
                  }
                }
              }
            }

            // Divider
            Rectangle { width: parent.width; height: 1; color: Util.alpha(root.foreground, 0.1) }

            // 2g. Camera & Sensitivity Quick Controls
            Column {
              width: parent.width
              spacing: Style.space(8)

              RowLayout {
                width: parent.width

                PlainText {
                  text: strings.t("section.camera")
                  color: root.dim
                  font.family: root.fontFamily
                  font.bold: true
                  font.pixelSize: Style.font.bodySmall
                  Layout.fillWidth: true
                }

                // Sensitivity pills
                Row {
                  spacing: Style.space(4)

                  Repeater {
                    model: ["low", "balanced", "strict"]

                    delegate: Rectangle {
                      required property string modelData
                      readonly property bool selected: root.svc && root.svc.settings.sensitivity === modelData
                      width: sensLbl.implicitWidth + Style.space(12)
                      height: Style.space(22)
                      radius: Math.min(Style.space(4), Style.cornerRadius)
                      color: selected ? Util.alpha(Commons.Color.accent, 0.24) : root.surfaceFill
                      border.width: selected ? 1 : 0
                      border.color: Commons.Color.accent

                      PlainText {
                        id: sensLbl
                        anchors.centerIn: parent
                        text: strings.t("sensitivity." + modelData)
                        color: selected ? root.foreground : root.dim
                        font.family: root.fontFamily
                        font.pixelSize: Style.font.caption
                      }

                      MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.svc) root.svc.updateSetting("sensitivity", modelData)
                      }
                    }
                  }
                }
              }

              // Camera selector row (cycles auto + detected V4L2 webcams)
              Rectangle {
                width: parent.width
                height: Style.space(30)
                radius: Math.min(Style.space(6), Style.cornerRadius)
                color: camMouse.containsMouse ? root.hoverFill : root.surfaceFill

                RowLayout {
                  anchors.fill: parent
                  anchors.leftMargin: Style.space(10)
                  anchors.rightMargin: Style.space(10)

                  PlainText {
                    text: "󰄀"
                    color: root.dim
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.body
                  }

                  PlainText {
                    Layout.fillWidth: true
                    text: {
                      var dev = root.svc ? root.svc.settings.cameraDevice : "auto"
                      if (!dev || dev === "auto") {
                        var active = root.svc && root.svc.activeDevice ? " (" + root.svc.activeDevice + ")" : ""
                        return strings.t("camera.auto") + active
                      }
                      return dev
                    }
                    color: root.foreground
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.bodySmall
                    elide: Text.ElideRight
                  }

                  PlainText {
                    text: "󰅂"
                    color: root.dim
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.bodySmall
                  }
                }

                MouseArea {
                  id: camMouse
                  anchors.fill: parent
                  hoverEnabled: true
                  cursorShape: Qt.PointingHandCursor
                  onClicked: {
                    if (!root.svc) return
                    var list = ["auto"]
                    var cams = root.svc.availableCameras || []
                    for (var i = 0; i < cams.length; i++) {
                      if (cams[i] && cams[i].device) list.push(cams[i].device)
                    }
                    var cur = root.svc.settings.cameraDevice || "auto"
                    var idx = list.indexOf(cur)
                    var next = list[(idx + 1) % list.length]
                    root.svc.updateSetting("cameraDevice", next)
                  }
                }
              }

              // Units (m / ft) & Sound chime row
              RowLayout {
                width: parent.width
                spacing: Style.space(6)

                PlainText {
                  text: strings.t("section.preferences")
                  color: root.dim
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.bodySmall
                  Layout.fillWidth: true
                }

                // Distance unit pills (m default / ft)
                Row {
                  spacing: Style.space(4)

                  Repeater {
                    model: ["m", "ft"]

                    delegate: Rectangle {
                      required property string modelData
                      readonly property bool selected: root.svc && root.svc.settings.distanceUnit === modelData
                      width: unitLbl.implicitWidth + Style.space(12)
                      height: Style.space(22)
                      radius: Math.min(Style.space(4), Style.cornerRadius)
                      color: selected ? Util.alpha(Commons.Color.accent, 0.24) : root.surfaceFill
                      border.width: selected ? 1 : 0
                      border.color: Commons.Color.accent

                      PlainText {
                        id: unitLbl
                        anchors.centerIn: parent
                        text: strings.t("unit." + modelData)
                        color: selected ? root.foreground : root.dim
                        font.family: root.fontFamily
                        font.pixelSize: Style.font.caption
                      }

                      MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.svc) root.svc.updateSetting("distanceUnit", modelData)
                      }
                    }
                  }
                }

                // Sound chime toggle
                Rectangle {
                  id: soundBtn
                  readonly property bool soundOn: !root.svc || root.svc.settings.soundCues !== false
                  Layout.preferredWidth: sndLbl.implicitWidth + Style.space(14)
                  Layout.preferredHeight: Style.space(22)
                  radius: Math.min(Style.space(4), Style.cornerRadius)
                  color: soundOn ? Util.alpha(Commons.Color.accent, 0.24) : root.surfaceFill
                  border.width: soundOn ? 1 : 0
                  border.color: Commons.Color.accent

                  PlainText {
                    id: sndLbl
                    anchors.centerIn: parent
                    text: (soundBtn.soundOn ? "󰕾 " : "󰖁 ") + (soundBtn.soundOn ? strings.t("action.soundOn") : strings.t("action.soundOff"))
                    color: soundBtn.soundOn ? root.foreground : root.dim
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.caption
                  }

                  MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: if (root.svc) root.svc.updateSetting("soundCues", !soundBtn.soundOn)
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
