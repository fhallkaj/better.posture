import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.Commons
import qs.Ui

// Click-through fullscreen edge vignette on the focused monitor.
// Uses empty input mask (Region {}) and WlrKeyboardFocus.None so mouse and
// keyboard events pass straight through to windows underneath.
Item {
  id: root

  property string glowMode: "off"     // off | amber | red | break_cyan | stretch_green
  property real targetOpacity: 0.0
  property int thickness: 48
  property bool pulsing: false

  readonly property bool active: glowMode !== "off" && targetOpacity > 0.01
  readonly property color edgeColor: {
    if (glowMode === "red") return "#FF3B30"
    if (glowMode === "amber") return "#FF9F1C"
    if (glowMode === "break_cyan") return "#38BDF8"
    if (glowMode === "stretch_green") return "#4ADE80"
    return "transparent"
  }

  // Smoothly animate master opacity; keep the OverlayWindow mapped until fade-out completes
  property real animatedOpacity: active ? targetOpacity : 0.0
  Behavior on animatedOpacity {
    NumberAnimation {
      duration: root.active ? Style.duration(260) : Style.duration(220)
      easing.type: Easing.OutCubic
    }
  }

  property real pulseFactor: 1.0
  SequentialAnimation {
    id: pulseAnim
    running: root.active && root.pulsing && !Style.reduceMotion
    loops: Animation.Infinite
    NumberAnimation {
      target: root
      property: "pulseFactor"
      to: 0.68
      duration: Style.duration(1700)
      easing.type: Easing.InOutSine
    }
    NumberAnimation {
      target: root
      property: "pulseFactor"
      to: 1.0
      duration: Style.duration(1700)
      easing.type: Easing.InOutSine
    }
    onRunningChanged: if (!running) root.pulseFactor = 1.0
  }

  OverlayWindow {
    id: overlay
    shown: root.active || root.animatedOpacity > 0.005
    shownLayer: WlrLayer.Overlay
    shownKeyboardFocus: WlrKeyboardFocus.None
    WlrLayershell.namespace: "better-posture-glow"
    mask: Region {}

    Item {
      anchors.fill: parent
      opacity: root.animatedOpacity * root.pulseFactor

      // Top soft edge band
      Rectangle {
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        height: root.thickness
        gradient: Gradient {
          orientation: Gradient.Vertical
          GradientStop { position: 0.0; color: root.edgeColor }
          GradientStop { position: 0.45; color: Qt.rgba(root.edgeColor.r, root.edgeColor.g, root.edgeColor.b, 0.52) }
          GradientStop { position: 1.0; color: "transparent" }
        }
      }

      // Bottom soft edge band
      Rectangle {
        anchors.bottom: parent.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        height: root.thickness
        gradient: Gradient {
          orientation: Gradient.Vertical
          GradientStop { position: 0.0; color: "transparent" }
          GradientStop { position: 0.55; color: Qt.rgba(root.edgeColor.r, root.edgeColor.g, root.edgeColor.b, 0.52) }
          GradientStop { position: 1.0; color: root.edgeColor }
        }
      }

      // Left soft edge band
      Rectangle {
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        anchors.left: parent.left
        width: root.thickness
        gradient: Gradient {
          orientation: Gradient.Horizontal
          GradientStop { position: 0.0; color: root.edgeColor }
          GradientStop { position: 0.45; color: Qt.rgba(root.edgeColor.r, root.edgeColor.g, root.edgeColor.b, 0.52) }
          GradientStop { position: 1.0; color: "transparent" }
        }
      }

      // Right soft edge band
      Rectangle {
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        anchors.right: parent.right
        width: root.thickness
        gradient: Gradient {
          orientation: Gradient.Horizontal
          GradientStop { position: 0.0; color: "transparent" }
          GradientStop { position: 0.55; color: Qt.rgba(root.edgeColor.r, root.edgeColor.g, root.edgeColor.b, 0.52) }
          GradientStop { position: 1.0; color: root.edgeColor }
        }
      }
    }
  }
}
