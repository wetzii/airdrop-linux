#!/bin/sh
# Installiert für den aktuellen Benutzer. Entfernen: ./install.sh --uninstall
set -eu
cd "$(dirname "$0")"
share=${XDG_DATA_HOME:-$HOME/.local/share}
bin=$HOME/.local/bin
id=io.github.wetzii.AirDrop
lib=$share/airdrop-linux
rm -rf "$lib/airdrop"
if [ "${1:-}" = --uninstall ]; then
  rm -f "$bin/airdrop" "$share/applications/$id.desktop" "$share/icons/hicolor/scalable/apps/$id.svg"
  rmdir "$lib" 2>/dev/null || true
  echo "Entfernt."; exit
fi
install -Dm644 -t "$lib/airdrop" airdrop/*.py
install -Dm644 -t "$share/icons/hicolor/scalable/apps" "data/$id.svg"
mkdir -p "$bin" "$share/applications"
# Desktop-Sitzungen haben ~/.local/bin nicht immer im PATH.
sed "s|^Exec=airdrop|Exec=\"$bin/airdrop\"|" "data/$id.desktop" > "$share/applications/$id.desktop"
printf '#!/bin/sh\nPYTHONPATH="%s" exec python3 -m airdrop "$@"\n' "$lib" > "$bin/airdrop"
chmod 755 "$bin/airdrop"
command -v owly >/dev/null || echo "Noch nötig: yay -S owly"
echo "Fertig. Starten mit: airdrop gui"
