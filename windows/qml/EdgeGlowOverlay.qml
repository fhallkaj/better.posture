import QtQuick
import QtQuick.Window
import "Theme.js" as Theme

// Click-through screen-edge glow on the primary screen. Four thin strip
// windows rather than one fullscreen window, so Windows never treats the
// overlay as a fullscreen app; none take focus or mouse input.
Item {
  id: root
  objectName: "edgeGlow"
  visible: false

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
  readonly property color midColor: Qt.rgba(edgeColor.r, edgeColor.g, edgeColor.b, 0.52)

  // Smoothly animate master opacity; keep the windows mapped until fade-out completes
  property real animatedOpacity: active ? targetOpacity : 0.0
  Behavior on animatedOpacity {
    NumberAnimation { duration: root.active ? 260 : 220; easing.type: Easing.OutCubic }
  }

  property real pulseFactor: 1.0
  SequentialAnimation {
    running: root.active && root.pulsing
    loops: Animation.Infinite
    NumberAnimation { target: root; property: "pulseFactor"; to: 0.68; duration: 1700; easing.type: Easing.InOutSine }
    NumberAnimation { target: root; property: "pulseFactor"; to: 1.0; duration: 1700; easing.type: Easing.InOutSine }
    onRunningChanged: if (!running) root.pulseFactor = 1.0
  }

  readonly property bool shown: active || animatedOpacity > 0.005
  // Primary screen geometry, refreshed whenever the glow appears.
  property var geo: ({ x: 0, y: 0, width: 0, height: 0 })
  onShownChanged: if (shown) geo = host.screenGeometry(false)
  Connections {
    target: host
    function onScreenChanged() { if (root.shown) root.geo = host.screenGeometry(false) }
  }

  readonly property int band: Math.max(4, Math.min(thickness, Math.floor(Math.min(geo.width, geo.height) / 4)))

  component Edge: Window {
    id: edge
    objectName: "glowEdge"
    property int side: 0              // 0 top, 1 bottom, 2 left, 3 right
    readonly property bool vertical: side >= 2
    // Top-level, not transient for the (windowless) service item, so it
    // shows as soon as it is made visible.
    transientParent: null
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
      | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus
    color: "transparent"
    visible: root.shown && root.geo.width > 0
    x: root.geo.x + (side === 3 ? root.geo.width - root.band : 0)
    y: root.geo.y + (side === 1 ? root.geo.height - root.band : 0)
    width: vertical ? root.band : root.geo.width
    height: vertical ? root.geo.height : root.band

    Rectangle {
      anchors.fill: parent
      opacity: root.animatedOpacity * root.pulseFactor
      gradient: Gradient {
        orientation: edge.vertical ? Gradient.Horizontal : Gradient.Vertical
        // The strip's screen edge is at 0 for top/left and at 1 for bottom/right.
        GradientStop { position: 0.0; color: edge.side === 0 || edge.side === 2 ? root.edgeColor : "transparent" }
        GradientStop { position: edge.side === 0 || edge.side === 2 ? 0.45 : 0.55; color: root.midColor }
        GradientStop { position: 1.0; color: edge.side === 0 || edge.side === 2 ? "transparent" : root.edgeColor }
      }
    }
  }

  Edge { side: 0 }
  Edge { side: 1 }
  Edge { side: 2 }
  Edge { side: 3 }
}
