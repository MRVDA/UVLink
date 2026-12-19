# UVLink - Copyright (C) 2026 MRVDA (github.com/MRVDA/UVLink)
#
# This program is free software: you can redistribute it and/or modify it under the
# terms of the GNU General Public License as published by the Free Software Foundation,
# either version 3 of the License, or (at your option) any later version.
# This program is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE. See the GNU General Public License (LICENSE file) for details.
"""Runs on its own: waits for UVLink to close (every copy), installs the new files, restarts UVLink.
If anything fails, the old version is put back. Settings and saved files are never touched."""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path


def pid_alive(pid):
    if sys.platform.startswith("win"):
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x00100000, False, pid)   # SYNCHRONIZE
        if not h:
            return False
        r = ctypes.windll.kernel32.WaitForSingleObject(h, 0)
        ctypes.windll.kernel32.CloseHandle(h)
        return r == 0x00000102                                          # WAIT_TIMEOUT
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def other_copies_running(app_dir):
    sys.path.insert(0, str(app_dir))
    try:
        from uvlink.settings import settings_dir
        pids = [int(x) for x in (settings_dir() / "running.pid").read_text().split()]
    except Exception:
        return False
    return any(pid_alive(p) for p in pids)


def main():
    pid, zpath, app_dir = int(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    t0 = time.time()
    while (pid_alive(pid) or other_copies_running(app_dir)) and time.time() - t0 < 60:
        time.sleep(0.5)
    tmp = Path(tempfile.mkdtemp(prefix="uvlink-new-"))
    backup = app_dir.parent / (app_dir.name + ".old")
    try:
        with zipfile.ZipFile(zpath) as z:
            z.extractall(tmp)
        roots = [p for p in tmp.iterdir() if p.is_dir()]
        src = roots[0] if len(roots) == 1 and not (tmp / "UVLink.pyw").exists() else tmp
        new_app = src / "app" if (src / "app").exists() else src
        if not (new_app / "UVLink.pyw").exists():
            raise RuntimeError("not a UVLink update")
        if backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        shutil.copytree(app_dir, backup)
        for item in new_app.iterdir():
            dest = app_dir / item.name
            if dest.is_dir():
                shutil.rmtree(dest)
            elif dest.exists():
                dest.unlink()
            if item.is_dir():
                shutil.copytree(item, dest)
            else:
                shutil.copy2(item, dest)
        wheels = src / "wheels"
        if wheels.exists():
            py = Path(sys.executable)
            if py.name.lower() == "pythonw.exe":
                py = py.with_name("python.exe")
            sub = wheels / ("win_amd64" if sys.platform.startswith("win") else
                            ("mac_arm64" if os.uname().machine == "arm64" else "mac_x86_64"))
            if sub.exists():
                subprocess.run([str(py), "-m", "pip", "install", "--no-index", "--find-links", str(sub),
                                "-r", str(sub / "requirements.txt")], capture_output=True,
                               creationflags=0x08000000 if sys.platform.startswith("win") else 0)
        shutil.rmtree(backup, ignore_errors=True)
    except Exception:
        if backup.exists():                       # put the old version back
            shutil.rmtree(app_dir, ignore_errors=True)
            shutil.copytree(backup, app_dir)
            shutil.rmtree(backup, ignore_errors=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            os.unlink(zpath)
        except OSError:
            pass
    mac_app = Path.home() / "Applications" / "UVLink.app"
    if sys.platform == "darwin" and mac_app.exists():
        subprocess.Popen(["open", str(mac_app)], close_fds=True)
        return
    py = sys.executable
    flags = 0x00000008 if sys.platform.startswith("win") else 0
    subprocess.Popen([py, str(app_dir / "UVLink.pyw")], close_fds=True, creationflags=flags)


if __name__ == "__main__":
    main()
