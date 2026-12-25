import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as QQC2
import org.kde.kirigami as Kirigami
import "HistoryLogic.js" as Logic

// Verlaufsseite: Wochenraster der 5-Stunden-Sitzungen mit Kennzahlen und Detailkurve.
Item {
    id: historyRoot

    // Daten werden nur geladen, solange die Seite sichtbar ist
    property bool active: false

    property var sessions: []
    property bool isLoaded: false
    property bool isLoading: false
    property string loadError: ""
    property int weekOffset: 0
    // Auswahl über den Startzeitpunkt, damit sie ein Neuladen übersteht
    property real selectedStart: -1

    readonly property bool isGerman: root.languageMode === 2
        || (root.languageMode === 0 && Qt.locale().name.indexOf("de") === 0)
    readonly property var dateLocale: Qt.locale(isGerman ? "de_DE" : "en_US")
    readonly property int limitPercent: root.threshold2Percent
    readonly property color usageColor: root.isGlass ? "#00e5ff" : "#27ae60"

    property date weekStart: new Date()
    readonly property date weekEnd: Logic.addDays(weekStart, 7)
    readonly property var weekSessions: Logic.sessionsStartingBetween(sessions, weekStart, weekEnd)
    readonly property bool hasOlderWeek: sessions.length > 0 && sessions[0].start < weekStart
    readonly property var selectedSession: {
        for (var i = 0; i < sessions.length; i++) {
            if (sessions[i].start.getTime() === selectedStart) return sessions[i];
        }
        return null;
    }

    // Schriftfaktor nur aus der Außengröße ableiten, sonst entsteht eine Bindungsschleife mit dem Layout.
    // Bezugsgröße ist etwa das Popup in Standardgröße; kleiner als 1 wäre unleserlich.
    readonly property real textScale: Math.max(1, Math.min(2.5,
        width / (Kirigami.Units.gridUnit * 19), height / (Kirigami.Units.gridUnit * 29)))
    // Die kleinste Plasma-Schrift ist auf dem Glas-Hintergrund zu klein, daher Untergrenze an der Standardschrift
    readonly property real smallSize: Math.max(Kirigami.Theme.smallFont.pixelSize,
                                               Kirigami.Theme.defaultFont.pixelSize * 0.85) * textScale
    // Fast deckende Balkenfläche: Text bleibt auf jedem Hintergrundbild lesbar, Rasterlinien scheinen nicht durch
    readonly property bool hasLightText: root.uiTextColor.hslLightness > 0.5
    readonly property color blockColor: hasLightText ? Qt.rgba(0.03, 0.05, 0.09, 0.78) : "#eef1f4"
    readonly property real normalSize: Kirigami.Theme.defaultFont.pixelSize * textScale

    implicitHeight: content.implicitHeight

    onActiveChanged: {
        if (active) {
            weekOffset = 0;
            selectedStart = -1;
            updateWeekStart();
            load();
        }
    }
    onWeekOffsetChanged: updateWeekStart()

    Connections {
        target: root
        function onStatsDataChanged() {
            if (historyRoot.active) {
                historyRoot.updateWeekStart();
                historyRoot.load();
            }
        }
    }

    function updateWeekStart() {
        var currentWeek = Logic.startOfWeek(new Date(), Qt.locale().firstDayOfWeek);
        weekStart = Logic.addDays(currentWeek, weekOffset * 7);
    }

    function changeWeek(step) {
        selectedStart = -1;
        weekOffset += step;
    }

    function toggleSelection(session) {
        var key = session.start.getTime();
        selectedStart = (selectedStart === key) ? -1 : key;
    }

    function load() {
        if (isLoading) return;
        isLoading = true;
        var xhr = new XMLHttpRequest();
        xhr.open("GET", "http://127.0.0.1:48291/history");
        xhr.timeout = 5000;
        xhr.onreadystatechange = function() {
            if (xhr.readyState !== XMLHttpRequest.DONE) return;
            historyRoot.isLoading = false;
            historyRoot.handleResponse(xhr.status, xhr.responseText);
        };
        xhr.send();
    }

    function handleResponse(status, body) {
        if (status === 404) {
            // Daemon läuft noch in einer Version ohne /history (Widget-Update ohne Dienst-Neustart)
            loadError = root.tr("The background service is older than the widget. Run 'systemctl --user stop token-monitor.service'; the widget then starts the current version.");
            return;
        }
        if (status !== 200) {
            loadError = root.tr("History could not be loaded");
            return;
        }
        try {
            sessions = Logic.parseSessions(JSON.parse(body).sessions);
            isLoaded = true;
            loadError = "";
        } catch (e) {
            loadError = root.tr("JSON parse error");
        }
    }

    function isAtLimit(session) {
        return session.peak >= limitPercent;
    }

    function formatDate(date) {
        return date.toLocaleDateString(dateLocale, isGerman ? "dd.MM." : "MMM d");
    }

    function formatDay(date) {
        return dateLocale.dayName(date.getDay(), Locale.ShortFormat) + " " + formatDate(date);
    }

    function formatGridDay(date) {
        return dateLocale.dayName(date.getDay(), Locale.ShortFormat) + " " + date.getDate();
    }

    function formatWindow(session) {
        return Qt.formatTime(session.start, "hh:mm") + "–" + Qt.formatTime(session.end, "hh:mm");
    }

    function formatPeak(session) {
        return (isAtLimit(session) ? "⚠ " : "") + Math.round(session.peak) + "%";
    }

    function formatWeeklyDelta(session) {
        return session.weeklyDelta === null ? "–" : "+" + Math.round(session.weeklyDelta) + "%";
    }

    function describe(session) {
        var lines = [
            formatDay(session.start) + " · " + formatWindow(session)
                + (session.isCurrent ? " (" + root.tr("running") + ")" : ""),
            root.tr("Peak: %1", Math.round(session.peak) + "%")
                + (isAtLimit(session) ? " ⚠ " + root.tr("at limit") : ""),
            root.tr("Share of weekly limit: %1", formatWeeklyDelta(session))
        ];
        return lines.join("\n");
    }

    component SmallText: Text {
        font.pixelSize: historyRoot.smallSize
        color: root.uiSubTextColor
    }

    component BlockText: Text {
        color: root.uiTextColor
    }

    component Card: Rectangle {
        default property alias cardContent: cardColumn.data
        Layout.fillWidth: true
        implicitHeight: cardColumn.implicitHeight + Kirigami.Units.smallSpacing * 2
        color: root.uiCardBg
        border.color: root.uiCardBorder
        radius: root.isGlass ? 10 : 6

        ColumnLayout {
            id: cardColumn
            anchors.fill: parent
            anchors.margins: Kirigami.Units.smallSpacing
            spacing: Kirigami.Units.smallSpacing
        }
    }

    component StatTile: ColumnLayout {
        property string value: ""
        property string label: ""
        Layout.fillWidth: true
        Layout.preferredWidth: 1
        Layout.alignment: Qt.AlignTop
        spacing: 0

        Text {
            text: parent.value
            font.bold: true
            font.pixelSize: historyRoot.normalSize * 1.3
            color: root.uiTextColor
        }
        SmallText {
            Layout.fillWidth: true
            text: parent.label
            wrapMode: Text.WordWrap
        }
    }

    // Klick-, Tastatur- und Screenreader-Verhalten für alles, was eine Sitzung auswählt
    component SessionArea: MouseArea {
        id: sessionArea
        required property var session
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        activeFocusOnTab: true
        onClicked: historyRoot.toggleSelection(session)
        Keys.onReturnPressed: historyRoot.toggleSelection(session)
        Keys.onEnterPressed: historyRoot.toggleSelection(session)
        Keys.onSpacePressed: historyRoot.toggleSelection(session)
        Accessible.role: Accessible.Button
        Accessible.name: historyRoot.describe(session)
        Accessible.onPressAction: historyRoot.toggleSelection(session)
        QQC2.ToolTip.visible: containsMouse || activeFocus
        QQC2.ToolTip.text: historyRoot.describe(session)
        QQC2.ToolTip.delay: Kirigami.Units.toolTipDelay
    }

    QQC2.ScrollView {
        id: scroll
        anchors.fill: parent
        contentWidth: availableWidth
        contentHeight: content.height

        ColumnLayout {
            id: content
            width: scroll.availableWidth
            // Freie Höhe ausfüllen; reicht der Platz nicht, wird gescrollt
            height: Math.max(implicitHeight, scroll.availableHeight)
            spacing: Kirigami.Units.mediumSpacing

            Card {
                visible: historyRoot.loadError !== ""
                Text {
                    Layout.fillWidth: true
                    text: historyRoot.loadError
                    wrapMode: Text.WordWrap
                    color: root.uiNegativeColor
                    font.pixelSize: historyRoot.smallSize
                    font.bold: true
                }
            }

            Card {
                visible: historyRoot.isLoaded
                Layout.fillHeight: true
                Layout.verticalStretchFactor: 2

                RowLayout {
                    Layout.fillWidth: true
                    QQC2.ToolButton {
                        icon.name: "go-previous"
                        // Widget-Theme kann vom Plasma-Theme abweichen, daher Farbe ausdrücklich setzen
                        icon.color: root.uiTextColor
                        enabled: historyRoot.hasOlderWeek
                        onClicked: historyRoot.changeWeek(-1)
                        Accessible.name: root.tr("Previous week")
                        QQC2.ToolTip.visible: hovered
                        QQC2.ToolTip.text: root.tr("Previous week")
                    }
                    Text {
                        Layout.fillWidth: true
                        horizontalAlignment: Text.AlignHCenter
                        text: historyRoot.formatDate(historyRoot.weekStart) + " – "
                            + historyRoot.formatDate(Logic.addDays(historyRoot.weekStart, 6))
                        font.bold: true
                        font.pixelSize: historyRoot.normalSize
                        color: root.uiTextColor
                    }
                    QQC2.ToolButton {
                        icon.name: "go-next"
                        icon.color: root.uiTextColor
                        enabled: historyRoot.weekOffset < 0
                        onClicked: historyRoot.changeWeek(1)
                        Accessible.name: root.tr("Next week")
                        QQC2.ToolTip.visible: hovered
                        QQC2.ToolTip.text: root.tr("Next week")
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: false
                    // Bei geöffneter Kurve bekommt das Raster den Platz, sonst wird die Balkenschrift zu klein
                    visible: historyRoot.selectedSession === null
                    StatTile {
                        value: historyRoot.weekSessions.length
                        label: root.tr("Sessions")
                    }
                    StatTile {
                        readonly property var average: Logic.averagePeak(historyRoot.weekSessions)
                        value: average === null ? "–" : Math.round(average) + "%"
                        label: root.tr("Average peak")
                    }
                    StatTile {
                        value: Logic.countAtLimit(historyRoot.weekSessions, historyRoot.limitPercent)
                        label: root.tr("At limit (from %1%)", historyRoot.limitPercent)
                    }
                }

                // Wochenraster: eine Zeile je Tag, waagerecht 0 bis 24 Uhr
                Item {
                    id: grid
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    implicitHeight: 7 * minimumRowHeight + axisHeight
                    Layout.minimumHeight: implicitHeight

                    // Breite am längsten Tagesnamen messen, sonst läuft die 0-Uhr-Linie je nach Schrift hindurch.
                    // Gemessen wird unskaliert: advanceWidth() löst bei Schriftänderung keine Neuberechnung aus.
                    readonly property int labelWidth: {
                        var widest = 0;
                        for (var i = 0; i < 7; i++) {
                            var label = historyRoot.formatGridDay(Logic.addDays(historyRoot.weekStart, i));
                            widest = Math.max(widest, dayMetrics.advanceWidth(label));
                        }
                        return Math.ceil(widest * historyRoot.textScale) + Kirigami.Units.smallSpacing * 2;
                    }
                    readonly property real minimumRowHeight: Kirigami.Units.gridUnit * 2.1 * historyRoot.textScale
                    readonly property real rowHeight: Math.max(minimumRowHeight, (height - axisHeight) / 7)
                    readonly property int axisHeight: historyRoot.smallSize + 6
                    readonly property real laneWidth: width - labelWidth
                    readonly property real usageBarHeight: Math.max(4, rowHeight * 0.12)
                    // Größte Schrift, bei der zwei Zeilen in die Höhe und "Wo +10%" in fünf Stunden Breite passen
                    readonly property real blockFontSize: Math.max(8, Math.min(
                        (rowHeight - 7 - usageBarHeight) / 2.55, laneWidth * 5 / 24 / 4.7))

                    FontMetrics {
                        id: dayMetrics
                        font.pixelSize: historyRoot.smallSize / historyRoot.textScale
                    }

                    Repeater {
                        model: [0, 6, 12, 18, 24]
                        delegate: Item {
                            required property int modelData
                            x: grid.labelWidth + grid.laneWidth * modelData / 24
                            height: grid.height

                            Rectangle {
                                x: parent.modelData === 24 ? -1 : 0
                                width: 1
                                height: 7 * grid.rowHeight
                                color: root.uiCardBorder
                            }
                            SmallText {
                                y: 7 * grid.rowHeight + 3
                                x: parent.modelData === 24 ? -width : -width / 2
                                text: parent.modelData + "h"
                                font.pixelSize: historyRoot.smallSize * 0.85
                            }
                        }
                    }

                    Repeater {
                        model: 7
                        delegate: Item {
                            id: dayRow
                            required property int index
                            readonly property date day: Logic.addDays(historyRoot.weekStart, index)
                            y: index * grid.rowHeight
                            width: grid.width
                            height: grid.rowHeight

                            SmallText {
                                anchors.verticalCenter: parent.verticalCenter
                                text: historyRoot.formatGridDay(dayRow.day)
                                color: root.uiTextColor
                            }

                            Repeater {
                                model: Logic.segmentsForDay(historyRoot.sessions, dayRow.day)
                                delegate: Rectangle {
                                    id: block
                                    required property var modelData
                                    readonly property bool isSelected: historyRoot.selectedSession === modelData.session

                                    // 1px je Seite frei lassen, damit angrenzende Fenster getrennt wirken
                                    x: grid.labelWidth + grid.laneWidth * modelData.x + 1
                                    y: 2
                                    width: Math.max(2, grid.laneWidth * modelData.width - 2)
                                    height: parent.height - 4
                                    radius: 3
                                    color: historyRoot.blockColor
                                    border.width: (isSelected || blockArea.activeFocus) ? 2 : 1
                                    border.color: Qt.rgba(root.uiTextColor.r, root.uiTextColor.g, root.uiTextColor.b,
                                                          (isSelected || blockArea.activeFocus) ? 1
                                                          : (blockArea.containsMouse ? 0.6 : 0.25))

                                    // Schiene unter dem Streifen, damit der Anteil an 100 % ablesbar ist
                                    Rectangle {
                                        id: usageTrack
                                        anchors.left: parent.left
                                        anchors.right: parent.right
                                        anchors.bottom: parent.bottom
                                        anchors.margins: 2
                                        height: grid.usageBarHeight
                                        radius: 2
                                        color: Qt.rgba(root.uiTextColor.r, root.uiTextColor.g, root.uiTextColor.b, 0.18)

                                        Rectangle {
                                            width: parent.width * block.modelData.fill
                                            height: parent.height
                                            radius: 2
                                            color: historyRoot.isAtLimit(block.modelData.session)
                                                ? root.uiNegativeColor : historyRoot.usageColor
                                        }
                                    }
                                    Column {
                                        x: 5
                                        y: Math.max(0, (usageTrack.y - height) / 2)
                                        visible: block.modelData.isMain
                                        BlockText {
                                            visible: implicitWidth + 7 <= block.width
                                            text: historyRoot.formatPeak(block.modelData.session)
                                            font.pixelSize: grid.blockFontSize
                                            font.bold: true
                                        }
                                        BlockText {
                                            visible: implicitWidth + 7 <= block.width
                                            text: root.tr("Wk %1", historyRoot.formatWeeklyDelta(block.modelData.session))
                                            font.pixelSize: grid.blockFontSize * 0.88
                                        }
                                    }
                                    SessionArea {
                                        id: blockArea
                                        anchors.fill: parent
                                        session: block.modelData.session
                                    }
                                }
                            }
                        }
                    }
                }

                SmallText {
                    Layout.fillWidth: true
                    visible: historyRoot.weekSessions.length === 0
                    text: root.tr("No sessions recorded in this week")
                    wrapMode: Text.WordWrap
                }
                SmallText {
                    Layout.fillWidth: true
                    visible: historyRoot.selectedSession === null // Platz für die Kurve lassen
                    text: root.tr("Bold = peak usage, Wk = share of weekly limit")
                    wrapMode: Text.WordWrap
                }
            }

            // Verbrauchskurve der ausgewählten Sitzung
            Card {
                visible: historyRoot.selectedSession !== null
                Layout.fillHeight: true
                Layout.verticalStretchFactor: 1

                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        Layout.fillWidth: true
                        text: historyRoot.selectedSession
                            ? historyRoot.formatDay(historyRoot.selectedSession.start) + " · "
                                + historyRoot.formatWindow(historyRoot.selectedSession)
                            : ""
                        font.bold: true
                        font.pixelSize: historyRoot.normalSize
                        color: root.uiTextColor
                        elide: Text.ElideRight
                    }
                    Text {
                        text: historyRoot.selectedSession
                            ? historyRoot.formatPeak(historyRoot.selectedSession) + " · "
                                + root.tr("Wk %1", historyRoot.formatWeeklyDelta(historyRoot.selectedSession))
                            : ""
                        font.bold: true
                        font.pixelSize: historyRoot.normalSize
                        color: root.uiTextColor
                    }
                }
                BurnupChart {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.minimumHeight: implicitHeight
                    implicitHeight: 70 * historyRoot.textScale
                    textScale: historyRoot.textScale
                    usagePoints: historyRoot.selectedSession ? historyRoot.selectedSession.usage : []
                    hits100: historyRoot.selectedSession ? historyRoot.isAtLimit(historyRoot.selectedSession) : false
                    separatorCount: 5
                    startLabel: historyRoot.selectedSession
                        ? Qt.formatTime(historyRoot.selectedSession.start, "hh:mm") : ""
                    endLabel: historyRoot.selectedSession
                        ? Qt.formatTime(historyRoot.selectedSession.end, "hh:mm") : ""
                }
            }
        }
    }
}
