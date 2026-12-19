#!/bin/bash
# UVLink uninstaller for Mac - Copyright (C) 2026 MRVDA (github.com/MRVDA/UVLink), GPL-3.0
printf "\n  \033[32mRemoving UVLink...\033[0m\n"
pkill -f "UVLink/app/UVLink.pyw" 2>/dev/null
sleep 1
rm -f "$HOME/Desktop/UVLink"
rm -rf "$HOME/Applications/UVLink.app"
rm -rf "$HOME/Library/Application Support/UVLink"
if [ -d "$HOME/Documents/UVLink" ]; then
  printf "\n  Keep your saved messages and files in Documents/UVLink? (Y = keep, N = delete) "
  read -r A
  case "$A" in [Nn]*) rm -rf "$HOME/Documents/UVLink"; echo "  Saved messages deleted." ;; *) echo "  Saved messages kept in Documents/UVLink." ;; esac
fi
cd /tmp
rm -rf "$HOME/Applications/UVLink"
printf "\n  \033[32mUVLink has been removed.\033[0m\n\n"
read -n 1 -s -r -p "  Press any key to close."
echo
