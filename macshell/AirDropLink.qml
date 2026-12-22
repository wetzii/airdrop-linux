// airdrop-linux: verbindet MacShell mit dem AirDrop-Dienst. Installiert von
// macshell/install.py, https://github.com/wetzii/airdrop-linux
//
// Läuft der Dienst nicht, kostet das hier nichts: geweckt wird es durch die
// Lock-Datei, in die der Dienst beim Start schreibt.
import QtQuick
import Quickshell
import Quickshell.Io

Scope {
    id: link

    property bool asks: true                // kann das Control Center fragen?
    property bool watching: false           // es ist offen: Uhr für Countdowns
    property var state: null                // letzter Stand des Dienstes, null = läuft nicht
    property string error: ""
    property double now: Date.now() / 1000
    property int seq: 0
    signal asked()                          // eine neue Anfrage ist da

    readonly property var receive: state ? state.receive : ({ on: false, ready: false, draining: false, until: null, folder: "" })
    readonly property var requests: state ? state.requests : []
    readonly property var recent: state ? state.recent : []
    readonly property bool app: state !== null && state.app        // das Fenster ist offen und fragt selbst
    readonly property bool starting: starter.running || (state !== null && (state.radio === "starting" || (receive.on && !receive.ready)))
    readonly property bool on: starter.running || (receive.on && !receive.draining)
    readonly property bool keepsWifi: state !== null && state.keeps_wifi
    // was gerade läuft, in einer Form für beide Richtungen
    readonly property var incoming: {
        if (!state || !state.running.length) return null;
        var r = state.running[0];
        return { name: r.sender, bytes: r.bytes, total: r.size, rate: r.rate, wait: r.bytes === 0 };
    }
    readonly property var outgoing: {
        var s = state ? state.send : null;
        if (!s || s.phase === "done" || s.phase === "failed") return null;
        return { name: s.target, bytes: s.bytes, total: s.total, rate: s.rate, wait: s.phase !== "sending" };
    }

    function size(n) {
        if (n < 1e6) return Math.round(n / 1e3) + " KB";
        return n < 1e9 ? (n / 1e6).toFixed(1) + " MB" : (n / 1e9).toFixed(1) + " GB";
    }
    function left(until) { return Math.max(0, Math.floor(until - now)); }

    function send(msg) {
        msg.seq = ++seq;
        sock.write(JSON.stringify(msg) + "\n");
        sock.flush();
    }
    function toggle() {
        error = "";
        if (starter.running) return;
        if (state) send({ cmd: "receive", on: !on });
        else starter.running = true;
    }
    function answer(ok) { if (requests.length) send({ cmd: "answer", id: requests[0].id, ok: ok }); }
    function cancelSend() { send({ cmd: "cancel" }); }
    // Argumente gehen einzeln und ohne Shell weiter, Namen kommen vom Absender.
    function openApp(args) {
        Quickshell.execDetached(["sh", "-c", "PATH=\"$HOME/.local/bin:$PATH\" exec airdrop gui \"$@\"", "airdrop"].concat(args));
    }
    function open(item) {
        if (item.kind === "file")               // nur zeigen, nie ausführen
            Quickshell.execDetached(["gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1", "--object-path",
                "/org/freedesktop/FileManager1", "--method", "org.freedesktop.FileManager1.ShowItems",
                JSON.stringify(["file://" + encodeURI(item.value).replace(/#/g, "%23").replace(/\?/g, "%3F").replace(/'/g, "%27")]), ""]);
        else if (/^https?:\/\//i.test(item.value)) Quickshell.execDetached(["xdg-open", item.value]);
        else Quickshell.clipboardText = item.value;
    }

    function connect() {
        if (sock.connected) return;
        sock.connected = false;
        sock.connected = true;
    }
    onWatchingChanged: { now = Date.now() / 1000; if (watching) connect(); else error = ""; }
    Component.onCompleted: connect()

    Socket {
        id: sock
        path: (Quickshell.env("XDG_RUNTIME_DIR") || "/tmp") + "/airdrop-linux.sock"
        parser: SplitParser {
            onRead: line => {
                var msg;
                try { msg = JSON.parse(line); } catch (e) { return; }
                if (msg.error) link.error = msg.error;
                if (!msg.state) return;
                var before = link.requests.length ? link.requests[0].id : null;
                var note = link.state ? link.state.note : msg.state.note;
                if (msg.state.receive.ready && !link.receive.ready) link.error = "";
                link.state = msg.state;
                if (msg.state.note && msg.state.note.error && (!note || msg.state.note.n > note.n)) link.error = msg.state.note.text;
                if (link.requests.length && link.requests[0].id !== before) { link.now = Date.now() / 1000; link.asked(); }
            }
        }
        onConnectionStateChanged: {
            if (connected) link.send({ cmd: "hello", passive: true, asks: link.asks });
            else link.state = null;
        }
    }
    onAsksChanged: if (sock.connected) send({ cmd: "hello", passive: true, asks: asks })

    FileView {
        path: sock.path + ".lock"
        watchChanges: true
        printErrors: false
        onFileChanged: { reload(); link.connect(); }
    }
    Timer {
        interval: 500; repeat: true
        running: link.watching && link.state !== null
        onTriggered: link.now = Date.now() / 1000
    }
    Process {
        id: starter
        command: ["sh", "-c", "PATH=\"$HOME/.local/bin:$PATH\"; command -v airdrop >/dev/null || { echo 'airdrop is not installed'; exit 1; }; exec airdrop on"]
        stdout: StdioCollector { id: said }
        onExited: code => { if (code) link.error = said.text.trim(); else link.connect(); }
    }
}
