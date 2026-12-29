# UVLink - Copyright (C) 2026 MRVDA (github.com/MRVDA/UVLink)
#
# This program is free software: you can redistribute it and/or modify it under the
# terms of the GNU General Public License as published by the Free Software Foundation,
# either version 3 of the License, or (at your option) any later version.
# This program is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE. See the GNU General Public License (LICENSE file) for details.
"""
UVLink protocol: who sends what, and when.

Rules built in (not settings):
  * MURS mode: nothing transmits unless the operator clicked, except while "At station" is on.
    At station is on for 7 minutes after the operator's last activity in UVLink, or 7 minutes
    after a transfer the operator started has finished, whichever is later. Automatic answers
    never extend it. While it is on, UVLink may: send files this station created when asked,
    resend missing parts of its own files, offer in a Get file turn, ask for missing parts of a
    file it is receiving, and say "got it". It never relays in MURS mode.
  * HAM mode: Network ON (operator's switch, always OFF at start) lets UVLink send, answer and
    relay file transfers automatically. With Network OFF it works like MURS mode.
  * Roll call check-ins are always a click.
  * Listen before talk; a random 1-4 s wait after the channel clears (EMERGENCY: 0.3-0.8 s).
  * One sender at a time (FM capture): Get file takes the file from one station.
  * Nothing is written to disk. Stations heard and transfers live in memory only.

Turn-taking for Get file, roll call and "Who hears me?" follows the directed-turn idea from
HFLink 1.9.11: the asking station names the stations it hears best, best first, and every
answer has its own time slot counted from the end of the question, plus open slots spread by
a hash for stations it didn't name. No roster is used.
"""

import heapq
import itertools
import json
import random
import threading
import time
import zlib

from . import modem

VERSION_BYTE = 1
SVC_MURS, SVC_HAM = 0, 1
ALL = 0xFFFFFFFF

DATA, NEED, DONE, ROLLCALL, CHECKIN, ROLLACK, PING, PONG, GETREQ, OFFER, PICK = range(1, 12)
REPLY_TYPES = (NEED, DONE, CHECKIN, PONG, OFFER)     # these carry a "how you sound" report
F_EMERG, F_LAST = 1, 2

CHUNK = {1: 880, 2: 1880, 3: 3480}          # file bytes per transmission at each speed
BURST_GAP = 1.5                              # listen gap between bursts of one transfer
AT_STATION_SECONDS = 7 * 60                  # fixed: not a setting
SLOT_ROLL = 2.5
SLOT_PING = 2.5


def code_of(sid):
    return (sid & 0xFFFF) or 1


def h32(text):
    return zlib.crc32(text.encode("utf-8", "replace"))


def pack_header(ftype, svc, src, dst, sess, aux, name, plen, mode, flags):
    h = bytearray(32)
    h[0] = 0xA5
    h[1] = (VERSION_BYTE << 4) | (svc & 0x0F)
    h[2] = ftype
    h[3] = ((mode if plen else 0) << 4) | (flags & 0x0F)
    h[4:8] = (src & 0xFFFFFFFF).to_bytes(4, "big")
    h[8:12] = (dst & 0xFFFFFFFF).to_bytes(4, "big")
    h[12:14] = (sess & 0xFFFF).to_bytes(2, "big")
    h[14:16] = (aux & 0xFFFF).to_bytes(2, "big")
    h[16:18] = plen.to_bytes(2, "big")
    h[18:28] = name.encode("ascii", "replace")[:10].ljust(10, b" ")
    h[28:32] = zlib.crc32(bytes(h[:28])).to_bytes(4, "big")
    return bytes(h)


class Frame:
    __slots__ = ("ftype", "svc", "src", "dst", "sess", "aux", "name", "payload", "mode", "flags",
                 "quality", "end_time")

    def __init__(self, ftype, src=0, dst=ALL, sess=0, aux=0, name="", payload=b"", mode=1, flags=0, svc=0):
        self.ftype, self.src, self.dst, self.sess, self.aux = ftype, src, dst, sess, aux
        self.name, self.payload, self.mode, self.flags, self.svc = name, payload, mode, flags, svc
        self.quality, self.end_time = 0, 0.0

    @staticmethod
    def from_decoded(d):
        h = d.header
        if zlib.crc32(h[:28]).to_bytes(4, "big") != h[28:32]:
            return None
        f = Frame(h[2], int.from_bytes(h[4:8], "big"), int.from_bytes(h[8:12], "big"),
                  int.from_bytes(h[12:14], "big"), int.from_bytes(h[14:16], "big"),
                  h[18:28].decode("ascii", "replace").strip(), d.payload, d.mode or 1, h[3] & 0x0F, h[1] & 0x0F)
        f.quality = d.quality
        return f

    def header(self):
        return pack_header(self.ftype, self.svc, self.src, self.dst, self.sess, self.aux, self.name,
                           len(self.payload), self.mode, self.flags)


# ---------------------------------------------------------------- application messages

def encode_message(meta, attachments):
    """meta: dict (kind, subject, text, from, to, ...). attachments: list of (name, bytes)."""
    meta = dict(meta)
    meta["files"] = [{"name": n, "size": len(b)} for n, b in attachments]
    raw = json.dumps(meta, separators=(",", ":")).encode("utf-8") + b"\n" + b"".join(b for _, b in attachments)
    z = zlib.compress(raw, 9)
    return (b"\x01" + z) if len(z) < len(raw) else (b"\x00" + raw)


def decode_message(blob):
    try:
        raw = zlib.decompress(blob[1:]) if blob[:1] == b"\x01" else blob[1:]
        head, _, rest = raw.partition(b"\n")
        meta = json.loads(head.decode("utf-8"))
        files, pos = [], 0
        for f in meta.get("files", []):
            n = int(f["size"])
            files.append((str(f["name"]), rest[pos:pos + n]))
            pos += n
        return meta, files
    except Exception:
        return None, []


# ---------------------------------------------------------------- bookkeeping (memory only)

class Heard:
    __slots__ = ("sid", "name", "svc", "q", "qmode", "last", "count", "lvl")

    def __init__(self, sid):
        self.sid, self.name, self.svc = sid, "", 0
        self.q, self.qmode, self.last, self.count = 0, {}, 0.0, 0
        self.lvl = 0.0


class Outgoing:
    def __init__(self, mid, dst, dst_name, blob, own, mode, title, has_files, operator_started, emergency):
        self.mid, self.dst, self.dst_name, self.blob = mid, dst, dst_name, blob
        self.own, self.mode, self.title, self.has_files = own, mode, title, has_files
        self.operator_started, self.emergency = operator_started, emergency
        self.crc = zlib.crc32(blob)
        self.state = "queued"
        self.delivered = set()
        self.pending_need = []
        self.need_timer = False


class Incoming:
    def __init__(self, src, mid, total, crc, name):
        self.src, self.mid, self.total, self.crc, self.name = src, mid, total, crc, name
        self.buf = bytearray(total)
        self.have = bytearray(total)
        self.last_rx = time.time()
        self.got_last = False
        self.done = False
        self.needs_sent = 0
        self.reported = False
        self.quality = 0
        self.mode = 1
        self.emergency = False
        self.title = ""
        self.answered = True             # got data since our last request for missing parts
        self.dst_all = False

    def add(self, off, data):
        n = min(len(data), self.total - off)
        if off < 0 or n <= 0:
            return
        self.buf[off:off + n] = data[:n]
        self.have[off:off + n] = b"\x01" * n
        self.last_rx = time.time()

    def complete(self):
        return self.have.count(0) == 0

    def missing(self, max_ranges=40):
        out, i, T = [], 0, self.total
        hv = self.have
        while i < T and len(out) < max_ranges:
            j = hv.find(0, i)
            if j < 0:
                break
            k = hv.find(1, j)
            if k < 0:
                k = T
            out.append((j, k - j))
            i = k
        return out

    def fraction(self):
        return 1.0 - self.have.count(0) / max(1, self.total)


class TxItem:
    def __init__(self, frames, prio=5, slot=False, on_sent=None, cont_gap=BURST_GAP, label=""):
        self.frames, self.prio, self.slot, self.on_sent = frames, prio, slot, on_sent
        self.cont_gap, self.label = cont_gap, label
        self.mid = None


# ---------------------------------------------------------------- engine

class Engine:
    def __init__(self, settings, audio, emit):
        self.s = settings
        self.audio = audio
        self.emit = emit                 # emit(kind, **data) -> GUI (called from worker threads)
        self.network_on = bool(settings.get("network_on", False))   # HAM only; remembered
        self.last_activity = 0.0
        self.op_transfer_end = 0.0
        self.heard = {}
        self.outgoing = {}
        self.incoming = {}
        self.holdings = {}               # lower-case file name -> (bytes, own)
        self.getreqs = {}                # my requests
        self.offers_pending = {}         # requests I may answer
        self.rollcalls = {}              # roll calls I'm running
        self.heard_rollcalls = {}
        self.pings = {}
        self.penalty = {}
        self.last_file_end = 0.0
        self._seq = itertools.count()
        self._sched = []
        self._sched_cv = threading.Condition()
        self._txq = []
        self._tx_cv = threading.Condition()
        self.tx_active = False
        self.running = True
        self.decoder = None
        self.level_reports = {}          # station -> (time, flag) about how loud we sound to them
        self.last_level_step = 0.0
        self.quiet_samples = []          # receive level while nothing is on the channel (memory only)
        threading.Thread(target=self._sched_loop, daemon=True).start()
        threading.Thread(target=self._tx_loop, daemon=True).start()
        self.after(2.0, self._tick)

    # ---- identity
    @property
    def my_id(self):
        return int(self.s["station_id"])

    @property
    def svc(self):
        return SVC_HAM if self.s["mode"] == "HAM" else SVC_MURS

    @property
    def my_name(self):
        return self.s.my_name

    def frame(self, ftype, dst=ALL, sess=0, aux=0, payload=b"", mode=1, flags=0):
        if ftype in REPLY_TYPES and dst != ALL and not aux:
            aux = self.report_for(dst)
        return Frame(ftype, self.my_id, dst, sess, aux, self.my_name, payload, mode, flags, 0)   # mode is not sent

    # ---- automatic audio level
    def report_for(self, sid):
        """How the station we're answering sounds to us: (quality + 1) << 8 | loudness flag.
        Flag: 0 unknown, 1 quieter than the others we hear, 2 about the same, 3 louder."""
        h = self.heard.get(sid)
        if h is None:
            return 0
        now = time.time()
        others = sorted(o.lvl for o in self.heard.values()
                        if o.sid != sid and o.lvl > 0 and now - o.last < 1800)
        flag = 0
        if len(others) >= 2 and h.lvl > 0:
            med = others[len(others) // 2]
            r = h.lvl / med if med > 0 else 1.0
            flag = 3 if r > 1.6 else (1 if r < 0.6 else 2)
        return ((min(100, max(0, h.q)) + 1) << 8) | flag

    def _got_report(self, f):
        flag = f.aux & 0xFF
        if not flag:
            return
        now = time.time()
        self.level_reports[f.src] = (now, flag)
        recent = [fl for t, fl in self.level_reports.values() if now - t < 600]
        loud, quiet = recent.count(3), recent.count(1)
        if now - self.last_level_step < 90:
            return
        lv = float(self.s["out_level"])
        new = lv
        if loud >= 2 and loud > quiet:
            new = max(0.20, round(lv - 0.05, 2))
        elif quiet >= 2 and quiet > loud:
            new = min(0.90, round(lv + 0.05, 2))
        if new != lv:
            self.s["out_level"] = new
            self.s.save()
            self.audio.level = new
            self.last_level_step = now
            self.level_reports = {}
            self.emit("status", text="Audio level adjusted to %d%%" % round(new * 100))

    # ---- At station / Network ON
    def bump_activity(self):
        self.last_activity = time.time()

    def at_station_remaining(self):
        ref = max(self.last_activity, self.op_transfer_end)
        if ref <= 0:
            return 0.0
        return max(0.0, AT_STATION_SECONDS - (time.time() - ref))

    def at_station(self):
        return self.at_station_remaining() > 0

    def auto_ok(self, own=True):
        if self.svc == SVC_HAM:
            return bool(self.network_on)          # HAM: Network ON, or a click. No At station.
        return own and self.at_station()

    # ---- scheduler
    def after(self, delay, fn, *a):
        with self._sched_cv:
            heapq.heappush(self._sched, (time.time() + delay, next(self._seq), fn, a))
            self._sched_cv.notify()

    def at(self, t, fn, *a):
        self.after(max(0.0, t - time.time()), fn, *a)

    def _sched_loop(self):
        while self.running:
            with self._sched_cv:
                while self.running and (not self._sched or self._sched[0][0] > time.time()):
                    wait = (self._sched[0][0] - time.time()) if self._sched else 1.0
                    self._sched_cv.wait(max(0.01, min(wait, 1.0)))
                if not self.running:
                    return
                _, _, fn, a = heapq.heappop(self._sched)
            try:
                fn(*a)
            except Exception as e:
                self.emit("error", text="Internal error: %s" % e)

    # ---- transmit queue
    def queue(self, item):
        with self._tx_cv:
            heapq.heappush(self._txq, (item.prio, next(self._seq), item))
            self._tx_cv.notify()

    def busy_threshold(self):
        """Learned from what an empty channel sounds like on this radio (no button needed)."""
        if len(self.quiet_samples) >= 10:
            q = sorted(self.quiet_samples)[len(self.quiet_samples) // 10]
            return max(0.006, q * 2.5)
        return float(self.s["busy_level"])

    def channel_busy(self):
        if self.decoder is not None and self.decoder.busy():
            return True
        return self.audio.recent_level(0.3) > self.busy_threshold()

    def _wait_clear(self, max_wait=None):
        t0 = time.time()
        while self.running and self.channel_busy():
            if max_wait is not None and time.time() - t0 > max_wait:
                return False
            time.sleep(0.1)
        return True

    def _tx_loop(self):
        while self.running:
            with self._tx_cv:
                while self.running and not self._txq:
                    self._tx_cv.wait(1.0)
                if not self.running:
                    return
                _, _, item = heapq.heappop(self._txq)
            try:
                self._send_item(item)
            except Exception as e:
                self.emit("error", text="Transmit error: %s" % e)

    def _send_item(self, item):
        emerg = item.prio == 0
        if item.slot:
            if not self._wait_clear(max_wait=1.5):
                return                    # our slot is taken: skip quietly
        else:
            while True:
                self._wait_clear()
                time.sleep(random.uniform(0.3, 0.8) if emerg else random.uniform(1.0, 4.0))
                if not self.channel_busy():
                    break
        for i, fr in enumerate(item.frames):
            if i:
                time.sleep(item.cont_gap)
                self._wait_clear()
            if item.mid is not None:
                o = self.outgoing.get(item.mid)
                if o is not None:
                    left = sum(self.frame_seconds(f2) for f2 in item.frames[i:]) + BURST_GAP * (len(item.frames) - i - 1)
                    self.emit("sending", mid=item.mid, part=i + 1, parts=len(item.frames), left=left,
                              name=o.dst_name, title=o.title)
            audio = modem.build_transmission(fr.header(), fr.payload, fr.mode, float(self.s["tx_lead"]))
            self.tx_active = True
            self.emit("tx", on=True, label=item.label)
            ok = self.audio.transmit(audio)
            self.tx_active = False
            self.emit("tx", on=False, label=item.label)
            if not ok:
                self.emit("status", text="Stopped.")
                return
        if item.on_sent:
            item.on_sent(time.time() - 0.2)

    def stop(self):
        """STOP button: stop transmitting now and drop everything waiting to go out."""
        with self._tx_cv:
            self._txq.clear()
        self.audio.stop_tx.set()

    # ---- speed choice
    def speed_for(self, dst):
        cap = max(1, min(3, int(self.s["max_speed"])))
        if dst == ALL:
            recent = [h for h in self.heard.values() if time.time() - h.last < 600]
            if not recent:
                return 1
            return min(self._speed_one(h, cap) for h in recent)
        h = self.heard.get(dst)
        if h is None:
            return 1
        return self._speed_one(h, cap)

    def _speed_one(self, h, cap):
        q1, q2, q3 = h.qmode.get(1), h.qmode.get(2), h.qmode.get(3)
        if q3 is not None:
            m = 3 if q3 >= 45 else (2 if q3 >= 20 else 1)
        elif q2 is not None:
            m = 3 if q2 >= 70 else (2 if q2 >= 35 else 1)
        elif q1 is not None:
            m = 2 if q1 >= 80 else 1
        else:
            m = 1
        m -= self.penalty.get(h.sid, 0)
        return max(1, min(cap, m))

    def frame_seconds(self, fr):
        return modem.airtime(len(fr.payload), fr.mode, float(self.s["tx_lead"]))

    def seconds_for(self, nbytes, mode):
        """Rough time on the air for nbytes more at this speed."""
        if nbytes <= 0:
            return 0.0
        C = CHUNK[mode]
        n = -(-nbytes // C)
        return n * (modem.airtime(C + 40, mode, float(self.s["tx_lead"])) + BURST_GAP)

    def estimate(self, nbytes, dst):
        """Seconds on the air (plus gaps) to send nbytes to dst."""
        mode = self.speed_for(dst)
        lead = float(self.s["tx_lead"])
        n = max(1, -(-nbytes // CHUNK[mode]))
        t = 0.0
        left = nbytes
        for _ in range(n):
            c = min(CHUNK[mode], left)
            left -= c
            t += modem.airtime(c + 12, mode, lead)
        return t + (n - 1) * BURST_GAP + 2.5, mode

    # ---- receive
    def on_decoded(self, d, end_time):
        f = Frame.from_decoded(d)
        if f is None or f.src == self.my_id:
            return
        f.end_time = end_time
        h = self.heard.get(f.src) or Heard(f.src)
        h.name, h.svc, h.last = f.name, f.svc, time.time()
        h.count += 1
        h.q = f.quality
        h.qmode[d.mode or 1] = f.quality
        if getattr(d, "level", 0):
            h.lvl = d.level if h.lvl <= 0 else 0.7 * h.lvl + 0.3 * d.level
        self.heard[f.src] = h
        if f.dst == self.my_id and f.ftype in REPLY_TYPES and f.aux:
            self._got_report(f)
        self.emit("heard")
        if f.dst not in (ALL, self.my_id):
            if f.ftype in (OFFER, PICK):
                self._overheard_offer(f)
            return
        fn = {DATA: self._rx_data, NEED: self._rx_need, DONE: self._rx_done, ROLLCALL: self._rx_rollcall,
              CHECKIN: self._rx_checkin, ROLLACK: self._rx_rollack, PING: self._rx_ping, PONG: self._rx_pong,
              GETREQ: self._rx_getreq, OFFER: self._rx_offer, PICK: self._rx_pick}.get(f.ftype)
        if fn:
            fn(f)

    def heard_list(self):
        return sorted(self.heard.values(), key=lambda h: -h.last)

    def best_heard(self, n=6, max_age=7200):
        now = time.time()
        c = [h for h in self.heard.values() if now - h.last < max_age]
        c.sort(key=lambda h: -h.q)
        return c[:n]

    # ================================================================ messages and files

    def new_mid(self):
        while True:
            m = random.randrange(1, 0xFFFF)
            if m not in self.outgoing:
                return m

    def send_message(self, dst, dst_name, meta, attachments, emergency=False, operator=True, own=True, via=None):
        meta = dict(meta)
        meta.setdefault("from", self.my_name)
        meta.setdefault("to", dst_name)
        if via is not None and self.svc == SVC_HAM:
            meta["final_id"], meta["final_name"] = dst, dst_name
            dst, dst_name = via, self.heard[via].name if via in self.heard else "?"
        blob = encode_message(meta, attachments)
        mode = self.speed_for(dst)
        title = meta.get("subject") or (meta.get("text", "")[:40]) or (attachments[0][0] if attachments else "message")
        o = Outgoing(self.new_mid(), dst, dst_name, blob, own, mode, title, bool(attachments), operator, emergency)
        self.outgoing[o.mid] = o
        if own:
            for n, b in attachments:
                self.holdings[n.lower()] = (b, True)
        self._queue_ranges(o, [(0, len(blob))])
        self.emit("outgoing", mid=o.mid)
        return o

    def _queue_ranges(self, o, ranges):
        frames = []
        cs = CHUNK[o.mode]
        pieces = []
        for off, ln in ranges:
            p = off
            while p < off + ln:
                c = min(cs, off + ln - p)
                pieces.append((p, c))
                p += c
        tb = (o.title or "")[:24].encode("utf-8", "ignore")[:24]
        for i, (p, c) in enumerate(pieces):
            payload = (len(o.blob).to_bytes(4, "big") + o.crc.to_bytes(4, "big") + p.to_bytes(4, "big") +
                       bytes([len(tb)]) + tb + o.blob[p:p + c])
            flags = (F_EMERG if o.emergency else 0) | (F_LAST if i == len(pieces) - 1 else 0)
            frames.append(self.frame(DATA, o.dst, o.mid, 0, payload, o.mode, flags))
        o.state = "sending"

        def sent(t_end, o=o):
            o.state = "sent" if o.dst == ALL else "waiting"
            if o.operator_started:
                self.op_transfer_end = time.time()
            if o.has_files and o.own:
                self.last_file_end = time.time()
            self.emit("outgoing", mid=o.mid)

        it = TxItem(frames, 0 if o.emergency else 5, on_sent=sent, label="Sending " + o.title)
        it.mid = o.mid
        self.queue(it)

    def resend(self, mid, ranges):
        o = self.outgoing.get(mid)
        if o:
            self._queue_ranges(o, ranges)

    def _rx_data(self, f):
        p = f.payload
        if len(p) < 12:
            return
        total = int.from_bytes(p[0:4], "big")
        crc = int.from_bytes(p[4:8], "big")
        off = int.from_bytes(p[8:12], "big")
        tl = p[12] if len(p) > 12 else 0
        title = bytes(p[13:13 + tl]).decode("utf-8", "replace")
        data = p[13 + tl:]
        key = (f.src, f.sess)
        inc = self.incoming.get(key)
        if inc is None or inc.crc != crc or inc.total != total:
            if inc is not None and inc.done and inc.crc == crc:
                return
            inc = Incoming(f.src, f.sess, total, crc, f.name)
            self.incoming[key] = inc
        if inc.done:
            return
        inc.add(off, data)
        inc.title = title or inc.title
        inc.answered = True
        inc.quality, inc.mode = f.quality, f.mode
        inc.emergency = inc.emergency or bool(f.flags & F_EMERG)
        inc.dst_all = f.dst == ALL
        if f.flags & F_LAST:
            inc.got_last = True
        left = self.seconds_for(inc.have.count(0), inc.mode) if not inc.got_last else 0.0
        if inc.needs_sent and inc.got_last:
            left = self.seconds_for(inc.have.count(0), inc.mode)
        self.emit("receiving", key=key, frac=inc.fraction(), name=f.name, title=inc.title, left=left)
        if inc.complete():
            self._finish_incoming(inc)

    def _finish_incoming(self, inc):
        if zlib.crc32(bytes(inc.buf)) != inc.crc:
            inc.have = bytearray(inc.total)        # damaged: start again
            return
        inc.done = True
        meta, files = decode_message(bytes(inc.buf))
        if meta is None:
            return
        for n, b in files:
            self.holdings.setdefault(n.lower(), (b, False))
        if self.auto_ok(own=True) and not getattr(inc, "dst_all", False):
            self.queue(TxItem([self.frame(DONE, inc.src, inc.mid, 0, inc.crc.to_bytes(4, "big"))], label="Got it"))
        final = meta.get("final_id")
        if final is not None and int(final) != self.my_id and self.svc == SVC_HAM:
            self.emit("relay", meta=meta, files=files, src=inc.src)
            if self.network_on:
                self.forward(meta, files)
            return
        self.emit("message", meta=meta, files=files, src=inc.src, name=inc.name, key=(inc.src, inc.mid),
                  quality=inc.quality, mode=inc.mode, emergency=inc.emergency)

    def forward(self, meta, files):
        """HAM mode only: send a message on to its final station."""
        if self.svc != SVC_HAM:
            return
        fid = int(meta.get("final_id"))
        m2 = {k: v for k, v in meta.items() if k not in ("final_id", "final_name", "files")}
        m2["relayed_by"] = self.my_name
        self.send_message(fid, meta.get("final_name", "?"), m2, files, operator=False, own=False)

    def request_missing(self, key, auto=False):
        inc = self.incoming.get(key)
        if inc is None or inc.done:
            return
        ranges = inc.missing()
        if not ranges:
            return
        payload = inc.crc.to_bytes(4, "big") + b"".join(o.to_bytes(4, "big") + l.to_bytes(4, "big") for o, l in ranges)
        inc.needs_sent += 1
        inc.answered = False
        inc.reported = False
        inc.got_last = False
        inc.last_rx = time.time()
        self.queue(TxItem([self.frame(NEED, inc.src, inc.mid, 0, payload)], label="Asking for missing parts"))
        self.emit("need", state="asked", key=key, name=inc.name, title=inc.title)

    def _rx_need(self, f):
        o = self.outgoing.get(f.sess)
        if o is None or len(f.payload) < 4 or int.from_bytes(f.payload[:4], "big") != o.crc:
            return
        rs = []
        p = f.payload[4:]
        for i in range(0, len(p) - 7, 8):
            rs.append((int.from_bytes(p[i:i + 4], "big"), int.from_bytes(p[i + 4:i + 8], "big")))
        missing = sum(l for _, l in rs)
        if missing > 0.25 * len(o.blob) and o.mode > 1:
            self.penalty[f.src] = min(2, self.penalty.get(f.src, 0) + 1)
            o.mode = max(1, o.mode - 1)
        o.pending_need.extend(rs)
        if o.need_timer:
            return
        o.need_timer = True
        # collect requests for 4 s (several stations may ask after a send to everyone)
        self.after(4.0, self._answer_need, o.mid, f.src, f.name)

    def _answer_need(self, mid, src, name):
        o = self.outgoing.get(mid)
        if o is None:
            return
        o.need_timer = False
        rs = _merge(o.pending_need)
        o.pending_need = []
        if not rs:
            return
        if self.auto_ok(own=o.own):
            self._queue_ranges(o, rs)
        else:
            self.emit("popup", what="resend", mid=mid, ranges=rs, title=o.title, who=name)

    def _rx_done(self, f):
        o = self.outgoing.get(f.sess)
        if o is not None:
            o.delivered.add(f.name)
            o.state = "delivered"
            self.emit("outgoing", mid=o.mid)

    def _tick(self):
        """Every 2 s: notice transfers that stopped before they were complete."""
        now = time.time()
        for key, inc in list(self.incoming.items()):
            if inc.done or inc.reported:
                continue
            quiet = now - inc.last_rx
            if (inc.got_last and quiet > 3.0) or quiet > 25.0:
                inc.reported = True
                no_answer = inc.needs_sent > 0 and not inc.answered
                if self.auto_ok(own=True) and inc.needs_sent < 3:
                    self.request_missing(key, auto=True)
                else:
                    self.emit("incomplete", key=key, name=inc.name, frac=inc.fraction(), title=inc.title,
                              no_answer=no_answer)
        if not self.tx_active and not self.audio.transmitting and not (self.decoder and self.decoder.busy()):
            self.quiet_samples.append(self.audio.recent_level(1.0))
            if len(self.quiet_samples) > 90:
                del self.quiet_samples[0]
        self.emit("clock")
        if self.running:
            self.after(2.0, self._tick)

    # ================================================================ Get file

    def get_file(self, filename, dst=ALL):
        rid = random.randrange(1, 0xFFFF)
        quick = self.svc == SVC_HAM and self.network_on
        turn = 6 if quick else 20
        if dst != ALL:
            named, n_open = [code_of(dst)], 0
        else:
            named = [code_of(h.sid) for h in self.best_heard(6)]
            n_open = 4
        payload = bytes([turn, len(named)]) + b"".join(c.to_bytes(2, "big") for c in named) + bytes([n_open]) + filename.encode("utf-8")[:120]
        req = {"rid": rid, "name": filename, "offers": [], "picked": False, "turn": turn,
               "n": len(named) + n_open, "t_end": None, "dst": dst}
        self.getreqs[rid] = req

        def sent(t_end):
            req["t_end"] = t_end
            self.at(t_end + 1.0 + req["n"] * turn + 8, self._getreq_timeout, rid)
            self.emit("getfile", rid=rid, state="asking", name=filename)

        self.queue(TxItem([self.frame(GETREQ, dst, rid, 0, payload)], on_sent=sent, label="Asking for " + filename))
        return rid

    def _getreq_timeout(self, rid):
        req = self.getreqs.get(rid)
        if req and not req["picked"] and not req["offers"]:
            self.emit("getfile", rid=rid, state="none", name=req["name"])

    def _rx_getreq(self, f):
        p = f.payload
        try:
            turn, nn = p[0], p[1]
            named = [int.from_bytes(p[2 + 2 * i:4 + 2 * i], "big") for i in range(nn)]
            n_open = p[2 + 2 * nn]
            fname = p[3 + 2 * nn:].decode("utf-8", "replace")
        except IndexError:
            return
        have = self.holdings.get(fname.lower())
        if have is None:
            return
        mine = code_of(self.my_id)
        if mine in named:
            idx = named.index(mine)
        elif n_open:
            idx = nn + h32("%d%d" % (self.my_id, f.sess)) % n_open
        else:
            return
        start = f.end_time + 1.0 + idx * turn
        key = (f.src, f.sess)
        st = {"req": f.sess, "src": f.src, "name": f.name, "file": fname, "start": start, "turn": turn,
              "consent": False, "cancelled": False, "own": have[1], "sent": False}
        self.offers_pending[key] = st
        if self.auto_ok(own=have[1]):
            st["consent"] = True
            self.at(start, self._send_offer, key)
        else:
            self.emit("popup", what="offer", key=key, who=f.name, file=fname, start=start)

    def offer_clicked(self, key):
        st = self.offers_pending.get(key)
        if not st or st["cancelled"]:
            return
        st["consent"] = True
        self.at(max(time.time(), st["start"]), self._send_offer, key)

    def _send_offer(self, key):
        st = self.offers_pending.get(key)
        if not st or st["cancelled"] or st["sent"]:
            return
        st["sent"] = True
        b, _ = self.holdings.get(st["file"].lower(), (b"", True))
        payload = len(b).to_bytes(4, "big") + zlib.crc32(b).to_bytes(4, "big") + st["file"].encode("utf-8")[:120]
        late = time.time() > st["start"] + st["turn"]
        self.queue(TxItem([self.frame(OFFER, st["src"], st["req"], 0, payload)], slot=not late,
                          label="Offering " + st["file"]))

    def _overheard_offer(self, f):
        # someone else offered (or was picked) for a request I was going to answer: stay quiet
        for key, st in self.offers_pending.items():
            if st["req"] == f.sess and not st["sent"]:
                st["cancelled"] = True
                self.emit("popup_close", key=key)

    def _rx_offer(self, f):
        req = self.getreqs.get(f.sess)
        if not req or req["picked"]:
            return
        req["offers"].append((f.quality, f.src, f.name))
        self.emit("getfile", rid=f.sess, state="offer", who=f.name, name=req["name"])
        if len(req["offers"]) == 1:
            self.after(2.0, self._decide_pick, f.sess)

    def _decide_pick(self, rid):
        req = self.getreqs.get(rid)
        if not req or req["picked"] or not req["offers"]:
            return
        q, src, name = max(req["offers"])
        if self.auto_ok(own=True):
            self.pick(rid, src)
        else:
            self.emit("popup", what="pick", rid=rid, src=src, who=name, file=req["name"])

    def pick(self, rid, src):
        req = self.getreqs.get(rid)
        if not req or req["picked"]:
            return
        req["picked"] = True
        self.queue(TxItem([self.frame(PICK, src, rid, 0)], label="Getting " + req["name"]))
        self.emit("getfile", rid=rid, state="picked", name=req["name"])

    def _rx_pick(self, f):
        key = (f.src, f.sess)
        st = self.offers_pending.get(key)
        if not st or not st["consent"]:
            return
        b, own = self.holdings.get(st["file"].lower(), (None, True))
        if b is None:
            return
        meta = {"kind": "file", "subject": st["file"], "text": "", "to": st["name"]}
        self.send_message(f.src, st["name"], meta, [(st["file"], b)], operator=False, own=own)

    # ================================================================ roll call

    def start_rollcall(self):
        rid = random.randrange(1, 0xFFFF)
        named = [code_of(h.sid) for h in self.best_heard(40)]
        n_open = max(5, (len(named) + 1) // 2)
        n_late = 4
        slot10 = int(SLOT_ROLL * 10)
        payload = bytes([slot10, len(named)]) + b"".join(c.to_bytes(2, "big") for c in named) + bytes([n_open, n_late])
        rc = {"rid": rid, "in": {}, "n": len(named) + n_open + n_late, "t_end": None}
        self.rollcalls[rid] = rc

        def sent(t_end):
            rc["t_end"] = t_end
            self.at(t_end + 1.5 + rc["n"] * SLOT_ROLL + 2.0, self._rollcall_end, rid)
            self.emit("rollcall", rid=rid, state="open", seconds=1.5 + rc["n"] * SLOT_ROLL)

        self.queue(TxItem([self.frame(ROLLCALL, ALL, rid, 0, payload)], on_sent=sent, label="Roll call"))
        return rid

    def _rollcall_end(self, rid):
        rc = self.rollcalls.get(rid)
        if not rc:
            return
        self.emit("rollcall", rid=rid, state="closed")
        if rc["in"] and self.auto_ok(own=True):
            codes = b"".join(code_of(s).to_bytes(2, "big") for s in rc["in"])
            self.queue(TxItem([self.frame(ROLLACK, ALL, rid, 0, codes[:240])], label="Roll call list"))

    def _rx_rollcall(self, f):
        p = f.payload
        try:
            slot = p[0] / 10.0
            nn = p[1]
            named = [int.from_bytes(p[2 + 2 * i:4 + 2 * i], "big") for i in range(nn)]
            n_open, n_late = p[2 + 2 * nn], p[3 + 2 * nn]
        except IndexError:
            return
        mine = code_of(self.my_id)
        if mine in named:
            idx = named.index(mine)
        else:
            idx = nn + h32("%d%d" % (self.my_id, f.sess)) % max(1, n_open)
        start = f.end_time + 1.5
        info = {"src": f.src, "rid": f.sess, "name": f.name, "my_slot": start + idx * slot,
                "late0": start + (nn + n_open) * slot, "n_late": n_late, "slot": slot, "done": False}
        self.heard_rollcalls[(f.src, f.sess)] = info
        self.emit("popup", what="checkin", key=(f.src, f.sess), who=f.name)

    def checkin(self, key):
        info = self.heard_rollcalls.get(key)
        if not info or info["done"]:
            return
        info["done"] = True
        now = time.time()
        fr = self.frame(CHECKIN, info["src"], info["rid"])
        if now < info["my_slot"]:
            t = info["my_slot"]
        elif now < info["late0"] + info["n_late"] * info["slot"]:
            k = random.randrange(info["n_late"])
            t = max(now, info["late0"] + k * info["slot"])
        else:
            self.queue(TxItem([fr], label="Check in"))
            return
        self.at(t, self.queue, TxItem([fr], slot=True, label="Check in"))

    def _rx_checkin(self, f):
        rc = self.rollcalls.get(f.sess)
        if rc is not None:
            rc["in"][f.src] = (f.name, f.quality)
            self.emit("rollcall", rid=f.sess, state="checkin", who=f.name, quality=f.quality)

    def _rx_rollack(self, f):
        mine = code_of(self.my_id)
        codes = [int.from_bytes(f.payload[i:i + 2], "big") for i in range(0, len(f.payload) - 1, 2)]
        if mine in codes:
            self.emit("status", text="%s logged your check-in." % f.name)

    # ================================================================ who hears me

    def ping(self):
        pid = random.randrange(1, 0xFFFF)
        self.pings[pid] = {"answers": []}
        self.queue(TxItem([self.frame(PING, ALL, pid)], label="Who hears me?"))
        return pid

    def _rx_ping(self, f):
        key = (f.src, f.sess)
        slot = h32("%d%d" % (self.my_id, f.sess)) % 8
        self.heard_rollcalls[("ping",) + key] = {"t": f.end_time + 1.0 + slot * SLOT_PING, "q": f.quality,
                                                 "src": f.src, "pid": f.sess, "done": False}
        self.emit("popup", what="ping", key=key, who=f.name)

    def answer_ping(self, key):
        info = self.heard_rollcalls.get(("ping",) + key)
        if not info or info["done"]:
            return
        info["done"] = True
        fr = self.frame(PONG, info["src"], info["pid"], 0, bytes([info["q"]]))
        if time.time() < info["t"]:
            self.at(info["t"], self.queue, TxItem([fr], slot=True, label="Answering"))
        else:
            self.queue(TxItem([fr], label="Answering"))

    def _rx_pong(self, f):
        if f.sess in self.pings:
            heard_me = f.payload[0] if f.payload else 0
            self.emit("pong", who=f.name, heard_me=heard_me, heard_them=f.quality)

    # ---- kept across a restart (the messages themselves, never a record of activity)
    def export_state(self):
        outs = [{"mid": o.mid, "dst": o.dst, "dst_name": o.dst_name, "blob": o.blob, "mode": o.mode,
                 "title": o.title, "has_files": o.has_files, "emergency": o.emergency,
                 "state": o.state, "delivered": sorted(o.delivered)}
                for o in self.outgoing.values() if o.own]
        ins = [{"src": i.src, "mid": i.mid, "total": i.total, "crc": i.crc, "name": i.name, "buf": bytes(i.buf),
                "have": bytes(i.have), "title": i.title, "mode": i.mode, "quality": i.quality,
                "emergency": i.emergency, "dst_all": i.dst_all}
               for i in self.incoming.values() if not i.done and i.have.count(1)]
        return {"outgoing": outs, "incoming": ins}

    def import_state(self, st):
        for d in (st or {}).get("outgoing", []):
            try:
                o = Outgoing(d["mid"], d["dst"], d["dst_name"], d["blob"], True, d["mode"], d["title"],
                             d["has_files"], True, d["emergency"])
                o.state = d["state"] if d["state"] in ("sent", "waiting", "delivered") else "stopped"
                o.delivered = set(d.get("delivered", []))
                self.outgoing[o.mid] = o
                if o.has_files:
                    meta, files = decode_message(o.blob)
                    for n, b in files:
                        self.holdings.setdefault(n.lower(), (b, True))
            except Exception:
                pass
        for d in (st or {}).get("incoming", []):
            try:
                i = Incoming(d["src"], d["mid"], d["total"], d["crc"], d["name"])
                i.buf, i.have = bytearray(d["buf"]), bytearray(d["have"])
                i.title, i.mode, i.quality = d["title"], d["mode"], d["quality"]
                i.emergency, i.dst_all = d["emergency"], d["dst_all"]
                i.reported = True                      # already shown as incomplete
                i.last_rx = 0.0
                self.incoming[(i.src, i.mid)] = i
            except Exception:
                pass

    def forget_outgoing(self, mid):
        self.outgoing.pop(mid, None)

    def forget_incoming(self, key):
        self.incoming.pop(tuple(key), None)

    def close(self):
        self.running = False
        with self._sched_cv:
            self._sched_cv.notify_all()
        with self._tx_cv:
            self._tx_cv.notify_all()


def _merge(ranges):
    out = []
    for o, l in sorted(ranges):
        if out and o <= out[-1][0] + out[-1][1]:
            e = max(out[-1][0] + out[-1][1], o + l)
            out[-1] = (out[-1][0], e - out[-1][0])
        else:
            out.append((o, l))
    return out
