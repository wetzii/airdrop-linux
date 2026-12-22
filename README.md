# airdrop-linux

Echtes AirDrop zwischen iPhone/Mac und Linux, als GTK-App und im Terminal.
Auf dem iPhone ist keine App nötig. Den Funk (AWDL) übernimmt
[owly](https://github.com/t4t5/owly).

![Screenshot](data/screenshot.png)

## Installation (Arch)

```sh
yay -S owly
sudo pacman -S --needed python-gobject gtk4 libadwaita libnotify kdialog
./install.sh          # nach ~/.local, entfernen mit --uninstall
airdrop doctor        # wird die WLAN-Karte unterstützt?
```

Unterstützte Karten stehen in der
[Liste von owly](https://github.com/t4t5/owly#supported-hardware).

## Benutzung

```sh
airdrop gui                # App (auch im Startmenü als „AirDrop“)
airdrop                    # im Terminal empfangen
airdrop send foto.jpg      # senden
```

Am iPhone AirDrop auf **„Jeder für 10 Minuten“** stellen.

- **Intel-WLAN mit Kernel 7.x kann abstürzen** (Kernel Panic,
  [owly #123](https://github.com/t4t5/owly/issues/123)). Das Tool startet dort
  nicht. Laut Bericht läuft es mit `linux-lts` (6.18). `AIRDROP_FORCE=1`
  umgeht die Sperre auf eigene Gefahr.
- Mit den meisten Karten ist das WLAN getrennt, solange AirDrop läuft. Danach
  kommt es von selbst zurück.
- Nach 10 Minuten ohne Aktivität endet der Empfang automatisch.
- Jede Übertragung muss angenommen werden. `--accept-all` schaltet das ab und
  nimmt Dateien von jedem in der Nähe an.

## Tests

```sh
python3 tests/test_airdrop.py
```

Die Tests laufen gegen ein nachgespieltes owly und fassen das WLAN nicht an.

---

Inoffizielles Projekt, nicht mit Apple verbunden. AirDrop ist eine Marke von Apple Inc.
