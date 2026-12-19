# UVLink - Copyright (C) 2026 MRVDA (github.com/MRVDA/UVLink)
#
# This program is free software: you can redistribute it and/or modify it under the
# terms of the GNU General Public License as published by the Free Software Foundation,
# either version 3 of the License, or (at your option) any later version.
# This program is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE. See the GNU General Public License (LICENSE file) for details.
"""Forms built into UVLink. Saved as a web page that opens in any browser and prints cleanly;
UVLink can open the same file again to edit or resend it."""

import html
import json
import re

FORMS = {
    "General message (ICS-213)": [
        ("To (name and position)", 1), ("From (name and position)", 1), ("Subject", 1),
        ("Date and time", 1), ("Message", 8), ("Approved by (name, position)", 1), ("Reply", 4),
    ],
    "Check-in / status report": [
        ("Name / station", 1), ("Location", 1), ("Number of people", 1), ("Injuries", 2),
        ("Needs (water, food, medical, shelter)", 3), ("Power / phone / internet", 1), ("Notes", 4),
    ],
    "Resource request": [
        ("Requested by", 1), ("Location for delivery", 1), ("What is needed", 3), ("How many", 1),
        ("How soon", 1), ("Contact", 1), ("Notes", 3),
    ],
}


def to_html(form_name, values):
    rows = "".join(
        "<tr><th>%s</th><td>%s</td></tr>" % (html.escape(k), html.escape(values.get(k, "")).replace("\n", "<br>"))
        for k, _ in FORMS.get(form_name, [(k, 1) for k in values]))
    data = html.escape(json.dumps({"form": form_name, "values": values}), quote=False)
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>%s</title>"
            "<style>body{font-family:sans-serif;margin:2em;background:#1b1e17;color:#d9dbcf}"
            "@media print{body{background:#fff;color:#000}}"
            "table{border-collapse:collapse;width:100%%}th,td{border:1px solid #777;padding:8px;text-align:left;vertical-align:top}"
            "th{width:30%%}</style></head><body><h1>%s</h1><table>%s</table>"
            "<script type='application/json' id='uvlink-form'>%s</script></body></html>"
            % (html.escape(form_name), html.escape(form_name), rows, data))


def from_html(text):
    m = re.search(r"<script type='application/json' id='uvlink-form'>(.*?)</script>", text, re.S)
    if not m:
        return None, {}
    try:
        d = json.loads(html.unescape(m.group(1)))
        return d.get("form"), d.get("values", {})
    except ValueError:
        return None, {}


def to_text(form_name, values):
    return "\n".join([form_name, ""] + ["%s: %s" % (k, values.get(k, "")) for k, _ in FORMS.get(form_name, [])])
