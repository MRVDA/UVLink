# UVLink - Copyright (C) 2026 MRVDA (github.com/MRVDA/UVLink)
#
# This program is free software: you can redistribute it and/or modify it under the
# terms of the GNU General Public License as published by the Free Software Foundation,
# either version 3 of the License, or (at your option) any later version.
# This program is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE. See the GNU General Public License (LICENSE file) for details.
"""Keeps the Inbox and sent messages between runs, until the user deletes them.

Only the messages themselves are kept: no times, no list of stations heard, no record of
what went out on the air. One file, written whole each time (a half-written file is never
left behind)."""

import io
import os
import pickle

from .settings import messages_path

_OK = {("builtins", n) for n in ("set", "frozenset", "bytearray", "tuple", "list", "dict", "bytes", "str",
                                 "int", "float", "bool", "complex")}


class _Safe(pickle.Unpickler):
    def find_class(self, module, name):
        if (module, name) in _OK:
            return super().find_class(module, name)
        raise pickle.UnpicklingError("not allowed")


def _plain(x):
    """Only plain values go in the file."""
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items() if not str(k).startswith("_")}
    if isinstance(x, (list, tuple)):
        t = [_plain(v) for v in x]
        return tuple(t) if isinstance(x, tuple) else t
    if isinstance(x, (set, frozenset)):
        return set(_plain(v) for v in x)
    if isinstance(x, bytearray):
        return bytes(x)
    if x is None or isinstance(x, (str, bytes, int, float, bool)):
        return x
    return str(x)


def load():
    p = messages_path()
    try:
        with open(p, "rb") as f:
            data = _Safe(io.BytesIO(f.read())).load()
        if isinstance(data, dict):
            return data
    except (OSError, pickle.UnpicklingError, EOFError, ValueError, TypeError, AttributeError):
        pass
    return {}


def save(data):
    p = messages_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        with open(tmp, "wb") as f:
            pickle.dump(_plain(data), f, protocol=4)
        os.replace(tmp, p)
        return True
    except (OSError, pickle.PicklingError, TypeError, ValueError):
        return False


def delete_all():
    for q in (messages_path(), messages_path().with_suffix(".tmp")):
        try:
            q.unlink()
        except OSError:
            pass
