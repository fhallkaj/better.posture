import QtQuick
import "Theme.js" as Theme
import "../.." as Shared

// Flat button used by the dashboard: plain, accent (primary) or selected.
Rectangle {
  id: root

  property string text: ""
  property bool primary: false
  property bool selected: false
  property bool enabledState: true
  property color textColor: primary ? Theme.onAccent : (selected ? Theme.text : Theme.text)
  property int fontSize: Theme.fontBodySmall
  property bool bold: primary
  signal clicked()

  implicitWidth: label.implicitWidth + 16
  implicitHeight: 28
  radius: 6
  color: primary
    ? (mouse.containsMouse && enabledState ? Qt.lighter(Theme.accent, 1.08) : (enabledState ? Theme.accent : Theme.alpha(Theme.accent, 0.35)))
    : (selected ? Theme.alpha(Theme.accent, 0.24)
      : (mouse.containsMouse ? Theme.alpha(Theme.text, 0.12) : Theme.alpha(Theme.text, 0.06)))
  border.width: selected ? 1 : 0
  border.color: Theme.accent

  Shared.PlainText {
    id: label
    anchors.centerIn: parent
    text: root.text
    color: root.textColor
    font.family: Theme.fontFamily
    font.bold: root.bold
    font.pixelSize: root.fontSize
  }

  MouseArea {
    id: mouse
    anchors.fill: parent
    hoverEnabled: true
    enabled: root.enabledState
    cursorShape: root.enabledState ? Qt.PointingHandCursor : Qt.ArrowCursor
    onClicked: root.clicked()
  }
}
