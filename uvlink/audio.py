# UVLink - Copyright (C) 2026 MRVDA (github.com/MRVDA/UVLink)
#
# This program is free software: you can redistribute it and/or modify it under the
# terms of the GNU General Public License as published by the Free Software Foundation,
# either version 3 of the License, or (at your option) any later version.
# This program is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE. See the GNU General Public License (LICENSE file) for details.
"""Sound card, PTT and the LAN test link. Everything is kept in memory; nothing is written to disk."""

import socket
import sys
import struct
import threading
import time
import random

import numpy as np

from . import modem

FS = modem.FS

try:
    import sounddevice as sd
except Exception:          # PortAudio missing: the program still opens, LAN test still works
    sd = None


# ---------------------------------------------------------------- resampling

def _lowpass(cut, fs, n=63):
    t = np.arange(n) - (n - 1) / 2
    h = np.sinc(2 * cut / fs * t) * np.hamming(n)
    return (h / h.sum()).astype(np.float32)


class Resampler:
    """Streaming resampler (anti-alias FIR + linear interpolation)."""

    def __init__(self, fs_in, fs_out):
        self.fi, self.fo = float(fs_in), float(fs_out)
        self.ratio = self.fi / self.fo
        cut = min(self.fi, self.fo) * 0.45
        self.h = _lowpass(min(cut, 4300.0), self.fi) if self.fi > self.fo else None
        self.hist = np.zeros(0 if self.h is None else len(self.h) - 1, dtype=np.float32)
        self.pos = 0.0          # read position (input samples) relative to buffer start
        self.buf = np.zeros(0, dtype=np.float32)

    def process(self, x):
        x = np.asarray(x, dtype=np.float32)
        if self.h is not None:
            xx = np.concatenate((self.hist, x))
            y = np.convolve(xx, self.h, mode="valid").astype(np.float32)
            self.hist = xx[-(len(self.h) - 1):]
        else:
            y = x
        self.buf = np.concatenate((self.buf, y))
        n_out = int((len(self.buf) - 1 - self.pos) / self.ratio)
        if n_out <= 0:
            return np.zeros(0, dtype=np.float32)
        t = self.pos + np.arange(n_out) * self.ratio
        out = np.interp(t, np.arange(len(self.buf)), self.buf).astype(np.float32)
        self.pos = t[-1] + self.ratio
        drop = int(self.pos)
        self.buf = self.buf[drop:]
        self.pos -= drop
        return out


def resample_block(x, fs_in, fs_out):
    r = Resampler(fs_in, fs_out)
    return np.concatenate((r.process(x), r.process(np.zeros(256, dtype=np.float32))))


# ---------------------------------------------------------------- devices

_ACTIVE_STREAMS = 0      # resetting the sound system while a stream is open can lock it up


def refresh_devices():
    if sd is None or _ACTIVE_STREAMS > 0:
        return
    try:
        sd._terminate()
        sd._initialize()
    except Exception:
        pass


def list_devices():
    """-> (inputs, outputs): lists of names, the system default first. Only plugged-in devices."""
    if sd is None:
        return [], []
    refresh_devices()
    try:
        devs = sd.query_devices()
        hostapis = sd.query_hostapis()
        din, dout = sd.default.device
    except Exception:
        return [], []
    pref = _preferred_hostapi(hostapis)
    ins, outs = [], []
    for i, d in enumerate(devs):
        if pref is not None and d["hostapi"] != pref:
            continue
        name = d["name"]
        if d["max_input_channels"] > 0:
            (ins.insert(0, name) if i == din else ins.append(name))
        if d["max_output_channels"] > 0:
            (outs.insert(0, name) if i == dout else outs.append(name))
    dedup = lambda l: list(dict.fromkeys(l))
    return dedup(ins), dedup(outs)


def _preferred_hostapi(hostapis):
    """On Windows the same sound card shows up once per driver type. UVLink always uses MME:
    the WDM-KS driver is known to freeze programs, and the list and the opened device must match."""
    for i, h in enumerate(hostapis):
        if "MME" in h["name"]:
            return i
    return None


def _find_device(name, kind):
    if sd is None or not name:
        return None
    try:
        pref = _preferred_hostapi(sd.query_hostapis())
        for i, d in enumerate(sd.query_devices()):
            if pref is not None and d["hostapi"] != pref:
                continue
            if d["name"] == name and d["max_%s_channels" % kind] > 0:
                return i
    except Exception:
        pass
    return None


def list_serial_ports():
    """-> ["COM5 · Silicon Labs CP210x USB to UART Bridge", ...]; a Digirig's port is listed first."""
    try:
        from serial.tools import list_ports
        ports = list(list_ports.comports())
    except Exception:
        return []
    out = []
    for p in ports:
        desc = (p.description or "").replace(" (%s)" % p.device, "")
        label = "%s · %s" % (p.device, desc) if desc and desc != "n/a" else p.device
        (out.insert(0, label) if "CP210" in desc else out.append(label))
    return out


def port_name(label):
    return (label or "").split(" · ")[0].strip()


# ---------------------------------------------------------------- finding the Digirig

DIGIRIG_VID, DIGIRIG_PID = 0x10C4, 0xEA60          # Silicon Labs CP210x, the Digirig's serial chip


def digirig_ports():
    """COM ports that are a CP210x, the chip inside a Digirig. Found by USB ID, not by COM number."""
    try:
        from serial.tools import list_ports
        return sorted(p.device for p in list_ports.comports()
                      if p.vid == DIGIRIG_VID and p.pid == DIGIRIG_PID)
    except Exception:
        return []


def looks_like_digirig_audio(name):
    n = (name or "").lower()
    return any(w in n for w in ("digirig", "usb audio device", "usb pnp sound", "cm108", "c-media"))


def _win_containers():
    """Windows only: which COM ports and sound cards are parts of the same USB device.
    -> (ports {COMn: container}, sound [(name, container)]). Read-only query, nothing is changed."""
    import subprocess
    ps = ("$ErrorActionPreference='SilentlyContinue';"
          "Get-PnpDevice -PresentOnly | Where-Object { $_.Class -eq 'Ports' -or $_.Class -eq 'AudioEndpoint' } | "
          "ForEach-Object { $c=(Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName DEVPKEY_Device_ContainerId).Data;"
          " Write-Output ($_.Class + [char]9 + $_.FriendlyName + [char]9 + $c) }")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                         text=True, timeout=20, creationflags=flags).stdout
    ports, sound = {}, []
    import re
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 3 or not parts[2].strip():
            continue
        cls, name, cont = parts[0].strip(), parts[1].strip(), parts[2].strip().lower()
        if cls == "Ports":
            m = re.search(r"\((COM\d+)\)", name)
            if m:
                ports[m.group(1)] = cont
        else:
            sound.append((name, cont))
    return ports, sound


def find_digirig_port(sound_name=""):
    """-> (port or None, candidates). One Digirig: its port. Several: the one built into the same
    USB device as the sound card UVLink listens to (Windows). Can't tell: None."""
    cands = digirig_ports()
    if len(cands) <= 1:
        return (cands[0] if cands else None), cands
    if sys.platform.startswith("win") and sound_name:
        try:
            ports, sound = _win_containers()
            want = sound_name.strip().lower()
            conts = {c for n, c in sound if n.lower().startswith(want[:31]) or want.startswith(n.lower()[:31])}
            hits = [p for p in cands if ports.get(p) in conts]
            if len(hits) == 1:
                return hits[0], cands
        except Exception:
            pass
    return None, cands


# ---------------------------------------------------------------- PTT

class PTT:
    """VOX (the interface keys from the audio, e.g. SignaLink), serial RTS/DTR, or CM108 GPIO."""

    METHODS = ["VOX (audio keys the radio)", "Serial port RTS", "Serial port DTR", "USB sound card GPIO (CM108)"]

    def __init__(self, method=0, port="", gpio=3):
        self.method, self.port, self.gpio = method, port, gpio
        self.ser = None
        self.hid = None
        self.error = ""
        self._open()

    def _open(self):
        try:
            if self.method in (1, 2) and self.port:
                import serial
                ser = serial.Serial()
                ser.port = self.port
                ser.rts = False          # set before opening, so the radio doesn't key up on open
                ser.dtr = False
                ser.open()
                self.ser = ser
            elif self.method == 3:
                import hid
                for d in hid.enumerate():
                    if d.get("vendor_id") == 0x0D8C:
                        self.hid = hid.device()
                        self.hid.open_path(d["path"])
                        break
                if self.hid is None:
                    self.error = "No CM108 USB sound card found"
        except Exception as e:
            self.error = str(e)

    def set(self, on):
        try:
            if self.ser is not None:
                if self.method == 1:
                    self.ser.rts = on
                else:
                    self.ser.dtr = on
            elif self.hid is not None:
                mask = 1 << (int(self.gpio) - 1)
                self.hid.write([0, 0, mask, mask if on else 0, 0])
        except Exception as e:
            self.error = str(e)

    def close(self):
        try:
            self.set(False)
            if self.ser is not None:
                self.ser.close()
            if self.hid is not None:
                self.hid.close()
        except Exception:
            pass


# ---------------------------------------------------------------- audio engine

class AudioEngine:
    """Collects received audio (at 9600 Hz) into a rolling buffer, plays transmissions with PTT.

    lan=True replaces the sound card with UDP broadcast audio between UVLink computers on the
    same home network (the LAN test)."""

    KEEP = FS * 40          # seconds of audio kept for decoding

    def __init__(self, in_name="", out_name="", lan=False, ptt=None, level=0.5, on_error=None):
        self.lan = lan
        self.ptt = ptt or PTT(0)
        self.level = level
        self.on_error = on_error or (lambda m: None)
        self.lock = threading.Lock()
        self.buf = np.zeros(0, dtype=np.float32)
        self.base = 0                       # absolute index of buf[0]
        self.transmitting = False
        self.stop_tx = threading.Event()
        self.rms = 0.0
        self.running = True
        self.dev_rate = 48000
        self.in_stream = None
        self.in_name, self.out_name = in_name, out_name
        self.out_dev = None
        if lan:
            self._lan_start()
        else:
            self._card_start()

    # ---- sound card
    def _card_start(self):
        if sd is None:
            self.on_error("Sound support is missing. Re-run Install UVLink.")
            return
        din = _find_device(self.in_name, "input")
        self.out_dev = _find_device(self.out_name, "output")
        for rate in (48000, 44100):
            try:
                self.rs_in = Resampler(rate, FS)
                self.in_stream = sd.InputStream(device=din, channels=1, samplerate=rate, dtype="float32",
                                                blocksize=int(rate * 0.05), callback=self._in_cb)
                self.in_stream.start()
                self.dev_rate = rate
                global _ACTIVE_STREAMS
                _ACTIVE_STREAMS += 1
                return
            except Exception as e:
                err = str(e)
        if self.in_name and din is None:
            self.on_error("The radio's sound card isn't plugged in. Plug in the Digirig, then choose Menu > Setup.")
        else:
            self.on_error("Can't open the radio's sound card. Check the cable, then choose Menu > Setup.")
        self.last_error = err

    def _in_cb(self, indata, frames, t, status):
        y = self.rs_in.process(indata[:, 0])
        self._push(y)

    def _push(self, y):
        if len(y) == 0:
            return
        self.rms = 0.8 * self.rms + 0.2 * float(np.sqrt(np.mean(y * y)))
        if self.transmitting:
            y = np.zeros_like(y)            # ignore our own transmission
        with self.lock:
            self.buf = np.concatenate((self.buf, y))
            extra = len(self.buf) - self.KEEP
            if extra > 0:
                self.buf = self.buf[extra:]
                self.base += extra

    def snapshot(self):
        with self.lock:
            return self.buf.copy(), self.base

    def recent_level(self, seconds=0.3):
        with self.lock:
            n = int(seconds * FS)
            seg = self.buf[-n:]
        if len(seg) == 0:
            return 0.0
        return float(np.sqrt(np.mean(seg * seg)))

    # ---- transmit
    def transmit(self, audio9600):
        """Blocking: key PTT, play, unkey. Returns False if stopped with STOP."""
        self.stop_tx.clear()
        audio = np.asarray(audio9600, dtype=np.float32) * float(self.level)
        self.transmitting = True
        ok = True
        limit = len(audio) / FS + 5.0

        def watchdog():
            # the sound card didn't finish in time: unkey the radio no matter what
            self.stop_tx.set()
            self.ptt.set(False)
            self.on_error("The sound card stopped responding while transmitting. The radio was unkeyed.")
        wd = threading.Timer(limit, watchdog)
        wd.daemon = True
        wd.start()
        try:
            self.ptt.set(True)
            time.sleep(0.05)
            if self.lan:
                ok = self._lan_send(audio)
            else:
                ok = self._card_play(audio)
            time.sleep(0.08)
        finally:
            wd.cancel()
            self.ptt.set(False)
            time.sleep(0.15)
            self.transmitting = False
        return ok

    def _card_play(self, audio):
        if sd is None:
            return False
        y = resample_block(audio, FS, self.dev_rate)
        y = np.concatenate((y, np.zeros(int(self.dev_rate * 0.05), dtype=np.float32)))
        try:
            with sd.OutputStream(device=self.out_dev, channels=1, samplerate=self.dev_rate, dtype="float32") as st:
                step = int(self.dev_rate * 0.1)
                for i in range(0, len(y), step):
                    if self.stop_tx.is_set():
                        return False
                    st.write(y[i:i + step].reshape(-1, 1))
        except Exception as e:
            self.on_error("Can't play audio: " + str(e))
            return False
        return True

    def play_test_tone(self, seconds=3.0, freq=1700.0):
        n = np.arange(int(seconds * FS))
        return self.transmit((0.95 * np.sin(2 * np.pi * freq * n / FS)).astype(np.float32))

    # ---- LAN test
    LAN_PORT = 47777

    def _lan_start(self):
        self.my_id = random.getrandbits(32)
        self.lan_peers = {}
        self.sock_tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock_tx.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.sock_rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock_rx.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self.sock_rx.bind(("", self.LAN_PORT))
        except OSError as e:
            self.on_error("LAN test can't start: " + str(e))
            return
        self.sock_rx.settimeout(0.5)
        threading.Thread(target=self._lan_rx, daemon=True).start()
        threading.Thread(target=self._lan_clock, daemon=True).start()

    def _lan_rx(self):
        while self.running:
            try:
                data, addr = self.sock_rx.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if len(data) < 8 or data[:4] != b"UVLA":
                continue
            sid = struct.unpack(">I", data[4:8])[0]
            if sid == self.my_id:
                continue
            pcm = np.frombuffer(data[8:], dtype="<i2").astype(np.float32) / 32767.0
            with self.lock:
                st = self.lan_peers.setdefault(sid, {"q": [], "n": 0, "playing": False, "last": 0.0})
                st["q"].append(pcm)
                st["n"] += len(pcm)
                st["last"] = time.time()

    def _lan_clock(self):
        """Every 20 ms, mix what each other computer sent into the receive buffer (plus a little hiss).
        A 0.25 s jitter buffer keeps network hiccups from putting gaps in the middle of a transmission."""
        step = FS // 50
        prebuf = FS // 4
        nxt = time.time()
        while self.running:
            nxt += 0.02
            mix = np.random.normal(0, 0.002, step).astype(np.float32)
            now = time.time()
            with self.lock:
                for sid, st in list(self.lan_peers.items()):
                    if not st["playing"]:
                        if st["n"] >= prebuf or (st["n"] > 0 and now - st["last"] > 0.3):
                            st["playing"] = True
                        else:
                            continue
                    if st["n"] >= step or now - st["last"] > 0.3:
                        cat = np.concatenate(st["q"]) if st["q"] else np.zeros(0, dtype=np.float32)
                        k = min(step, len(cat))
                        mix[:k] += cat[:k]
                        rest = cat[k:]
                        st["q"] = [rest] if len(rest) else []
                        st["n"] = len(rest)
                    if st["n"] == 0 and now - st["last"] > 0.3:
                        st["playing"] = False
            self._push(mix)
            d = nxt - time.time()
            if d > 0:
                time.sleep(d)
            else:
                nxt = time.time()

    def _lan_send(self, audio):
        step = FS // 50
        pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2")
        t = time.time()
        for i in range(0, len(pcm), step):
            if self.stop_tx.is_set():
                return False
            pkt = b"UVLA" + struct.pack(">I", self.my_id) + pcm[i:i + step].tobytes()
            try:
                self.sock_tx.sendto(pkt, ("255.255.255.255", self.LAN_PORT))
            except OSError as e:
                self.on_error("LAN test send failed: " + str(e))
                return False
            t += 0.02
            d = t - time.time()
            if d > 0:
                time.sleep(d)
        return True

    def close(self):
        self.running = False
        self.stop_tx.set()
        try:
            if self.in_stream is not None:
                self.in_stream.stop()
                self.in_stream.close()
                global _ACTIVE_STREAMS
                _ACTIVE_STREAMS = max(0, _ACTIVE_STREAMS - 1)
                self.in_stream = None
        except Exception:
            pass
        try:
            self.ptt.close()
        except Exception:
            pass
        if self.lan:
            for s in (self.sock_tx, self.sock_rx):
                try:
                    s.close()
                except Exception:
                    pass


class Decoder(threading.Thread):
    """Watches the receive buffer and hands every decoded transmission to on_frame()."""

    def __init__(self, audio, on_frame):
        super().__init__(daemon=True)
        self.audio, self.on_frame = audio, on_frame
        self.searched = 0          # absolute sample index searched up to
        self.pending = []          # absolute sync positions waiting for more audio
        self.receiving_until = 0.0
        self.running = True

    def run(self):
        while self.running:
            time.sleep(0.4)
            try:
                self.step()
            except Exception:
                pass

    def step(self):
        x, base = self.audio.snapshot()
        now = time.time()
        if len(x) < FS:
            return
        end_abs = base + len(x)
        start_abs = max(base, self.searched - 400)
        # only look at audio from the oldest frame still being received (plus margin)
        first = min([start_abs] + self.pending) - 2 * FS
        cut = max(0, first - base)
        x = x[cut:]
        base += cut
        soft = modem.afsk_soft(x)
        syncs = modem.find_syncs(soft, start=max(0, start_abs - base))
        for s in syncs:
            a = base + s
            if all(abs(a - p) > modem.SPB * 16 for p in self.pending):
                self.pending.append(a)
                self.receiving_until = time.time() + 2.0
        keep = []
        for a in sorted(self.pending):
            i = a - base
            if i < 0:
                continue
            d = modem.decode_at(x, soft, i)
            if d == "wait":
                if end_abs - a < FS * 30:
                    keep.append(a)
                    self.receiving_until = time.time() + 1.0
                continue
            if isinstance(d, modem.Decoded):
                self.searched = max(self.searched, base + d.end)
                seg = x[i:max(i + 1, d.end)]
                d.level = float(np.sqrt(np.mean(seg * seg))) if len(seg) else 0.0
                end_time = now - (end_abs - (base + d.end)) / FS
                try:
                    self.on_frame(d, end_time)
                except Exception:
                    import traceback; traceback.print_exc()
        self.pending = keep
        self.searched = max(self.searched, end_abs - len(modem._SYNC_TPL) - modem.SPB * 4)

    def busy(self):
        return time.time() < self.receiving_until
