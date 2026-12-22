#!/usr/bin/env python3
"""Baut AirDrop in das Control Center von MacShell ein (Kachel und Seite).

  python3 macshell/install.py            einbauen oder auffrischen, auch nach
                                         einem MacShell-Update
  python3 macshell/install.py --remove   restlos entfernen

In MacBar.qml kommen nur Zeilen dazu, alle mit Marke, geändert wird keine.
Passt eine Stelle nicht mehr zur MacShell-Fassung, bleibt alles, wie es war.
"""
import argparse
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BEGIN, END, ONE = "// >>> airdrop-linux", "// <<< airdrop-linux", "// airdrop-linux"
LINK = "AirDropLink.qml"

# (Stelle, davor/danach, Text). Die Stelle ist eine ganze Zeile oder ihr Anfang.
PATCHES = [
    ('    property bool ccMigGame: false', "after", """
    property bool ccMigAirDrop: false         // one-time: add the AirDrop tile to an existing Control Center layout
    property alias air: airLink
    AirDropLink { id: airLink; asks: root.ccEnabled }
"""),
    ('        "notifDnd", "dnd", "nightOn", "keepAwake",', "after", '        "ccMigAirDrop",'),
    ('        { id: "gaming",     label:', "after",
     '        { id: "airdrop",    label: I18n.tr("AirDrop"),       glyph: "airdrop",    w: 2, h: 1 },'),
    ('            } else if (k === "gamepad") {', "before", """
            } else if (k === "airdrop") {
                ctx.lineWidth = 1.35;
                for (i2 = 1; i2 <= 3; i2++) { ctx.beginPath(); ctx.arc(9, 9.4, 2.6 * i2, PI * 0.79, PI * 2.21); ctx.stroke(); }
                rpoly([9, 9.6, 13, 17, 5, 17], 0.9);
"""),
    ('            if (!root.ccMigGame) {', "before", """
            if (!root.ccMigAirDrop) {
                root.ccMigAirDrop = true;
                if (root.ccControls.indexOf("airdrop") < 0) root.ccControls = root.ccControls.concat(["airdrop"]);
            }
"""),
    ('                // the Control Center IPC: the focused screen opens it', "before", """
                // AirDrop asks: the focused screen opens the Control Center on its page (unless the AirDrop window is open)
                Connections {
                    target: root.air
                    function onAsked() {
                        if (!ui.toastScreen || !root.ccEnabled || root.air.app) return;
                        ui.ccEdit = false;
                        ui.pop = "cc";
                        ui.ccPage = "airdrop";
                        root.playSound("notification");
                    }
                }
"""),
    ('                        case "gaming": return cGaming;', "after", '                        case "airdrop": return cAirDrop;'),
    ('                    // Wi-Fi page: the network list opens inside the Control Center', "before", (HERE / "page.qml").read_text()),
]


def strip(text):
    """Entfernt alles, was dieses Skript je eingefügt hat."""
    text = re.sub(rf"^[ \t]*{re.escape(BEGIN)}\n.*?^[ \t]*{re.escape(END)}\n", "", text, flags=re.S | re.M)
    return re.sub(rf"^.*{re.escape(ONE)}\n", "", text, flags=re.M)


def insert(text):
    lines = text.splitlines(keepends=True)
    for where, side, new in PATCHES:
        at = [i for i, line in enumerate(lines) if line.startswith(where)]
        if len(at) != 1:
            raise ValueError(f"Stelle {len(at)}x statt einmal gefunden: {where.strip()}")
        new = new.strip("\n")
        block = [f"{BEGIN}\n", *(f"{line}\n" for line in new.split("\n")), f"{END}\n"] if "\n" in new else [f"{new}  {ONE}\n"]
        i = at[0] + (side == "after")
        lines[i:i] = block
    return "".join(lines)


def write(path, text):
    """In einem Zug ersetzen: MacShell lädt geänderte Dateien sofort neu."""
    new = path.with_name(f".{path.name}.airdrop-new")
    new.write_text(text)
    new.chmod(path.stat().st_mode & 0o777 if path.exists() else 0o644)
    new.replace(path)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--remove", action="store_true", help="wieder ausbauen")
    p.add_argument("--dir", type=Path, help="Ordner von MacShell",
                   default=Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "quickshell/MacShell")
    a = p.parse_args()
    bar = a.dir / "MacBar.qml"
    if not bar.is_file():
        sys.exit(f"MacShell nicht gefunden: {bar}")
    old = bar.read_text()
    clean = strip(old)
    if a.remove:
        if clean != old:
            write(bar, clean)
        (a.dir / LINK).unlink(missing_ok=True)
        return print("AirDrop ist aus dem Control Center entfernt.")
    try:
        new = insert(clean)
    except ValueError as e:
        sys.exit(f"Diese MacShell-Fassung passt nicht, nichts geändert. {e}")
    if strip(new) != clean:
        sys.exit("Der Einbau wäre nicht sauber entfernbar, nichts geändert.")
    write(a.dir / LINK, (HERE / LINK).read_text())  # zuerst, MacBar.qml braucht sie
    if new != old:
        write(bar, new)
    print("AirDrop ist im Control Center. Kachel verschieben: Control Center → Edit Controls.")


if __name__ == "__main__":
    main()
