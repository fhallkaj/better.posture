import QtQuick
import QtQuick.Layouts
import "Theme.js" as Theme
import "../.." as Shared

// Seated / Standing baseline calibration inside the dashboard window. Shows
// the live in-memory skeleton preview streamed by the worker (never written
// to disk) with framing guidance and a 3-second countdown.
Column {
  id: root

  required property var service
  property real panelWidth: 380

  Translations { id: tr }

  width: panelWidth
  spacing: 12

  readonly property string activeMode: service ? service.calibrationMode : "seated"
  readonly property bool running: service ? service.calibrationRunning : false
  readonly property bool framingOk: service ? service.framingOk : false
  readonly property color dim: Qt.darker(Theme.text, 1.55)

  RowLayout {
    width: parent.width
    spacing: 8

    Column {
      Layout.fillWidth: true
      spacing: 2

      Shared.PlainText {
        text: tr.t("calibrate.title")
        color: Theme.text
        font.family: Theme.fontFamily
        font.bold: true
        font.pixelSize: Theme.fontTitle
      }

      Shared.PlainText {
        text: tr.t("calibrate.subtitle")
        color: root.dim
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontBodySmall
        wrapMode: Text.WordWrap
        width: parent.width
      }
    }

    Btn {
      text: tr.t("action.cancel")
      onClicked: if (root.service) root.service.closeCalibration()
    }
  }

  // Seated / Standing target selector
  Row {
    width: parent.width
    spacing: 8

    Repeater {
      model: [
        { id: "seated", label: tr.t("mode.seated"), saved: root.service ? root.service.hasSeatedBaseline : false },
        { id: "standing", label: tr.t("mode.standing"), saved: root.service ? root.service.hasStandingBaseline : false }
      ]

      delegate: Btn {
        required property var modelData
        width: (root.width - 8) / 2
        height: 32
        selected: root.activeMode === modelData.id
        // Fixed while a capture runs or awaits review ("Keep anyway" saves
        // the reviewed capture under its own mode).
        enabledState: !root.running && !(root.service && root.service.pendingBaseline)
        text: (modelData.saved ? "\u2713 " : "\u25CB ") + modelData.label
        fontSize: Theme.fontBody
        bold: selected
        onClicked: if (root.service) root.service.calibrationMode = modelData.id
      }
    }
  }

  // Live in-memory preview
  Rectangle {
    width: parent.width
    height: Math.round(parent.width * 0.62)
    radius: Theme.radius
    color: "#111318"
    border.width: 1
    border.color: root.framingOk ? "#34D399" : Theme.alpha(Theme.text, 0.2)
    clip: true

    Image {
      anchors.fill: parent
      fillMode: Image.PreserveAspectCrop
      cache: false
      asynchronous: false
      source: root.service ? root.service.previewFrameUrl : ""
      visible: source !== ""
    }

    Shared.PlainText {
      anchors.centerIn: parent
      visible: !root.service || root.service.previewFrameUrl === ""
      text: root.service && root.service.cameraBlocked ? tr.t("state.cameraBlocked")
        : root.service && root.service.workerStatus === "camera_busy" ? tr.t("state.cameraBusy") : "..."
      color: root.dim
      font.family: Theme.fontFamily
      font.pixelSize: Theme.fontBody
    }

    // Countdown overlay during the 3 s capture
    Rectangle {
      anchors.fill: parent
      visible: root.running
      color: Qt.rgba(0, 0, 0, 0.36)

      Column {
        anchors.centerIn: parent
        spacing: 4

        Shared.PlainText {
          anchors.horizontalCenter: parent.horizontalCenter
          text: root.service && root.service.calibrationRemainingSec > 0.3
            ? tr.formatNumber(Math.ceil(root.service.calibrationRemainingSec)) : "\u25CF"
          color: "#FFFFFF"
          font.family: Theme.fontFamily
          font.bold: true
          font.pixelSize: 40
        }

        Shared.PlainText {
          anchors.horizontalCenter: parent.horizontalCenter
          text: root.service && root.service.calibrationRemainingSec > 0.3
            ? tr.t("calibrate.countdown").arg(tr.formatNumber(Math.ceil(root.service.calibrationRemainingSec)))
            : tr.t("calibrate.capturing")
          color: "#E5E7EB"
          font.family: Theme.fontFamily
          font.pixelSize: Theme.fontBodySmall
        }
      }
    }
  }

  // Framing status
  Row {
    width: parent.width
    spacing: 6

    Rectangle {
      width: 8
      height: 8
      radius: 4
      anchors.verticalCenter: parent.verticalCenter
      color: root.framingOk ? "#34D399" : "#FF9F1C"
    }

    Shared.PlainText {
      text: root.framingOk ? tr.t("calibrate.framingOk") : tr.t("calibrate.framingBad")
      color: root.framingOk ? "#34D399" : "#FF9F1C"
      font.family: Theme.fontFamily
      font.pixelSize: Theme.fontBodySmall
      elide: Text.ElideRight
      width: parent.width - 16
    }
  }

  // Saved / error notice
  Rectangle {
    visible: !!root.service && root.service.calibrationNotice !== ""
    width: parent.width
    height: noticeText.implicitHeight + 12
    radius: 6
    color: root.service && root.service.calibrationNoticeError ? Theme.alpha("#FF3B30", 0.18) : Theme.alpha("#34D399", 0.18)

    Shared.PlainText {
      id: noticeText
      anchors.fill: parent
      anchors.margins: 6
      text: root.service ? root.service.calibrationNotice : ""
      color: root.service && root.service.calibrationNoticeError ? "#FF6B6B" : "#34D399"
      font.family: Theme.fontFamily
      font.pixelSize: Theme.fontBodySmall
      wrapMode: Text.WordWrap
    }
  }

  // Baseline quality review: retake (default) or keep anyway.
  Rectangle {
    id: review
    readonly property var warnings: root.service ? root.service.pendingBaselineWarnings : []
    visible: !!root.service && !!root.service.pendingBaseline
    width: parent.width
    height: reviewCol.implicitHeight + 16
    radius: 6
    color: Theme.alpha("#FF9F1C", 0.14)
    border.width: 1
    border.color: Theme.alpha("#FF9F1C", 0.45)

    Column {
      id: reviewCol
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.top: parent.top
      anchors.margins: 8
      spacing: 6

      Shared.PlainText {
        width: parent.width
        text: tr.t("baseline.review.title")
        color: "#FF9F1C"
        font.family: Theme.fontFamily
        font.bold: true
        font.pixelSize: Theme.fontBody
        wrapMode: Text.WordWrap
      }

      Repeater {
        model: review.warnings
        delegate: Shared.PlainText {
          required property var modelData
          width: reviewCol.width
          text: "\u2022 " + modelData
          color: Theme.text
          font.family: Theme.fontFamily
          font.pixelSize: Theme.fontBodySmall
          wrapMode: Text.WordWrap
        }
      }

      Shared.PlainText {
        width: parent.width
        text: tr.t("baseline.review.body")
        color: root.dim
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontCaption
        wrapMode: Text.WordWrap
      }

      Row {
        spacing: 8
        Btn {
          height: 30
          primary: true
          text: tr.t("baseline.review.retake")
          onClicked: if (root.service) root.service.retakePendingBaseline()
        }
        Btn {
          height: 30
          text: tr.t("baseline.review.keep")
          onClicked: if (root.service) root.service.keepPendingBaseline()
        }
      }
    }
  }

  // Start the 3 s capture
  Btn {
    visible: !root.service || !root.service.pendingBaseline
    width: parent.width
    height: 36
    primary: true
    enabledState: !root.running
    fontSize: Theme.fontBody
    text: root.running ? tr.t("calibrate.capturing")
      : (root.service && root.service.calibrationAutoReady && root.framingOk
        ? tr.t("calibrate.autoHold") : tr.t("action.startCountdown"))
    onClicked: if (root.service) root.service.startCalibrationCapture(root.activeMode)
  }

  Shared.PlainText {
    width: parent.width
    text: tr.t("calibrate.privacyNote")
    color: root.dim
    font.family: Theme.fontFamily
    font.pixelSize: Theme.fontCaption
    wrapMode: Text.WordWrap
  }
}
