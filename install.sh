#!/bin/sh
# Installiert für den aktuellen Benutzer. Entfernen: ./install.sh --uninstall
set -eu
cd "$(dirname "$0")"
share=${XDG_DATA_HOME:-$HOME/.local/share}
bin=$HOME/.local/bin
id=io.github.wetzii.AirDrop
lib=$share/airdrop-linux
case "${1:-}" in
  "") ;;
  --uninstall)
    rm -rf "$lib/airdrop"
    rm -f "$bin/airdrop" "$share/applications/$id.desktop" "$share/icons/hicolor/scalable/apps/$id.svg"
    rmdir "$lib" 2>/dev/null || true
    echo "Entfernt. Kachel in MacShell entfernen: python3 macshell/install.py --remove"; exit ;;
  *) echo "Aufruf: ./install.sh [--uninstall]"; [ "$1" = --help ]; exit ;;
esac
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "Nötig ist Python 3.11 oder neuer."; exit 1; }
# Erst vollständig daneben ablegen, dann tauschen: ein Fehler lässt die alte Fassung stehen.
rm -rf "$lib/airdrop.new"
install -Dm644 -t "$lib/airdrop.new" airdrop/*.py airdrop/style.css
rm -rf "$lib/airdrop"
mv "$lib/airdrop.new" "$lib/airdrop"
install -Dm644 -t "$share/icons/hicolor/scalable/apps" "data/$id.svg"
mkdir -p "$bin" "$share/applications"
# Desktop-Sitzungen haben ~/.local/bin nicht immer im PATH.
sed "s|^Exec=airdrop|Exec=\"$bin/airdrop\"|" "data/$id.desktop" > "$share/applications/$id.desktop"
# -P: sonst lüde Python Module aus dem aktuellen Ordner, also auch eine
# empfangene queue.py aus Downloads.
printf '#!/bin/sh\nPYTHONPATH="%s" exec python3 -P -m airdrop "$@"\n' "$lib" > "$bin/airdrop"
chmod 755 "$bin/airdrop"
command -v owly >/dev/null || echo "Noch nötig: yay -S owly"
echo "Fertig. Starten mit: airdrop gui"
