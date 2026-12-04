import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Commons as Commons

// Interactive Seated / Standing baseline calibration view inside the popup panel.
// Displays the live in-memory skeleton preview streamed from posture_worker.py
// (never written to disk) with green framing guidance and a 3-second countdown.
Column {
  id: root

  required property var service
  required property color foreground
  required property color dim
  required property string fontFamily
  property real panelWidth: Style.space(348)

  Commons.Translations {
    id: tr
    directory: Qt.resolvedUrl("i18n")
  }

  width: panelWidth
  spacing: Style.space(12)

  readonly property string activeMode: service ? service.calibrationMode : "seated"
  readonly property bool running: service ? service.calibrationRunning : false
  readonly property bool framingOk: service ? service.framingOk : false

  // Header row with Back/Cancel
  RowLayout {
    width: parent.width
    spacing: Style.space(8)

    Column {
      Layout.fillWidth: true
      spacing: Style.space(2)

      PlainText {
        text: tr.t("calibrate.title")
        color: root.foreground
        font.family: root.fontFamily
        font.bold: true
        font.pixelSize: Style.font.title
      }

      PlainText {
        text: tr.t("calibrate.subtitle")
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
        width: parent.width
      }
    }

    Rectangle {
      width: cancelLabel.implicitWidth + Style.space(16)
      height: Style.space(28)
      radius: Math.min(Style.space(6), Style.cornerRadius)
      color: cancelMouse.containsMouse ? Util.alpha(root.foreground, 0.14) : Util.alpha(root.foreground, 0.08)

      PlainText {
        id: cancelLabel
        anchors.centerIn: parent
        text: tr.t("action.cancel")
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
      }

      MouseArea {
        id: cancelMouse
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: if (root.service) root.service.closeCalibration()
      }
    }
  }

  // Seated / Standing target selector
  Row {
    width: parent.width
    spacing: Style.space(8)

    Repeater {
      model: [
        { id: "seated", label: tr.t("mode.seated"), saved: root.service ? root.service.hasSeatedBaseline : false },
        { id: "standing", label: tr.t("mode.standing"), saved: root.service ? root.service.hasStandingBaseline : false }
      ]

      delegate: Rectangle {
        required property var modelData
        readonly property bool selected: root.activeMode === modelData.id
        width: (root.width - Style.space(8)) / 2
        height: Style.space(32)
        radius: Math.min(Style.space(6), Style.cornerRadius)
        color: selected ? Util.alpha(Commons.Color.accent, 0.22) : Util.alpha(root.foreground, 0.07)
        border.width: 1
        border.color: selected ? Commons.Color.accent : Util.alpha(root.foreground, 0.14)

        Row {
          anchors.centerIn: parent
          spacing: Style.space(6)

          PlainText {
            text: modelData.saved ? "󰄬" : "○"
            color: modelData.saved ? "#34D399" : root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.body
            anchors.verticalCenter: parent.verticalCenter
          }

          PlainText {
            text: modelData.label
            color: selected ? root.foreground : root.dim
            font.family: root.fontFamily
            font.bold: selected
            font.pixelSize: Style.font.body
            anchors.verticalCenter: parent.verticalCenter
          }
        }

        MouseArea {
          anchors.fill: parent
          cursorShape: Qt.PointingHandCursor
          // Fixed while a capture runs or awaits review ("Keep anyway" saves
          // the reviewed capture under its own mode).
          enabled: !root.running && !(root.service && root.service.pendingBaseline)
          onClicked: if (root.service) root.service.calibrationMode = modelData.id
        }
      }
    }
  }

  // Live in-memory preview box
  Rectangle {
    id: previewFrame
    width: parent.width
    height: Math.round(parent.width * 0.62)
    radius: Math.min(Style.space(8), Style.cornerRadius)
    color: "#111318"
    border.width: 1
    border.color: root.framingOk ? "#34D399" : Util.alpha(root.foreground, 0.2)
    clip: true

    Image {
      anchors.fill: parent
      fillMode: Image.PreserveAspectCrop
      cache: false
      asynchronous: false
      source: root.service ? root.service.previewFrameUrl : ""
      visible: source !== ""
    }

    PlainText {
      anchors.centerIn: parent
      visible: !root.service || root.service.previewFrameUrl === ""
      text: root.service && root.service.cameraBlocked
        ? tr.t("state.cameraBlocked")
        : root.service && root.service.workerStatus === "camera_busy"
        ? tr.t("state.cameraBusy")
        : "..."
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.body
    }

    // Countdown overlay during active 3s capture
    Rectangle {
      anchors.fill: parent
      visible: root.running
      color: Qt.rgba(0, 0, 0, 0.36)

      Column {
        anchors.centerIn: parent
        spacing: Style.space(4)

        PlainText {
          anchors.horizontalCenter: parent.horizontalCenter
          text: root.service && root.service.calibrationRemainingSec > 0.3
            ? Commons.I18n.formatNumber(Math.ceil(root.service.calibrationRemainingSec))
            : "●"
          color: "#FFFFFF"
          font.family: root.fontFamily
          font.bold: true
          font.pixelSize: Style.space(40)
        }

        PlainText {
          anchors.horizontalCenter: parent.horizontalCenter
          text: root.service && root.service.calibrationRemainingSec > 0.3
            ? tr.t("calibrate.countdown").arg(Commons.I18n.formatNumber(Math.ceil(root.service.calibrationRemainingSec)))
            : tr.t("calibrate.capturing")
          color: "#E5E7EB"
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
        }
      }
    }
  }

  // Framing status row
  Row {
    width: parent.width
    spacing: Style.space(6)

    Rectangle {
      width: Style.space(8)
      height: Style.space(8)
      radius: width / 2
      anchors.verticalCenter: parent.verticalCenter
      color: root.framingOk ? "#34D399" : "#FF9F1C"
    }

    PlainText {
      text: root.framingOk ? tr.t("calibrate.framingOk") : tr.t("calibrate.framingBad")
      color: root.framingOk ? "#34D399" : "#FF9F1C"
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      elide: Text.ElideRight
      width: parent.width - Style.space(16)
    }
  }

  // Saved / error feedback notice
  Rectangle {
    visible: !!root.service && root.service.calibrationNotice !== ""
    width: parent.width
    height: noticeText.implicitHeight + Style.space(12)
    radius: Math.min(Style.space(6), Style.cornerRadius)
    color: root.service && root.service.calibrationNoticeError
      ? Util.alpha("#FF3B30", 0.18)
      : Util.alpha("#34D399", 0.18)

    PlainText {
      id: noticeText
      anchors.fill: parent
      anchors.margins: Style.space(6)
      text: root.service ? root.service.calibrationNotice : ""
      color: root.service && root.service.calibrationNoticeError ? "#FF6B6B" : "#34D399"
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      wrapMode: Text.WordWrap
    }
  }

  // Baseline quality review: shown instead of the capture button when the
  // capture looks like bad posture. Retake (default) or keep anyway.
  Rectangle {
    readonly property var warnings: root.service ? root.service.pendingBaselineWarnings : []
    visible: !!root.service && !!root.service.pendingBaseline
    width: parent.width
    height: reviewCol.implicitHeight + Style.space(16)
    radius: Math.min(Style.space(6), Style.cornerRadius)
    color: Util.alpha("#FF9F1C", 0.14)
    border.width: 1
    border.color: Util.alpha("#FF9F1C", 0.45)

    Column {
      id: reviewCol
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.top: parent.top
      anchors.margins: Style.space(8)
      spacing: Style.space(6)

      PlainText {
        width: parent.width
        text: tr.t("baseline.review.title")
        color: "#FF9F1C"
        font.family: root.fontFamily
        font.bold: true
        font.pixelSize: Style.font.body
        wrapMode: Text.WordWrap
      }

      Repeater {
        model: parent.parent.warnings
        delegate: PlainText {
          required property var modelData
          width: reviewCol.width
          text: "• " + modelData
          color: root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
          wrapMode: Text.WordWrap
        }
      }

      PlainText {
        width: parent.width
        text: tr.t("baseline.review.body")
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        wrapMode: Text.WordWrap
      }

      Row {
        spacing: Style.space(8)

        Rectangle {
          width: retakeLbl.implicitWidth + Style.space(18)
          height: Style.space(30)
          radius: Math.min(Style.space(6), Style.cornerRadius)
          color: retakeMouse.containsMouse ? Qt.lighter(Commons.Color.accent, 1.08) : Commons.Color.accent

          PlainText {
            id: retakeLbl
            anchors.centerIn: parent
            text: tr.t("baseline.review.retake")
            color: Commons.Color.background
            font.family: root.fontFamily
            font.bold: true
            font.pixelSize: Style.font.bodySmall
          }

          MouseArea {
            id: retakeMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: if (root.service) root.service.retakePendingBaseline()
          }
        }

        Rectangle {
          width: keepLbl.implicitWidth + Style.space(18)
          height: Style.space(30)
          radius: Math.min(Style.space(6), Style.cornerRadius)
          color: keepMouse.containsMouse ? Util.alpha(root.foreground, 0.14) : Util.alpha(root.foreground, 0.08)

          PlainText {
            id: keepLbl
            anchors.centerIn: parent
            text: tr.t("baseline.review.keep")
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
          }

          MouseArea {
            id: keepMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: if (root.service) root.service.keepPendingBaseline()
          }
        }
      }
    }
  }

  // Start 3s capture button
  Rectangle {
    visible: !root.service || !root.service.pendingBaseline
    width: parent.width
    height: Style.space(36)
    radius: Math.min(Style.space(6), Style.cornerRadius)
    color: root.running
      ? Util.alpha(Commons.Color.accent, 0.35)
      : (captureMouse.containsMouse ? Qt.lighter(Commons.Color.accent, 1.08) : Commons.Color.accent)

    PlainText {
      anchors.centerIn: parent
      text: root.running
        ? tr.t("calibrate.capturing")
        : (root.service && root.service.calibrationAutoReady && root.framingOk
          ? tr.t("calibrate.autoHold")
          : tr.t("action.startCountdown"))
      color: Commons.Color.background
      font.family: root.fontFamily
      font.bold: true
      font.pixelSize: Style.font.body
    }

    MouseArea {
      id: captureMouse
      anchors.fill: parent
      hoverEnabled: true
      enabled: !root.running
      cursorShape: root.running ? Qt.ArrowCursor : Qt.PointingHandCursor
      onClicked: if (root.service) root.service.startCalibrationCapture(root.activeMode)
    }
  }

  // Privacy & standing desk hint
  PlainText {
    width: parent.width
    text: tr.t("calibrate.privacyNote")
    color: root.dim
    font.family: root.fontFamily
    font.pixelSize: Style.font.caption
    wrapMode: Text.WordWrap
  }
}
