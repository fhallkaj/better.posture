import QtQuick

// Placeholder until the break pill window lands with the UI port: reminders
// go to a tray notification, and the countdown keeps Service.qml's
// "finished" cue (done chime) working.
Item {
  id: root
  visible: false

  property bool opened: false
  property string kind: "eye"      // sitBreak | eye | stretch | hydration
  property string title: ""
  property string body: ""
  property int totalSeconds: 0
  property int remainingSeconds: 0

  signal finished(string pillKind)

  function show(pillKind, pillTitle, pillBody, durationSec) {
    kind = pillKind
    title = pillTitle
    body = pillBody
    totalSeconds = Math.max(1, Math.round(durationSec))
    remainingSeconds = totalSeconds
    opened = true
    countdown.restart()
    // No pill window yet: deliver the reminder as a tray notification.
    host.notify(true, pillTitle + " — " + pillBody)
  }

  function dismiss() {
    countdown.stop()
    opened = false
  }

  Timer {
    id: countdown
    interval: 1000
    repeat: true
    onTriggered: {
      root.remainingSeconds--
      if (root.remainingSeconds <= 0) {
        stop()
        root.opened = false
        root.finished(root.kind)
      }
    }
  }
}
