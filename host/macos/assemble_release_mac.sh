#!/bin/bash
# assemble_release_mac.sh: a macOS release folder in the layout host/launch expects. Experimental
# (docs/macos.md). The result holds the translated game: keep it local, never share it.
#
#   MOLTENVK=/path/to/libMoltenVK.dylib bash host/macos/assemble_release_mac.sh [OUT]
#
# OUT defaults to private/generated/macos/release; MOLTENVK to
# private/moltenvk/MoltenVK/MoltenVK/dynamic/dylib/macOS/libMoltenVK.dylib (KhronosGroup's
# MoltenVK-macos.tar, unpacked into private/moltenvk).
#
#   bin/sa2recomp              the launcher        (host/launch/build.sh)
#   bin/sa2-install            the installer       (host/install/build.sh)
#   bin/sa2-game               the game            (tools/macos/mac_game.py link --variant game)
#   bin/sa2_player_gpu         a two-line script that runs the player from its bundle
#   OpenSA2 Player.app         the player (host/macos/build_player_mac.sh) in a minimal app bundle:
#                              macOS sends keyboard and GameController input only to an app, so the
#                              bare executable gets none; signed ad hoc for local use only
#   lib/libSDL3*.dylib, lib/libMoltenVK.dylib
#   share/game.env             the release's game settings (written beside the game by mac_game.py)
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
OUT=${1:-$REPO/private/generated/macos/release}
G=$REPO/private/generated/macos
MVK=${MOLTENVK:-$REPO/private/moltenvk/MoltenVK/MoltenVK/dynamic/dylib/macOS/libMoltenVK.dylib}
TABLE=$REPO/private/generated/s7/install/sa2_install_table.cpp
for f in "$G/game/sa2-game" "$G/game/game.env" "$G/player/bin/sa2_player_gpu" "$MVK" "$TABLE"; do
  [ -e "$f" ] || { echo "missing input: $f" >&2; exit 2; }
done
mkdir -p "$OUT/bin" "$OUT/lib" "$OUT/share"
CXX=clang++ bash "$REPO/host/install/build.sh" --table "$TABLE" --out "$OUT/bin/sa2-install"
bash "$REPO/host/launch/build.sh" --table "$TABLE" --out "$OUT/bin/sa2recomp"
cp "$G/game/sa2-game" "$OUT/bin/sa2-game"
cp -a "$G"/player/lib/libSDL3*.dylib "$OUT/lib/"
cp "$MVK" "$OUT/lib/libMoltenVK.dylib"
cp "$G/game/game.env" "$OUT/share/game.env"

APP="$OUT/OpenSA2 Player.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS"
cp "$G/player/bin/sa2_player_gpu" "$APP/Contents/MacOS/sa2_player_gpu"
ln -s ../../lib "$APP/Contents/lib"         # the player's @executable_path/../lib
cat > "$APP/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>local.opensa2.player</string>
  <key>CFBundleName</key><string>OpenSA2</string>
  <key>CFBundleExecutable</key><string>sa2_player_gpu</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>GCSupportsControllerUserInteraction</key><true/>
</dict>
</plist>
EOF
codesign -f -s - "$APP"
rm -f "$OUT/bin/sa2_player_gpu"
cat > "$OUT/bin/sa2_player_gpu" <<'EOF'
#!/bin/sh
exec "$(dirname "$0")/../OpenSA2 Player.app/Contents/MacOS/sa2_player_gpu" "$@"
EOF
chmod +x "$OUT/bin/sa2_player_gpu"
echo "MAC_RELEASE_OK $OUT"
