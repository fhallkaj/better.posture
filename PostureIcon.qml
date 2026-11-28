import QtQuick

// Crisp vector posture silhouette for the Omarchy bar (no Nerd Font PUA glyph
// dependency). Visually hunches its spine & juts its head forward during
// turtle-neck/slouch alerts, straightens when upright, and stands in standing mode.
Canvas {
  id: root

  property color color: "#CDD6F4"
  property string mode: "seated"     // seated | standing
  property bool hunched: false       // true during grace / amber / red posture drift
  property bool paused: false
  property int iconSize: 16

  width: iconSize
  height: iconSize

  onColorChanged: requestPaint()
  onModeChanged: requestPaint()
  onHunchedChanged: requestPaint()
  onPausedChanged: requestPaint()
  onIconSizeChanged: requestPaint()

  onPaint: {
    var ctx = getContext("2d")
    ctx.reset()
    ctx.clearRect(0, 0, width, height)

    var s = Math.min(width, height) / 16.0
    ctx.scale(s, s)
    ctx.strokeStyle = root.color
    ctx.fillStyle = root.color
    ctx.lineCap = "round"
    ctx.lineJoin = "round"

    if (root.mode === "standing") {
      // Head
      ctx.beginPath()
      ctx.arc(8.0, 3.0, 1.9, 0, Math.PI * 2)
      ctx.fill()
      // Upright torso
      ctx.lineWidth = 1.9
      ctx.beginPath()
      ctx.moveTo(8.0, 5.4)
      ctx.lineTo(8.0, 10.2)
      ctx.stroke()
      // Legs
      ctx.lineWidth = 1.7
      ctx.beginPath()
      ctx.moveTo(8.0, 10.2)
      ctx.lineTo(6.2, 14.4)
      ctx.moveTo(8.0, 10.2)
      ctx.lineTo(9.8, 14.4)
      ctx.stroke()
    } else if (root.hunched) {
      // Hunched / turtle-neck seated silhouette: head juts forward, curved upper back
      ctx.beginPath()
      ctx.arc(10.6, 3.8, 1.95, 0, Math.PI * 2)
      ctx.fill()

      ctx.lineWidth = 2.0
      ctx.beginPath()
      // Curved hunchback spine from forward neck back down to hips
      ctx.moveTo(9.6, 5.7)
      ctx.quadraticCurveTo(5.2, 6.2, 5.6, 10.6)
      // Thighs forward
      ctx.lineTo(10.8, 10.6)
      // Lower leg down
      ctx.lineTo(11.4, 14.2)
      ctx.stroke()
    } else {
      // Upright seated silhouette: aligned head over straight spine
      ctx.beginPath()
      ctx.arc(6.6, 3.0, 1.95, 0, Math.PI * 2)
      ctx.fill()

      ctx.lineWidth = 2.0
      ctx.beginPath()
      // Straight vertical spine
      ctx.moveTo(6.6, 5.5)
      ctx.lineTo(6.6, 10.6)
      // Thighs forward
      ctx.lineTo(11.2, 10.6)
      // Lower leg down
      ctx.lineTo(11.2, 14.2)
      ctx.stroke()
    }

    if (root.paused) {
      ctx.lineWidth = 1.6
      ctx.beginPath()
      ctx.moveTo(2.4, 13.6)
      ctx.lineTo(13.6, 2.4)
      ctx.stroke()
    }
  }
}
