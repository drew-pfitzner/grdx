#!/bin/zsh
# Build "GRDX.app" into ~/Applications and put it in the Dock (once).
# Re-run after changing any .py or ui/ file: the app carries its own copy of the code.
# Data is NOT copied: the app reads and writes this folder's projects/ and survey_dir.txt (path baked into home.txt).
set -e
cd "$(dirname "$0")"
HERE="$PWD"
APP="$HOME/Applications/GRDX.app"

.venv/bin/pip install -q --disable-pip-version-check pyinstaller
[[ -f packaging/icon.icns ]] || .venv/bin/python packaging/make_icon.py
print -r -- "$HERE" > packaging/home.txt

# numba / highspy are pulled in by name so the frozen app finds them. grdx/ also goes in as source:
# numba's cache=True needs the .py files next to the code.
.venv/bin/pyinstaller --noconfirm --clean --windowed --log-level WARN \
  --name "GRDX" --icon "$HERE/packaging/icon.icns" \
  --osx-bundle-identifier com.drewpfitzner.grdx \
  --add-data "$HERE/ui:ui" --add-data "$HERE/packaging/home.txt:." \
  --collect-submodules grdx --collect-all highspy --collect-all shapely --collect-submodules numba \
  --hidden-import olefile --python-option "X utf8" \
  --add-data "$HERE/grdx:grdx" \
  --distpath build/dist --workpath build/work --specpath build \
  app.py

mkdir -p "$HOME/Applications"
# Quit a running copy first: replacing the files under it breaks its lazy imports
# (lazy imports fail half-way through a solve).
if pgrep -f "GRDX.app/Contents/MacOS/GRDX" >/dev/null; then
  echo "Quitting the running GRDX (reopen it after the build)"
  osascript -e 'quit app "GRDX"' 2>/dev/null || true
  for _ in {1..20}; do pgrep -f "GRDX.app/Contents/MacOS/GRDX" >/dev/null || break; sleep 0.5; done
  pkill -f "GRDX.app/Contents/MacOS/GRDX" 2>/dev/null || true
fi
rm -rf "$APP"
ditto "build/dist/GRDX.app" "$APP"
echo "Installed $APP"

# Add to the Dock if it isn't there yet.
if ! defaults read com.apple.dock persistent-apps | grep -q "GRDX.app"; then
  defaults write com.apple.dock persistent-apps -array-add \
    "<dict><key>tile-data</key><dict><key>file-data</key><dict><key>_CFURLString</key><string>file://${APP// /%20}/</string><key>_CFURLStringType</key><integer>15</integer></dict></dict></dict>"
  killall Dock
  echo "Added to the Dock"
fi
