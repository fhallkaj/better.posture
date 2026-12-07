import QtQuick
import QtQuick.Window
import "Theme.js" as Theme
import "../.." as Shared

// Calm, non-blocking ergonomic reminder pill above the taskbar. It never
// takes focus; a click on the pill dismisses it.
Item {
  id: root
  objectName: "breakPill"
  visible: false

  property bool opened: false
  property string kind: "eye"      // sitBreak | eye | stretch | hydration
  property string title: ""
  property string body: ""
  property int totalSeconds: 0
  property int remainingSeconds: 0

  signal finished(string pillKind)

  Translations { id: tr }

  readonly property color accentColor: {
    if (kind === "sitBreak") return "#38BDF8"
    if (kind === "stretch") return "#FF9F1C"
    if (kind === "hydration") return "#34D399"
    return Theme.accent
  }

  function show(pillKind, pillTitle, pillBody, durationSec) {
    kind = pillKind || "eye"
    title = String(pillTitle || "")
    body = String(pillBody || "")
    totalSeconds = Math.max(3, Math.round(Number(durationSec) || 8))
    remainingSeconds = totalSeconds
    area = host.screenGeometry(true)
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

  Connections {
    target: host
    function onScreenChanged() { if (root.opened) root.area = host.screenGeometry(true) }
  }

  property real animOpacity: opened ? 1.0 : 0.0
  Behavior on animOpacity {
    NumberAnimation { duration: root.opened ? 180 : 120; easing.type: Easing.OutCubic }
  }

  property var area: ({ x: 0, y: 0, width: 0, height: 0 })

  Window {
    id: window
    objectName: "pillWindow"
    // Top-level, not transient for the (windowless) service item, so it
    // shows as soon as it is made visible.
    transientParent: null
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
    color: "transparent"
    visible: (root.opened || root.animOpacity > 0.01) && root.area.width > 0
    width: card.width
    height: card.height
    x: root.area.x + Math.round((root.area.width - width) / 2)
    y: root.area.y + root.area.height - height - 48

    Rectangle {
      id: card
      width: 380
      height: contentCol.implicitHeight + 24
      color: Theme.alpha(Theme.background, 0.96)
      border.color: Theme.border
      border.width: 2
      radius: Theme.radius
      opacity: root.animOpacity

      MouseArea {
        anchors.fill: parent
        cursorShape: Qt.PointingHandCursor
        onClicked: root.dismiss()
      }

      Column {
        id: contentCol
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.margins: 16
        spacing: 8

        Row {
          spacing: 10
          width: parent.width

          Shared.PostureIcon {
            iconSize: 20
            color: root.accentColor
            mode: root.kind === "sitBreak" ? "standing" : "seated"
            anchors.verticalCenter: parent.verticalCenter
          }

          Column {
            spacing: 2
            width: parent.width - 70

            Shared.PlainText {
              text: root.title
              color: Theme.text
              font.family: Theme.fontFamily
              font.bold: true
              font.pixelSize: Theme.fontBody
              elide: Text.ElideRight
              width: parent.width
            }

            Shared.PlainText {
              text: root.body
              color: Qt.darker(Theme.text, 1.35)
              font.family: Theme.fontFamily
              font.pixelSize: Theme.fontBodySmall
              wrapMode: Text.WordWrap
              width: parent.width
            }
          }

          Shared.PlainText {
            visible: root.remainingSeconds > 0
            text: tr.formatNumber(root.remainingSeconds) + "s"
            color: root.accentColor
            font.family: Theme.fontFamily
            font.bold: true
            font.pixelSize: Theme.fontBody
            anchors.verticalCenter: parent.verticalCenter
          }
        }

        // Countdown progress bar
        Rectangle {
          width: parent.width
          height: 4
          radius: height / 2
          color: Theme.alpha(Theme.text, 0.16)
          visible: root.totalSeconds > 0

          Rectangle {
            anchors.left: parent.left
            height: parent.height
            radius: height / 2
            width: parent.width * (root.totalSeconds > 0 ? (root.remainingSeconds / root.totalSeconds) : 0)
            color: root.accentColor
            Behavior on width { NumberAnimation { duration: 220; easing.type: Easing.OutCubic } }
          }
        }
      }
    }
  }
}
