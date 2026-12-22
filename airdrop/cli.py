"""airdrop - echtes AirDrop zwischen iPhone/Mac und Linux (via owly).

  airdrop                    im Terminal empfangen, fragt jedes Mal nach
  airdrop gui [DATEI...]     grafische Oberfläche, mit Dateien gleich senden
  airdrop send DATEI...      an ein Gerät in der Nähe senden
  airdrop on|off|toggle      Empfang im Hintergrund, z. B. für Tastenkürzel
  airdrop status             was gerade läuft
  airdrop doctor             WLAN-Karte und Umgebung prüfen
  airdrop tune               WLAN beim Teilen behalten (experimentell)

Mit den meisten Karten ist das WLAN getrennt, solange AirDrop läuft.
"""
import argparse
import asyncio
import json
import math
import os
import select
import signal
import subprocess
import sys
import time

from . import core, service


class Fail(Exception):
    pass


def say(msg):
    # Namen kommen vom Absender: keine Steuerzeichen ins Terminal lassen.
    print("".join(c if c.isprintable() or c == "\n" else "?" for c in msg), flush=True)


def human(n):
    for unit in ("B", "KB", "MB"):
        if n < 1000:
            break
        n /= 1000
    else:
        unit = "GB"
    return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}".replace(".", ",")


class Link:
    """Verbindung zum Dienst. `state` ist immer der letzte Stand."""

    def __init__(self, start=True):
        self.sock, self.buf, self.state, self.seq = service.connect(start), b"", {}, 0
        while not self.state:
            self.next(10)
        self.notes = (self.state["note"] or {"n": 0})["n"]
        self.seen = max((r["n"] for r in self.state["recent"]), default=0)

    def next(self, timeout=None, stdin=False):
        """Nächste Meldung, None bei Zeitablauf, "stdin" bei einer Eingabe."""
        while b"\n" not in self.buf:
            ready = select.select([self.sock, *([sys.stdin] if stdin else [])], [], [], timeout)[0]
            if not ready:
                return None
            if self.sock not in ready:
                return "stdin"
            data = self.sock.recv(1 << 16)
            if not data:
                raise Fail("Der AirDrop-Dienst wurde beendet.")
            self.buf += data
        line, self.buf = self.buf.split(b"\n", 1)
        msg = core.parse(line)
        self.state = msg.get("state", self.state)
        return msg

    def ask(self, cmd, **args):
        self.seq += 1
        self.sock.sendall((json.dumps({"cmd": cmd, "seq": self.seq} | args) + "\n").encode())
        while (msg := self.next(15)) is not None:
            if msg.get("reply") == self.seq:
                if msg["error"]:
                    raise Fail(msg["error"])
                return
        raise Fail("Der AirDrop-Dienst antwortet nicht.")

    def news(self):
        """Gibt aus, was neu ist. True, wenn es ein Fehler war."""
        for r in sorted(self.state["recent"], key=lambda r: r["n"]):
            if r["n"] > self.seen:
                self.seen = r["n"]
                say(f"{'Empfangen' if r['kind'] == 'file' else 'Link empfangen'}: {r['value']}")
        note = self.state["note"]
        if note and note["n"] > self.notes:
            self.notes = note["n"]
            say(note["text"])
            return note["error"]
        return False

    def finish(self, cmd, **args):
        """Räumt auf und wartet, bis das WLAN zurück ist."""
        try:
            self.ask(cmd, **args)
            end = time.monotonic() + 25
            while self.state["radio"] != "off" and not self.state["receive"]["on"] and time.monotonic() < end:
                self.next(1)
            if self.state["radio"] == "off" and not self.state["keeps_wifi"]:
                say("AirDrop beendet, das WLAN verbindet sich wieder.")
        except (Fail, OSError):
            pass


def announce(state):
    if state["radio"] == "off":
        say("Starte AirDrop-Funk ..." if state["keeps_wifi"] else
            "Starte AirDrop-Funk, das WLAN wird solange getrennt ...")


def receive(folder, minutes, accept_all):
    link, shown, asks = Link(), None, sys.stdin.isatty()
    announce(link.state)
    try:
        link.ask("hello", asks=asks)  # sonst öffnet der Dienst zum Fragen die App
        link.ask("receive", on=True, hold=True, minutes=minutes, accept_all=accept_all,
                 folder=os.path.abspath(os.path.expanduser(folder)) if folder else None)
        ready, failed = False, False
        while True:
            state = link.state
            failed = link.news() or failed
            if not state["receive"]["on"]:
                if failed:
                    raise Fail("AirDrop ist aus. Mehr dazu: airdrop doctor")
                return
            if state["receive"]["ready"] and not ready:
                ready = True
                say("Bereit zum Empfangen. iPhone: AirDrop auf „Jeder für 10 Minuten“ stellen")
            ask = state["requests"][0] if state["requests"] else None
            if ask and ask["id"] != shown:
                shown = ask["id"]
                say(f"Anfrage von {ask['sender']}: {', '.join(ask['items'])}"
                    + (f" ({human(ask['size'])})" if ask["size"] else "")
                    + (" - ACHTUNG: dafür ist nicht genug Platz frei" if ask["full"] else ""))
                if asks:
                    print("Annehmen? [j/N] ", end="", flush=True)
            if link.next(stdin=bool(ask) and asks) == "stdin":
                answer(link, shown, sys.stdin.readline().strip().lower() in ("j", "ja", "y", "yes"))
    finally:
        link.finish("receive", on=False, force=True)


def answer(link, tid, ok):
    try:
        link.ask("answer", id=tid, ok=ok)
    except Fail as e:
        say(str(e))


def send(files, to):
    files = [os.path.abspath(f) for f in files]
    link, shown = Link(), 0
    announce(link.state)
    try:
        link.ask("send", files=files, to=to)
        if not to:
            say("Suche Geräte. iPhone entsperrt lassen, AirDrop auf „Jeder“ ...")
        phase = ""
        while True:
            out = link.state["send"]
            if out is None:
                raise Fail("Abgebrochen.")
            for d in out["devices"][shown:]:
                shown += 1
                say(f"  {shown}) {d['name']}")
                if shown == 1:
                    say("An welche Nummer senden? (Die Suche läuft weiter.)")
            if out["phase"] == "waiting" and phase != "waiting":
                say("Warte auf das Gerät ...")
            if out["phase"] == "sending" and out["total"]:
                print(f"\r{min(1, out['bytes'] / out['total']):4.0%}  {human(out['rate'])}/s   ", end="", flush=True)
            if out["phase"] in ("done", "failed"):
                print()
                if out["phase"] == "failed":
                    raise Fail(f"Senden fehlgeschlagen. {out['reason']}")
                return say(f"Gesendet: {len(files)} Datei(en) an {out['target']}")
            phase = out["phase"]
            if link.next(stdin=phase == "searching" and shown > 0) == "stdin":
                choice = sys.stdin.readline().strip()
                if not choice.isdigit() or not 1 <= int(choice) <= shown:
                    raise Fail("Abgebrochen.")
                link.ask("pick", device=out["devices"][int(choice) - 1]["id"])
    finally:
        link.finish("cancel")


def switch(how):
    link = Link()
    on = not link.state["receive"]["on"] if how == "toggle" else how == "on"
    link.ask("receive", on=on)
    say("AirDrop ist an." if on else "AirDrop ist aus.")


def status(as_json):
    try:
        state = Link(start=False).state
    except OSError:
        state = None
    if as_json:
        return print(json.dumps(state))
    if not state or not (state["receive"]["on"] or state["send"]):
        return say("AirDrop ist aus.")
    if state["receive"]["on"]:
        say("Empfang: bereit" if state["receive"]["ready"] else "Empfang: startet")
    for t in state["running"]:
        say(f"Empfängt von {t['sender']}: {human(t['bytes'])} ({human(t['rate'])}/s)")
    if state["send"]:
        say(f"Senden: {state['send']['phase']} {state['send']['target']}")


def duration(text):
    value = float(text)
    if not (math.isfinite(value) and value >= 0):
        raise ValueError
    return value


def main():
    argv = sys.argv[1:]
    if not argv or argv[0].startswith("-") and argv[0] not in ("-h", "--help"):
        argv = ["receive", *argv]
    p = argparse.ArgumentParser(prog="airdrop", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True, metavar="BEFEHL")
    r = sub.add_parser("receive", help="empfangen (Standard)")
    r.add_argument("--dir", help="Zielordner (Standard: Downloads)")
    r.add_argument("--minutes", type=duration, default=service.IDLE / 60, metavar="N",
                   help="Ende nach Leerlauf, 0 = nie (Standard: 10)")
    r.add_argument("--accept-all", action="store_true", help="ohne Nachfrage annehmen, von JEDEM in der Nähe")
    s = sub.add_parser("send", help="Dateien senden")
    s.add_argument("--to", help="Gerätename statt Auswahl")
    s.add_argument("files", nargs="+")
    g = sub.add_parser("gui", help="grafische Oberfläche")
    g.add_argument("--send", action="store_true", help="gleich nach Dateien zum Senden fragen")
    g.add_argument("files", nargs="*")
    for name, text in (("on", "Empfang einschalten"), ("off", "Empfang ausschalten"), ("toggle", "umschalten")):
        sub.add_parser(name, help=text)
    st = sub.add_parser("status", help="was gerade läuft")
    st.add_argument("--json", action="store_true", help="ganzer Zustand als JSON")
    sub.add_parser("doctor", help="Karte prüfen")
    t = sub.add_parser("tune", help="WLAN beim Teilen behalten (experimentell)")
    t.add_argument("how", nargs="?", default="status", choices=("status", "an", "schnell", "aus"))
    sub.add_parser("service")
    a = p.parse_args(argv)
    if a.cmd == "service":
        return asyncio.run(service.main())
    if a.cmd == "gui":
        from .gui import run
        return run(a.files, a.send)
    if a.cmd in ("on", "off", "toggle"):
        return switch(a.cmd)
    if a.cmd == "status":
        return status(a.json)
    if not core.installed():
        raise Fail(f"owly fehlt. Installieren mit: {core.INSTALL}")
    if a.cmd == "doctor":
        return subprocess.run(["owly", "doctor"]).returncode
    if a.cmd == "tune":
        from .tune import tune
        try:
            return say(tune(a.how))
        except ValueError as e:
            raise Fail(str(e)) from None
    if core.risk():
        raise Fail(f"{core.risk()}\nDetails: https://github.com/t4t5/owly/issues/123")
    if a.cmd == "send":
        return send(a.files, a.to)
    return receive(a.dir, a.minutes, a.accept_all)


def interrupted(*_):
    # Weitere Signale ignorieren, damit das Aufräumen durchläuft.
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, signal.SIG_IGN)
    raise KeyboardInterrupt


def entry():
    if sys.argv[1:2] != ["service"]:  # der Dienst hat eigene
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, interrupted)
    try:
        sys.exit(main())
    except Fail as e:
        say(str(e))
        sys.exit(1)
    except (KeyboardInterrupt, EOFError):
        sys.exit(130)
