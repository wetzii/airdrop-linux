"""Der Hintergrunddienst: Funk, Empfangen und Senden an EINER Stelle.

App, Control Center und Terminal sind nur Anzeigen. Sie sprechen über einen
Unix-Socket in JSON-Zeilen mit ihm:

  Dienst -> Anzeige   {"state": {...}}            nach jeder Änderung, komplett
                      {"reply": 1, "error": ""}   Antwort auf einen Befehl, immer
                                                  nach dem Zustand, den er bewirkt
  Anzeige -> Dienst   {"cmd": "receive", "on": true, "seq": 1}
                      {"cmd": "hello", ...}       stellt sich vor, siehe HELLO

Er startet bei Bedarf und beendet sich, wenn ihn niemand mehr braucht.
"""
import asyncio
import collections
import fcntl
import glob
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time

from . import core

IDLE = 600          # Empfang endet nach so vielen Sekunden ohne Aktivität
LOST = 60           # angenommen, aber owly schreibt nichts (mehr)
CHOOSE = 120        # so lange bleibt das WLAN für die Geräteauswahl weg
LINGER = 8          # so lange lebt der Dienst ohne Aufgabe weiter
# asks: kann den Menschen fragen. app: ist das Fenster. passive: schaut nur zu
# und hält den Dienst nicht am Leben (Control Center).
HELLO = {"asks": True, "app": False, "passive": False}
BUSY = ("starting", "searching", "waiting", "sending")


class Refused(Exception):
    """Ein Befehl geht gerade nicht; der Text ist für den Menschen."""


def socket_path():
    base = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/airdrop-linux-{os.getuid()}"
    return os.path.join(base, "airdrop-linux.sock")


class Meter:
    """Geschwindigkeit aus dem Fortschritt, geglättet."""

    def __init__(self):
        self.bytes, self.rate, self.at = 0, 0.0, None

    def update(self, total):
        now = time.monotonic()
        if self.at is None:
            self.bytes, self.at = total, now
        elif now - self.at >= .4:
            speed = max(0, total - self.bytes) / (now - self.at)
            self.rate = speed if not self.rate else .7 * self.rate + .3 * speed
            self.bytes, self.at = total, now
        return int(self.rate)


class Service:
    def __init__(self, loop):
        self.loop, self.clients, self.pushing = loop, {}, False
        self.problem, self.risk, self.json = core.problem(), bool(core.risk()), False
        self.card = {} if self.problem else core.card()
        self.radio, self.radio_state = None, "off"
        # Empfangen: `holders` sind Verbindungen, mit denen der Empfang endet;
        # None steht für „läuft, bis ihn jemand ausschaltet“.
        self.on, self.ready, self.draining, self.holders = False, False, False, set()
        self.folder, self.minutes, self.accept_all = core.downloads(), IDLE / 60, False
        self.receiver, self.last = None, 0.0
        self.requests, self.running = {}, {}
        self.recent = collections.deque(maxlen=30)
        self.out, self.out_proc, self.out_owner = None, None, None
        self.meter, self.searched = Meter(), 0.0
        self.note, self.notes, self.count = None, 0, 0
        self.free_since = time.monotonic()

    # --- Zustand ---------------------------------------------------------
    def state(self):
        wall = time.time() - time.monotonic()
        mode = self.card.get("mode", "")
        return {
            "problem": self.problem, "risk": self.risk, "radio": self.radio_state,
            "keeps_wifi": mode in ("shared", "concurrent"), "app": any(c["app"] for c in self.clients.values()),
            "receive": {
                "on": self.on, "ready": self.ready, "draining": self.draining, "folder": self.folder,
                "until": self.last + self.minutes * 60 + wall
                if self.ready and self.minutes and not self.running and not self.requests else None,
            },
            "requests": [{k: r[k] for k in ("id", "sender", "items", "size", "full")} | {"until": r["end"] + wall}
                         for r in self.requests.values()],
            "running": [{k: r[k] for k in ("id", "sender", "items", "size", "bytes", "rate")}
                        for r in self.running.values()],
            "send": self.out, "recent": list(self.recent), "note": self.note,
        }

    def changed(self):
        """Schickt den Zustand, mehrere Änderungen am Stück nur einmal."""
        if not self.pushing:
            self.pushing = True
            self.loop.call_soon(self._push)

    def _push(self):
        if not self.pushing:
            return
        self.pushing = False
        line = json.dumps({"state": self.state()}) + "\n"
        for w in list(self.clients):
            self.write(w, line)

    @staticmethod
    def write(w, line):
        # Wer nicht liest, bekommt nichts mehr, statt Speicher zu füllen.
        if not w.is_closing() and w.transport.get_write_buffer_size() < 1 << 20:
            w.write(line.encode())

    def say(self, text, error=False):
        self.notes += 1
        self.note = {"n": self.notes, "text": text, "error": error}
        self.changed()

    def usable(self):
        self.problem, self.risk = core.problem(), bool(core.risk())
        if self.problem:
            raise Refused(self.problem)
        if self.radio_state == "off":
            self.card = core.card()

    # --- Ist an Soll angleichen ------------------------------------------
    def sync(self):
        """Einzige Stelle, die Funk und Empfänger startet oder stoppt."""
        sending = self.out is not None and self.out["phase"] in BUSY
        if self.receiver and not self.on:
            self.receiver.stop()
        if self.on or sending:
            if self.radio_state == "off":
                self.json = core.supports_json()
                self.radio_state = "starting"
                self.radio = core.Radio(self.events(self.on_radio), self.json)
            elif self.radio_state == "on":
                if self.on and not self.receiver:
                    self.start_receiver()
                if sending and self.out["phase"] == "starting":
                    self.start_sending()
        elif self.radio_state in ("starting", "on") and not self.receiver:
            self.radio_state = "stopping"
            self.radio.stop()
        self.changed()

    def events(self, handler):
        """Ereignisse aus owlys Lese-Threads in die Hauptschleife holen."""
        def post(ev):
            try:
                self.loop.call_soon_threadsafe(handler, ev)
            except RuntimeError:  # Schleife schon beendet
                pass
        return post

    def on_radio(self, ev):
        if ev["event"] == "radio-ready":
            if self.radio_state == "starting":
                self.radio_state = "on"
        else:
            planned, self.radio_state, self.radio = self.radio_state == "stopping", "off", None
            if not planned:
                reason = ev["reason"] or "Der AirDrop-Funk ist ausgefallen."
                self.stop_receiving()
                if self.out and self.out["phase"] in BUSY:
                    self.end_send("failed", reason)
                self.say(reason, True)
        self.sync()

    # --- Empfangen -------------------------------------------------------
    def receive(self, client, on, hold=False, minutes=None, accept_all=False, folder=None, force=False):
        if not on:
            if self.running and not self.draining and not force:
                self.draining = True  # die laufende Datei noch fertig holen
                return self.changed()
            self.stop_receiving()
            return self.sync()
        self.usable()
        if folder:
            self.set_folder(folder)
        self.check_folder(self.folder)
        if not self.on:
            self.accept_all = bool(accept_all)
            self.minutes = IDLE / 60 if minutes is None else max(0, float(minutes))
            self.holders = set()
            self.last = time.monotonic()
        self.on, self.draining = True, False
        self.holders.add(client if hold else None)
        self.sync()

    def stop_receiving(self):
        self.on, self.ready, self.draining = False, False, False
        self.holders = set()
        self.requests.clear()
        self.running.clear()

    @staticmethod
    def check_folder(folder):
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            raise Refused(f"Zielordner geht nicht: {e.strerror}: {folder}") from None
        if not os.access(folder, os.W_OK | os.X_OK):
            raise Refused(f"In den Zielordner darf nicht geschrieben werden: {folder}")

    def set_folder(self, folder):
        folder = os.path.abspath(os.path.expanduser(folder))
        if folder == self.folder:
            return
        if self.running or self.requests:
            raise Refused("Erst die laufende Übertragung abwarten, dann den Ordner wechseln.")
        self.check_folder(folder)
        self.folder = folder
        if self.receiver:
            self.ready = False
            self.receiver.stop()  # receiver-down startet ihn mit dem neuen Ordner

    def start_receiver(self):
        try:
            self.check_folder(self.folder)
        except Refused as e:
            self.stop_receiving()
            self.loop.call_soon(self.sync)  # gibt den Funk wieder her
            return self.say(str(e), True)
        cell = []
        self.receiver = core.Receiver(self.folder, self.events(lambda ev: self.on_receiver(cell[0], ev)),
                                      self.json, self.accept_all)
        cell.append(self.receiver)

    def on_receiver(self, rec, ev):
        kind = ev["event"]
        if kind == "receiver-down":
            self.receiver, self.ready = None, False
            if self.on and not rec.stopping:
                self.stop_receiving()
                self.say(ev["reason"] or "Der Empfänger wurde beendet.", True)
            return self.sync()
        if not self.on or rec is not self.receiver:
            return
        self.last = time.monotonic()
        if kind == "ready":
            self.ready = True
        elif kind == "request":
            self.on_request(ev)
        elif kind == "withdrawn":
            self.withdraw(ev["id"])
        elif kind in ("received", "urls", "failed"):
            self.finish(ev)
        self.changed()

    def on_request(self, ev):
        size = ev.get("size") or 0
        try:
            full = size > shutil.disk_usage(self.folder).free
        except OSError:
            full = False
        t = {"id": ev["id"], "sender": core.clean(ev.get("sender") or "?", 60), "size": size, "full": full,
             "names": [str(i) for i in ev.get("items", [])],
             "end": time.monotonic() + min(core.ANSWER_SECONDS, ev.get("timeout", 15) - 1)}
        t["items"] = [core.clean(i) for i in t["names"]]
        if self.accept_all:
            self.start_transfer(t)
        elif self.draining:
            self.receiver.answer(t["id"], False)
        elif any(c["asks"] for c in self.clients.values()):
            self.requests[t["id"]] = t
        elif os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY"):
            self.requests[t["id"]] = t
            spawn("gui")  # niemand da, der fragen könnte: das Fenster öffnen
        else:
            self.receiver.answer(t["id"], False)
            self.say("Abgelehnt: ohne Terminal und Bildschirm kann ich nicht fragen.")

    def start_transfer(self, t):
        self.running[t["id"]] = t | {"bytes": 0, "rate": 0, "meter": Meter(), "begun": False,
                                     "alive": time.monotonic()}

    def answer(self, tid, ok):
        t = self.requests.pop(tid, None)
        self.changed()
        if not t or not self.receiver or not self.receiver.answer(tid, ok):
            raise Refused("Zu spät, die Anfrage ist abgelaufen.")
        self.last = time.monotonic()
        if ok:
            self.start_transfer(t)

    def withdraw(self, tid):
        """Ohne id: die älteste angenommene, von der noch nichts ankam."""
        if tid is None:
            tid = next((i for i, t in self.running.items() if not t["begun"]), None)
        if self.requests.pop(tid, None) or self.running.pop(tid, None):
            self.say("Die Anfrage wurde zurückgezogen oder ist abgelaufen.")

    def match(self, names):
        """Zu welcher laufenden Übertragung gehören diese Dateien?"""
        names = {os.path.splitext(n)[0] for n in names}

        def hits(t):
            return sum(any(n.startswith(os.path.splitext(w)[0]) for n in names) for w in t["names"])
        return max(self.running.values(), key=hits, default=None)

    def finish(self, ev):
        paths = [str(p) for p in ev.get("paths", [])]
        urls = [str(u) for u in ev.get("urls", [])]
        t = self.running.get(ev["id"]) if ev["id"] is not None else self.match([*map(os.path.basename, paths), *urls])
        if t:
            del self.running[t["id"]]
        sender = t["sender"] if t else ""
        for value in paths or urls:
            self.count += 1
            self.recent.appendleft({
                "n": self.count, "kind": "file" if paths else "url", "sender": sender, "time": time.time(),
                "name": core.clean(os.path.basename(value) if paths else value, 120),
                "value": value if paths else "".join(c for c in value if c.isprintable())})
        if ev["event"] == "failed":
            reason = core.clean(ev.get("reason") or "unbekannter Grund", 200)
            self.say(f"Übertragung fehlgeschlagen: {reason}", True)
            core.notify("Übertragung fehlgeschlagen", reason)
        else:
            names = [r["name"] for r in list(self.recent)[:len(paths or urls)][::-1]]
            title = "Link empfangen" if urls else "Empfangen" if len(names) == 1 else f"{len(names)} Dateien empfangen"
            core.notify(title, "\n".join(names[:5]) + (f"\n… und {len(names) - 5} weitere" if len(names) > 5 else ""))
        if self.draining and not self.running:
            self.stop_receiving()
            self.sync()

    def watch(self):
        """Fortschritt aus owlys Ablage im Zielordner, dazu alle Fristen."""
        now = time.monotonic()
        for tid in [i for i, t in self.requests.items() if now > t["end"]]:
            # Nicht antworten: owly lehnt gleich selbst ab.
            del self.requests[tid]
            self.say("Die Anfrage ist abgelaufen.")
        if self.running:
            for stage in glob.glob(os.path.join(glob.escape(self.folder), ".owly-staging-*")):
                names, size = [], 0
                for top, _, files in os.walk(stage):
                    for f in files:
                        try:
                            size += os.stat(os.path.join(top, f)).st_size
                        except OSError:
                            pass
                        names.append(os.path.relpath(os.path.join(top, f), stage).split(os.sep)[0])
                if names and (t := self.match(names)):
                    if size != t["bytes"]:
                        t["alive"] = self.last = now
                    t["begun"], t["bytes"], t["rate"] = True, size, t["meter"].update(size)
            for tid in [i for i, t in self.running.items() if now - t["alive"] > LOST]:
                del self.running[tid]  # kam nie oder das Ende ging verloren
                self.last = now
                self.say("Von der Übertragung kam nichts mehr an.", True)
            if self.draining and not self.running:
                self.receive(None, False, force=True)
            self.changed()
        elif self.on and self.minutes and not self.requests and now - self.last > self.minutes * 60:
            self.stop_receiving()
            self.say("AirDrop beendet: längere Zeit nichts empfangen.")
            core.notify("AirDrop beendet", "Längere Zeit nichts empfangen")
            self.sync()

        if self.out and self.out["phase"] == "searching" and not self.out["searching"] \
                and now - self.searched > CHOOSE:
            self.end_send("failed", "Es wurde kein Gerät ausgewählt.")

    # --- Senden ----------------------------------------------------------
    def send(self, client, files, to=None):
        self.usable()
        if self.out and self.out["phase"] in ("waiting", "sending"):
            raise Refused("Es wird gerade schon etwas gesendet.")
        files = [os.path.abspath(f) for f in files]
        for f in files:
            if not os.path.isfile(f):
                raise Refused(f"Keine Datei: {f}")
        if not files:
            raise Refused("Keine Dateien ausgewählt.")
        self.drop_sender()
        self.out_owner = client
        self.out = {"phase": "starting", "files": files, "names": [core.clean(os.path.basename(f)) for f in files],
                    "size": sum(map(os.path.getsize, files)), "devices": [], "searching": True, "to": to,
                    "target": core.clean(to or ""), "bytes": 0, "total": 0, "rate": 0, "reason": "", "deaf": False}
        self.sync()

    def start_sending(self):
        self.pick(self.out["to"]) if self.out["to"] else self.search()

    def drop_sender(self):
        if self.out_proc:
            self.out_proc.stop()
        self.out_proc = None

    def run_out(self, make):
        """Startet einen Prozess; Ereignisse abgelöster Prozesse verfallen."""
        self.drop_sender()
        cell = []
        proc = make(self.events(lambda ev: self.on_send(ev) if cell[0] is self.out_proc else None))
        cell.append(proc)
        self.out_proc = proc

    def search(self):
        if not self.out or self.out["phase"] in ("waiting", "sending"):
            raise Refused("Gerade gibt es nichts zu suchen.")
        self.out |= {"phase": "starting", "devices": [], "searching": True, "reason": "", "target": "", "to": None}
        if self.radio_state != "on":
            return self.sync()
        self.out["phase"] = "searching"
        self.run_out(lambda emit: core.Browser(emit, self.json))
        self.changed()

    def pick(self, device):
        if not self.out or self.out["phase"] not in ("starting", "searching"):
            raise Refused("Gerade gibt es nichts zu senden.")
        name = next((d["name"] for d in self.out["devices"] if d["id"] == device), core.clean(device))
        self.out |= {"phase": "waiting", "target": name, "searching": False, "bytes": 0, "rate": 0}
        self.meter = Meter()
        self.run_out(lambda emit: core.Sender(self.out["files"], device, emit))
        self.changed()

    def on_send(self, ev):
        out, kind = self.out, ev["event"]
        if kind == "device":
            if all(d["id"] != ev["id"] for d in out["devices"]):
                out["devices"].append({"id": ev["id"], "name": core.clean(ev["name"], 40)})
        elif kind == "browse-done":
            out["searching"], out["deaf"], self.searched = False, self.out_proc.deaf(), time.monotonic()
            self.out_proc = None
            if not out["devices"]:  # WLAN gleich zurückgeben, neu suchen geht immer
                self.end_send("failed", ev["reason"] or (
                    "Bluetooth ist aus. Ohne wacht das iPhone nicht auf." if out["deaf"] else
                    "Kein Gerät gefunden. Ist das iPhone entsperrt und AirDrop auf „Jeder“?"))
        elif kind == "accepted":
            out["phase"] = "sending"
        elif kind == "progress":
            out["phase"] = "sending"
            out |= {"bytes": ev["bytes"], "total": ev["size"], "rate": self.meter.update(ev["bytes"])}
        elif kind == "sent":
            self.out_proc = None
            self.end_send("done" if ev["ok"] else "failed", ev["reason"])
            if ev["ok"] and self.out_owner not in self.clients:
                core.notify("Gesendet", f"An {out['target']}")
        self.changed()

    def end_send(self, phase, reason=""):
        self.drop_sender()
        self.out |= {"phase": phase, "reason": core.clean(reason, 200), "searching": False}
        self.sync()

    def cancel(self):
        self.drop_sender()
        self.out = None
        self.sync()

    # --- Anzeigen --------------------------------------------------------
    def command(self, client, msg):
        cmd = msg.get("cmd")
        if cmd == "hello":
            self.clients[client] = {k: bool(msg.get(k, v)) for k, v in HELLO.items()}
        elif cmd == "receive":
            self.receive(client, bool(msg.get("on")), bool(msg.get("hold")), msg.get("minutes"),
                         msg.get("accept_all", False), msg.get("folder"), bool(msg.get("force")))
        elif cmd == "answer":
            self.answer(msg.get("id"), msg.get("ok") is True)
        elif cmd == "folder":
            self.set_folder(str(msg["path"]))
        elif cmd == "send":
            self.send(client, [str(f) for f in msg["files"]], msg.get("to"))
        elif cmd == "pick":
            self.pick(str(msg["device"]))
        elif cmd == "search":
            self.search()
        elif cmd == "cancel":
            self.cancel()
        elif cmd == "clear":
            self.recent.clear()
        else:
            raise Refused(f"Unbekannter Befehl: {cmd}")
        self.changed()

    async def serve(self, reader, writer):
        self.clients[writer] = HELLO
        self.write(writer, json.dumps({"state": self.state()}) + "\n")
        try:
            while line := await reader.readline():
                msg = core.parse(line)
                error = ""
                try:
                    self.command(writer, msg)
                except Refused as e:
                    error = str(e)
                except (KeyError, TypeError, ValueError, OSError) as e:
                    error = f"Das hat nicht geklappt: {e}"
                self._push()
                if "seq" in msg:
                    self.write(writer, json.dumps({"reply": msg["seq"], "error": error}) + "\n")
                elif error:
                    self.say(error, True)
        except (ConnectionError, ValueError):
            pass
        finally:
            del self.clients[writer]
            writer.close()
            self.left(writer)
            self.changed()

    def left(self, client):
        """Eine Anzeige ist weg: was nur für sie lief, endet."""
        if client in self.holders:
            self.holders.discard(client)
            if not self.holders and self.on:
                self.requests.clear()
                self.receive(None, False)
        if self.out and self.out_owner is client and self.out["phase"] not in ("waiting", "sending"):
            self.cancel()

    async def run(self):
        """Bis niemand mehr zuschaut und nichts mehr läuft."""
        while True:
            busy = self.on or self.radio_state != "off"
            await asyncio.sleep(.5 if busy else 1)
            self.watch()
            if busy or any(not c["passive"] for c in self.clients.values()):
                self.free_since = time.monotonic()
            elif time.monotonic() - self.free_since > LINGER:
                return

    async def shutdown(self):
        self.stop_receiving()
        self.drop_sender()
        self.out = None
        self.sync()
        end = time.monotonic() + 25
        while self.radio_state != "off" and time.monotonic() < end:
            await asyncio.sleep(.05)


async def main():
    path = socket_path()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    lock = open(path + ".lock", "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return  # es läuft schon einer
    if os.path.exists(path):
        os.unlink(path)
    loop = asyncio.get_running_loop()
    service = Service(loop)
    mask = os.umask(0o077)
    server = await asyncio.start_unix_server(service.serve, path, limit=1 << 20)
    os.umask(mask)  # sonst wären empfangene Dateien anders als sonst
    lock.truncate(0)  # wer die Datei beobachtet, erfährt so vom Start
    lock.write(f"{os.getpid()}\n")
    lock.flush()
    task = asyncio.ensure_future(service.run())
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        loop.add_signal_handler(sig, task.cancel)
    try:
        await task
    except asyncio.CancelledError:
        pass
    os.unlink(path)
    server.close()
    await service.shutdown()


# --- Für die Anzeigen --------------------------------------------------------
def spawn(*args):
    """Startet ein weiteres airdrop, unabhängig von uns. -P: nie Code aus dem
    aktuellen Ordner laden, dort könnten empfangene Dateien liegen."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = os.environ | {"PYTHONPATH": os.pathsep.join(filter(None, (here, os.environ.get("PYTHONPATH"))))}
    err = None if os.environ.get("AIRDROP_DEBUG") else subprocess.DEVNULL
    return subprocess.Popen([sys.executable, "-P", "-m", "airdrop", *args], env=env, cwd="/", start_new_session=True,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err)


def connect(start=True):
    """Verbundener Socket. Startet den Dienst, wenn noch keiner läuft."""
    path, proc, end = socket_path(), None, time.monotonic() + 10
    while True:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.connect(path)
            return s
        except OSError:
            s.close()
            if not start or time.monotonic() > end:
                raise
        if proc is None or proc.poll() is not None:
            if proc:  # der alte räumt noch auf
                time.sleep(.3)
            proc = spawn("service")
        time.sleep(.03)
