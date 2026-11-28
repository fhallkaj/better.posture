import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Calm, non-blocking ergonomic reminder pill styled with Omarchy's native
// BorderSurface + live theme tokens. Clicks pass straight through (mask: Region {}).
Item {
  id: root

  property bool opened: false
  property string kind: "eye"      // sitBreak | eye | stretch | hydration
  property string title: ""
  property string body: ""
  property int totalSeconds: 0
  property int remainingSeconds: 0

  signal finished(string pillKind)

  readonly property color accentColor: {
    if (kind === "sitBreak") return "#38BDF8"
    if (kind === "stretch") return "#FF9F1C"
    if (kind === "hydration") return "#34D399"
    return Commons.Color.accent
  }

  readonly property string glyph: {
    if (kind === "sitBreak") return "󰙃"
    if (kind === "stretch") return "󰛐"
    if (kind === "hydration") return "󰖌"
    return "󰈈"
  }

  function show(pillKind, pillTitle, pillBody, durationSec) {
    kind = pillKind || "eye"
    title = String(pillTitle || "")
    body = String(pillBody || "")
    totalSeconds = Math.max(3, Math.round(Number(durationSec) || 8))
    remainingSeconds = totalSeconds
    opened = true
    countdownTimer.restart()
  }

  function dismiss() {
    countdownTimer.stop()
    opened = false
  }

  Timer {
    id: countdownTimer
    interval: 1000
    repeat: true
    onTriggered: {
      if (root.remainingSeconds <= 1) {
        var doneKind = root.kind
        root.dismiss()
        root.finished(doneKind)
      } else {
        root.remainingSeconds -= 1
      }
    }
  }

  property real animOpacity: opened ? 1.0 : 0.0
  Behavior on animOpacity {
    NumberAnimation {
      duration: root.opened ? Style.duration(180) : Style.duration(120)
      easing.type: Easing.OutCubic
    }
  }

  OverlayWindow {
    id: window
    shown: root.opened || root.animOpacity > 0.01
    shownLayer: WlrLayer.Overlay
    shownKeyboardFocus: WlrKeyboardFocus.None
    WlrLayershell.namespace: "better-posture-pill"
    // Clicks pass straight through everywhere except the pill itself,
    // allowing a quick click directly on the pill to dismiss it.
    mask: Region { item: root.opened ? card : null }

    BorderSurface {
      id: card
      width: Math.min(Style.space(410), Math.max(Style.space(280), contentCol.implicitWidth + Style.space(32)))
      height: contentCol.implicitHeight + Style.space(24)
      anchors.horizontalCenter: parent.horizontalCenter
      anchors.bottom: parent.bottom
      anchors.bottomMargin: Style.space(64)
      color: Util.alpha(Commons.Color.popups.background, 0.96)
      borderSpec: Border.surfaceSpec("popups", "border", Commons.Color.popups.border, Math.max(1, Style.space(2)))
      radius: Style.cornerRadius
      opacity: root.animOpacity
      scale: root.opened ? 1.0 : 0.96

      MouseArea {
        anchors.fill: parent
        cursorShape: Qt.PointingHandCursor
        onClicked: root.dismiss()
      }

      Behavior on scale {
        NumberAnimation {
          duration: Style.duration(180)
          easing.type: Easing.Bezier
          easing.bezierCurve: Style.easeOut
        }
      }

      Column {
        id: contentCol
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.margins: Style.space(16)
        spacing: Style.space(8)

        Row {
          spacing: Style.space(10)
          width: parent.width

          PlainText {
            text: root.glyph
            color: root.accentColor
            font.family: Style.font.family
            font.pixelSize: Style.font.title + 4
            anchors.verticalCenter: parent.verticalCenter
          }

          Column {
            spacing: Style.space(2)
            width: parent.width - Style.space(64)

            PlainText {
              text: root.title
              color: Commons.Color.popups.text
              font.family: Style.font.family
              font.bold: true
              font.pixelSize: Style.font.body
              elide: Text.ElideRight
              width: parent.width
            }

            PlainText {
              text: root.body
              color: Qt.darker(Commons.Color.popups.text, 1.35)
              font.family: Style.font.family
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
              width: parent.width
            }
          }

          PlainText {
            visible: root.remainingSeconds > 0
            text: Commons.I18n.formatNumber(root.remainingSeconds) + "s"
            color: root.accentColor
            font.family: Style.font.family
            font.bold: true
            font.pixelSize: Style.font.body
            anchors.verticalCenter: parent.verticalCenter
          }
        }

        // Countdown progress bar (especially helpful for 20-20-20 and 30s stretch)
        Rectangle {
          width: parent.width
          height: Math.max(3, Style.space(4))
          radius: height / 2
          color: Util.alpha(Commons.Color.popups.text, 0.16)
          visible: root.totalSeconds > 0

          Rectangle {
            anchors.left: parent.left
            height: parent.height
            radius: height / 2
            width: parent.width * (root.totalSeconds > 0 ? (root.remainingSeconds / root.totalSeconds) : 0)
            color: root.accentColor

            Behavior on width {
              NumberAnimation { duration: Style.duration(220); easing.type: Easing.OutCubic }
            }
          }
        }
      }
    }
  }
}
