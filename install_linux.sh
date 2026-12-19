#!/bin/bash
# UVLink installer for Linux - Copyright (C) 2026 MRVDA (github.com/MRVDA/UVLink), GPL-3.0
# Needs Python 3.11 or newer with Tk (Debian/Ubuntu/Mint: sudo apt install python3-venv python3-tk libportaudio2)
set -e
cd "$(dirname "$0")"
DEST="$HOME/.local/share/uvlink"
mkdir -p "$DEST"
python3 -m venv "$DEST/venv"
"$DEST/venv/bin/pip" install -q --upgrade pip
"$DEST/venv/bin/pip" install -q numpy==2.2.6 pillow==11.3.0 pillow-heif==1.1.1 sounddevice==0.5.2 hidapi==0.14.0.post4 pyserial==3.5 customtkinter==5.2.2 reedsolo==1.7.0 certifi
rm -rf "$DEST/app"; cp -R app "$DEST/app"
for f in Messages Files Forms Drafts; do mkdir -p "$HOME/Documents/UVLink/$f"; done
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/uvlink.desktop" <<D
[Desktop Entry]
Type=Application
Name=UVLink
Exec=$DEST/venv/bin/python $DEST/app/UVLink.pyw
Icon=$DEST/app/uvlink/uvlink.png
Terminal=false
Categories=Network;HamRadio;
D
cp "$HOME/.local/share/applications/uvlink.desktop" "$HOME/Desktop/" 2>/dev/null && chmod +x "$HOME/Desktop/uvlink.desktop" || true
echo "UVLink is installed. Start it from your applications menu or the desktop icon."
