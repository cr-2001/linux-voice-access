import QtQuick
import QtQuick.Controls as QQC2
import org.kde.kirigami as Kirigami

Kirigami.FormLayout {
    property alias cfg_segmentWidth: widthSpin.value

    QQC2.SpinBox {
        id: widthSpin
        Kirigami.FormData.label: i18n("Segment width (px):")
        from: 120
        to: 1500
    }
}
