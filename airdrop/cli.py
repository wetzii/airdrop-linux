"""airdrop - echtes AirDrop zwischen iPhone/Mac und Linux (via owly).

  airdrop                    empfangen, fragt bei jeder Übertragung nach
  airdrop gui                grafische Oberfläche
  airdrop send DATEI...      an ein Gerät in der Nähe senden
  airdrop doctor             WLAN-Karte und Umgebung prüfen

Mit den meisten Karten ist das WLAN getrennt, solange AirDrop läuft.
"""
import argparse
import html
import os
import queue
import signal
import subprocess
import sys
import threading
import time

from . import core


class Fail(Exception):
    pass


def say(msg):
    # Namen kommen vom Absender: keine Steuerzeichen ins Terminal lassen.
    print("".join(c if c.isprintable() or c == "\n" else "?" for c in msg), flush=True)


def tell(title, body=""):
    say(f"{title}: {body}" if body else title)
    core.notify(title, body)


class Session:
    """Funk an, Ereignisse in einer Schlange, am Ende alles wieder aus."""

    def __enter__(self):
        self.q, self.procs = queue.Queue(), []
        self.json = core.supports_json()
        say("Starte AirDrop-Funk, das WLAN wird solange getrennt ...")
        self.radio = core.Radio(self.q.put, self.json)
        try:
            while self.next()["event"] != "radio-ready":
                pass
        except BaseException:
            self.__exit__()
            raise
        return self

    def add(self, proc):
        self.procs.append(proc)
        return proc

    def next(self, timeout=None):
        ev = self.q.get(timeout=timeout)
        if ev["event"] == "radio-down":
            raise Fail(f"AirDrop-Funk ist aus. {ev['reason']}\nMehr dazu: airdrop doctor")
        return ev

    def __exit__(self, *_):
        for p in (*self.procs, self.radio):
            p.wait()
        say("AirDrop beendet, das WLAN verbindet sich wieder.")


def ask(ev, answer, dialogs):
    items = [str(i) for i in ev.get("items", [])]
    names = "<br>".join(html.escape(i) for i in items[:8])
    if len(items) > 8:
        names += f"<br>... und {len(items) - 8} weitere"
    text = f"<qt><b>{html.escape(str(ev.get('sender', '?')))}</b> möchte senden:<br>{names}</qt>"
    try:
        dlg = subprocess.Popen(["kdialog", "--title", "AirDrop", "--yes-label", "Annehmen",
                                "--no-label", "Ablehnen", "--yesno", text],
                               stderr=subprocess.DEVNULL)
    except OSError:
        tell("Abgelehnt", "kdialog fehlt, nutze: airdrop gui")
        answer(ev["id"], False)
        return
    dialogs[ev["id"]] = dlg

    def wait():
        code = dlg.wait()
        if dialogs.pop(ev["id"], None):  # sonst schon zurückgezogen
            answer(ev["id"], code == 0)
    threading.Thread(target=wait, daemon=True).start()


def receive(folder, minutes, accept_all):
    os.makedirs(folder, exist_ok=True)
    dialogs, pending = {}, set()
    with Session() as s:
        rec = s.add(core.Receiver(folder, s.q.put, s.json, accept_all))
        last = time.monotonic()
        try:
            while True:
                try:
                    ev = s.next(0.5)
                except queue.Empty:
                    if minutes and not pending and time.monotonic() - last > minutes * 60:
                        return tell("AirDrop beendet", "Längere Zeit nichts empfangen")
                    continue
                last, kind, tid = time.monotonic(), ev["event"], ev.get("id")
                if kind == "ready":
                    tell("Bereit zum Empfangen", "iPhone: AirDrop auf „Jeder für 10 Minuten“ stellen")
                elif kind == "request":
                    say(f"Anfrage von {ev.get('sender')}: {', '.join(map(str, ev.get('items', [])))}")
                    pending.add(tid)
                    if not accept_all:
                        def answer(i, ok):
                            rec.answer(i, ok)
                            if not ok:
                                pending.discard(i)
                        ask(ev, answer, dialogs)
                elif kind == "receiver-down":
                    raise Fail(f"Der Empfänger wurde beendet. {ev['reason']}")
                elif kind in ("received", "urls", "failed", "withdrawn"):
                    pending.discard(tid)
                    if dlg := dialogs.pop(tid, None):
                        dlg.terminate()
                    if kind == "received":
                        tell("Empfangen", "\n".join(map(str, ev.get("paths", []))))
                    elif kind == "urls":
                        tell("Link empfangen", "\n".join(map(str, ev.get("urls", []))))
                    elif kind == "failed":
                        tell("Übertragung fehlgeschlagen", str(ev.get("reason", "")))
                    else:
                        say("Anfrage zurückgezogen oder abgelaufen.")
        finally:
            for dlg in list(dialogs.values()):
                dlg.terminate()
            dialogs.clear()


def send(files, to):
    files = [os.path.abspath(f) for f in files]
    for f in files:
        if not os.path.isfile(f):
            raise Fail(f"Keine Datei: {f}")
    with Session() as s:
        if not to:
            say("Suche Geräte (15 s). iPhone entsperrt lassen, AirDrop auf „Jeder“ ...")
            found = {}
            s.add(core.Browser(s.q.put, s.json, 15))
            while (ev := s.next())["event"] != "browse-done":
                if ev["event"] == "device" and ev["id"] not in found:
                    found[ev["id"]] = ev["name"]
                    say(f"  {len(found)}) {ev['name']}")
            if not found:
                raise Fail("Kein Gerät gefunden.")
            choice = input("An welche Nummer senden? ").strip()
            if not choice.isdigit() or not 1 <= int(choice) <= len(found):
                raise Fail("Abgebrochen.")
            to = list(found)[int(choice) - 1]
        s.add(core.Sender(files, to, s.q.put))
        say("Warte auf das Gerät ...")
        while (ev := s.next())["event"] != "sent":
            if ev["event"] == "progress":
                print(f"\r{ev['value']:4.0%}", end="", flush=True)
        print()
        if not ev["ok"]:
            raise Fail(f"Senden fehlgeschlagen. {ev['reason']}")
        tell("Gesendet", f"{len(files)} Datei(en)")


def main():
    argv = sys.argv[1:]
    if not argv or argv[0].startswith("-") and argv[0] not in ("-h", "--help"):
        argv = ["receive", *argv]
    p = argparse.ArgumentParser(prog="airdrop", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("receive", help="empfangen (Standard)")
    r.add_argument("--dir", help="Zielordner (Standard: Downloads)")
    r.add_argument("--minutes", type=float, default=10, help="Ende nach Leerlauf, 0 = nie (Standard: 10)")
    r.add_argument("--accept-all", action="store_true", help="ohne Nachfrage annehmen, von JEDEM in der Nähe")
    s = sub.add_parser("send", help="Dateien senden")
    s.add_argument("--to", help="Gerätename statt Auswahl")
    s.add_argument("files", nargs="+")
    sub.add_parser("gui", help="grafische Oberfläche")
    sub.add_parser("doctor", help="Karte prüfen")
    a = p.parse_args(argv)
    if a.cmd == "gui":
        from .gui import run
        return run()
    if not core.installed():
        raise Fail(f"owly fehlt. Installieren mit: {core.INSTALL}")
    if a.cmd == "doctor":
        return subprocess.run(["owly", "doctor"]).returncode
    if risk := core.risk():
        raise Fail(f"{risk}\nDetails: https://github.com/t4t5/owly/issues/123")
    if a.cmd == "send":
        return send(a.files, a.to)
    return receive(os.path.abspath(os.path.expanduser(a.dir or core.downloads())), a.minutes, a.accept_all)


def interrupted(*_):
    # Weitere Signale ignorieren, damit das Aufräumen durchläuft.
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, signal.SIG_IGN)
    raise KeyboardInterrupt


def entry():
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupted)
    try:
        sys.exit(main())
    except Fail as e:
        tell("AirDrop-Fehler", str(e))
        sys.exit(1)
    except (KeyboardInterrupt, EOFError):
        sys.exit(130)
