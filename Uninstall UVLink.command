#!/bin/bash
# UVLink uninstaller for Mac - Copyright (C) 2026 MRVDA (github.com/MRVDA/UVLink), GPL-3.0
printf "\n  \033[32mRemoving UVLink...\033[0m\n"
pkill -f "UVLink/app/UVLink.pyw" 2>/dev/null
sleep 1
rm -f "$HOME/Desktop/UVLink"
rm -rf "$HOME/Applications/UVLink.app"
S="$HOME/Library/Application Support/UVLink"
KEEP=1
if [ -d "$HOME/Documents/UVLink" ] || [ -f "$S/messages.dat" ]; then
  printf "\n  Keep your messages (Inbox, Sent and Documents/UVLink)? (Y = keep, N = delete) "
  read -r A
  case "$A" in [Nn]*) KEEP=0 ;; esac
fi
if [ -d "$S" ]; then
  if [ $KEEP = 1 ]; then find "$S" -mindepth 1 -maxdepth 1 ! -name messages.dat -exec rm -rf {} +; else rm -rf "$S"; fi
fi
if [ -d "$HOME/Documents/UVLink" ]; then
  if [ $KEEP = 1 ]; then echo "  Messages kept."; else rm -rf "$HOME/Documents/UVLink"; echo "  Messages deleted."; fi
fi
cd /tmp
rm -rf "$HOME/Applications/UVLink"
printf "\n  \033[32mUVLink has been removed.\033[0m\n\n"
read -n 1 -s -r -p "  Press any key to close."
echo
