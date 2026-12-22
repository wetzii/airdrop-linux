                    // AirDrop tile: a click switches receiving on / off, the arrow end opens the page
                    Component {
                        id: cAirDrop
                        CCTile {
                            id: tl
                            readonly property var job: root.air.incoming || root.air.outgoing
                            clickable: true
                            on: root.air.on
                            onClicked: root.air.toggle()
                            t: ccPal; gx: ccg
                            CCBtn {
                                plain: true
                                t: ccPal; gx: ccg
                                x: 12; anchors.verticalCenter: parent.verticalCenter
                                kind: "airdrop"; on: root.air.on
                            }
                            MouseArea {
                                x: parent.width - 48; width: 48; height: parent.height
                                onClicked: ui.ccPage = "airdrop"
                            }
                            Column {
                                x: 62; anchors.verticalCenter: parent.verticalCenter
                                width: parent.width - 62 - 10
                                spacing: 1
                                Text { text: I18n.tr("AirDrop"); color: tl.fg; font.family: Fonts.forWeight(Font.DemiBold, root.boldFontFamily); font.pixelSize: 13; font.weight: Font.DemiBold }
                                MorphText {
                                    animateWidth: false; duration: 420
                                    width: parent.width; elide: Text.ElideRight
                                    text: root.air.requests.length ? I18n.tr("Request")
                                        : tl.job && tl.job.total && !tl.job.wait ? Math.min(100, Math.round(100 * tl.job.bytes / tl.job.total)) + " %"
                                        : tl.job ? (root.air.incoming ? I18n.tr("Receiving") : I18n.tr("Sending"))
                                        : root.air.error !== "" ? I18n.tr("Failed")
                                        : !root.air.on ? I18n.tr("Off") : root.air.starting ? I18n.tr("Starting\u2026") : I18n.tr("Ready")
                                    color: tl.fg2; font.family: Fonts.forWeight(Font.DemiBold, root.boldFontFamily); font.weight: Font.DemiBold; font.pixelSize: 12
                                }
                            }
                        }
                    }
                    Binding { target: root.air; property: "watching"; value: true; when: ui.pop === "cc" }
                    Binding { target: cc; property: "height"; value: ccAirPage.height; when: ui.ccPage === "airdrop" }

                    // names come from whoever is sending, so every text here is PlainText
                    Component {
                        id: airContent
                        Column {
                            id: airCol
                            property var pp: ccPal
                            readonly property var ask: root.air.requests.length ? root.air.requests[0] : null
                            signal back()
                            width: parent ? parent.width : 276
                            spacing: 8

                            Item {
                                width: parent.width; height: 32
                                Glyph { x: 9; anchors.verticalCenter: parent.verticalCenter; width: 12; height: 12; kind: "chevL"; color: airCol.pp.fg }
                                MouseArea { width: 30; height: parent.height; onClicked: airCol.back() }
                                Text {
                                    x: 30; anchors.verticalCenter: parent.verticalCenter
                                    text: I18n.tr("AirDrop"); color: airCol.pp.fg
                                    font.family: root.fontForWeight(Font.DemiBold, airCol.pp.fam); font.pixelSize: 15; font.weight: Font.DemiBold
                                }
                                PSwitch {
                                    t: airCol.pp
                                    anchors.right: parent.right; anchors.rightMargin: 4
                                    anchors.verticalCenter: parent.verticalCenter
                                    checked: root.air.on
                                    onToggled: root.air.toggle()
                                }
                            }
                            Rectangle { width: parent.width; height: 1; color: airCol.pp.sep }

                            // ── what is going on ──
                            Column {
                                visible: !airCol.ask
                                width: parent.width - 12; x: 6
                                topPadding: 4; bottomPadding: 4; spacing: 2
                                Text {
                                    width: parent.width; elide: Text.ElideRight; textFormat: Text.PlainText
                                    text: root.air.receive.draining ? I18n.tr("Finishing the transfer\u2026") : !root.air.on ? I18n.tr("Receiving is off")
                                        : root.air.starting ? I18n.tr("Starting\u2026") : root.air.incoming ? I18n.tr("Receiving") : I18n.tr("Ready to receive")
                                    color: airCol.pp.fg; font.family: root.fontForWeight(Font.DemiBold, airCol.pp.fam); font.pixelSize: 13; font.weight: Font.DemiBold
                                }
                                Text {
                                    visible: root.air.error !== "" || (!root.air.incoming && !root.air.outgoing)
                                    width: parent.width; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    text: root.air.error !== "" ? root.air.error
                                        : !root.air.on ? (root.air.keepsWifi ? I18n.tr("Wi-Fi stays connected while AirDrop is on") : I18n.tr("Wi-Fi is disconnected while AirDrop is on"))
                                        : root.air.receive.until ? I18n.tr("On the iPhone choose \u201cEveryone for 10 Minutes\u201d. Ends in ") + Math.floor(root.air.left(root.air.receive.until) / 60) + ":" + String(root.air.left(root.air.receive.until) % 60).padStart(2, "0")
                                        : I18n.tr("On the iPhone choose \u201cEveryone for 10 Minutes\u201d")
                                    color: root.air.error !== "" ? "#FF9F0A" : airCol.pp.fg2
                                    font.family: root.fontForWeight(Font.DemiBold, airCol.pp.fam); font.pixelSize: 12; font.weight: Font.DemiBold
                                }
                            }

                            // ── someone wants to send something ──
                            Column {
                                visible: airCol.ask !== null
                                width: parent.width - 12; x: 6
                                topPadding: 4; bottomPadding: 4; spacing: 4
                                Text {
                                    width: parent.width; elide: Text.ElideRight; textFormat: Text.PlainText
                                    text: airCol.ask ? airCol.ask.sender : ""
                                    color: airCol.pp.fg; font.family: root.fontForWeight(Font.DemiBold, airCol.pp.fam); font.pixelSize: 15; font.weight: Font.DemiBold
                                }
                                Text {
                                    width: parent.width; elide: Text.ElideMiddle; textFormat: Text.PlainText; maximumLineCount: 4
                                    text: {
                                        if (!airCol.ask) return "";
                                        var n = airCol.ask.items, a = n.slice(0, 3);
                                        if (n.length > 3) a.push("+ " + (n.length - 3));
                                        return a.join("\n");
                                    }
                                    color: airCol.pp.fg2; font.family: root.fontForWeight(Font.DemiBold, airCol.pp.fam); font.pixelSize: 12; font.weight: Font.DemiBold
                                }
                                Text {
                                    visible: airCol.ask !== null && (airCol.ask.size > 0 || airCol.ask.full)
                                    text: !airCol.ask ? "" : airCol.ask.full ? I18n.tr("Not enough free space") : root.air.size(airCol.ask.size)
                                    color: airCol.ask && airCol.ask.full ? "#FF9F0A" : airCol.pp.fg2
                                    font.family: root.fontForWeight(Font.DemiBold, airCol.pp.fam); font.pixelSize: 12; font.weight: Font.DemiBold
                                }
                                Row {
                                    width: parent.width; spacing: 8; topPadding: 6
                                    Repeater {
                                        model: 2
                                        Item {
                                            id: airBtn
                                            required property int index
                                            readonly property bool yes: index === 1
                                            width: (parent.width - 8) / 2; height: 34
                                            scale: airBtnMa.pressed ? 0.96 : 1
                                            Behavior on scale { NumberAnimation { duration: 200; easing.type: Easing.OutBack } }
                                            GGlass { visible: !airBtn.yes; anchors.fill: parent; gx: ccg; cornerR: 17; thickness: 14; strengthMul: 0.6; shadowAmt: 0; flatInner: 1 }
                                            Rectangle { visible: airBtn.yes; anchors.fill: parent; radius: 17; color: root.accent; opacity: airBtnMa.containsMouse ? 0.88 : 1 }
                                            CornerBorder { z: 2; anchors.fill: parent; cornerR: 17; dark: ccg.dark; tint: ccg.borderTint; amount: ccg.borderAmount; lineW: 0.8 }
                                            Text {
                                                anchors.centerIn: parent
                                                text: airBtn.yes ? I18n.tr("Accept") : I18n.tr("Decline") + (airCol.ask ? " (" + root.air.left(airCol.ask.until) + ")" : "")
                                                color: airBtn.yes ? "white" : airCol.pp.fg
                                                font.family: root.fontForWeight(Font.DemiBold, airCol.pp.fam); font.pixelSize: 13; font.weight: Font.DemiBold
                                            }
                                            MouseArea { id: airBtnMa; anchors.fill: parent; hoverEnabled: true; onClicked: root.air.answer(airBtn.yes) }
                                        }
                                    }
                                }
                            }

                            // ── transfers: 0 = incoming, 1 = outgoing ──
                            Repeater {
                                model: 2
                                Column {
                                    id: airJob
                                    required property int index
                                    readonly property var job: index ? root.air.outgoing : root.air.incoming
                                    visible: job !== null
                                    width: airCol.width - 12; x: 6
                                    spacing: 5; bottomPadding: 4
                                    Text {
                                        width: parent.width; elide: Text.ElideMiddle; textFormat: Text.PlainText
                                        text: !airJob.job ? "" : (airJob.index ? I18n.tr("To ") : I18n.tr("From ")) + (airJob.job.name || "\u2026")
                                        color: airCol.pp.fg; font.family: root.fontForWeight(Font.DemiBold, airCol.pp.fam); font.pixelSize: 13; font.weight: Font.DemiBold
                                    }
                                    Rectangle {
                                        width: parent.width; height: 6; radius: 3
                                        color: airCol.pp.dark ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.12)
                                        Rectangle {
                                            height: 6; radius: 3; color: root.accent
                                            width: airJob.job && airJob.job.total ? Math.max(6, parent.width * Math.min(1, airJob.job.bytes / airJob.job.total)) : 0
                                            Behavior on width { NumberAnimation { duration: 500 } }
                                        }
                                    }
                                    Text {
                                        width: parent.width; elide: Text.ElideRight; textFormat: Text.PlainText
                                        text: !airJob.job ? "" : airJob.job.wait ? I18n.tr("Waiting\u2026")
                                            : root.air.size(airJob.job.bytes) + (airJob.job.total ? " / " + root.air.size(airJob.job.total) : "") + (airJob.job.rate ? "  \u00b7  " + root.air.size(airJob.job.rate) + "/s" : "")
                                        color: airCol.pp.fg2; font.family: root.fontForWeight(Font.DemiBold, airCol.pp.fam); font.pixelSize: 11; font.weight: Font.DemiBold
                                    }
                                }
                            }

                            // ── recently received: a click shows the file in its folder ──
                            Column {
                                visible: !airCol.ask && root.air.recent.length > 0
                                width: parent.width
                                Text {
                                    x: 6; height: 20
                                    text: I18n.tr("Recent"); color: airCol.pp.fg2
                                    font.family: root.fontForWeight(Font.DemiBold, airCol.pp.fam); font.pixelSize: 11; font.weight: Font.DemiBold
                                }
                                Repeater {
                                    model: root.air.recent.slice(0, 4)
                                    Item {
                                        id: airRow
                                        required property var modelData
                                        width: airCol.width; height: 32
                                        Rectangle { anchors.fill: parent; radius: 8; color: root.accent; visible: airRowMa.containsMouse }
                                        Glyph { x: 8; anchors.verticalCenter: parent.verticalCenter; width: 14; height: 14; kind: airRow.modelData.kind === "url" ? "link" : "doc"; color: airRowMa.containsMouse ? "white" : airCol.pp.fg2 }
                                        Text {
                                            x: 30; width: parent.width - 38; anchors.verticalCenter: parent.verticalCenter
                                            elide: Text.ElideMiddle; textFormat: Text.PlainText
                                            text: airRow.modelData.name; color: airRowMa.containsMouse ? "white" : airCol.pp.fg
                                            font.family: root.fontForWeight(Font.DemiBold, airCol.pp.fam); font.pixelSize: 12; font.weight: Font.DemiBold
                                        }
                                        MouseArea { id: airRowMa; anchors.fill: parent; hoverEnabled: true; onClicked: root.air.open(airRow.modelData) }
                                    }
                                }
                            }

                            Row {
                                visible: !airCol.ask
                                x: 2; spacing: 8; topPadding: 2
                                CCPill { visible: root.air.outgoing === null; t: airCol.pp; gx: ccg; text: I18n.tr("Send Files\u2026"); strong: true; onClicked: { root.air.openApp(["--send"]); ui.pop = ""; } }
                                CCPill { visible: root.air.outgoing !== null; t: airCol.pp; gx: ccg; text: I18n.tr("Cancel"); strong: true; onClicked: root.air.cancelSend() }
                                CCPill { t: airCol.pp; gx: ccg; text: I18n.tr("Open AirDrop"); onClicked: { root.air.openApp([]); ui.pop = ""; } }
                            }
                        }
                    }
                    Item {
                        id: ccAirPage
                        readonly property bool shown: ui.ccPage === "airdrop"
                        width: parent.width
                        height: airPageLoad.height + 24
                        opacity: shown ? 1 : 0
                        visible: opacity > 0.01
                        Behavior on opacity { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                        GGlass { visible: root.ccStyle !== "macos"; anchors.fill: parent; gx: ccg; cornerR: 26; thickness: 22; shadowAmt: 0.45 }
                        CornerBorder { visible: root.ccStyle !== "macos"; z: 2; anchors.fill: parent; cornerR: 26; dark: ccg.dark; tint: ccg.borderTint; amount: ccg.borderAmount; lineW: 0.8 }
                        MouseArea { anchors.fill: parent }
                        Loader {
                            id: airPageLoad
                            active: ccAirPage.shown || ccAirPage.visible
                            x: 12; y: 12
                            width: parent.width - 24
                            sourceComponent: airContent
                            onLoaded: item.back.connect(function () { ui.ccPage = ""; })
                        }
                    }

