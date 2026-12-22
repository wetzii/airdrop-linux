"""Steuert owly. Alles läuft über Ereignisse (dicts), die `emit` aus
Hintergrund-Threads bekommt; der Dienst (service.py) holt sie in seinen
Hauptthread.

Wichtig: Prozesse immer aus dem Hauptthread starten. PDEATHSIG hängt am
startenden Thread, nicht am Prozess.
"""
import codecs
import glob
import html
import json
import os
import re
import select
import shutil
import subprocess
import threading
import time
import unicodedata

INSTALL = "yay -S owly"
RADIO_TIMEOUT = 60
PROMPT = "accept? [y/N] "
# owly lehnt nach 15 s selbst ab. Eine spätere Antwort bliebe im Puffer und
# würde die NÄCHSTE Anfrage beantworten, deshalb hören wir früher auf.
ANSWER_SECONDS = 14
# So lange muss die Ausgabe still sein, bis eine Liste als vollständig gilt.
QUIET = 0.15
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


def problem():
    """Warum AirDrop hier gar nicht erst starten kann, sonst ""."""
    return risk() if installed() else f"owly fehlt. Installieren mit: {INSTALL}"


def card():
    """Was owly über die WLAN-Karte weiß, {} wenn es nichts sagt."""
    try:
        out = subprocess.run(["owly", "doctor", "--json"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return {}
    return parse(out)


def clean(text, limit=80):
    """Fremder Text für die Anzeige: einzeilig, ohne Steuer- und Bidi-Zeichen."""
    text = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in str(text)
                   if unicodedata.category(c) not in ("Cf", "Cs"))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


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
        threading.Thread(target=subprocess.run, daemon=True, args=(
            ["notify-send", "-a", "AirDrop", "-i", "io.github.wetzii.AirDrop", "--", title, html.escape(body)],),
            kwargs={"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}).start()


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
        self.errors, self.stopping = [], False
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
            for pipe in filter(None, (self.p.stdin, self.p.stdout, self.p.stderr)):
                try:
                    pipe.close()
                except OSError:  # ungelesene Antwort in stdin
                    pass
            if done:
                done(code)
        for t in (*readers, threading.Thread(target=wait, daemon=True)):
            t.start()

    def _read(self, pipe, fn):
        decode = codecs.getincrementaldecoder("utf-8")("replace").decode
        buf, fresh = "", False
        while True:
            if fresh and not select.select([pipe], [], [], QUIET)[0]:
                fresh = False
                self.quiet(pipe)
            chunk = os.read(pipe.fileno(), 65536)
            if not chunk:
                break
            fresh = True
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
        self.quiet(pipe)

    def quiet(self, pipe):
        """Seit der letzten Ausgabe war kurz Ruhe."""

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
        self.stopping = True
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
        self.ready, self.unwanted, self.late = False, False, False
        self.timer = threading.Timer(RADIO_TIMEOUT, self._timeout)
        self.timer.daemon = True

        def up():
            self.ready = True
            self.timer.cancel()
            if self.unwanted:
                super(Radio, self).stop()
            else:
                emit({"event": "radio-ready"})

        def out(line):
            if parse(line).get("event") == "ready":
                up()

        def err(line):
            if not use_json and not self.ready and re.match(r"\S+ is up: ", line):
                up()

        def done(code):
            self.timer.cancel()
            reason = "\n".join(self.errors[-2:])
            if self.late:
                reason = f"Der Funk kam in {RADIO_TIMEOUT} s nicht hoch.\n{reason}".strip()
            emit({"event": "radio-down", "reason": reason})
        super().__init__(["radio", "up", *(["--json"] if use_json else [])], out, err, done)
        self.timer.start()

    def _timeout(self):
        self.late = True
        super().stop()

    def stop(self):
        """Mitten im Start fängt owly SIGTERM noch nicht ab und stellt das
        WLAN nicht selbst wieder her. Dann erst hochkommen lassen."""
        if self.ready:
            super().stop()
        else:
            self.unwanted = True
            if self.ready:  # kam genau jetzt hoch
                super().stop()


class Receiver(Proc):
    """Meldet ready, request, withdrawn, received, urls, failed, receiver-down.

    Die Textausgabe nennt bei Ergebnissen keine Übertragung, `id` ist dann
    None. Zuordnen muss, wer die laufenden Übertragungen kennt.
    """

    def __init__(self, folder, emit, use_json, accept_all=False):
        self.emit, self.use_json, self.accept_all = emit, use_json, accept_all
        self.lock = threading.Lock()
        self.id, self.open, self.asked = 0, None, 0.0
        self.sender, self.items, self.size = None, [], 0
        self.paths, self.urls = [], []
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
            self._ask()
            self._text_out(line)
        elif line.strip():
            self.errors = [*self.errors[-4:], line.strip()]
            self._text_err(line)

    def _text_out(self, line):
        if line.startswith("/"):
            self.paths.append(line)
        elif line.strip():
            self.urls.append(unquote(line))

    def _text_err(self, line):
        if line.startswith("  ") and self.sender is not None:
            self.items.append(unquote(line))
            if m := re.search(r" (\d+) bytes$", line):
                self.size += int(m[1])
            return
        if line == PROMPT or self.accept_all:
            self._ask()
        if line.startswith("receiving as "):
            self.emit({"event": "ready"})
        elif line.endswith(" wants to send:"):
            self.sender, self.items, self.size = unquote(line), [], 0
        elif line == "timed out":  # gilt immer der zuletzt gestellten Frage
            with self.lock:
                self.open = None
            self.emit({"event": "withdrawn", "id": self.id})
        elif line == "the request was withdrawn":
            self.emit({"event": "withdrawn", "id": None})
        elif line.startswith("transfer failed: "):
            self.emit({"event": "failed", "id": None, "reason": line[17:]})

    def quiet(self, pipe):
        """Erst jetzt sind Datei- und Namenslisten sicher vollständig."""
        if pipe is self.p.stdout:
            paths, self.paths = self.paths, []
            urls, self.urls = self.urls, []
            if self.accept_all:
                self._ask()
            if paths:
                self.emit({"event": "received", "id": None, "paths": paths})
            if urls:
                self.emit({"event": "urls", "id": None, "urls": urls})

    def _ask(self):
        """Meldet die gelesene Anfrage, sobald alle Namen da sind."""
        if self.use_json or self.sender is None:
            return
        with self.lock:
            self.id += 1
            self.open, self.asked = self.id, time.monotonic()
        self.emit({"event": "request", "id": self.id, "sender": self.sender or "?",
                   "items": self.items, "size": self.size, "timeout": 15})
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
    """Meldet device (id, name) je gefundenem Gerät, dann browse-done (reason)."""

    def __init__(self, emit, use_json, seconds=30):
        def out(line):
            if use_json:
                ev = parse(line)
                if ev.get("event") == "receiver":
                    emit({"event": "device", "id": ev["id"], "name": ev.get("name") or ev["id"]})
            elif m := re.match(r'(\S+)\s+(".*") \(\S+\)$', line):
                emit({"event": "device", "id": m[1], "name": unquote(m[2]) or m[1]})
        super().__init__(["browse", *(["--json"] if use_json else []), "--seconds", str(seconds)],
                         out, None, lambda code: emit({"event": "browse-done", "reason": "" if code == 0 else
                                                       "\n".join(self.errors[-1:]) or f"owly endete mit {code}"}))

    def deaf(self):
        """Ohne Bluetooth weckt owly kein iPhone auf."""
        return any("not advertising over Bluetooth" in e for e in self.errors)


class Sender(Proc):
    """Meldet accepted, progress (0..1), zuletzt sent (ok, reason)."""

    def __init__(self, files, to, emit):
        result = []

        def err(line):
            if line == "accepted":
                emit({"event": "accepted"})
            elif m := re.match(r"(\d+) / (\d+) bytes", line):
                emit({"event": "progress", "bytes": int(m[1]), "size": int(m[2])})

        def done(code):
            if "declined" in result:
                reason = "Das Gerät hat abgelehnt."
            else:
                reason = "\n".join(result or self.errors[-1:]) or "Unbekannter Fehler"
            emit({"event": "sent", "ok": code == 0, "reason": "" if code == 0 else reason})
        super().__init__(["send", "--to", to, "--", *files], result.append, err, done)
