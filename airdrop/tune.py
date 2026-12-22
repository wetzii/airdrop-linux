"""Lässt AirDrop neben dem WLAN laufen, statt es zu trennen (experimentell).

owly kann das bisher nur auf der Intel AX211 8086:51f0 von sich aus. Andere
Intel-Karten, deren Treiber dieselbe Kombination anbietet, bekommen hier
denselben Eintrag in /etc/owly/drivers.toml.
"""
import os
import subprocess

from . import core

FILE = "/etc/owly/drivers.toml"
MARK = "# Angelegt von airdrop-linux (airdrop tune)."
ENTRY = """{mark} Zurück: airdrop tune aus
[devices."{device}"]
status = "tested"
mode = "concurrent"
channels = [{channels}]
issues = ["Läuft neben dem WLAN. Der Funk endet, wenn das WLAN den Zugangspunkt wechselt."]
"""


def ours():
    """True: Datei ist von uns, None: es gibt keine, False: gehört wem anders."""
    try:
        with open(FILE) as f:
            return f.readline().startswith(MARK)
    except FileNotFoundError:
        return None


def able(card):
    """Kann die Karte WLAN und eine P2P-Gruppe zugleich?"""
    return card.get("driver") == "iwlwifi" and bool((card.get("card") or {}).get("go_beside_station"))


def tune(how):
    """Gibt den Text für den Menschen zurück, wirft ValueError, wenn es nicht geht."""
    card = core.card()
    if not card.get("device"):
        raise ValueError("owly erkennt keine WLAN-Karte. Mehr dazu: airdrop doctor")
    if ours() is False and how != "status":
        raise ValueError(f"{FILE} gibt es schon und ist nicht von mir. Bitte selbst anpassen.")
    if how == "aus":
        if ours() is None:
            return "Es war nichts geändert."
        root(["rm", "--", FILE])
    elif how != "status":
        if not able(card):
            raise ValueError("Diese Karte kann WLAN und AirDrop nicht gleichzeitig.")
        # Auf 149 gibt ein iPhone mehr Sendezeit her als auf 6; lehnt die
        # Karte 149 ab, nimmt owly von selbst 6.
        text = ENTRY.format(mark=MARK, device=card["device"], channels="149, 6" if how == "schnell" else "6")
        root(["install", "-Dm644", "/dev/stdin", FILE], text)
    now = core.card()
    lines = [f"Karte {now.get('device')}, Modus {now.get('mode')}, Kanal {now.get('channel')}",
             "Das WLAN bleibt beim Teilen verbunden." if now.get("mode") in ("shared", "concurrent")
             else "Das WLAN ist beim Teilen getrennt."]
    if how == "status" and able(now) and now.get("mode") == "exclusive":
        lines.append("Diese Karte könnte beides zugleich, ausprobieren mit: airdrop tune an")
    return "\n".join(lines)


def root(command, text=""):
    if os.getuid():
        command = ["pkexec", *command]
    try:
        r = subprocess.run(command, input=text, text=True, capture_output=True)
    except OSError as e:
        raise ValueError(f"{command[0]}: {e.strerror}") from None
    if r.returncode:
        raise ValueError(r.stderr.strip().split("\n")[-1] or "Nicht erlaubt.")
