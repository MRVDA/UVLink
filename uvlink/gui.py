# UVLink - Copyright (C) 2026 MRVDA (github.com/MRVDA/UVLink)
#
# This program is free software: you can redistribute it and/or modify it under the
# terms of the GNU General Public License as published by the Free Software Foundation,
# either version 3 of the License, or (at your option) any later version.
# This program is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE. See the GNU General Public License (LICENSE file) for details.
"""UVLink window. Everything shown here lives in memory only: closing UVLink clears it."""

import os
import queue
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog

import customtkinter as ctk

from . import store, __version__, audio, forms, modem, photos, protocol, themes, updater
from .settings import (MURS_CHANNELS, Settings, documents_dir, ensure_folders, next_numbered, settings_dir,
                       unique_path)

HERE = Path(__file__).resolve().parent
SPEED_NAMES = {1: "UV1", 2: "UV2", 3: "UV3"}


def _safe_grab(w):
    try:
        if w.winfo_exists():
            w.grab_set()
    except Exception:
        pass


def looks_digirig(*names):
    return any(audio.looks_like_digirig_audio(n) for n in names)


def signal_word(q):
    return "Strong" if q >= 75 else ("Fair" if q >= 45 else "Weak")


def ago(t):
    s = int(time.time() - t)
    if s < 60:
        return "just now"
    if s < 3600:
        return "%d min ago" % (s // 60)
    return "%d h ago" % (s // 3600)


def mmss(sec):
    sec = max(0, int(round(sec)))
    return "%d:%02d" % (sec // 60, sec % 60)


def about_time(sec):
    if sec < 50:
        return "about %d seconds" % max(5, int(round(sec / 5.0) * 5))
    m = sec / 60.0
    return "about %d minute%s" % (max(1, round(m)), "" if round(m) == 1 else "s")


PICTURE_EXT = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp")


def is_picture(name):
    return str(name).lower().endswith(PICTURE_EXT)


def picture(data, max_w, max_h):
    """CTkImage of a picture in memory, made to fit; None if it can't be read. Nothing is written to disk."""
    try:
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        im.load()
        im = im.convert("RGB")
        r = min(max_w / im.width, max_h / im.height, 1.0 if max_w < 600 else 4.0)
        size = (max(1, int(im.width * r)), max(1, int(im.height * r)))
        return ctk.CTkImage(light_image=im, dark_image=im, size=size)
    except Exception:
        return None


TABS = ["Inbox", "Send", "Net / Roll call", "Stations heard", "Forms"]


class App(ctk.CTk):
    def __init__(self):
        ctk.set_appearance_mode("dark")
        super().__init__()
        self.s = Settings()
        self.P = themes.palette(self.s["theme"])
        self.title("UVLink")
        self.geometry("1080x720")
        self.minsize(900, 620)
        try:
            if sys.platform.startswith("win"):
                self.iconbitmap(str(HERE / "uvlink.ico"))
            else:
                self.iconphoto(True, tk.PhotoImage(file=str(HERE / "uvlink.png")))
        except Exception:
            pass
        self.events = queue.Queue()
        kept = store.load()        # messages kept until the user deletes them (no activity record)
        self.inbox = list(kept.get("inbox", []))
        self.sent = list(kept.get("sent", []))
        self.kept_transfers = kept.get("transfers")
        self.next_id = int(kept.get("next_id", 1))
        for it in self.inbox + self.sent:
            if isinstance(it.get("key"), list):
                it["key"] = tuple(it["key"])
        self.box_view = "Inbox"
        self.xfer = None           # what the progress bar shows: dict or None
        self.update_info = None
        self.update_told = set()
        self.checkins = []
        self.pongs = []
        self.attachments = []      # (name, bytes, source path or None, is_photo)
        self.popups = {}
        self.audio = None
        self.engine = None
        self.decoder = None
        self.tab = "Inbox"
        self.rx_text = ""
        self.warned_at_station = False
        self.selected_inbox = None
        self.form_name = list(forms.FORMS)[0]
        self.form_values = {}
        ensure_folders()
        self.protocol("WM_DELETE_WINDOW", self.quit_app)
        for seq in ("<ButtonPress>", "<KeyPress>", "<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind_all(seq, self._activity, add="+")
        self.build()
        self.after(150, self.poll)
        self.after(1000, self.tick)
        self.after(20000, self.auto_update_check)      # at start, then every 8 hours
        if not self.s["setup_done"]:
            self.after(300, self.open_setup)
        else:
            self.start_radio()

    # ------------------------------------------------------------ styling helpers
    def font(self, size=14, bold=False):
        return ctk.CTkFont(size=size, weight="bold" if bold else "normal")

    def button(self, master, text, command, kind="plain", width=120, height=36):
        P = self.P
        if kind == "accent":
            fg, hv, tc = P["accent"], P["accent2"], P["on_accent"]
        elif kind == "stop":
            fg, hv, tc = P["stop"], P["emerg"], P["stop_text"]
        else:
            fg, hv, tc = P["panel2"], P["rx"], P["text"]
        return ctk.CTkButton(master, text=text, command=command, fg_color=fg, hover_color=hv, text_color=tc,
                             corner_radius=12, width=width, height=height, font=self.font(14, kind != "plain"))

    def label(self, master, text="", size=14, bold=False, color=None, **kw):
        return ctk.CTkLabel(master, text=text, text_color=color or self.P["text"], font=self.font(size, bold), **kw)

    def frame(self, master, color=None, radius=14):
        return ctk.CTkFrame(master, fg_color=color or self.P["panel"], corner_radius=radius)

    def option(self, master, values, command=None, width=200, variable=None):
        P = self.P
        return ctk.CTkOptionMenu(master, values=values or ["-"], command=command, width=width, variable=variable,
                                 fg_color=P["panel2"], button_color=P["panel2"], button_hover_color=P["rx"],
                                 text_color=P["text"], dropdown_fg_color=P["panel"], dropdown_text_color=P["text"],
                                 dropdown_hover_color=P["panel2"], corner_radius=10, font=self.font(14),
                                 dropdown_font=self.font(14))

    def entry(self, master, placeholder="", width=200):
        P = self.P
        return ctk.CTkEntry(master, placeholder_text=placeholder, width=width, fg_color=P["entry"],
                            border_color=P["panel2"], text_color=P["text"], corner_radius=10, height=34,
                            font=self.font(14))

    def textbox(self, master, height=120):
        P = self.P
        return ctk.CTkTextbox(master, height=height, fg_color=P["entry"], text_color=P["text"], border_width=0,
                              corner_radius=10, wrap="word", font=self.font(14))

    # ------------------------------------------------------------ layout
    def build(self):
        P = self.P
        for w in self.winfo_children():
            if not isinstance(w, ctk.CTkToplevel):
                w.destroy()
        self.configure(fg_color=P["bg"])
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(14, 6))
        self.label(top, "UVLink", 20, True).pack(side="left", padx=(2, 12))
        self.mode_pill = self.label(top, "", 13, color=P["accent"], fg_color=P["panel"], corner_radius=14, padx=12)
        self.mode_pill.pack(side="left", padx=4)
        self.name_pill = self.label(top, "", 13, fg_color=P["panel"], corner_radius=14, padx=12)
        self.name_pill.pack(side="left", padx=4)
        self.station_badge = self.label(top, "", 13, fg_color=P["panel"], corner_radius=14, padx=12)
        self.station_badge.pack(side="left", padx=4)
        self.net_switch = ctk.CTkSwitch(top, text="Network ON", command=self.toggle_network, text_color=P["text"],
                                        progress_color=P["accent"], button_color=P["text"], fg_color=P["panel2"],
                                        font=self.font(13))
        self.menu_btn = self.button(top, "Menu", self.open_menu, width=90, height=32)
        self.menu_btn.pack(side="right", padx=4)
        self.update_btn = self.button(top, "Update", self.update_clicked, width=90, height=32)
        self.update_btn.pack(side="right", padx=4)
        if self.update_info:
            self.update_btn.configure(text="Update ready", fg_color=P["accent"], text_color=P["on_accent"])
        self.txrx = self.label(top, "  Receiving", 13, fg_color=P["panel"], corner_radius=14, padx=12)
        self.txrx.pack(side="right", padx=4)

        self.banner = ctk.CTkFrame(self, fg_color=P["warn_bg"], border_color=P["warn_border"], border_width=1,
                                   corner_radius=12)
        self.banner.pack(fill="x", padx=16, pady=6)
        self.banner_text = self.label(self.banner, "", 14, color=P["text"])
        self.banner_text.pack(side="left", padx=12, pady=8)
        self.chan_menu = self.option(self.banner, [], self.change_channel, width=230)
        self.chan_menu.pack(side="right", padx=10, pady=6)

        strip = ctk.CTkFrame(self, fg_color="transparent")
        strip.pack(fill="x", padx=16, pady=(0, 2))
        self.with_label = self.label(strip, "", 13, True, color=P["accent"])
        self.with_label.pack(side="right", padx=4)
        self.strip_box = ctk.CTkFrame(strip, fg_color="transparent")
        self.strip_box.pack(side="left", fill="x", expand=True)
        self.prog = ctk.CTkFrame(self, fg_color=P["panel"], corner_radius=12)
        self.prog_text = self.label(self.prog, "", 14, True, anchor="w")
        self.prog_text.pack(side="left", padx=12, pady=8)
        self.prog_bar = ctk.CTkProgressBar(self.prog, progress_color=P["accent"], fg_color=P["panel2"], height=12,
                                           corner_radius=6)
        self.prog_bar.pack(side="right", fill="x", expand=True, padx=12, pady=8)
        self.prog_anchor = strip

        tabs = [self.tab_label(t) for t in TABS]
        self.tabbar = ctk.CTkSegmentedButton(self, values=tabs, command=self.show_tab, font=self.font(14),
                                             fg_color=P["panel"], selected_color=P["accent"],
                                             selected_hover_color=P["accent2"], unselected_color=P["panel"],
                                             unselected_hover_color=P["panel2"], text_color=P["text"],
                                             corner_radius=12, height=36)
        self.tabbar.pack(fill="x", padx=16, pady=6)
        self.prog_before = self.tabbar
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=16, pady=6)

        bottom = ctk.CTkFrame(self, fg_color="transparent")
        bottom.pack(fill="x", padx=16, pady=(4, 14))
        self.status = self.label(bottom, "", 13, color=P["muted"], anchor="w")
        self.status.pack(side="left", fill="x", expand=True)
        self.button(bottom, "STOP", self.stop, kind="stop", width=140, height=44).pack(side="right")
        self.refresh_header()
        self.tabbar.set(self.tab_label(self.tab))
        self.show_tab(self.tab)
        self.refresh_strip()
        self.refresh_progress()

    # ------------------------------------------------------------ tabs, unread count
    def unread(self):
        return sum(1 for i in self.inbox if i.get("unread"))

    def tab_label(self, name):
        n = self.unread() if name == "Inbox" else 0
        return "Inbox (%d)" % n if n else name

    def refresh_tabs(self):
        try:
            vals = [self.tab_label(t) for t in TABS]
            self.tabbar.configure(values=vals)
            self.tabbar.set(self.tab_label(self.tab))
            P = self.P
            b = self.tabbar._buttons_dict.get(self.tab_label("Inbox"))
            if b is not None and self.tab != "Inbox":
                lit = self.unread() > 0
                b.configure(fg_color=P["accent2"] if lit else P["panel"],
                            text_color=P["on_accent"] if lit else P["text"])
        except Exception:
            pass

    # ------------------------------------------------------------ stations strip, "With:", progress bar
    def refresh_strip(self):
        P = self.P
        try:
            for w in self.strip_box.winfo_children():
                w.destroy()
        except Exception:
            return
        now = time.time()
        hl = [h for h in (self.engine.heard_list() if self.engine else []) if now - h.last < 600 and h.name][:12]
        if not hl:
            self.label(self.strip_box, "No stations heard in the last 10 minutes", 13, color=P["muted"]).pack(side="left", padx=4)
        for h in hl:
            dot = P["accent"] if h.q >= 75 else (P["warn_border"] if h.q >= 45 else P["emerg"])
            pill = ctk.CTkFrame(self.strip_box, fg_color=P["panel"], corner_radius=12)
            pill.pack(side="left", padx=3)
            self.label(pill, "●", 13, color=dot).pack(side="left", padx=(10, 4), pady=3)
            self.label(pill, h.name, 13).pack(side="left", padx=(0, 10), pady=3)

    def set_progress(self, **x):
        x["t"] = time.time()
        self.xfer = x
        self.refresh_progress()

    def clear_progress(self, key=None):
        if self.xfer is not None and (key is None or self.xfer.get("key") == key):
            self.xfer = None
            self.refresh_progress()

    def refresh_progress(self):
        x = self.xfer
        try:
            if x is None:
                self.prog.pack_forget()
                self.with_label.configure(text="")
                return
            if not self.prog.winfo_ismapped():
                self.prog.pack(fill="x", padx=16, pady=(2, 4), before=self.prog_before)
            self.prog_text.configure(text=x["text"])
            if x.get("frac") is None:
                self.prog_bar.configure(mode="indeterminate")
                self.prog_bar.start()
            else:
                self.prog_bar.stop()
                self.prog_bar.configure(mode="determinate")
                self.prog_bar.set(max(0.0, min(1.0, x["frac"])))
            self.with_label.configure(text="With: %s" % x["who"] if x.get("who") else "")
        except Exception:
            pass

    def refresh_header(self):
        P = self.P
        ham = self.s["mode"] == "HAM"
        self.mode_pill.configure(text="HAM mode" if ham else "MURS mode")
        self.name_pill.configure(text=self.s.my_name or "(no name yet)")
        if ham:
            self.net_switch.pack(side="left", padx=10, before=self.menu_btn) if not self.net_switch.winfo_ismapped() else None
            if self.engine and self.engine.network_on:
                self.net_switch.select()
            else:
                self.net_switch.deselect()
            freqs = list(self.s["ham_freqs"]) or ["145.050"]
            self.chan_menu.configure(values=["%s MHz" % f for f in freqs])
            self.chan_menu.set("%s MHz" % self.s["ham_freq"])
            self.banner_text.configure(text="Set your radio to %s MHz" % self.s["ham_freq"])
        else:
            self.net_switch.pack_forget()
            ch = int(self.s["murs_channel"])
            vals = ["Channel %d · %s MHz" % (c, f) for c, f in MURS_CHANNELS.items()]
            self.chan_menu.configure(values=vals)
            self.chan_menu.set(vals[ch - 1])
            self.banner_text.configure(text="Set your radio to MURS channel %d (%s MHz)" % (ch, MURS_CHANNELS[ch]))
        if self.s["lan_test"]:
            self.banner_text.configure(text=self.banner_text.cget("text") + "      ·  LAN test: no radio, audio goes over your home network")
        self.update_station_badge()

    def update_station_badge(self):
        P = self.P
        if self.engine is None:
            self.station_badge.configure(text="Not at station")
            return
        if self.s["mode"] == "HAM":
            if self.engine.network_on:
                self.station_badge.configure(text="Network ON · automatic", text_color=P["accent"])
            else:
                self.station_badge.configure(text="Network OFF · answers need a click", text_color=P["muted"])
            return
        rem = self.engine.at_station_remaining()
        if rem > 0:
            self.station_badge.configure(text="At station · %s" % mmss(rem), text_color=P["accent"])
        else:
            self.station_badge.configure(text="Not at station", text_color=P["muted"])

    def show_tab(self, name):
        name = name.split(" (")[0]
        self.tab = name
        self.after_idle(self.refresh_tabs)
        for w in self.body.winfo_children():
            w.destroy()
        {"Inbox": self.tab_inbox, "Send": self.tab_send, "Net / Roll call": self.tab_net,
         "Stations heard": self.tab_heard, "Forms": self.tab_forms}[name]()

    # ------------------------------------------------------------ Inbox (and Sent)
    def tab_inbox(self):
        P = self.P
        grid = ctk.CTkFrame(self.body, fg_color="transparent")
        grid.pack(fill="both", expand=True)
        grid.columnconfigure(0, weight=2, uniform="c")
        grid.columnconfigure(1, weight=3, uniform="c")
        grid.rowconfigure(1, weight=1)
        bar = ctk.CTkFrame(grid, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", padx=(0, 6), pady=(0, 6))
        view = ctk.CTkSegmentedButton(bar, values=["Inbox", "Sent"], command=self.set_box_view, font=self.font(13),
                                      fg_color=P["panel"], selected_color=P["accent"], selected_hover_color=P["accent2"],
                                      unselected_color=P["panel"], unselected_hover_color=P["panel2"],
                                      text_color=P["text"], corner_radius=10, height=30)
        view.set(self.box_view)
        view.pack(side="left")
        items = self.inbox if self.box_view == "Inbox" else self.sent
        if items:
            self.button(bar, "Delete all", self.delete_all, width=100, height=30).pack(side="right")
        left = ctk.CTkScrollableFrame(grid, fg_color=P["panel"], corner_radius=14, scrollbar_button_color=P["panel2"])
        left.grid(row=1, column=0, sticky="nsew", padx=(0, 6))
        right = self.frame(grid)
        right.grid(row=0, column=1, rowspan=2, sticky="nsew", padx=(6, 0))
        if not items:
            self.label(left, "Nothing received yet.\nMessages show up here as they arrive." if self.box_view == "Inbox"
                       else "Nothing sent yet.", 14, color=P["muted"]).pack(pady=30, padx=10)
        for item in reversed(items):
            sel = item is self.selected_inbox
            card = ctk.CTkFrame(left, fg_color=P["panel2"] if sel else P["panel"], corner_radius=10,
                                border_width=2 if item.get("emergency") else 0, border_color=P["emerg"])
            card.pack(fill="x", padx=6, pady=3)
            head = ctk.CTkFrame(card, fg_color="transparent")
            head.pack(fill="x", padx=10, pady=(6, 0))
            who = item["from"] if self.box_view == "Inbox" else "To " + item.get("to", "?")
            self.label(head, ("● " if item.get("unread") else "") + who, 14, True, color=P["accent"]).pack(side="left")
            right_txt = item.get("signal", "") if self.box_view == "Inbox" else self.sent_state(item)
            self.label(head, right_txt, 12, color=P["accent2"]).pack(side="right")
            pic = "  · photo" if any(is_picture(n) for n, _ in item.get("files", [])) else ""
            self.label(card, item["title"][:46] + pic, 13, True if item.get("unread") else False, anchor="w").pack(fill="x", padx=10, pady=(0, 6))
            for w in (card, head) + tuple(card.winfo_children()) + tuple(head.winfo_children()):
                w.bind("<Button-1>", lambda e, it=item: self.select_inbox(it))
        it = self.selected_inbox if self.selected_inbox in items else None
        if it is None:
            self.label(right, "Pick a message on the left.", 14, color=P["muted"]).pack(pady=40)
            return
        if self.box_view == "Inbox":
            self.label(right, "From %s" % it["from"], 16, True, color=P["accent"], anchor="w").pack(fill="x", padx=14, pady=(12, 2))
        else:
            self.label(right, "To %s · %s" % (it.get("to", "?"), self.sent_state(it)), 16, True, color=P["accent"],
                       anchor="w").pack(fill="x", padx=14, pady=(12, 2))
        if it.get("emergency"):
            self.label(right, "EMERGENCY", 14, True, color=P["emerg"], anchor="w").pack(fill="x", padx=14)
        self.label(right, it["title"], 14, anchor="w").pack(fill="x", padx=14)
        row = ctk.CTkFrame(right, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(8, 0))
        if it.get("incomplete"):
            self.button(row, "Ask for missing parts", lambda: self.ask_missing(it), kind="accent", width=200).pack(side="left", padx=(0, 8))
        else:
            self.button(row, "Save", lambda: self.save_item(it), kind="accent", width=90).pack(side="left", padx=(0, 8))
            if self.box_view == "Inbox" and it.get("src"):
                self.button(row, "Reply", lambda: self.reply(it), width=90).pack(side="left", padx=4)
            if it.get("relay"):
                self.button(row, "Forward", lambda: self.forward(it), width=90).pack(side="left", padx=4)
            if self.box_view == "Sent" and self.engine and it.get("mid") in self.engine.outgoing:
                self.button(row, "Send again", lambda: self.send_again(it), width=110).pack(side="left", padx=4)
        self.button(row, "Delete", lambda: self.delete_item(it), width=90).pack(side="right")
        if it.get("saved"):
            self.label(right, "Saved to Documents › UVLink", 13, color=P["muted"], anchor="w").pack(fill="x", padx=14, pady=(4, 0))
        pics = [(n, d) for n, d in it.get("files", []) if is_picture(n)]
        tb = self.textbox(right, 90 if pics else 260)
        tb.pack(fill="both", expand=not pics, padx=14, pady=8)
        tb.insert("1.0", it.get("body", ""))
        tb.configure(state="disabled")
        if pics:
            strip = ctk.CTkFrame(right, fg_color="transparent")
            strip.pack(fill="x", padx=14)
            h = 200 if len(pics) == 1 else 130
            for n, d in pics[:3]:
                img = picture(d, 360 if len(pics) == 1 else 180, h)
                if img is None:
                    continue
                lab = ctk.CTkLabel(strip, text="", image=img, cursor="hand2")
                lab.pack(side="left", padx=(0, 8), anchor="nw")
                lab.bind("<Button-1>", lambda e, n=n, d=d: self.view_picture(n, d))
            self.label(right, "Click the picture to see it bigger.", 12, color=P["muted"], anchor="w").pack(fill="x", padx=14, pady=(4, 10))

    def set_box_view(self, v):
        self.box_view = v
        self.selected_inbox = None
        self.show_tab("Inbox")

    def sent_state(self, it):
        o = self.engine.outgoing.get(it.get("mid")) if self.engine else None
        st = o.state if o else it.get("state", "sent")
        if o is not None:
            it["state"] = o.state
        return {"queued": "Waiting for a clear channel", "sending": "Sending", "sent": "Sent to everyone",
                "waiting": "Sent", "delivered": "Delivered", "stopped": "Didn't finish"}.get(st, "Sent")

    def select_inbox(self, it):
        self.selected_inbox = it
        if it.get("unread"):
            it["unread"] = False
            self.persist()
        self.show_tab("Inbox")

    def view_picture(self, name, data):
        P = self.P
        d = ctk.CTkToplevel(self)
        d.title(name)
        d.configure(fg_color=P["bg"])
        d.transient(self)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        img = picture(data, int(sw * 0.8), int(sh * 0.8))
        if img is None:
            d.destroy()
            return
        lab = ctk.CTkLabel(d, text="", image=img)
        lab.pack(padx=10, pady=10)
        lab.bind("<Button-1>", lambda e: d.destroy())
        d.bind("<Escape>", lambda e: d.destroy())
        d._img = img
        self._center(d)
        d.after(100, d.focus_force)

    def delete_item(self, it):
        if it in self.inbox:
            self.inbox.remove(it)
            if it.get("incomplete") and self.engine and it.get("key"):
                self.engine.forget_incoming(it["key"])
        if it in self.sent:
            self.sent.remove(it)
            if self.engine and it.get("mid") is not None:
                self.engine.forget_outgoing(it["mid"])
        if self.selected_inbox is it:
            self.selected_inbox = None
        self.persist()
        self.refresh_tabs()
        self.show_tab("Inbox")

    def delete_all(self):
        which = self.box_view
        n = len(self.inbox if which == "Inbox" else self.sent)

        def go():
            for it in list(self.inbox if which == "Inbox" else self.sent):
                self.delete_item(it)
            self.status_set("Deleted %d message%s." % (n, "" if n == 1 else "s"))
        self.popup("delall", "Delete all", "Delete all %d message%s in %s?\nThis can't be undone." %
                   (n, "" if n == 1 else "s", which), [("Delete all", go), ("Cancel", None)])

    def send_again(self, it):
        if self.engine and it.get("mid") in self.engine.outgoing:
            o = self.engine.outgoing[it["mid"]]
            self.engine.resend(o.mid, [(0, len(o.blob))])
            self.status_set("Sending again to %s…" % o.dst_name)

    def new_id(self):
        self.next_id += 1
        return self.next_id

    def persist(self, soon=True):
        """Keep the Inbox and Sent messages (and unfinished transfers) for next time."""
        if soon:
            if getattr(self, "_persist_job", None):
                return
            self._persist_job = self.after(1500, lambda: self.persist(False))
            return
        self._persist_job = None
        tr = self.engine.export_state() if self.engine else self.kept_transfers
        if self.engine:
            ids = {i.get("mid") for i in self.sent}
            tr["outgoing"] = [o for o in tr["outgoing"] if o["mid"] in ids]
            keys = {i.get("key") for i in self.inbox if i.get("incomplete")}
            tr["incoming"] = [d for d in tr["incoming"] if (d["src"], d["mid"]) in keys]
        self.kept_transfers = tr
        store.save({"inbox": self.inbox, "sent": self.sent, "transfers": tr, "next_id": self.next_id})

    def add_inbox(self, item):
        item.setdefault("id", self.new_id())
        item["unread"] = True
        self.inbox.append(item)
        self.selected_inbox = self.selected_inbox or item
        if self.tab == "Inbox":
            self.show_tab("Inbox")
        self.refresh_tabs()
        self.persist()
        try:
            self.bell()
        except Exception:
            pass
        if item.get("emergency"):
            self.deiconify()
            self.lift()
            self.status_set("EMERGENCY message from %s" % item["from"], self.P["emerg"])

    def save_item(self, it):
        base = documents_dir()
        try:
            if it.get("form"):
                p = next_numbered(base / "Forms", it["form"][0].split(" (")[0], ".html")
                p.write_text(forms.to_html(it["form"][0], it["form"][1]), encoding="utf-8")
            else:
                p = next_numbered(base / "Messages", "Message", ".txt")
                p.write_text(it.get("body", ""), encoding="utf-8")
            for name, data in it.get("files", []):
                safe = "".join(c for c in Path(name).name if c not in '<>:"/\\|?*') or "file"
                unique_path(base / "Files", safe).write_bytes(data)
            it["saved"] = True
            self.status_set("Saved to Documents › UVLink")
        except OSError as e:
            self.status_set("Couldn't save: %s" % e, self.P["emerg"])
        self.show_tab("Inbox")

    def ask_missing(self, it):
        if self.engine and it.get("key"):
            self.engine.request_missing(it["key"])
            self.status_set("Asking %s for the missing parts…" % it["from"])

    def reply(self, it):
        self.reply_to = (it["src"], it["from"])
        self.tab = "Send"
        self.tabbar.set("Send")
        self.show_tab("Send")

    def forward(self, it):
        if self.engine and it.get("relay"):
            self.engine.forward(it["relay"][0], it["relay"][1])
            it["relay"] = None
            self.status_set("Forwarding…")

    # ------------------------------------------------------------ Send
    def dest_choices(self):
        out = [("All stations", protocol.ALL)]
        if self.engine:
            for h in self.engine.heard_list():
                if h.name:
                    out.append((h.name, h.sid))
        return out

    def tab_send(self):
        P = self.P
        f = self.frame(self.body)
        f.pack(fill="both", expand=True)
        row = ctk.CTkFrame(f, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(14, 6))
        self.label(row, "To", 14, color=P["accent2"]).pack(side="left", padx=(0, 8))
        self.dests = self.dest_choices()
        names = [n for n, _ in self.dests]
        self.to_menu = self.option(row, names, width=220)
        self.to_menu.pack(side="left")
        rt = getattr(self, "reply_to", None)
        if rt and rt[1] in names:
            self.to_menu.set(rt[1])
        self.via_menu = None
        if self.s["mode"] == "HAM":
            self.label(row, "Via", 14, color=P["accent2"]).pack(side="left", padx=(16, 8))
            self.via_menu = self.option(row, ["(direct)"] + names[1:], width=180)
            self.via_menu.pack(side="left")
        self.emerg_var = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(row, text="EMERGENCY", variable=self.emerg_var, text_color=P["emerg"], fg_color=P["emerg"],
                        hover_color=P["emerg"], border_color=P["muted"], font=self.font(14, True)).pack(side="right")
        self.subject = self.entry(f, "Subject (optional)", 400)
        self.subject.pack(fill="x", padx=14, pady=6)
        self.msgbox = self.textbox(f, 200)
        self.msgbox.pack(fill="both", expand=True, padx=14, pady=6)
        if getattr(self, "draft_text", None):
            self.msgbox.insert("1.0", self.draft_text)
            self.draft_text = None
        att = ctk.CTkFrame(f, fg_color="transparent")
        att.pack(fill="x", padx=14, pady=4)
        self.att_label = self.label(att, "", 13, color=P["muted"], anchor="w", justify="left")
        self.att_label.pack(side="left", fill="x", expand=True)
        self.label(att, "Photo size", 13, color=P["accent2"]).pack(side="left", padx=(8, 6))
        self.photo_seg = ctk.CTkSegmentedButton(att, values=["Small", "Medium", "Large"], command=self.photo_size,
                                                fg_color=P["panel2"], selected_color=P["accent"],
                                                selected_hover_color=P["accent2"], unselected_color=P["panel2"],
                                                unselected_hover_color=P["rx"], text_color=P["text"], font=self.font(13))
        self.photo_seg.set(self.s["photo_size"])
        self.photo_seg.pack(side="left")
        self.refresh_attachments()
        btns = ctk.CTkFrame(f, fg_color="transparent")
        btns.pack(fill="x", padx=14, pady=(6, 14))
        self.button(btns, "Attach", self.attach).pack(side="left", padx=(0, 8))
        self.button(btns, "Remove files", self.clear_attachments).pack(side="left", padx=8)
        self.button(btns, "Save draft", self.save_draft).pack(side="left", padx=8)
        self.button(btns, "Open draft", self.open_draft).pack(side="left", padx=8)
        self.button(btns, "Send", self.send_clicked, kind="accent", width=140).pack(side="right")

    def photo_size(self, v):
        self.s["photo_size"] = v
        self.s.save()
        new = []
        for name, data, src, is_photo in self.attachments:
            if is_photo and src:
                try:
                    data, name = photos.shrink(src, v)
                except ValueError as e:
                    self.status_set(str(e), self.P["emerg"])
            new.append((name, data, src, is_photo))
        self.attachments = new
        self.refresh_attachments()

    def refresh_attachments(self):
        if not self.attachments:
            self.att_label.configure(text="No files attached.")
            return
        parts = ["%s (%.1f KB)" % (n, len(d) / 1024.0) for n, d, _, _ in self.attachments]
        self.att_label.configure(text="Attached: " + ", ".join(parts))

    def attach(self):
        paths = filedialog.askopenfilenames(title="Attach files")
        for p in paths:
            self.engine and self.engine.bump_activity()
            try:
                if photos.is_photo(p):
                    data, name = photos.shrink(p, self.s["photo_size"])
                    self.attachments.append((name, data, p, True))
                else:
                    data = Path(p).read_bytes()
                    self.attachments.append((Path(p).name, data, p, False))
            except (OSError, ValueError) as e:
                self.status_set(str(e), self.P["emerg"])
        self.refresh_attachments()

    def clear_attachments(self):
        self.attachments = []
        self.refresh_attachments()

    def save_draft(self):
        text = "To: %s\nSubject: %s\n\n%s" % (self.to_menu.get(), self.subject.get(), self.msgbox.get("1.0", "end").rstrip())
        p = next_numbered(documents_dir() / "Drafts", "Draft", ".txt")
        try:
            p.write_text(text, encoding="utf-8")
            self.status_set("Draft saved to Documents › UVLink › Drafts (attachments aren't kept in drafts)")
        except OSError as e:
            self.status_set("Couldn't save: %s" % e, self.P["emerg"])

    def open_draft(self):
        p = filedialog.askopenfilename(title="Open a draft", initialdir=str(documents_dir() / "Drafts"),
                                       filetypes=[("Drafts", "*.txt")])
        if not p:
            return
        try:
            text = Path(p).read_text(encoding="utf-8")
        except OSError:
            return
        head, _, body = text.partition("\n\n")
        subj = ""
        for line in head.splitlines():
            if line.startswith("Subject:"):
                subj = line[8:].strip()
        self.draft_text = body
        self.show_tab("Send")
        self.subject.insert(0, subj)

    def send_clicked(self):
        if not self.engine:
            self.status_set("The radio isn't set up yet. Open Menu › Setup.", self.P["emerg"])
            return
        if not self.s.my_name:
            self.status_set("Set your %s first (Menu › Setup)." % ("call sign" if self.s["mode"] == "HAM" else "station name"), self.P["emerg"])
            return
        text = self.msgbox.get("1.0", "end").rstrip()
        subj = self.subject.get().strip()
        if not text and not self.attachments and not subj:
            self.status_set("Type a message first.")
            return
        name = self.to_menu.get()
        dst = dict(self.dests).get(name, protocol.ALL)
        via = None
        if self.via_menu is not None and self.via_menu.get() not in ("(direct)", "-"):
            via = dict(self.dests).get(self.via_menu.get())
        meta = {"kind": "file" if self.attachments else "text", "subject": subj, "text": text}
        att = [(n, d) for n, d, _, _ in self.attachments]
        emerg = bool(self.emerg_var.get())
        go = lambda: self._do_send(dst, name, meta, att, emerg, via)
        if att:
            self.time_dialog(dst, name, meta, att, go)
        else:
            go()

    def _do_send(self, dst, name, meta, att, emerg, via):
        o = self.engine.send_message(dst, name, meta, att, emergency=emerg, via=via)
        body = meta.get("text", "")
        if att:
            body += "\n\nAttached: " + ", ".join("%s (%.1f KB)" % (n, len(b) / 1024.0) for n, b in att)
        self.sent.append({"id": self.new_id(), "to": name, "title": o.title, "body": body, "files": list(att),
                          "mid": o.mid, "state": o.state, "emergency": emerg, "from": self.s.my_name,
                          "form": (meta.get("form"), meta.get("values", {})) if meta.get("kind") == "form" else None})
        self.persist()
        self.attachments = []
        self.reply_to = None
        try:
            self.msgbox.delete("1.0", "end")
            self.subject.delete(0, "end")
            self.refresh_attachments()
        except Exception:
            pass                             # the Send screen isn't showing
        self.status_set("Sending to %s…" % name)

    def time_dialog(self, dst, name, meta, att, go):
        P = self.P
        blob = protocol.encode_message(meta, att)
        secs, mode = self.engine.estimate(len(blob), dst)
        h = self.engine.heard.get(dst)
        if dst == protocol.ALL:
            why = "set by the weakest station heard"
        elif h:
            why = "signal is %s" % signal_word(h.q).lower()
        else:
            why = "station not heard yet"
        too_big = len(blob) > int(self.s["max_file_kb"]) * 1024
        too_long = secs > float(self.s["max_minutes"]) * 60
        d = ctk.CTkToplevel(self)
        d.title("Time on the air")
        d.configure(fg_color=P["bg"])
        d.transient(self)
        d.after(150, lambda: _safe_grab(d))
        box = self.frame(d)
        box.pack(fill="both", expand=True, padx=16, pady=16)
        self.label(box, "This will take %s on the air" % about_time(secs), 18, True).pack(padx=20, pady=(18, 4))
        self.label(box, "to %s" % name, 14).pack()
        self.label(box, "Size: %.1f KB · Speed: %s (%s)" % (len(blob) / 1024.0, SPEED_NAMES[mode], why),
                   13, color=P["muted"]).pack(pady=8)
        blocked = False
        if too_big:
            self.label(box, "Too big: the limit is %d KB." % int(self.s["max_file_kb"]), 14, True, color=P["emerg"]).pack(pady=2)
            blocked = True
        if too_long:
            self.label(box, "Too long: the limit is %d minutes." % int(self.s["max_minutes"]), 14, True, color=P["emerg"]).pack(pady=2)
            blocked = True
        if blocked and any(p for _, _, _, p in self.attachments):
            self.label(box, "Tip: choose a smaller photo size on the Send screen.", 13, color=P["muted"]).pack()
        if blocked and not any(p for _, _, _, p in self.attachments):
            self.label(box, "This file can't be made smaller. Try sending a shorter text message instead.", 13,
                       color=P["muted"]).pack()
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(pady=16)
        self._center(d)
        if not blocked:
            self.button(row, "Send", lambda: (d.destroy(), go()), kind="accent").pack(side="left", padx=8)
        self.button(row, "Cancel", d.destroy).pack(side="left", padx=8)

    # ------------------------------------------------------------ Net / Roll call
    def tab_net(self):
        P = self.P
        grid = ctk.CTkFrame(self.body, fg_color="transparent")
        grid.pack(fill="both", expand=True)
        grid.columnconfigure(0, weight=1, uniform="c")
        grid.columnconfigure(1, weight=1, uniform="c")
        grid.rowconfigure(1, weight=1)
        a = self.frame(grid)
        a.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=(0, 6))
        self.label(a, "Net", 16, True, anchor="w").pack(fill="x", padx=14, pady=(12, 4))
        r = ctk.CTkFrame(a, fg_color="transparent")
        r.pack(fill="x", padx=14, pady=(4, 12))
        self.button(r, "Roll call", self.rollcall, kind="accent").pack(side="left", padx=(0, 8))
        self.button(r, "Who hears me?", self.ping, width=150).pack(side="left")
        b = self.frame(grid)
        b.grid(row=0, column=1, sticky="nsew", padx=(6, 0), pady=(0, 6))
        self.label(b, "Get file", 16, True, anchor="w").pack(fill="x", padx=14, pady=(12, 4))
        r2 = ctk.CTkFrame(b, fg_color="transparent")
        r2.pack(fill="x", padx=14, pady=(4, 12))
        self.getname = self.entry(r2, "File name, e.g. bulletin.txt", 220)
        self.getname.pack(side="left", padx=(0, 8))
        self.getdests = [("Everyone", protocol.ALL)] + self.dest_choices()[1:]
        self.getfrom = self.option(r2, [n for n, _ in self.getdests], width=140)
        self.getfrom.pack(side="left", padx=(0, 8))
        self.button(r2, "Get", self.getfile, kind="accent", width=80).pack(side="left")
        c = ctk.CTkScrollableFrame(grid, fg_color=P["panel"], corner_radius=14, scrollbar_button_color=P["panel2"])
        c.grid(row=1, column=0, sticky="nsew", padx=(0, 6))
        self.label(c, "Check-ins and answers", 15, True, anchor="w").pack(fill="x", padx=8, pady=(6, 4))
        if not self.checkins and not self.pongs:
            self.label(c, "None yet.", 13, color=P["muted"]).pack(anchor="w", padx=8)
        for who, q, kind in self.checkins + self.pongs:
            row = ctk.CTkFrame(c, fg_color=P["panel2"], corner_radius=10)
            row.pack(fill="x", padx=6, pady=3)
            self.label(row, who, 14, True, color=P["accent"]).pack(side="left", padx=10, pady=6)
            self.label(row, kind, 13, color=P["muted"]).pack(side="left", padx=6)
            self.label(row, signal_word(q), 13, color=P["accent2"]).pack(side="right", padx=10)
        d = ctk.CTkScrollableFrame(grid, fg_color=P["panel"], corner_radius=14, scrollbar_button_color=P["panel2"])
        d.grid(row=1, column=1, sticky="nsew", padx=(6, 0))
        self.label(d, "My transfers", 15, True, anchor="w").pack(fill="x", padx=8, pady=(6, 4))
        outs = list(self.engine.outgoing.values())[-30:] if self.engine else []
        if not outs:
            self.label(d, "None yet.", 13, color=P["muted"]).pack(anchor="w", padx=8)
        words = {"queued": "Waiting for a clear channel", "sending": "Sending", "sent": "Sent to everyone",
                 "waiting": "Sent", "delivered": "Delivered"}
        for o in reversed(outs):
            row = ctk.CTkFrame(d, fg_color=P["panel2"], corner_radius=10)
            row.pack(fill="x", padx=6, pady=3)
            self.label(row, o.title[:30], 13, anchor="w").pack(side="left", padx=10, pady=6)
            self.label(row, "%s · %s" % (o.dst_name, words.get(o.state, o.state)), 12, color=P["muted"]).pack(side="right", padx=10)

    def rollcall(self):
        if self.engine and self.s.my_name:
            self.checkins = []
            self.engine.start_rollcall()
            self.status_set("Calling the roll…")
            self.show_tab("Net / Roll call")

    def ping(self):
        if self.engine and self.s.my_name:
            self.pongs = []
            self.engine.ping()
            self.status_set("Asking who hears you…")

    def getfile(self):
        name = self.getname.get().strip()
        if not name or not self.engine:
            return
        dst = dict(self.getdests).get(self.getfrom.get(), protocol.ALL)
        self.engine.get_file(name, dst)

    # ------------------------------------------------------------ Stations heard
    def tab_heard(self):
        P = self.P
        f = ctk.CTkScrollableFrame(self.body, fg_color=P["panel"], corner_radius=14, scrollbar_button_color=P["panel2"])
        f.pack(fill="both", expand=True)
        hdr = ctk.CTkFrame(f, fg_color="transparent")
        hdr.pack(fill="x", padx=8, pady=(8, 2))
        for t, w in (("Station", 220), ("Signal", 120), ("Speed", 100), ("Last heard", 140)):
            self.label(hdr, t, 13, True, color=P["accent2"], width=w, anchor="w").pack(side="left")
        hl = self.engine.heard_list() if self.engine else []
        if not hl:
            self.label(f, "No stations heard yet. This list clears when UVLink closes.", 13, color=P["muted"]).pack(pady=20)
        for h in hl:
            row = ctk.CTkFrame(f, fg_color=P["panel2"], corner_radius=10)
            row.pack(fill="x", padx=6, pady=3)
            sp = SPEED_NAMES[self.engine._speed_one(h, int(self.s["max_speed"]))]
            for t, w, c in ((h.name or "?", 220, P["accent"]), (signal_word(h.q), 120, P["text"]), (sp, 100, P["text"]),
                            (ago(h.last), 140, P["muted"])):
                self.label(row, t, 14, c == P["accent"], color=c, width=w, anchor="w").pack(side="left", padx=(8, 0), pady=6)

    # ------------------------------------------------------------ Forms
    def tab_forms(self):
        P = self.P
        f = self.frame(self.body)
        f.pack(fill="both", expand=True)
        top = ctk.CTkFrame(f, fg_color="transparent")
        top.pack(fill="x", padx=14, pady=(14, 6))
        self.label(top, "Form", 14, color=P["accent2"]).pack(side="left", padx=(0, 8))
        fm = self.option(top, list(forms.FORMS), self.pick_form, width=280)
        fm.set(self.form_name)
        fm.pack(side="left")
        self.label(top, "To", 14, color=P["accent2"]).pack(side="left", padx=(16, 8))
        self.dests = self.dest_choices()
        self.form_to = self.option(top, [n for n, _ in self.dests], width=200)
        self.form_to.pack(side="left")
        body = ctk.CTkScrollableFrame(f, fg_color="transparent", scrollbar_button_color=P["panel2"])
        body.pack(fill="both", expand=True, padx=8, pady=4)
        self.form_widgets = {}
        for field, lines in forms.FORMS[self.form_name]:
            self.label(body, field, 13, color=P["accent2"], anchor="w").pack(fill="x", padx=6, pady=(6, 0))
            if lines > 1:
                w = self.textbox(body, 24 * lines)
                w.insert("1.0", self.form_values.get(field, ""))
            else:
                w = self.entry(body, "", 500)
                w.insert(0, self.form_values.get(field, ""))
            w.pack(fill="x", padx=6, pady=2)
            self.form_widgets[field] = w
        row = ctk.CTkFrame(f, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(6, 14))
        self.button(row, "Open saved form", self.open_form, width=170).pack(side="left", padx=(0, 8))
        self.button(row, "Save form", self.save_form).pack(side="left", padx=8)
        self.button(row, "Clear", self.clear_form).pack(side="left", padx=8)
        self.button(row, "Send form", self.send_form, kind="accent", width=150).pack(side="right")

    def _collect_form(self):
        vals = {}
        for k, w in self.form_widgets.items():
            vals[k] = w.get("1.0", "end").rstrip() if isinstance(w, ctk.CTkTextbox) else w.get()
        self.form_values = vals
        return vals

    def pick_form(self, name):
        self._collect_form()
        self.form_name = name
        self.show_tab("Forms")

    def clear_form(self):
        self.form_values = {}
        self.show_tab("Forms")

    def save_form(self):
        vals = self._collect_form()
        p = next_numbered(documents_dir() / "Forms", self.form_name.split(" (")[0], ".html")
        try:
            p.write_text(forms.to_html(self.form_name, vals), encoding="utf-8")
            self.status_set("Form saved to Documents › UVLink › Forms")
        except OSError as e:
            self.status_set("Couldn't save: %s" % e, self.P["emerg"])

    def open_form(self):
        p = filedialog.askopenfilename(title="Open a saved form", initialdir=str(documents_dir() / "Forms"),
                                       filetypes=[("UVLink forms", "*.html")])
        if not p:
            return
        try:
            name, vals = forms.from_html(Path(p).read_text(encoding="utf-8"))
        except OSError:
            return
        if name in forms.FORMS:
            self.form_name, self.form_values = name, vals
            self.show_tab("Forms")
        else:
            self.status_set("That isn't a UVLink form.")

    def send_form(self):
        if not self.engine or not self.s.my_name:
            self.status_set("Finish setup first (Menu › Setup).", self.P["emerg"])
            return
        vals = self._collect_form()
        name = self.form_to.get()
        dst = dict(self.dests).get(name, protocol.ALL)
        meta = {"kind": "form", "form": self.form_name, "values": vals, "subject": self.form_name,
                "text": forms.to_text(self.form_name, vals)}
        o = self.engine.send_message(dst, name, meta, [])
        self.sent.append({"id": self.new_id(), "to": name, "title": o.title, "body": meta["text"], "files": [],
                          "mid": o.mid, "state": o.state, "emergency": False, "from": self.s.my_name,
                          "form": (self.form_name, vals)})
        self.persist()
        self.status_set("Sending form to %s…" % name)

    # ------------------------------------------------------------ popups
    def popup(self, key, title, text, actions, countdown_to=None):
        P = self.P
        if key in self.popups:
            try:
                self.popups[key].destroy()
            except Exception:
                pass
        # if a modal window (Setup, time on air) holds the mouse and keyboard, the pop-up must
        # take them over while it is open, or its buttons can't be clicked
        holder = None
        try:
            holder = self.grab_current()
        except Exception:
            holder = None
        d = ctk.CTkToplevel(self)
        d.title(title)
        d.configure(fg_color=P["bg"])
        d.attributes("-topmost", True)
        d.resizable(False, False)
        if holder is not None:
            try:
                d.transient(holder)
            except Exception:
                pass
        box = self.frame(d)
        box.pack(fill="both", expand=True, padx=12, pady=12)
        self.label(box, text, 15, wraplength=380, justify="left").pack(padx=18, pady=(16, 6))
        if countdown_to:
            cd = self.label(box, "", 14, True, color=P["accent"])
            cd.pack()

            def upd():
                if not d.winfo_exists():
                    return
                left = countdown_to - time.time()
                cd.configure(text=("Your turn in %s" % mmss(left)) if left > 0 else "Your turn is now")
                d.after(500, upd)
            upd()
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(pady=14)

        def wrap(fn):
            def go():
                try:
                    d.grab_release()
                except Exception:
                    pass
                d.destroy()
                self.popups.pop(key, None)
                if holder is not None:
                    try:
                        if holder.winfo_exists():
                            holder.grab_set()
                    except Exception:
                        pass
                if fn:
                    fn()
            return go
        for i, (label, fn) in enumerate(actions):
            self.button(row, label, wrap(fn), kind="accent" if i == 0 else "plain", width=140).pack(side="left", padx=6)
        self.popups[key] = d
        d.protocol("WM_DELETE_WINDOW", wrap(None))
        self._center(d)
        if holder is not None:
            tries = [0]

            def take():
                try:
                    if not d.winfo_exists():
                        return
                    holder.grab_release()
                    d.grab_set()
                    d.lift()
                    d.focus_force()
                except Exception:
                    tries[0] += 1
                    if tries[0] < 20:
                        self.after(150, take)
            self.after(150, take)
        return d

    def _center(self, d):
        """Put a small window in the middle of the main window, on screen."""
        try:
            d.update_idletasks()
            w, h = d.winfo_reqwidth(), d.winfo_reqheight()
            x = self.winfo_rootx() + (self.winfo_width() - w) // 2
            y = self.winfo_rooty() + (self.winfo_height() - h) // 3
            x = max(0, min(x, d.winfo_screenwidth() - w))
            y = max(0, min(y, d.winfo_screenheight() - h))
            d.geometry("+%d+%d" % (x, y))
        except Exception:
            pass

    def close_popup(self, key):
        d = self.popups.pop(key, None)
        if d is not None:
            try:
                d.destroy()
            except Exception:
                pass

    # ------------------------------------------------------------ events from the radio side
    def emit(self, kind, **kw):
        self.events.put((kind, kw))

    def ui(self, fn):
        """Run fn in the window's own thread. Background work must use this, never touch widgets
        (or call after()) itself: on Windows that can freeze the whole window."""
        self.events.put(("call", {"fn": fn}))

    def poll(self):
        try:
            for _ in range(200):
                kind, kw = self.events.get_nowait()
                self.handle(kind, kw)
        except queue.Empty:
            pass
        self.after(150, self.poll)

    def handle(self, kind, kw):
        P = self.P
        e = self.engine
        if kind == "call":
            try:
                kw["fn"]()
            except Exception as ex:
                self.status_set("Error: %s" % ex, P["emerg"])
            return
        if kind == "tx":
            if kw["on"]:
                self.txrx.configure(text="●  Transmitting", text_color=P["tx"])
                self.status_set(kw.get("label", "") + "…")
            else:
                self.txrx.configure(text="  Receiving", text_color=P["text"])
        elif kind == "heard":
            self._throttle("strip", self.refresh_strip, 1500)
            if self.tab == "Stations heard":
                self._throttle("heard", lambda: self.show_tab("Stations heard"))
        elif kind == "receiving":
            left = kw.get("left") or 0
            txt = "Receiving from %s" % kw["name"]
            if kw.get("title"):
                txt += " · %s" % kw["title"]
            txt += " · %d%%" % int(kw["frac"] * 100)
            if left > 5:
                txt += " · %s left" % about_time(left)
            self.set_progress(text=txt, frac=kw["frac"], who=kw["name"], key=kw["key"], kind="rx")
        elif kind == "sending":
            txt = "Sending to %s · %s · part %d of %d" % (kw["name"], kw["title"], kw["part"], kw["parts"])
            if kw["left"] > 5:
                txt += " · %s left" % about_time(kw["left"])
            self.set_progress(text=txt, frac=(kw["part"] - 1) / max(1, kw["parts"]), who=kw["name"],
                              key=("tx", kw["mid"]), kind="tx", parts=kw["parts"], part=kw["part"])
        elif kind == "need":
            self.set_progress(text="Asked %s for missing parts%s · waiting…" %
                              (kw["name"], (" of " + kw["title"]) if kw.get("title") else ""),
                              frac=None, who=kw["name"], key=kw["key"], kind="need")
        elif kind == "message":
            meta, files = kw["meta"], kw["files"]
            body = ""
            if meta.get("relayed_by"):
                body += "(relayed by %s)\n\n" % meta["relayed_by"]
            body += meta.get("text", "")
            if files:
                body += "\n\nAttached: " + ", ".join("%s (%.1f KB)" % (n, len(b) / 1024.0) for n, b in files)
            item = {"from": meta.get("from") or kw["name"], "src": kw["src"], "title": meta.get("subject") or (meta.get("text", "")[:40] or "Message"),
                    "body": body, "files": files, "emergency": kw.get("emergency"),
                    "signal": signal_word(kw.get("quality", 0)),
                    "form": (meta.get("form"), meta.get("values", {})) if meta.get("kind") == "form" else None}
            self.inbox = [i for i in self.inbox if not (i.get("incomplete") and i.get("key") == kw.get("key"))]
            self.add_inbox(item)
            self.clear_progress(kw.get("key"))
            self.status_set("Message from %s" % item["from"])
        elif kind == "incomplete":
            what = kw.get("title") or "transfer"
            body = ("Part of this transfer didn't come through.\nClick \"Ask for missing parts\" and "
                    "%s's station will send only what's missing." % kw["name"])
            if kw.get("no_answer"):
                body = ("No answer from %s.\nTheir station may need someone to click Resend, or it isn't hearing you.\n\n"
                        % kw["name"]) + body
            item = {"from": kw["name"], "src": None, "title": "Incomplete: %s (%d%% received)" % (what, int(kw["frac"] * 100)),
                    "body": body, "incomplete": True, "key": kw["key"], "signal": ""}
            self.inbox = [i for i in self.inbox if i.get("key") != kw["key"]]
            self.add_inbox(item)
            self.clear_progress(kw["key"])
            if kw.get("no_answer"):
                self.popup(("noanswer", kw["key"]), "No answer",
                           "No answer from %s.\nTheir station may need someone to click Resend,\nor it isn't hearing you." % kw["name"],
                           [("Ask again", lambda k=kw["key"]: self.engine and self.engine.request_missing(k)), ("OK", None)])
        elif kind == "outgoing":
            o = e.outgoing.get(kw["mid"]) if e else None
            if o and o.state in ("sent", "waiting", "delivered"):
                self.clear_progress(("tx", kw["mid"]))
            if o and o.state == "delivered":
                self.status_set("Delivered to %s: %s" % (o.dst_name, o.title))
            for it in self.sent:
                if o and it.get("mid") == o.mid and it.get("state") != o.state:
                    it["state"] = o.state
                    self.persist()
                    if self.tab == "Inbox" and self.box_view == "Sent":
                        self._throttle("sentview", lambda: self.show_tab("Inbox"))
            if self.tab == "Net / Roll call":
                self._throttle("net", lambda: self.show_tab("Net / Roll call"))
        elif kind == "popup":
            self.handle_popup(kw)
        elif kind == "popup_close":
            self.close_popup(("offer", kw["key"]))
        elif kind == "rollcall":
            if kw["state"] == "checkin":
                self.checkins.append((kw["who"], kw.get("quality", 0), "checked in"))
                self.status_set("%s checked in" % kw["who"])
            elif kw["state"] == "open":
                self.status_set("Roll call open for %s" % mmss(kw["seconds"]))
            elif kw["state"] == "closed":
                self.status_set("Roll call closed: %d checked in" % len(self.checkins))
            if self.tab == "Net / Roll call":
                self._throttle("net", lambda: self.show_tab("Net / Roll call"))
        elif kind == "pong":
            self.pongs.append((kw["who"], kw.get("heard_them", 0), "hears you (%s)" % signal_word(kw.get("heard_me", 0)).lower()))
            if self.tab == "Net / Roll call":
                self._throttle("net", lambda: self.show_tab("Net / Roll call"))
        elif kind == "getfile":
            st = kw["state"]
            if st == "asking":
                self.status_set("Asked for %s. Waiting for offers…" % kw["name"])
            elif st == "offer":
                self.status_set("%s has %s" % (kw["who"], kw["name"]))
            elif st == "picked":
                self.status_set("Getting %s…" % kw["name"])
            elif st == "none":
                self.popup(("none", kw["rid"]), "Get file", "No station offered %s." % kw["name"], [("OK", None)])
        elif kind == "relay":
            if not (e and e.network_on):
                meta = kw["meta"]
                item = {"from": meta.get("from", "?"), "src": None,
                        "title": "Relay request: to %s" % meta.get("final_name", "?"),
                        "body": "%s asked your station to pass this on to %s.\n\n%s" % (meta.get("from"), meta.get("final_name"), meta.get("text", "")),
                        "files": [], "relay": (meta, kw["files"]), "signal": ""}
                self.add_inbox(item)
        elif kind == "status":
            self.status_set(kw["text"])
        elif kind == "error":
            self.status_set(kw["text"], P["emerg"])

    def handle_popup(self, kw):
        e = self.engine
        w = kw["what"]
        if w == "checkin":
            self.popup(("checkin", kw["key"]), "Roll call", "%s is calling the roll." % kw["who"],
                       [("Check in", lambda k=kw["key"]: e.checkin(k)), ("Not now", None)])
        elif w == "ping":
            self.popup(("ping", kw["key"]), "Who hears me?", "%s is asking who hears them." % kw["who"],
                       [("Answer", lambda k=kw["key"]: e.answer_ping(k)), ("Not now", None)])
        elif w == "offer":
            self.popup(("offer", kw["key"]), "Get file", "%s wants %s." % (kw["who"], kw["file"]),
                       [("Offer", lambda k=kw["key"]: e.offer_clicked(k)), ("Not now", None)],
                       countdown_to=kw["start"])
        elif w == "pick":
            self.popup(("pick", kw["rid"]), "Get file", "%s has %s." % (kw["who"], kw["file"]),
                       [("Get from %s" % kw["who"], lambda r=kw["rid"], s=kw["src"]: e.pick(r, s)), ("Cancel", None)])
        elif w == "resend":
            self.popup(("resend", kw["mid"]), "Missing parts", "%s is missing parts of \"%s\"." % (kw["who"], kw["title"]),
                       [("Resend", lambda m=kw["mid"], r=kw["ranges"]: e.resend(m, r)), ("Not now", None)])

    def _throttle(self, key, fn, delay=800):
        attr = "_thr_" + key
        if getattr(self, attr, False):
            return
        setattr(self, attr, True)

        def run():
            setattr(self, attr, False)
            fn()
        self.after(delay, run)

    def status_set(self, text, color=None):
        try:
            self.status.configure(text=text, text_color=color or self.P["muted"])
        except Exception:
            pass

    # ------------------------------------------------------------ At station
    def _activity(self, event=None):
        if self.engine is not None:
            self.engine.bump_activity()
            self.warned_at_station = False

    def tick(self):
        self.update_station_badge()
        e = self.engine
        self._ticks = getattr(self, "_ticks", 0) + 1
        if self._ticks % 20 == 0:
            self.refresh_strip()
        x = self.xfer
        if x is not None and time.time() - x["t"] > (90 if x.get("kind") == "need" else 40):
            self.clear_progress()
        if e is not None and self.s["mode"] != "HAM":
            rem = e.at_station_remaining()
            if 0 < rem <= 120 and not self.warned_at_station:
                self.warned_at_station = True
                self.popup("atstation", "At station", "At station turns off in 2 minutes.",
                           [("I'm still here", self._activity)])
            if rem <= 0:
                self.close_popup("atstation")
        self.after(1000, self.tick)

    def toggle_network(self):
        if self.engine:
            self.engine.network_on = bool(self.net_switch.get())
            self.s["network_on"] = self.engine.network_on
            self.s.save()
            self.status_set("Network ON: UVLink sends, answers and relays file transfers automatically. "
                            "It does not mean you are on the air." if self.engine.network_on else
                            "Network OFF: nothing transmits unless you click.")
            self.update_station_badge()

    # ------------------------------------------------------------ radio
    def start_radio(self):
        self.stop_radio()
        s = self.s
        if not s["lan_test"]:
            self.check_digirig()
        ptt = audio.PTT(int(s["ptt_method"]), s["ptt_port"], int(s["cm108_gpio"]))
        if ptt.error:
            self.status_set("PTT: " + ptt.error, self.P["emerg"])
        self.audio = audio.AudioEngine(s["in_device"], s["out_device"], lan=bool(s["lan_test"]), ptt=ptt,
                                       level=float(s["out_level"]), on_error=lambda m: self.emit("error", text=m))
        self.engine = protocol.Engine(s, self.audio, self.emit)
        if self.kept_transfers:
            self.engine.import_state(self.kept_transfers)
        self.decoder = audio.Decoder(self.audio, self.engine.on_decoded)
        self.engine.decoder = self.decoder
        self.decoder.start()
        self.refresh_header()

    def check_digirig(self, background=True):
        """Find the Digirig's COM port by its USB ID and use it, so a changed COM number or a leftover
        VOX setting can't stop the radio from keying."""
        s = self.s
        port, cands = audio.find_digirig_port(s["in_device"])
        if not cands:
            return
        msgs = []
        if port is None and s["ptt_port"] in cands:
            port = s["ptt_port"]            # several Digirigs and it can't tell: keep the one chosen
        if port is None:
            port = cands[0]
            msgs.append("More than one Digirig found. Using %s; change it in Setup if needed." % port)
        if int(s["ptt_method"]) == 0 and looks_digirig(s["in_device"], s["out_device"]):
            s["ptt_method"] = 1
            msgs.append("Push-to-talk set to Serial port RTS.")
        if int(s["ptt_method"]) in (1, 2) and s["ptt_port"] != port:
            s["ptt_port"] = port
            msgs.insert(0, "Digirig found on %s." % port)
        if msgs:
            s.save()
            self.after(1500, lambda: self.status_set(" ".join(msgs), self.P["accent"]))

    def stop_radio(self):
        if self.decoder:
            self.decoder.running = False
        if self.engine:
            self.engine.close()
        if self.audio:
            self.audio.close()
        self.audio = self.engine = self.decoder = None

    def stop(self):
        if self.engine:
            self.engine.stop()
            self.status_set("Stopped.")

    def change_channel(self, v):
        if self.s["mode"] == "HAM":
            self.s["ham_freq"] = v.replace(" MHz", "")
        else:
            self.s["murs_channel"] = int(v.split()[1])
        self.s.save()
        self.refresh_header()

    def busy_transfer(self):
        e = self.engine
        if not e:
            return False
        if e.tx_active or e._txq:
            return True
        if any(o.state == "sending" for o in e.outgoing.values()):
            return True
        return any(not i.done and time.time() - i.last_rx < 30 for i in e.incoming.values())

    # ------------------------------------------------------------ menu
    def open_menu(self):
        m = tk.Menu(self, tearoff=0, bg=self.P["panel"], fg=self.P["text"], activebackground=self.P["accent"],
                    activeforeground=self.P["on_accent"], font=("TkDefaultFont", 13))
        m.add_command(label="Setup", command=self.open_setup)
        tm = tk.Menu(m, tearoff=0, bg=self.P["panel"], fg=self.P["text"], activebackground=self.P["accent"],
                     activeforeground=self.P["on_accent"], font=("TkDefaultFont", 13))
        for g in themes.GROUPS:
            tm.add_command(label=g, state="disabled")
            for n, v in themes.THEMES.items():
                if v[0] == g:
                    tm.add_command(label=("   ✓ " if n == self.s["theme"] else "      ") + n, command=lambda n=n: self.set_theme(n))
        m.add_cascade(label="Theme", menu=tm)
        m.add_command(label="Settings and limits", command=self.open_limits)
        m.add_command(label="Update", command=self.update_clicked)
        m.add_command(label="Open saved files folder", command=self.open_folder)
        m.add_separator()
        m.add_command(label="About UVLink", command=self.about)
        m.add_command(label="Quit", command=self.quit_app)
        x = self.menu_btn.winfo_rootx()
        y = self.menu_btn.winfo_rooty() + self.menu_btn.winfo_height()
        m.tk_popup(x, y)

    def set_theme(self, name):
        self.s["theme"] = name
        self.s.save()
        self.P = themes.palette(name)
        self.build()

    def open_folder(self):
        p = str(ensure_folders())
        try:
            if sys.platform.startswith("win"):
                os.startfile(p)
            elif sys.platform == "darwin":
                os.system('open "%s"' % p)
            else:
                os.system('xdg-open "%s"' % p)
        except Exception:
            pass

    def about(self):
        self.popup("about", "About UVLink",
                   "UVLink %s\n\nMessages, forms, photos and small files over MURS and 2 m / 70 cm FM radios.\n\n"
                   "Free software under the GNU GPL version 3. Copyright MRVDA.\ngithub.com/MRVDA/UVLink\n\n"
                   "UVLink keeps no logs. Your messages and files stay until you delete them." % __version__, [("OK", None)])

    def update_clicked(self):
        if self.busy_transfer():
            self.popup("upd", "Update", "Finish or stop the current transfer first.", [("OK", None)])
            return
        self.status_set("Checking for updates…")

        def show(*args):
            self.ui(lambda: (self.status_set(""), self.popup(*args)))
        if self.update_info:
            self.status_set("")
            self.popup("upd", "Update", "UVLink %s is ready.\nYour settings and messages will stay." % self.update_info["version"],
                       [("Update now", lambda i=self.update_info: self.do_update(i)), ("Not now", None)])
            return

        def work():
            try:
                info = updater.check()
            except Exception:
                show("upd", "Update", "Can't check for updates. No internet right now.", [("OK", None)])
                return
            if info is None:
                show("upd", "Update", "UVLink is up to date.", [("OK", None)])
            else:
                self.ui(lambda: self.status_set("") or self.popup("upd", "Update", "UVLink %s is ready.\nYour settings and saved messages will stay." % info["version"],
                                                 [("Update now", lambda: self.do_update(info)), ("Not now", None)]))
        threading.Thread(target=work, daemon=True).start()

    def auto_update_check(self):
        """At start and every 8 hours: look on GitHub (internet only, never the radio). Ask before installing."""
        self.after(8 * 3600 * 1000, self.auto_update_check)

        def work():
            try:
                info = updater.check()
            except Exception:
                return                      # no internet: say nothing, try again in 8 hours
            if info:
                self.ui(lambda: self.update_found(info))
        threading.Thread(target=work, daemon=True).start()

    def update_found(self, info):
        P = self.P
        self.update_info = info
        try:
            self.update_btn.configure(text="Update ready", fg_color=P["accent"], text_color=P["on_accent"])
        except Exception:
            pass
        if info["version"] in self.update_told:
            return
        self.update_told.add(info["version"])
        self.popup("upd", "Update", "UVLink %s is ready.\nYour settings and messages will stay." % info["version"],
                   [("Update now", lambda: self.do_update(info)), ("Later", None)])

    def do_update(self, info):
        if self.busy_transfer():
            self.popup("upd", "Update", "Finish or stop the current transfer first.", [("OK", None)])
            return
        self.status_set("Downloading UVLink %s…" % info["version"])

        def work():
            try:
                z = updater.download(info)
            except Exception as ex:
                msg = str(ex) if isinstance(ex, ValueError) else "The download didn't finish. Nothing was changed."
                self.ui(lambda: (self.status_set(""), self.popup("upd", "Update", msg, [("OK", None)])))
                return
            self.ui(lambda: self.persist(False))
            updater.launch_helper(z)
            self.ui(self.quit_app)
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ limits
    def open_limits(self):
        P = self.P
        d = ctk.CTkToplevel(self)
        d.title("Settings and limits")
        d.configure(fg_color=P["bg"])
        d.transient(self)
        box = self.frame(d)
        box.pack(fill="both", expand=True, padx=14, pady=14)
        rows = [("Largest file to send", "max_file_kb", ["5", "10", "15", "20", "30"], "KB"),
                ("Longest time per transfer", "max_minutes", ["2", "3", "5", "7", "10"], "minutes"),
                ("Fastest speed this radio can use", "max_speed", ["1", "2", "3"], "(1 = UV1, 3 = UV3)")]
        menus = {}
        for text, key, vals, unit in rows:
            r = ctk.CTkFrame(box, fg_color="transparent")
            r.pack(fill="x", padx=14, pady=6)
            self.label(r, text, 14, width=260, anchor="w").pack(side="left")
            om = self.option(r, vals, width=90)
            om.set(str(self.s[key]))
            om.pack(side="left", padx=8)
            self.label(r, unit, 13, color=P["muted"]).pack(side="left")
            menus[key] = om
        self.label(box, "These limits apply only to what you send. Receiving has no limits.", 13,
                   color=P["muted"]).pack(padx=14, pady=(8, 0))

        def save():
            for k, om in menus.items():
                self.s[k] = int(om.get())
            self.s.save()
            d.destroy()
        self.button(box, "Save", save, kind="accent").pack(pady=14)

    # ------------------------------------------------------------ setup wizard
    def open_setup(self):
        Setup(self)

    def quit_app(self):
        try:
            if getattr(self, "_persist_job", None):
                self.after_cancel(self._persist_job)
            self.persist(False)
        except Exception:
            pass
        try:
            self.stop_radio()
        finally:
            try:
                (settings_dir() / "running.pid").unlink()
            except OSError:
                pass
            self.destroy()


class Setup(ctk.CTkToplevel):
    STEPS = ["Your station", "Sound card", "Transmit (PTT)", "Audio level", "Channel"]

    def __init__(self, app):
        super().__init__(app)
        self.app, self.s, self.P = app, app.s, app.P
        self.title("UVLink setup")
        self.configure(fg_color=self.P["bg"])
        self.geometry("640x560")
        self.transient(app)
        self.step = 0
        self.vals = dict(self.s)
        app.stop_radio()                 # stop listening first: the device list must not reset a busy card
        self.ins, self.outs = audio.list_devices()
        self.finished = False
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.meter_job = None
        self.box = app.frame(self)
        self.box.pack(fill="both", expand=True, padx=14, pady=14)
        self.render()
        self.after(200, lambda: _safe_grab(self))

    def L(self, text, size=14, bold=False, color=None, **kw):
        return self.app.label(self.inner, text, size, bold, color, **kw)

    def render(self):
        a, P = self.app, self.P
        for w in self.box.winfo_children():
            w.destroy()
        a.label(self.box, "Step %d of %d · %s" % (self.step + 1, len(self.STEPS), self.STEPS[self.step]), 18, True).pack(padx=18, pady=(16, 8), anchor="w")
        self.inner = ctk.CTkFrame(self.box, fg_color="transparent")
        self.inner.pack(fill="both", expand=True, padx=18)
        getattr(self, "step%d" % self.step)()
        nav = ctk.CTkFrame(self.box, fg_color="transparent")
        nav.pack(fill="x", padx=18, pady=14)
        if self.step > 0:
            a.button(nav, "Back", lambda: self.go(-1)).pack(side="left")
        if self.step < len(self.STEPS) - 1:
            a.button(nav, "Next", lambda: self.go(1), kind="accent").pack(side="right")
        else:
            a.button(nav, "Finish", self.finish, kind="accent").pack(side="right")

    def go(self, d):
        self.collect()
        self.step += d
        self.render()

    def collect(self):
        for k, w in getattr(self, "fields", {}).items():
            v = w.get()
            self.vals[k] = v
        self.fields = {}

    def step0(self):
        a = self.app
        self.fields = {}
        self.L("Which radio service?").pack(anchor="w", pady=(4, 2))
        self.mode = a.option(self.inner, ["MURS (no license)", "HAM (licensed amateurs)"], self.mode_changed, width=280)
        self.mode.set("HAM (licensed amateurs)" if self.vals["mode"] == "HAM" else "MURS (no license)")
        self.mode.pack(anchor="w")
        self.name_area = ctk.CTkFrame(self.inner, fg_color="transparent")
        self.name_area.pack(fill="x", pady=10)
        self.mode_changed(self.mode.get())

    def mode_changed(self, v):
        a = self.app
        for w in self.name_area.winfo_children():
            w.destroy()
        ham = v.startswith("HAM")
        self.vals["mode"] = "HAM" if ham else "MURS"
        if ham:
            a.label(self.name_area, "Call sign", 14).pack(anchor="w")
            e = a.entry(self.name_area, "", 220)
            e.insert(0, self.vals.get("callsign", ""))
            e.pack(anchor="w")
            self.fields = {"callsign": e}
        else:
            a.label(self.name_area, "Station name (up to 10 letters, numbers or dashes, e.g. RED-3)", 14).pack(anchor="w")
            e = a.entry(self.name_area, "", 220)
            e.insert(0, self.vals.get("station_name", ""))
            e.pack(anchor="w")
            self.fields = {"station_name": e}
            a.label(self.name_area, "MURS mode needs a MURS-certified radio such as the BTech MURS-V2.\n"
                                    "UV-5Rs and other ham radios are not allowed on MURS channels.", 13,
                    color=self.P["emerg"], justify="left", wraplength=400).pack(anchor="w", pady=10)

    def step1(self):
        a, P = self.app, self.P
        self.L("Radio interface: receive (input)").pack(anchor="w", pady=(4, 2))
        i = a.option(self.inner, self.ins or ["(no sound cards found)"], width=420)
        if self.vals["in_device"] in self.ins:
            i.set(self.vals["in_device"])
        i.pack(anchor="w")
        self.L("Radio interface: transmit (output)").pack(anchor="w", pady=(12, 2))
        o = a.option(self.inner, self.outs or ["(no sound cards found)"], width=420)
        if self.vals["out_device"] in self.outs:
            o.set(self.vals["out_device"])
        o.pack(anchor="w")
        lan = ctk.CTkCheckBox(self.inner, text="LAN test: no radio, send the audio to another UVLink computer on my home network",
                              text_color=P["text"], fg_color=P["accent"], hover_color=P["accent2"], border_color=P["muted"],
                              font=a.font(13))
        if self.vals["lan_test"]:
            lan.select()
        lan.pack(anchor="w", pady=16)
        self.fields = {"in_device": i, "out_device": o, "lan_test": lan}

    def step2(self):
        a = self.app
        ports = audio.list_serial_ports() or ["(none found)"]
        found, cands = audio.find_digirig_port(str(self.vals.get("in_device", "")))
        found = found or (cands[0] if cands else None)
        digirig = next((x for x in ports if audio.port_name(x) == found), None) if found else None
        method = self.vals["ptt_method"]
        if isinstance(method, str):
            method = audio.PTT.METHODS.index(method) if method in audio.PTT.METHODS else 0
        if digirig and int(method) == 0:
            method = 1                       # a Digirig keys the radio with RTS on its serial port
        self.L("How does the computer key the radio?").pack(anchor="w", pady=(4, 2))
        m = a.option(self.inner, audio.PTT.METHODS, width=360)
        m.set(audio.PTT.METHODS[int(method)])
        m.pack(anchor="w")
        self.L("Serial port (for RTS / DTR)").pack(anchor="w", pady=(12, 2))
        p = a.option(self.inner, ports, width=420)
        cur = next((x for x in ports if audio.port_name(x) == self.vals["ptt_port"]), None)
        if digirig and (cur is None or audio.port_name(cur) not in cands):
            cur = digirig                    # the saved port isn't a Digirig (or is gone): use the Digirig
        if cur:
            p.set(cur)
        p.pack(anchor="w")
        self.L("Digirig: choose \"Serial port RTS\" and the Silicon Labs CP210x port.\n"
               "Turn the radio's own VOX off when using a serial or USB PTT cable.", 13,
               color=self.P["muted"], justify="left").pack(anchor="w", pady=10)
        self.test_msg = self.L("", 13, color=self.P["accent"])
        a.button(self.inner, "Test transmit (2 seconds)", self.test_tx, width=220).pack(anchor="w", pady=6)
        self.test_msg.pack(anchor="w")
        self.fields = {"ptt_method": m, "ptt_port": p}

    def _apply_temp(self):
        self.collect_keep()
        vals = self._clean(dict(self.vals))
        for k, v in vals.items():
            self.s[k] = v
        self.app.start_radio()

    def collect_keep(self):
        for k, w in getattr(self, "fields", {}).items():
            self.vals[k] = w.get()

    def test_tx(self):
        self._apply_temp()
        self.test_msg.configure(text="Transmitting a test tone… watch the radio's transmit light.")

        def run():
            ok = self.app.audio.play_test_tone(2.0) if self.app.audio else False
            self.app.ui(lambda: self.test_msg.configure(text="Done. Did the radio transmit?" if ok else "The test didn't play."))
        threading.Thread(target=run, daemon=True).start()

    def step3(self):
        a, P = self.app, self.P
        self.L("UVLink sets the audio level by itself while you use it: stations that answer you\n"
               "report how loud you sound, and UVLink adjusts in small steps. It also learns what a\n"
               "quiet channel sounds like. Starting level:", 13, justify="left").pack(anchor="w", pady=(4, 8))
        sl = ctk.CTkSlider(self.inner, from_=0.2, to=0.9, number_of_steps=14, progress_color=P["accent"],
                           button_color=P["accent2"], button_hover_color=P["accent"], fg_color=P["panel2"], width=360,
                           command=lambda v: self.lvl_lbl.configure(text="%d%%" % round(v * 100)))
        sl.set(min(0.9, max(0.2, float(self.vals["out_level"]))))
        sl.pack(anchor="w")
        self.lvl_lbl = self.L("%d%%" % round(sl.get() * 100), 14, True, color=P["accent"])
        self.lvl_lbl.pack(anchor="w", pady=(2, 0))
        self.fields = {"out_level": sl}
        self.L("Keep the radio's squelch closed (normal). Receive level:", 13).pack(anchor="w", pady=(18, 2))
        self.meter = ctk.CTkProgressBar(self.inner, progress_color=P["accent"], fg_color=P["panel2"], width=360)
        self.meter.set(0)
        self.meter.pack(anchor="w")
        self.test_msg = self.L("", 13, color=P["accent"])
        self.test_msg.pack(anchor="w")
        if self.app.audio is None:
            self._apply_temp()
        self.meter_loop()

    def meter_loop(self):
        try:
            if self.step == 3 and self.winfo_exists():
                lv = self.app.audio.recent_level(0.3) if self.app.audio else 0
                self.meter.set(min(1.0, lv * 5))
                self.after(200, self.meter_loop)
        except Exception:
            pass

    def step4(self):
        a, P = self.app, self.P
        if self.vals["mode"] == "HAM":
            self.L("Your frequencies (MHz), separated by commas.\n2 m: 144.1–148 · 70 cm: 420–450. Use your local band plan's data frequencies.",
                   13, justify="left").pack(anchor="w", pady=(4, 6))
            e = a.entry(self.inner, "", 400)
            e.insert(0, ", ".join(self.vals["ham_freqs"]))
            e.pack(anchor="w")
            self.fields = {"ham_freqs": e}
        else:
            vals = ["Channel %d · %s MHz" % (c, f) for c, f in MURS_CHANNELS.items()]
            self.L("Home channel (4 and 5 are best for data)").pack(anchor="w", pady=(4, 2))
            m = a.option(self.inner, vals, width=260)
            m.set(vals[int(self.vals["murs_channel"]) - 1])
            m.pack(anchor="w")
            self.fields = {"murs_channel": m}
        self.L("Theme", 14).pack(anchor="w", pady=(16, 2))
        t = a.option(self.inner, list(themes.THEMES), width=260)
        t.set(self.vals["theme"])
        t.pack(anchor="w")
        self.fields["theme"] = t

    def _clean(self, v):
        if isinstance(v.get("ptt_method"), str) and v["ptt_method"] in audio.PTT.METHODS:
            v["ptt_method"] = audio.PTT.METHODS.index(v["ptt_method"])
        if isinstance(v.get("murs_channel"), str) and v["murs_channel"].startswith("Channel"):
            v["murs_channel"] = int(v["murs_channel"].split()[1])
        if isinstance(v.get("ham_freqs"), str):
            fs = []
            for x in v["ham_freqs"].replace(";", ",").split(","):
                x = x.strip()
                try:
                    float(x)
                    fs.append(x)
                except ValueError:
                    pass
            v["ham_freqs"] = fs or ["145.050"]
            if v.get("ham_freq") not in v["ham_freqs"]:
                v["ham_freq"] = v["ham_freqs"][0]
        if "lan_test" in v:
            v["lan_test"] = bool(v["lan_test"]) if not isinstance(v["lan_test"], int) else bool(v["lan_test"])
        if isinstance(v.get("out_level"), (float, int)):
            v["out_level"] = round(float(v["out_level"]), 2)
        for k in ("in_device", "out_device", "ptt_port"):
            if str(v.get(k, "")).startswith("("):
                v[k] = ""
        if v.get("ptt_port"):
            v["ptt_port"] = audio.port_name(v["ptt_port"])
        if isinstance(v.get("station_name"), str):
            v["station_name"] = "".join(c for c in v["station_name"].strip() if c.isalnum() or c == "-")[:10]
        if isinstance(v.get("callsign"), str):
            v["callsign"] = v["callsign"].strip().upper()[:10]
        return v

    def cancel(self):
        """Closing Setup with the X keeps what was set, the same as Finish."""
        if self.finished:
            self.destroy()
            return
        try:
            self.finish()
        except Exception:
            self.destroy()
            self.app.start_radio()

    def finish(self):
        self.finished = True
        self.collect()
        v = self._clean(dict(self.vals))
        theme_changed = v.get("theme") != self.s["theme"]
        for k in self.s:
            if k in v:
                self.s[k] = v[k]
        self.s["setup_done"] = True
        self.s.save()
        self.destroy()
        if theme_changed:
            self.app.P = themes.palette(self.s["theme"])
            self.app.build()
        self.app.start_radio()


_LOCK = None


def single_instance():
    """Only one UVLink at a time. Uses a local network port as the lock, so the lock is freed
    even if UVLink is closed with Task Manager (a left-over file can't block the next start)."""
    global _LOCK
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform.startswith("win") and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", 47791))
        sock.listen(1)
    except OSError:
        sock.close()
        return False
    _LOCK = sock
    try:
        p = settings_dir() / "running.pid"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(str(os.getpid()))
    except OSError:
        pass
    return True


def main():
    if not single_instance():
        r = tk.Tk()
        r.withdraw()
        from tkinter import messagebox
        messagebox.showinfo("UVLink", "UVLink is already open.")
        r.destroy()
        return
    app = App()
    app.mainloop()
