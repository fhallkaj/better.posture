.pragma library

// Fixed dark palette for the Windows windows (the Omarchy plugin follows the
// shell theme instead). Colors are "#RRGGBB" strings.

var background = "#1E1E2E"
var surface = "#181825"
var text = "#CDD6F4"
var border = "#45475A"
var accent = "#89B4FA"
var onAccent = "#11111B"
var fontFamily = "Segoe UI"

var fontTitle = 15
var fontBody = 13
var fontBodySmall = 12
var fontCaption = 11
var radius = 8

// "#RRGGBB" (or "#AARRGGBB") with the given alpha, as "#AARRGGBB".
function alpha(color, a) {
  var s = String(color)
  var rgb = s.length === 9 ? s.slice(3) : s.slice(1)
  var v = Math.max(0, Math.min(255, Math.round(Number(a) * 255)))
  var hex = v.toString(16)
  return "#" + (hex.length < 2 ? "0" + hex : hex) + rgb
}
