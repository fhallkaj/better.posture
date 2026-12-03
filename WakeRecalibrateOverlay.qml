import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Sleek, translucent floating prompt shown on top after boot, wake from sleep,
// or when the camera setup has moved since calibration
// so laptop users can re-zero their posture baseline in 2 seconds with one click.
// Clicks outside the card pass straight through (mask: Region { item: card }).
Item {
  id: root

  required property var service

  Commons.Translations {
    id: tr
    directory: Qt.resolvedUrl("i18n")
  }

  property bool opened: false
  property string stage: "prompt"   // prompt | capturing | saved | error
  property string statusMessage: ""
  property string reason: "wake"   // wake | drift
  // With both modes calibrated the active mode may be the wrong guess (a
  // moved setup can keep auto-detection stuck in "seated" while standing),
  // so the user picks which baseline to update instead.
  readonly property bool pickMode: !!(service && service.baselines
    && service.baselines.seated && service.baselines.standing)

  function showPrompt(why) {
    reason = why === "drift" ? "drift" : "wake"
    stage = "prompt"
    statusMessage = ""
    opened = true
    autoHideTimer.interval = 12000
    autoHideTimer.restart()
  }

  // Saving a baseline also makes its mode the active one.
  function startQuickCapture(modeName) {
    if (!service) return
    autoHideTimer.stop()
    stage = "capturing"
    statusMessage = ""
    service.quickCalibrate(modeName || service.postureMode)
  }

  function showResult(ok, msg) {
    stage = ok ? "saved" : "error"
    statusMessage = String(msg || "")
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

  property real animOpacity: opened ? 1.0 : 0.0
  Behavior on animOpacity {
    NumberAnimation {
      duration: root.opened ? Style.duration(200) : Style.duration(150)
      easing.type: Easing.OutCubic
    }
  }

  OverlayWindow {
    id: window
    shown: root.opened || root.animOpacity > 0.01
    shownLayer: WlrLayer.Overlay
    shownKeyboardFocus: WlrKeyboardFocus.None
    WlrLayershell.namespace: "better-posture-wake"
    mask: Region { item: root.opened ? card : null }

    BorderSurface {
      id: card
      width: Style.space(390)
      height: col.implicitHeight + Style.space(24)
      anchors.horizontalCenter: parent.horizontalCenter
      anchors.top: parent.top
      anchors.topMargin: Style.space(52)
      color: Util.alpha(Commons.Color.popups.background, 0.88)
      borderSpec: Border.surfaceSpec(
        "popups",
        "border",
        root.stage === "saved" ? "#34D399" : Commons.Color.popups.border,
        Math.max(1, Style.space(2))
      )
      radius: Style.cornerRadius > 0 ? Style.cornerRadius : Style.space(8)
      opacity: root.animOpacity
      scale: root.opened ? 1.0 : 0.96

      Behavior on scale {
        NumberAnimation {
          duration: Style.duration(200)
          easing.type: Easing.Bezier
          easing.bezierCurve: Style.easeOut
        }
      }

      Column {
        id: col
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.margins: Style.space(14)
        spacing: Style.space(10)

        RowLayout {
          width: parent.width
          spacing: Style.space(10)

          PostureIcon {
            iconSize: Style.space(18)
            color: root.stage === "saved" ? "#34D399"
              : (root.stage === "error" ? "#FF6B6B" : Commons.Color.accent)
            mode: root.service ? root.service.postureMode : "seated"
          }

          Column {
            Layout.fillWidth: true
            spacing: Style.space(2)

            PlainText {
              width: parent.width
              text: root.stage === "capturing"
                ? tr.t("wake.capturingTitle")
                : (root.stage === "saved"
                  ? tr.t("wake.savedTitle")
                  : (root.stage === "error" ? tr.t("wake.errorTitle") : tr.t("wake.title")))
              color: root.stage === "saved" ? "#34D399" : Commons.Color.popups.text
              font.family: Style.font.family
              font.bold: true
              font.pixelSize: Style.font.body
              elide: Text.ElideRight
            }

            PlainText {
              width: parent.width
              text: root.stage === "capturing"
                ? tr.t("wake.capturingBody").arg(
                    Commons.I18n.formatNumber(Math.max(1, Math.ceil(root.service ? root.service.calibrationRemainingSec : 2)))
                  )
                : (root.statusMessage !== "" ? root.statusMessage
                   : tr.t((root.reason === "drift" ? "wake.driftBody" : "wake.body")
                          + (root.pickMode ? "PickMode" : "")))
              color: Qt.darker(Commons.Color.popups.text, 1.35)
              font.family: Style.font.family
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
            }
          }
        }

        // Action buttons (prompt state only)
        Row {
          visible: root.stage === "prompt"
          width: parent.width
          spacing: Style.space(8)

          Repeater {
            model: root.pickMode ? ["seated", "standing"] : []

            Rectangle {
              required property string modelData
              readonly property bool current: root.service && root.service.postureMode === modelData
              width: (parent.width - Style.space(16)) * 0.36
              height: Style.space(30)
              radius: Math.min(Style.space(6), Style.cornerRadius > 0 ? Style.cornerRadius : Style.space(5))
              color: modeMouse.containsMouse
                ? Qt.lighter(Commons.Color.accent, 1.08)
                : (current ? Commons.Color.accent : Util.alpha(Commons.Color.accent, 0.55))

              PlainText {
                anchors.centerIn: parent
                text: tr.t(modelData === "standing" ? "wake.recalibrateStanding" : "wake.recalibrateSeated")
                color: Commons.Color.background
                font.family: Style.font.family
                font.bold: true
                font.pixelSize: Style.font.bodySmall
              }

              MouseArea {
                id: modeMouse
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: root.startQuickCapture(parent.modelData)
              }
            }
          }

          Rectangle {
            visible: !root.pickMode
            width: (parent.width - Style.space(8)) * 0.62
            height: Style.space(30)
            radius: Math.min(Style.space(6), Style.cornerRadius > 0 ? Style.cornerRadius : Style.space(5))
            color: recMouse.containsMouse ? Qt.lighter(Commons.Color.accent, 1.08) : Commons.Color.accent

            PlainText {
              anchors.centerIn: parent
              text: tr.t("wake.recalibrate")
              color: Commons.Color.background
              font.family: Style.font.family
              font.bold: true
              font.pixelSize: Style.font.bodySmall
            }

            MouseArea {
              id: recMouse
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: root.startQuickCapture("")
            }
          }

          Rectangle {
            width: root.pickMode ? (parent.width - Style.space(16)) * 0.28 : (parent.width - Style.space(8)) * 0.38
            height: Style.space(30)
            radius: Math.min(Style.space(6), Style.cornerRadius > 0 ? Style.cornerRadius : Style.space(5))
            color: skipMouse.containsMouse
              ? Util.alpha(Commons.Color.popups.text, 0.16)
              : Util.alpha(Commons.Color.popups.text, 0.08)

            PlainText {
              anchors.centerIn: parent
              text: tr.t("wake.skip")
              color: Commons.Color.popups.text
              font.family: Style.font.family
              font.pixelSize: Style.font.bodySmall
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

        // Progress bar during 2s capture
        Rectangle {
          visible: root.stage === "capturing"
          width: parent.width
          height: Style.space(5)
          radius: height / 2
          color: Util.alpha(Commons.Color.popups.text, 0.16)

          Rectangle {
            anchors.left: parent.left
            height: parent.height
            radius: height / 2
            width: parent.width * Math.max(0.08, Math.min(1.0, 1.0 - ((root.service ? root.service.calibrationRemainingSec : 2.0) / 2.0)))
            color: Commons.Color.accent

            Behavior on width {
              NumberAnimation { duration: Style.duration(160); easing.type: Easing.OutCubic }
            }
          }
        }
      }
    }
  }
}
