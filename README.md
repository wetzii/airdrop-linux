# airdrop-linux

Echtes AirDrop zwischen iPhone/Mac und Linux, als App im Liquid-Glass-Look, im
Control Center von [MacShell](https://github.com/0-ss/MacShell) und im Terminal.
Auf dem iPhone ist keine App nötig. Den Funk (AWDL) übernimmt
[owly](https://github.com/t4t5/owly).

![Screenshot](data/screenshot.png)

## Installation (Arch)

```sh
yay -S owly
sudo pacman -S --needed python-gobject python-cairo gtk4 libadwaita libnotify
./install.sh          # nach ~/.local, entfernen mit --uninstall
airdrop doctor        # wird die WLAN-Karte unterstützt?
```

Nötig ist Python 3.11 oder neuer. Die Lichtbrechung im Glas braucht GTK 4.22,
mit älterem GTK bleiben die Flächen nur durchscheinend. Unterstützte Karten
stehen in der [Liste von owly](https://github.com/t4t5/owly#supported-hardware).

**Firewall:** Läuft eine (ufw, firewalld, nftables), muss sie auf `awdl0`
eingehend TCP 8771 erlauben, sonst kommt nie eine Anfrage an. Mit ufw:

```sh
sudo ufw allow in on awdl0 to any port 8771 proto tcp
```

## Benutzung

```sh
airdrop gui                # App (auch im Startmenü als „AirDrop“)
airdrop                    # im Terminal empfangen
airdrop send foto.jpg      # senden
airdrop toggle             # Empfang im Hintergrund an/aus, z. B. als Tastenkürzel
airdrop status             # was gerade läuft
```

Am iPhone AirDrop auf **„Jeder für 10 Minuten“** stellen. In der App lassen sich
Dateien auch ins Fenster ziehen.

- **Intel-WLAN mit Kernel 7.x kann abstürzen** (Kernel Panic,
  [owly #123](https://github.com/t4t5/owly/issues/123)). Das Tool startet dort
  nicht. Laut Bericht läuft es mit `linux-lts` (6.18). `AIRDROP_FORCE=1`
  umgeht die Sperre auf eigene Gefahr.
- Mit den meisten Karten ist das WLAN getrennt, solange AirDrop läuft. Danach
  kommt es von selbst zurück.
- Nach 10 Minuten ohne Aktivität endet der Empfang automatisch, aber nie
  mitten in einer Übertragung.
- Jede Übertragung muss angenommen werden. `--accept-all` schaltet das ab und
  nimmt Dateien von jedem in der Nähe an.

### WLAN behalten (experimentell)

Manche Karten können AirDrop und WLAN gleichzeitig, owly nutzt das aber nur bei
geprüften Modellen. `airdrop tune` zeigt, ob die eigene Karte infrage kommt.
`airdrop tune an` schaltet es ein, `schnell` bevorzugt zusätzlich den 5-GHz-Kanal,
`aus` macht beides rückgängig. Das schreibt `/etc/owly/drivers.toml` und fragt
nach dem Passwort.

### Control Center von MacShell

```sh
python3 macshell/install.py            # Kachel und Seite einbauen
python3 macshell/install.py --remove   # restlos entfernen
```

Ein Klick auf die Kachel schaltet den Empfang um, das rechte Ende öffnet die
Seite mit Anfragen, Fortschritt und zuletzt Empfangenem. Kommt eine Anfrage,
geht sie von selbst auf. Nach einem Update von MacShell den Befehl wiederholen.
Geprüft mit MacShell 0.5.1.

### Hyprland

Damit das Fenster schwebt (Block-Syntax, geprüft mit 0.55):

```
windowrule {
    name = airdrop
    match:class = ^io\.github\.wetzii\.AirDrop$
    float = on
    center = on
    size = 420 740
    rounding = 24
    border_size = 0
}
```

## Aufbau

Ein kleiner Hintergrunddienst (`airdrop/service.py`) hält Funk und Übertragungen.
App, Control Center und Terminal sind nur Anzeigen, die über einen Unix-Socket
mit ihm sprechen. Er startet bei Bedarf und beendet sich von selbst.

## Tests

```sh
python3 tests              # alles, gleichzeitig; mit Namensteil nur diese
```

Die Tests laufen gegen ein nachgespieltes owly und fassen das WLAN nicht an. Die
Fenstertests brauchen einen Bildschirm und öffnen dort kurz Fenster.

---

Inoffizielles Projekt, nicht mit Apple verbunden. AirDrop ist eine Marke von Apple Inc.
