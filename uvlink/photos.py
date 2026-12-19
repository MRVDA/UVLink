# UVLink - Copyright (C) 2026 MRVDA (github.com/MRVDA/UVLink)
#
# This program is free software: you can redistribute it and/or modify it under the
# terms of the GNU General Public License as published by the Free Software Foundation,
# either version 3 of the License, or (at your option) any later version.
# This program is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE. See the GNU General Public License (LICENSE file) for details.
"""Photo shrinker: makes a small JPEG copy for the radio. The original is never changed.
Hidden photo details (GPS location, date, phone model) are not copied."""

import io
from pathlib import Path

SIZES = {"Small": 5000, "Medium": 10000, "Large": 20000}
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".heic", ".heif"}

try:
    from PIL import Image, ImageOps
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except Exception:
        pass
except Exception:          # pragma: no cover
    Image = None


def is_photo(path):
    return Path(path).suffix.lower() in PHOTO_EXT


def shrink(path, size_name="Medium"):
    """-> (jpeg bytes, new file name). Raises ValueError if the file can't be read as a picture."""
    if Image is None:
        raise ValueError("Picture support is missing. Re-run Install UVLink.")
    target = SIZES.get(size_name, 10000)
    try:
        im = Image.open(path)
        im = ImageOps.exif_transpose(im)        # keep it the right way up, then drop the details
        im = im.convert("RGB")
    except Exception as e:
        raise ValueError("Can't read this picture: %s" % e)
    best = None
    for width in (1024, 800, 640, 512, 400, 320, 256, 200, 160):
        w = min(width, im.width)
        h = max(1, round(im.height * w / im.width))
        small = im.resize((w, h), Image.LANCZOS) if w != im.width else im
        lo, hi = 8, 85
        found = None
        while lo <= hi:
            q = (lo + hi) // 2
            buf = io.BytesIO()
            small.save(buf, "JPEG", quality=q, optimize=True, progressive=True)   # no exif written
            data = buf.getvalue()
            if len(data) <= target:
                found = data
                lo = q + 1
            else:
                hi = q - 1
        if found is not None and lo - 1 >= 20:
            best = found
            break
        if found is not None and best is None:
            best = found
    if best is None:
        raise ValueError("This picture can't be made small enough.")
    name = Path(path).stem + ".jpg"
    return best, name
