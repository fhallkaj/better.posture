import QtQuick

// Placeholder: the click-through screen-edge glow window lands with the UI
// port. Keeps Service.qml's bindings intact meanwhile.
QtObject {
  property string glowMode: "off"     // off | amber | red | break_cyan | stretch_green
  property real targetOpacity: 0.0
  property int thickness: 48
  property bool pulsing: false
}
