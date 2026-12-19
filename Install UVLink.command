#!/bin/bash
# UVLink installer for Mac - Copyright (C) 2026 MRVDA (github.com/MRVDA/UVLink), GPL-3.0
# Installs UVLink for this user only: no admin password, nothing else on the Mac is changed.
cd "$(dirname "$0")" || exit 1
HERE="$(pwd)"
DEST="$HOME/Applications/UVLink"
APPB="$HOME/Applications/UVLink.app"
green() { printf "\n  \033[32m%s\033[0m\n" "$1"; }
fail() { printf "\n  \033[31mSomething went wrong:\n  %s\033[0m\n  Nothing else on your Mac was changed. Try again, or ask your group's setup person.\n\n" "$1"; read -n 1 -s -r -p "  Press any key to close."; exit 1; }

printf "\n  \033[32m============================================\n    Installing UVLink\n  ============================================\033[0m\n"
xattr -dr com.apple.quarantine "$HERE" 2>/dev/null
pkill -f "UVLink/app/UVLink.pyw" 2>/dev/null

case "$(uname -m)" in
  arm64)  PYURL="https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.11.18%2B20261215-aarch64-apple-darwin-install_only_stripped.tar.gz"
          PYSHA="4532afc17efb9c01267f8ff8e691b5cbd7479e5dfa77c8987043c8d6124af2c8"; WH="mac_arm64" ;;
  *)      PYURL="https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.11.18%2B20261215-x86_64-apple-darwin-install_only_stripped.tar.gz"
          PYSHA="56b1ed9e7e9a6b70e827026058a0fdba5bbaab843df22d0da376a05a99feea15"; WH="mac_x86_64" ;;
esac
mkdir -p "$DEST" || fail "Can't create $DEST"
MARK="$DEST/python/uvlink-python-3.11.18-$WH.txt"

if [ ! -f "$MARK" ]; then
  green "Step 1 of 4: Downloading Python (one time only, needs internet)..."
  TMP="$(mktemp -t uvlink-python).tar.gz"
  curl -fsSL "$PYURL" -o "$TMP" || fail "Couldn't download Python. Check the internet connection."
  GOT="$(shasum -a 256 "$TMP" | awk '{print $1}')"
  [ "$GOT" = "$PYSHA" ] || { rm -f "$TMP"; fail "The Python download was damaged."; }
  rm -rf "$DEST/python"
  tar -xzf "$TMP" -C "$DEST" || fail "Couldn't unpack Python."
  rm -f "$TMP"
  echo "UVLink private Python" > "$MARK"
else
  green "Step 1 of 4: Python is already installed."
fi
PY="$DEST/python/bin/python3"
[ -x "$PY" ] || fail "Python is missing after unpacking."

green "Step 2 of 4: Installing the parts UVLink needs..."
"$PY" -m pip install --disable-pip-version-check --no-warn-script-location --no-index \
      --find-links "$HERE/wheels/$WH" -r "$HERE/wheels/$WH/requirements.txt" >/dev/null 2>&1 || {
  "$PY" -m ensurepip >/dev/null 2>&1
  "$PY" -m pip install --disable-pip-version-check --no-warn-script-location --no-index \
        --find-links "$HERE/wheels/$WH" -r "$HERE/wheels/$WH/requirements.txt" >/dev/null 2>&1 || fail "Couldn't install the parts UVLink needs."
}

green "Step 3 of 4: Copying UVLink..."
rm -rf "$DEST/app"
cp -R "$HERE/app" "$DEST/app" || fail "Couldn't copy UVLink."
cp "$HERE/Uninstall UVLink.command" "$DEST/" 2>/dev/null
for f in Messages Files Forms Drafts; do mkdir -p "$HOME/Documents/UVLink/$f"; done

green "Step 4 of 4: Adding the UVLink icon to your desktop..."
rm -rf "$APPB"
mkdir -p "$APPB/Contents/MacOS" "$APPB/Contents/Resources"
cp "$DEST/app/uvlink/uvlink.icns" "$APPB/Contents/Resources/uvlink.icns"
cat > "$APPB/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>UVLink</string>
  <key>CFBundleDisplayName</key><string>UVLink</string>
  <key>CFBundleIdentifier</key><string>com.mrvda.uvlink</string>
  <key>CFBundleExecutable</key><string>UVLink</string>
  <key>CFBundleIconFile</key><string>uvlink</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.1.0</string>
  <key>LSMinimumSystemVersion</key><string>10.15</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>UVLink listens to your radio through the sound card.</string>
</dict></plist>
PLIST
cat > "$APPB/Contents/MacOS/UVLink" <<'LAUNCH'
#!/bin/bash
exec "$HOME/Applications/UVLink/python/bin/python3" "$HOME/Applications/UVLink/app/UVLink.pyw"
LAUNCH
chmod +x "$APPB/Contents/MacOS/UVLink"
touch "$APPB"
rm -f "$HOME/Desktop/UVLink"
ln -s "$APPB" "$HOME/Desktop/UVLink"

printf "\n  \033[32m============================================\n    UVLink is installed.\n    Double-click the UVLink icon on your desktop.\n    The first time, click Allow when your Mac asks\n    about the microphone (that's how UVLink hears the radio).\n  ============================================\033[0m\n\n"
read -n 1 -s -r -p "  Press any key to close."
echo
