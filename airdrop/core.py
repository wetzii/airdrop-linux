"""Steuert owly. Alles läuft über Ereignisse (dicts), die `emit` aus
Hintergrund-Threads bekommt; CLI und GUI holen sie in ihren Hauptthread.

Wichtig: Prozesse immer aus dem Hauptthread starten. PDEATHSIG hängt am
startenden Thread, nicht am Prozess.
"""
import codecs
import glob
import html
import json
import os
import re
import shutil
import subprocess
import threading
import time

INSTALL = "yay -S owly"
RADIO_TIMEOUT = 60
PROMPT = "accept? [y/N] "
# owly lehnt nach 15 s selbst ab. Eine spätere Antwort bliebe im Puffer und
# würde die NÄCHSTE Anfrage beantworten, deshalb hören wir früher auf.
ANSWER_SECONDS = 14
QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')


def installed():
    return shutil.which("owly") is not None


def risk():
    """Warnung, wenn der Funk hier den Kernel abstürzen lassen kann, sonst "".

    iwlwifi + Kernel 7.x: https://github.com/t4t5/owly/issues/123
    Der LTS-Kernel 6.18 ist laut Bericht nicht betroffen.
    """
    if os.environ.get("AIRDROP_FORCE") == "1":
        return ""
    release = os.uname().release
    intel = any(os.path.basename(os.path.realpath(d)) == "iwlwifi"
                for d in glob.glob("/sys/class/net/*/device/driver"))
    if intel and int(release.split(".")[0]) >= 7:
        return f"Gesperrt: Kernel {release} kann mit Intel-WLAN abstürzen. Bitte linux-lts starten."
    return ""


def supports_json():
    """owly bis 0.5.0 kennt kein --json, dann lesen wir die Textausgabe."""
    out = subprocess.run(["owly", "receive", "--help"], capture_output=True, text=True).stdout
    return "--json" in out


def downloads():
    try:
        path = subprocess.run(["xdg-user-dir", "DOWNLOAD"], capture_output=True, text=True).stdout.strip()
    except OSError:
        path = ""
    return path or os.path.expanduser("~/Downloads")


def notify(title, body=""):
    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-a", "AirDrop", "-i", "io.github.wetzii.AirDrop", "--",
                          title, html.escape(body)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def unquote(text):
    """Erster Rust-{:?}-String in text, ohne Escapes."""
    m = QUOTED.search(text)
    if not m:
        return text.strip()
    simple = {"n": "\n", "r": "\r", "t": "\t", "0": "\0"}

    def one(e):
        if e[1]:
            code = int(e[1], 16)
            return chr(code) if code < 0x110000 else "?"
        return simple.get(e[2], e[2])
    return re.sub(r"\\(?:u\{([0-9a-fA-F]+)\}|(.))", one, m[1])


def parse(line):
    try:
        ev = json.loads(line)
        return ev if isinstance(ev, dict) else {}
    except ValueError:
        return {}


class Proc:
    """Ein owly-Prozess, dessen Ausgaben zeilenweise gemeldet werden."""

    def __init__(self, args, out=None, err=None, done=None, stdin=False, merge=False):
        self.errors = []
        # Eigene Session: Strg-C trifft nur uns, wir räumen geordnet auf.
        # pdeathsig: sterben wir hart, wird das WLAN trotzdem freigegeben.
        self.p = subprocess.Popen(["setpriv", "--pdeathsig", "TERM", "owly", *args],
                                  stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT if merge else subprocess.PIPE,
                                  start_new_session=True)

        def on_err(line):
            if line.strip():
                self.errors = [*self.errors[-4:], line.strip()]
            if err:
                err(line)
        readers = [threading.Thread(target=self._read, args=a, daemon=True)
                   for a in ((self.p.stdout, out), (self.p.stderr, on_err)) if a[0]]

        def wait():
            for r in readers:
                r.join()
            code = self.p.wait()
            if done:
                done(code)
        for t in (*readers, threading.Thread(target=wait, daemon=True)):
            t.start()

    @staticmethod
    def _read(pipe, fn):
        decode = codecs.getincrementaldecoder("utf-8")("replace").decode
        buf = ""
        while chunk := os.read(pipe.fileno(), 65536):
            buf += decode(chunk)
            *lines, buf = re.split(r"[\r\n]", buf)
            if buf == PROMPT:  # kommt ohne Zeilenende
                lines.append(buf)
                buf = ""
            for line in lines:
                if fn:
                    fn(line)
        if buf and fn:
            fn(buf)

    def write(self, text):
        try:
            self.p.stdin.write(text.encode())
            self.p.stdin.flush()
        except (OSError, ValueError):
            pass

    def alive(self):
        return self.p.poll() is None

    def stop(self):
        """Bittet um Ende, kehrt sofort zurück und tötet erst nach 20 s."""
        if self.alive():
            self.p.terminate()
            t = threading.Timer(20, self._kill)
            t.daemon = True
            t.start()

    def _kill(self):
        if self.alive():
            self.p.kill()

    def wait(self):
        self.stop()
        try:
            self.p.wait(25)
        except subprocess.TimeoutExpired:
            self.p.kill()


class Radio(Proc):
    """Hält den AWDL-Funk. Meldet radio-ready, am Ende radio-down."""

    def __init__(self, emit, use_json):
        self.ready = False
        timer = threading.Timer(RADIO_TIMEOUT, self.stop)
        timer.daemon = True

        def up():
            self.ready = True
            timer.cancel()
            emit({"event": "radio-ready"})

        def out(line):
            if parse(line).get("event") == "ready":
                up()

        def err(line):
            if not use_json and not self.ready and re.match(r"\S+ is up: ", line):
                up()

        def done(code):
            timer.cancel()
            emit({"event": "radio-down", "reason": "\n".join(self.errors[-2:])})
        super().__init__(["radio", "up", *(["--json"] if use_json else [])], out, err, done)
        timer.start()


class Receiver(Proc):
    """Meldet ready, request, withdrawn, received, urls, failed, receiver-down."""

    def __init__(self, folder, emit, use_json, accept_all=False):
        self.emit, self.use_json, self.accept_all = emit, use_json, accept_all
        self.lock = threading.Lock()
        self.id, self.open, self.asked = 0, None, 0.0
        self.sender, self.items = None, []
        args = ["receive", *(["--json"] if use_json else []), "--dir", folder,
                *(["--accept"] if accept_all else [])]
        out = (lambda l: self._json(parse(l))) if use_json else self._text_out
        # Ohne Rückfrage kann „empfangen“ (stdout) die Anfrage (stderr)
        # überholen. Ein gemeinsamer Kanal hält die Reihenfolge.
        merge = accept_all and not use_json
        if merge:
            out = self._text_any
        super().__init__(args, out, None if use_json else self._text_err,
                         lambda code: emit({"event": "receiver-down",
                                            "reason": "\n".join(self.errors[-2:])}),
                         stdin=True, merge=merge)

    def _json(self, ev):
        if ev.get("event"):
            self.emit(ev)

    def _text_any(self, line):
        if line.startswith(("/", '"')) and not line.endswith(" wants to send:"):
            self._text_out(line)
        elif line.strip():
            self.errors = [*self.errors[-4:], line.strip()]
            self._text_err(line)

    def _text_out(self, line):
        if line.startswith("/"):
            self.emit({"event": "received", "id": self.id, "paths": [line]})
        elif line.strip():
            self.emit({"event": "urls", "id": self.id, "urls": [unquote(line)]})

    def _text_err(self, line):
        if line.startswith("receiving as "):
            self.emit({"event": "ready"})
        elif line.endswith(" wants to send:"):
            self.sender, self.items = unquote(line), []
            if self.accept_all:
                self._request()
        elif line == PROMPT:
            self._request()
        elif line.startswith("  ") and self.sender is not None:
            self.items.append(unquote(line))
        elif line in ("timed out", "the request was withdrawn"):
            with self.lock:
                self.open = None
            self.emit({"event": "withdrawn", "id": self.id})
        elif line.startswith("transfer failed: "):
            self.emit({"event": "failed", "id": self.id, "reason": line[17:]})

    def _request(self):
        with self.lock:
            self.id += 1
            self.open, self.asked = self.id, time.monotonic()
        self.emit({"event": "request", "id": self.id, "sender": self.sender or "?",
                   "items": self.items, "timeout": 15})
        if not self.accept_all:
            self.sender = None

    def answer(self, tid, ok):
        """False, wenn die Anfrage nicht mehr offen ist."""
        if self.use_json:
            self.write(json.dumps({"id": tid, "accept": ok}) + "\n")
            return True
        with self.lock:
            if self.open != tid or time.monotonic() - self.asked > ANSWER_SECONDS:
                return False
            self.open = None
            self.write("y\n" if ok else "n\n")
            return True


class Browser(Proc):
    """Meldet device (id, name) je gefundenem Gerät, dann browse-done."""

    def __init__(self, emit, use_json, seconds=30):
        def out(line):
            if use_json:
                ev = parse(line)
                if ev.get("event") == "receiver":
                    emit({"event": "device", "id": ev["id"], "name": ev.get("name") or ev["id"]})
            elif m := re.match(r'(\S+)\s+(".*") \(\S+\)$', line):
                emit({"event": "device", "id": m[1], "name": unquote(m[2]) or m[1]})
        super().__init__(["browse", *(["--json"] if use_json else []), "--seconds", str(seconds)],
                         out, None, lambda code: emit({"event": "browse-done"}))


class Sender(Proc):
    """Meldet accepted, progress (0..1), zuletzt sent (ok, reason)."""

    def __init__(self, files, to, emit):
        result = []

        def err(line):
            if line == "accepted":
                emit({"event": "accepted"})
            elif m := re.match(r"(\d+) / (\d+) bytes", line):
                emit({"event": "progress", "value": min(1, int(m[1]) / max(1, int(m[2])))})

        def done(code):
            if "declined" in result:
                reason = "Das Gerät hat abgelehnt."
            else:
                reason = "\n".join(result or self.errors[-1:]) or "Unbekannter Fehler"
            emit({"event": "sent", "ok": code == 0, "reason": "" if code == 0 else reason})
        super().__init__(["send", "--to", to, "--", *files], result.append, err, done)
