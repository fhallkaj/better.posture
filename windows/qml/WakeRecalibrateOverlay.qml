import QtQuick
import QtQuick.Layouts
import QtQuick.Window
import "Theme.js" as Theme
import "../.." as Shared

// Translucent floating prompt at the top of the primary screen, shown after
// boot, wake from sleep, or when the camera setup has moved since
// calibration, so the baseline can be re-zeroed in 2 seconds with one
// click. It never takes focus. Also shows the progress and outcome of a
// quick capture started from the tray or the CLI.
Item {
  id: root
  objectName: "wakeOverlay"
  visible: false

  required property var service

  Translations { id: tr }

  property bool opened: false
  property string stage: "prompt"   // prompt | capturing | saved | error
  property string statusMessage: ""
  property string reason: "wake"   // wake | drift
  // With both modes calibrated the active mode may be the wrong guess (a
  // moved setup can keep auto-detection stuck in "seated" while standing),
  // so the user picks which baseline to update instead.
  readonly property bool pickMode: !!(service && service.baselines
    && service.baselines.seated && service.baselines.standing)
  property var area: ({ x: 0, y: 0, width: 0, height: 0 })

  function open() {
    area = host.screenGeometry(true)
    opened = true
  }

  function showPrompt(why) {
    reason = why === "drift" ? "drift" : "wake"
    stage = "prompt"
    statusMessage = ""
    open()
    autoHideTimer.interval = 12000
    autoHideTimer.restart()
  }

  // Starts a 2-second capture in the given mode (default: the current one).
  // A rejection is shown on the card (and returned by quickCalibrate).
  function startQuickCapture(mode) {
    if (!service) return
    var m = mode === "standing" || mode === "seated" ? mode : service.postureMode
    autoHideTimer.stop()
    stage = "capturing"
    statusMessage = ""
    open()
    if (service.quickCalibrate(m) === "") service.noteCalibrationResult("capturing", m, "")
  }

  function showResult(ok, msg) {
    stage = ok ? "saved" : "error"
    statusMessage = String(msg || "")
    if (service) service.noteCalibrationResult(ok ? "saved" : "failed", service.calibrationMode, statusMessage)
    autoHideTimer.interval = ok ? 1600 : 3000
    autoHideTimer.restart()
  }

  function dismiss() {
    autoHideTimer.stop()
    opened = false
  }

  Timer {
    id: autoHideTimer
    interval: 12000
    repeat: false
    onTriggered: root.dismiss()
  }

  Connections {
    target: host
    function onScreenChanged() { if (root.opened) root.area = host.screenGeometry(true) }
  }

  property real animOpacity: opened ? 1.0 : 0.0
  Behavior on animOpacity {
    NumberAnimation { duration: root.opened ? 200 : 150; easing.type: Easing.OutCubic }
  }

  readonly property real remainingSec: service ? service.calibrationRemainingSec : 2.0

  Window {
    id: window
    objectName: "wakeWindow"
    // Top-level, not transient for the (windowless) service item, so it
    // shows as soon as it is made visible.
    transientParent: null
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
    color: "transparent"
    visible: (root.opened || root.animOpacity > 0.01) && root.area.width > 0
    width: card.width
    height: card.height
    x: root.area.x + Math.round((root.area.width - width) / 2)
    y: root.area.y + 52

    Rectangle {
      id: card
      width: 390
      height: col.implicitHeight + 24
      color: Theme.alpha(Theme.background, 0.92)
      border.color: root.stage === "saved" ? "#34D399" : Theme.border
      border.width: 2
      radius: Theme.radius
      opacity: root.animOpacity

      Column {
        id: col
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.margins: 14
        spacing: 10

        RowLayout {
          width: parent.width
          spacing: 10

          Shared.PostureIcon {
            iconSize: 18
            color: root.stage === "saved" ? "#34D399" : (root.stage === "error" ? "#FF6B6B" : Theme.accent)
            mode: root.service ? root.service.postureMode : "seated"
          }

          Column {
            Layout.fillWidth: true
            spacing: 2

            Shared.PlainText {
              width: parent.width
              text: root.stage === "capturing" ? tr.t("wake.capturingTitle")
                : (root.stage === "saved" ? tr.t("wake.savedTitle")
                  : (root.stage === "error" ? tr.t("wake.errorTitle") : tr.t("wake.title")))
              color: root.stage === "saved" ? "#34D399" : Theme.text
              font.family: Theme.fontFamily
              font.bold: true
              font.pixelSize: Theme.fontBody
              elide: Text.ElideRight
            }

            Shared.PlainText {
              width: parent.width
              text: root.stage === "capturing"
                ? tr.t("wake.capturingBody").arg(tr.formatNumber(Math.max(1, Math.ceil(root.remainingSec))))
                : (root.statusMessage !== "" ? root.statusMessage
                   : tr.t((root.reason === "drift" ? "wake.driftBody" : "wake.body")
                          + (root.pickMode ? "PickMode" : "")))
              color: Qt.darker(Theme.text, 1.35)
              font.family: Theme.fontFamily
              font.pixelSize: Theme.fontBodySmall
              wrapMode: Text.WordWrap
            }
          }
        }

        // Action buttons (prompt state only)
        Row {
          visible: root.stage === "prompt"
          width: parent.width
          spacing: 8

          // Both baselines exist: "Sitting" / "Standing" (the chosen one
          // becomes the active mode once saved).
          Repeater {
            model: root.pickMode ? ["seated", "standing"] : []

            Btn {
              required property string modelData
              objectName: "wakePick_" + modelData
              width: (parent.width - 16) * 0.36
              height: 30
              // The active mode is highlighted; either can be chosen.
              primary: !!root.service && root.service.postureMode === modelData
              bold: true
              text: tr.t(modelData === "standing" ? "wake.recalibrateStanding" : "wake.recalibrateSeated")
              onClicked: root.startQuickCapture(modelData)
            }
          }

          Rectangle {
            visible: !root.pickMode
            width: (parent.width - 8) * 0.62
            height: 30
            radius: 6
            color: recMouse.containsMouse ? Qt.lighter(Theme.accent, 1.08) : Theme.accent

            Shared.PlainText {
              anchors.centerIn: parent
              text: tr.t("wake.recalibrate")
              color: Theme.onAccent
              font.family: Theme.fontFamily
              font.bold: true
              font.pixelSize: Theme.fontBodySmall
            }

            MouseArea {
              id: recMouse
              objectName: "wakeRecalibrateButton"
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: root.startQuickCapture("")
            }
          }

          Rectangle {
            width: root.pickMode ? (parent.width - 16) * 0.28 : (parent.width - 8) * 0.38
            height: 30
            radius: 6
            color: skipMouse.containsMouse ? Theme.alpha(Theme.text, 0.16) : Theme.alpha(Theme.text, 0.08)

            Shared.PlainText {
              anchors.centerIn: parent
              text: tr.t("wake.skip")
              color: Theme.text
              font.family: Theme.fontFamily
              font.pixelSize: Theme.fontBodySmall
            }

            MouseArea {
              id: skipMouse
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: root.dismiss()
            }
          }
        }

        // Progress bar during the 2 s capture
        Rectangle {
          visible: root.stage === "capturing"
          width: parent.width
          height: 5
          radius: height / 2
          color: Theme.alpha(Theme.text, 0.16)

          Rectangle {
            anchors.left: parent.left
            height: parent.height
            radius: height / 2
            width: parent.width * Math.max(0.08, Math.min(1.0, 1.0 - root.remainingSec / 2.0))
            color: Theme.accent
            Behavior on width { NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }
          }
        }
      }
    }
  }
}
