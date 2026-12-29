# UVLink - Copyright (C) 2026 MRVDA (github.com/MRVDA/UVLink)
#
# This program is free software: you can redistribute it and/or modify it under the
# terms of the GNU General Public License as published by the Free Software Foundation,
# either version 3 of the License, or (at your option) any later version.
# This program is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE. See the GNU General Public License (LICENSE file) for details.
"""Update button: checks github.com/MRVDA/UVLink for the newest finished release (never test
versions), downloads it, checks it isn't damaged, then hands over to update_helper.py, which
waits for UVLink to close, installs, and starts UVLink again. Only when someone clicks."""

import hashlib
import json
import os
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__

REPO = "MRVDA/UVLink"
API = "https://api.github.com/repos/%s/releases/latest" % REPO


def _ctx():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "UVLink/" + __version__,
                                               "Accept": "application/octet-stream" if "assets" in url else "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout, context=_ctx()) as r:
        return r.read()


def _vtuple(v):
    """'0.1.1-dev' < '0.1.1' < '0.1.2-dev'."""
    v = v.lstrip("vV")
    base, _, tag = v.partition("-")
    out = []
    for p in base.split("."):
        try:
            out.append(int(p))
        except ValueError:
            out.append(0)
    out = (out + [0] * 3)[:3]
    return tuple(out) + ((0,) if tag else (1,))


def asset_name():
    return "UVLink-Windows.zip" if sys.platform.startswith("win") else "UVLink-Mac.zip"


def check():
    """-> dict(version, zip_url, sums_url) if a newer release exists, None if up to date.
    Raises OSError if there's no internet."""
    try:
        rel = json.loads(_get(API).decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:          # no finished release published yet: nothing to update to
            return None
        raise
    if rel.get("prerelease") or rel.get("draft"):
        return None
    tag = rel.get("tag_name", "")
    if _vtuple(tag) <= _vtuple(__version__):
        return None
    zurl = surl = None
    for a in rel.get("assets", []):
        if a.get("name") == asset_name():
            zurl = a.get("browser_download_url")
        if a.get("name") == "SHA256SUMS.txt":
            surl = a.get("browser_download_url")
    if not zurl or not surl:
        return None
    return {"version": tag.lstrip("vV"), "zip_url": zurl, "sums_url": surl}


def download(info):
    """-> path of a checked zip. Raises ValueError if the download is damaged."""
    data = _get(info["zip_url"], timeout=120)
    sums = _get(info["sums_url"]).decode("utf-8", "replace")
    want = None
    for line in sums.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == asset_name():
            want = parts[0].lower()
    if not want or hashlib.sha256(data).hexdigest() != want:
        raise ValueError("The download was damaged. Nothing was changed.")
    fd, path = tempfile.mkstemp(suffix=".zip", prefix="uvlink-update-")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return path


def launch_helper(zip_path):
    """Start the helper that waits for this UVLink to close, installs, and restarts it."""
    app_dir = Path(__file__).resolve().parent.parent
    helper = app_dir / "uvlink" / "update_helper.py"
    py = sys.executable
    if sys.platform.startswith("win") and py.lower().endswith("pythonw.exe") is False:
        alt = Path(py).with_name("pythonw.exe")
        if alt.exists():
            py = str(alt)
    args = [py, str(helper), str(os.getpid()), zip_path, str(app_dir)]
    flags = 0
    if sys.platform.startswith("win"):
        flags = 0x00000008 | 0x00000200      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(args, close_fds=True, creationflags=flags)
