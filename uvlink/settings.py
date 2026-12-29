# UVLink - Copyright (C) 2026 MRVDA (github.com/MRVDA/UVLink)
#
# This program is free software: you can redistribute it and/or modify it under the
# terms of the GNU General Public License as published by the Free Software Foundation,
# either version 3 of the License, or (at your option) any later version.
# This program is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE. See the GNU General Public License (LICENSE file) for details.
"""Where things live, and the one settings file. UVLink keeps no logs or history."""

import json
import os
import random
import sys
from pathlib import Path

APP = "UVLink"


def settings_dir():
    if sys.platform.startswith("win"):
        root = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return root / APP


def documents_dir():
    home = Path.home()
    if sys.platform.startswith("win"):
        try:
            import ctypes.wintypes
            buf = ctypes.create_unicode_buffer(260)
            ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf)   # My Documents
            if buf.value:
                return Path(buf.value) / APP
        except Exception:
            pass
    return home / "Documents" / APP


SAVE_FOLDERS = ["Messages", "Files", "Forms", "Drafts"]


def ensure_folders():
    d = documents_dir()
    for f in SAVE_FOLDERS:
        try:
            (d / f).mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    return d


def unique_path(folder, name):
    """name.ext, name (2).ext, name (3).ext ... so nothing gets overwritten."""
    folder = Path(folder)
    p = folder / name
    if not p.exists():
        return p
    stem, suf = p.stem, p.suffix
    n = 2
    while True:
        q = folder / f"{stem} ({n}){suf}"
        if not q.exists():
            return q
        n += 1


def next_numbered(folder, prefix, ext):
    """Message 1.txt, Message 2.txt ... (simple names: no sender, no time)."""
    folder = Path(folder)
    n = 1
    while (folder / f"{prefix} {n}{ext}").exists():
        n += 1
    return folder / f"{prefix} {n}{ext}"


MURS_CHANNELS = {1: "151.820", 2: "151.880", 3: "151.940", 4: "154.570", 5: "154.600"}

DEFAULTS = {
    "mode": "MURS",              # MURS or HAM
    "station_name": "",
    "callsign": "",
    "station_id": 0,             # hidden random ID, made on first run
    "murs_channel": 4,
    "ham_freqs": ["145.050", "441.000"],
    "ham_freq": "145.050",
    "theme": "Olive drab",
    "in_device": "",
    "out_device": "",
    "ptt_method": 0,
    "ptt_port": "",
    "cm108_gpio": 3,
    "out_level": 0.5,
    "tx_lead": 0.4,              # seconds of lead-in for PTT/VOX keying delay
    "busy_level": 0.02,          # receive level that counts as "channel in use"
    "max_file_kb": 20,
    "max_minutes": 5,
    "max_speed": 3,              # 1..3: fastest speed this radio may use
    "lan_test": False,
    "photo_size": "Medium",
    "setup_done": False,
    "network_on": False,         # HAM only; remembered between runs
    "settings_version": 2,
}


def messages_path():
    """The Inbox and sent messages, kept until the user deletes them. No record of activity."""
    return settings_dir() / "messages.dat"


class Settings(dict):
    def __init__(self):
        super().__init__(DEFAULTS)
        self.path = settings_dir() / "settings.json"
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for k, v in data.items():
                if k in DEFAULTS:
                    self[k] = v
        except (OSError, ValueError):
            data = None
        if data is not None and int(data.get("settings_version", 1)) < 2:
            # 0.1.2: a Large photo (20 KB) must fit
            if int(self.get("max_file_kb", 20)) < 20:
                self["max_file_kb"] = 20
            self["settings_version"] = 2
            self.save()
        if not self.get("station_id"):
            self["station_id"] = random.randrange(1, 0xFFFFFFFE)
            self.save()

    def save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            out = {}
            for k in DEFAULTS:
                v = self[k]
                if hasattr(v, "item"):            # a numpy number: plain Python value
                    v = v.item()
                out[k] = v
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(out, f, indent=1)
            os.replace(tmp, self.path)
        except (OSError, TypeError, ValueError):
            pass

    @property
    def my_name(self):
        if self["mode"] == "HAM":
            return (self["callsign"] or "").strip().upper()[:10]
        return (self["station_name"] or "").strip()[:10]
