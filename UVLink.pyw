#!/usr/bin/env python3
# UVLink - Copyright (C) 2026 MRVDA (github.com/MRVDA/UVLink)
#
# This program is free software: you can redistribute it and/or modify it under the
# terms of the GNU General Public License as published by the Free Software Foundation,
# either version 3 of the License, or (at your option) any later version.
# This program is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE. See the GNU General Public License (LICENSE file) for details.
"""Start UVLink. If something goes wrong at start, the reason is shown on screen (nothing is logged)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _show(text):
    try:
        import tkinter as tk
        from tkinter import messagebox
        r = tk.Tk()
        r.withdraw()
        messagebox.showerror("UVLink", text)
        r.destroy()
    except Exception:
        print(text, file=sys.stderr)


try:
    from uvlink.gui import main
except Exception as e:
    import traceback
    _show("UVLink couldn't start. Try running Install UVLink again.\n\n" + traceback.format_exc()[-1500:])
    sys.exit(1)

if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        _show("UVLink stopped because of an error:\n\n" + traceback.format_exc()[-1500:])
