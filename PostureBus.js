.pragma library

// Shared in-process bridge between Service.qml (singleton background service)
// and Panel.qml (bar widget instance(s)). Omarchy's third-party PluginBarApi
// intentionally omits bar.shell.serviceFor(), so this library-scoped JS module
// hands Panel.qml a direct live reference to its own plugin's Service.qml.

var _service = null
var _listeners = []

function service() {
  return _service
}

function listenerCount() {
  return _listeners.length
}

function register(svc) {
  _service = svc || null
  var copy = _listeners.slice()
  for (var i = 0; i < copy.length; i++) {
    try {
      copy[i](_service)
    } catch (e) {}
  }
}

function subscribe(fn) {
  if (typeof fn !== "function") return
  if (_listeners.indexOf(fn) === -1) _listeners.push(fn)
  try {
    fn(_service)
  } catch (e) {}
}

function unsubscribe(fn) {
  var idx = _listeners.indexOf(fn)
  if (idx !== -1) _listeners.splice(idx, 1)
}
