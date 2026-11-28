import QtQuick

// Plain-text wrapper enforcing Text.PlainText on every plugin text sink,
// preventing QML AutoText from interpreting dynamic strings as rich markup.
Text {
  textFormat: Text.PlainText
}
