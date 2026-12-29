# UVLink - Copyright (C) 2026 MRVDA (github.com/MRVDA/UVLink)
#
# This program is free software: you can redistribute it and/or modify it under the
# terms of the GNU General Public License as published by the Free Software Foundation,
# either version 3 of the License, or (at your option) any later version.
# This program is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE. See the GNU General Public License (LICENSE file) for details.
"""
UVLink modem: audio in, audio out, through the mic/speaker path of an FM radio.

Written from the published descriptions of the standards (no code copied):
  UV1  AFSK 1200 baud, 1200 / 2200 Hz tones (Bell 202 tones)          1200 bit/s
  UV2  QPSK 1200 baud on an 1800 Hz carrier (V.26-style), RRC 0.35     2400 bit/s
  UV3  8PSK 1600 baud on an 1800 Hz carrier (V.27-style), RRC 0.35     4800 bit/s

Every transmission:  lead-in (alternating AFSK bits, covers PTT/VOX delay)
                     32-bit sync word (AFSK)
                     header, 48 bytes, Reed-Solomon coded (AFSK)
                     payload (optional) in UV1, UV2 or UV3, Reed-Solomon coded and interleaved
The header always goes at UV1 so every station can read it, and it says how the payload
is sent. PSK payloads start with a training sequence and carry pilot symbols every
240 symbols so the adaptive equalizer and timing follow the sound cards' clocks.

All processing is at 9600 samples/s; audio.py resamples to and from the sound card.
"""

import zlib

import numpy as np
from reedsolo import RSCodec, ReedSolomonError

FS = 9600
UV1, UV2, UV3 = 1, 2, 3
MODE_NAMES = {0: "-", UV1: "UV1", UV2: "UV2", UV3: "UV3"}
MODE_BPS = {UV1: 1200, UV2: 2400, UV3: 4800}

# ---- AFSK ----
SPB = 8                      # samples per bit at 9600 Hz, 1200 baud
F_MARK, F_SPACE = 1200.0, 2200.0
SYNC_WORD = 0x1ACFFC1D       # 32-bit sync (a well-known marker pattern)
HDR_LEN = 32                 # header bytes before coding
HDR_NSYM = 16
HDR_CODED = HDR_LEN + HDR_NSYM
RS_NSYM = 32                 # payload Reed-Solomon check bytes per codeword
RS_K = 223                   # max data bytes per codeword

_rs_hdr = RSCodec(HDR_NSYM)
_rs_pay = RSCodec(RS_NSYM)

# ---- PSK ----
FC = 1800.0
PSK_SPS = {UV2: 8, UV3: 6}   # samples per symbol at 9600 Hz
PSK_BITS = {UV2: 2, UV3: 3}
SEG_DATA = 240               # data symbols between pilot blocks
PILOT_LEN = 16
TRAIN_LEN = 96
RRC_ALPHA = 0.35
RRC_SPAN = 8                 # symbols


def _bits_from_int(v, n):
    return [(v >> (n - 1 - i)) & 1 for i in range(n)]


SYNC_BITS = np.array(_bits_from_int(SYNC_WORD, 32), dtype=np.int8)


def bytes_to_bits(b):
    a = np.frombuffer(bytes(b), dtype=np.uint8)
    return np.unpackbits(a)            # MSB first


def bits_to_bytes(bits):
    bits = np.asarray(bits, dtype=np.uint8)
    n = len(bits) // 8 * 8
    return np.packbits(bits[:n]).tobytes()


def _prbs(n, seed=0x5A):
    """Additive scrambler sequence (x^7 + x^6 + 1), so data has no long runs of one tone."""
    out = np.empty(n, dtype=np.uint8)
    s = seed & 0x7F or 1
    for i in range(n):
        byte = 0
        for _ in range(8):
            fb = ((s >> 6) ^ (s >> 5)) & 1
            s = ((s << 1) | fb) & 0x7F
            byte = (byte << 1) | fb
        out[i] = byte
    return out


_PRBS_CACHE = _prbs(64 * 1024)


def scramble(data):
    a = np.frombuffer(bytes(data), dtype=np.uint8)
    if len(a) > len(_PRBS_CACHE):
        raise ValueError("block too long")
    return (a ^ _PRBS_CACHE[:len(a)]).tobytes()


descramble = scramble


# ---------------------------------------------------------------- Reed-Solomon framing

def payload_layout(n_bytes):
    """data bytes -> (codewords, data bytes per codeword) after adding a CRC32."""
    total = n_bytes + 4
    n_cw = max(1, -(-total // RS_K))
    k = -(-total // n_cw)
    return n_cw, k


def coded_len(n_bytes):
    n_cw, k = payload_layout(n_bytes)
    return n_cw * (k + RS_NSYM)


def encode_payload(data):
    data = bytes(data) + zlib.crc32(data).to_bytes(4, "big")
    n_cw, k = payload_layout(len(data) - 4)
    data = data.ljust(n_cw * k, b"\0")
    rows = [bytes(_rs_pay.encode(data[i * k:(i + 1) * k])) for i in range(n_cw)]
    # interleave: read column by column so a burst of bad bytes spreads over all codewords
    width = k + RS_NSYM
    out = bytearray(n_cw * width)
    for r, row in enumerate(rows):
        out[r::n_cw] = row
    return scramble(bytes(out))


def decode_payload(coded, n_bytes):
    """-> (data or None, corrected byte count)"""
    n_cw, k = payload_layout(n_bytes)
    width = k + RS_NSYM
    coded = descramble(coded[:n_cw * width])
    if len(coded) < n_cw * width:
        return None, 0
    data = bytearray()
    fixed = 0
    for r in range(n_cw):
        row = bytearray(coded[r::n_cw])
        try:
            msg, _, errata = _rs_pay.decode(row)
            fixed += len(errata)
        except ReedSolomonError:
            return None, 0
        data += msg
    total = n_bytes + 4
    body, crc = bytes(data[:n_bytes]), bytes(data[n_bytes:total])
    if zlib.crc32(body).to_bytes(4, "big") != crc:
        return None, 0
    return body, fixed


def encode_header(hdr32):
    assert len(hdr32) == HDR_LEN
    return scramble(bytes(_rs_hdr.encode(hdr32)))


def decode_header(coded48):
    try:
        msg, _, errata = _rs_hdr.decode(bytearray(descramble(coded48)))
    except ReedSolomonError:
        return None
    return bytes(msg)


# ---------------------------------------------------------------- AFSK

def afsk_modulate(bits, phase=0.0):
    bits = np.asarray(bits)
    f = np.where(np.repeat(bits, SPB) > 0, F_MARK, F_SPACE)
    ph = phase + np.cumsum(2 * np.pi * f / FS)
    return np.sin(ph).astype(np.float32), float(ph[-1] % (2 * np.pi)) if len(ph) else phase


def _boxcar(x, n):
    c = np.cumsum(np.concatenate(([0], x)))
    y = (c[n:] - c[:-n]) / n
    return np.concatenate((np.full(n - 1, y[0] if len(y) else 0), y))


def afsk_soft(x):
    """Per-sample soft bit value (+ = mark = 1). Tone levels are normalized separately,
    so the treble boost/cut that FM radios add (pre/de-emphasis) doesn't bias decisions."""
    n = np.arange(len(x))
    em = np.abs(_boxcar(x * np.exp(-2j * np.pi * F_MARK * n / FS), SPB))
    es = np.abs(_boxcar(x * np.exp(-2j * np.pi * F_SPACE * n / FS), SPB))
    w = 960                                   # 0.1 s level average
    am = _boxcar(em, w) + 1e-9
    as_ = _boxcar(es, w) + 1e-9
    # centre the averages on each sample
    sh = w // 2
    am = np.concatenate((am[sh:], np.full(sh, am[-1])))
    as_ = np.concatenate((as_[sh:], np.full(sh, as_[-1])))
    return em / am - es / as_


_SYNC_TPL = np.repeat(SYNC_BITS.astype(np.float32) * 2 - 1, SPB)


def find_syncs(soft, start=0, threshold=0.62):
    """Return sample indices where a sync word starts (index of its first sample)."""
    if len(soft) < len(_SYNC_TPL) + start:
        return []
    seg = soft[start:]
    tpl = _SYNC_TPL[::-1]
    corr = np.convolve(seg, tpl, mode="valid")
    energy = np.sqrt(np.convolve(seg * seg, np.ones(len(tpl)), mode="valid") * len(tpl)) + 1e-9
    nc = corr / energy
    out = []
    i = 0
    L = len(nc)
    while i < L:
        if nc[i] > threshold:
            j = min(L, i + SPB * 4)
            k = i + int(np.argmax(nc[i:j]))
            out.append(start + k)
            i = k + len(_SYNC_TPL)
        else:
            i += 1
    return out


def afsk_read_bits(soft, first_center, nbits, track=True):
    """Sample nbits bits starting at bit centre first_center (float), following timing drift.
    Returns (bits, margin, next_center)."""
    bits = np.zeros(nbits, dtype=np.uint8)
    t = float(first_center)
    mags = []
    N = len(soft)
    for i in range(nbits):
        ti = int(round(t))
        if ti + 2 >= N:
            return None, 0.0, t
        v = soft[ti]
        bits[i] = 1 if v > 0 else 0
        mags.append(abs(v))
        if track and i > 0 and bits[i] != bits[i - 1]:
            # bit edge should sit half a bit before this centre: nudge toward it
            edge = ti - SPB // 2
            a, b = soft[edge - 1], soft[edge + 1]
            if (a > 0) != (b > 0):
                # zero crossing position relative to edge
                frac = a / (a - b) if a != b else 0.5
                err = (edge - 1 + 2 * frac) - (ti - SPB / 2.0)
                t += 0.15 * err
        t += SPB
    m = np.array(mags)
    margin = float(np.median(m)) if len(m) else 0.0
    return bits, margin, t


# ---------------------------------------------------------------- PSK

def _rrc(sps):
    n = np.arange(-RRC_SPAN * sps // 2, RRC_SPAN * sps // 2 + 1) / sps
    a = RRC_ALPHA
    h = np.zeros_like(n)
    for i, t in enumerate(n):
        if abs(t) < 1e-9:
            h[i] = 1 - a + 4 * a / np.pi
        elif abs(abs(t) - 1 / (4 * a)) < 1e-9:
            h[i] = a / np.sqrt(2) * ((1 + 2 / np.pi) * np.sin(np.pi / (4 * a)) + (1 - 2 / np.pi) * np.cos(np.pi / (4 * a)))
        else:
            h[i] = (np.sin(np.pi * t * (1 - a)) + 4 * a * t * np.cos(np.pi * t * (1 + a))) / (np.pi * t * (1 - (4 * a * t) ** 2))
    return h / np.sqrt(np.sum(h * h))


_RRC = {m: _rrc(s) for m, s in PSK_SPS.items()}


def _gray(n):
    return n ^ (n >> 1)


def _constellation(m):
    M = 1 << PSK_BITS[m]
    pts = np.zeros(M, dtype=complex)
    for i in range(M):
        pts[_gray(i)] = np.exp(1j * (2 * np.pi * i / M + (np.pi / 4 if M == 4 else 0)))
    return pts


CONST = {m: _constellation(m) for m in PSK_SPS}


def _known(n, seed):
    """Known BPSK-like symbols (+/-1 rotated 45 deg) for training and pilots."""
    rng = np.random.default_rng(seed)
    return np.exp(1j * (np.pi / 4 + np.pi * rng.integers(0, 2, n)))


TRAIN = _known(TRAIN_LEN, 1234)
PILOT = _known(PILOT_LEN, 4321)


def psk_symbol_layout(mode, n_coded_bytes):
    nb = PSK_BITS[mode]
    n_data = -(-n_coded_bytes * 8 // nb)
    return n_data


def psk_build_symbols(mode, coded):
    nb = PSK_BITS[mode]
    bits = bytes_to_bits(coded)
    pad = (-len(bits)) % nb
    bits = np.concatenate((bits, np.zeros(pad, dtype=np.uint8)))
    idx = bits.reshape(-1, nb) @ (1 << np.arange(nb - 1, -1, -1))
    data = CONST[mode][idx]
    out = [TRAIN]
    for i in range(0, len(data), SEG_DATA):
        out.append(data[i:i + SEG_DATA])
        out.append(PILOT)
    out.append(np.ones(8) * np.exp(1j * np.pi / 4))   # tail for the filter
    return np.concatenate(out)


def psk_total_symbols(mode, n_coded_bytes):
    n_data = psk_symbol_layout(mode, n_coded_bytes)
    n_seg = -(-n_data // SEG_DATA)
    return TRAIN_LEN + n_data + n_seg * PILOT_LEN + 8


def psk_modulate(mode, coded):
    sps = PSK_SPS[mode]
    sym = psk_build_symbols(mode, coded)
    up = np.zeros(len(sym) * sps, dtype=complex)
    up[::sps] = sym
    bb = np.convolve(up, _RRC[mode])
    n = np.arange(len(bb))
    x = np.real(bb * np.exp(2j * np.pi * FC * n / FS)) * np.sqrt(2)
    # level similar to AFSK (peak about 1)
    x = x / (np.max(np.abs(x)) + 1e-9) * 0.95
    return x.astype(np.float32)


def psk_demodulate(mode, x, n_coded_bytes, coarse_start):
    """x: audio at FS. coarse_start: expected sample index of the first training symbol peak
    (after the transmit filter delay). Returns (coded bytes or None, evm_db)."""
    sps = PSK_SPS[mode]
    h = _RRC[mode]
    n = np.arange(len(x))
    bb = np.convolve(x * np.exp(-2j * np.pi * FC * n / FS) * np.sqrt(2), h)
    delay = len(h) - 1           # tx filter + rx filter delays: (len-1)/2 each
    base = coarse_start + delay
    # --- timing: correlate training at every sample offset near base
    best, best_off = -1.0, 0
    for off in range(-3 * sps, 3 * sps + 1):
        idx = base + off + np.arange(TRAIN_LEN) * sps
        if idx[0] < 0 or idx[-1] >= len(bb):
            continue
        c = abs(np.vdot(TRAIN, bb[idx]))
        if c > best:
            best, best_off = c, off
    if best < 0:
        return None, 0.0
    t0 = base + best_off
    n_data = psk_symbol_layout(mode, n_coded_bytes)
    # sequence of symbol types: known (value) or data (None)
    layout = [(True, s) for s in TRAIN]
    k = 0
    while k < n_data:
        m = min(SEG_DATA, n_data - k)
        layout += [(False, None)] * m
        layout += [(True, s) for s in PILOT]
        k += m
    need = t0 + len(layout) * sps + 4 * sps
    if need >= len(bb):
        return None, 0.0
    # --- clock offset between the two sound cards: measure where each pilot block really
    #     sits, fit a straight line, and sample every symbol on that line
    pilot_pos = []
    k = TRAIN_LEN
    left = n_data
    while left > 0:
        m = min(SEG_DATA, left)
        k += m
        pilot_pos.append(k)
        k += PILOT_LEN
        left -= m
    pts_t, pts_off = [0.0], [0.0]
    slope = 0.0
    for ps in pilot_pos:
        pred = slope * ps * sps
        cs = []
        offs = np.arange(-3, 4)
        for o in offs:
            idx = t0 + int(round(pred)) + o + (ps + np.arange(PILOT_LEN)) * sps
            if idx[-1] >= len(bb):
                cs.append(0.0)
                continue
            cs.append(abs(np.vdot(PILOT, bb[idx])))
        cs = np.array(cs)
        i = int(np.argmax(cs))
        frac = 0.0
        if 0 < i < len(cs) - 1:
            a, b, c = cs[i - 1], cs[i], cs[i + 1]
            den = a - 2 * b + c
            frac = 0.5 * (a - c) / den if den != 0 else 0.0
        meas = int(round(pred)) + offs[i] + frac
        pts_t.append(ps * sps)
        pts_off.append(meas)
        tt, oo = np.array(pts_t), np.array(pts_off)
        slope = float(np.dot(tt, oo) / (np.dot(tt, tt) + 1e-9))
    # --- fractionally spaced (T/2) LMS equalizer with decision direction
    half = sps / 2.0
    ntaps = 11
    ctr = ntaps // 2
    nsym = len(layout)
    centres = t0 + np.arange(nsym) * sps * (1.0 + slope)
    tpos = centres[:, None] + (np.arange(ntaps) - ctr)[None, :] * half
    if tpos[-1, -1] >= len(bb) - 1 or tpos[0, 0] < 0:
        return None, 0.0
    ix = np.arange(len(bb))
    T = np.interp(tpos, ix, bb.real) + 1j * np.interp(tpos, ix, bb.imag)
    w = np.zeros(ntaps, dtype=complex)
    tr = T[:TRAIN_LEN, ctr]
    w[ctr] = np.vdot(tr, TRAIN) / (np.vdot(tr, tr) + 1e-12)
    pts = CONST[mode]
    mu_train, mu_dd = 0.05, 0.01
    for _ in range(3):
        for j in range(TRAIN_LEN):
            taps = T[j]
            e = TRAIN[j] - np.dot(w, taps)
            w += mu_train * e * np.conj(taps) / (np.vdot(taps, taps).real + 1e-9)
    phase, freq = 0.0, 0.0
    out_data = []
    errs = []
    for j, (known, val) in enumerate(layout):
        taps = T[j]
        y = np.dot(w, taps) * np.exp(-1j * phase)
        if known:
            d = val
            mu = mu_train
        else:
            d = pts[int(np.argmin(np.abs(pts - y)))]
            out_data.append(d)
            mu = mu_dd
        e = d - y
        if not known:
            errs.append(abs(e) ** 2)
        pe = np.angle(y * np.conj(d)) if abs(y) > 1e-6 else 0.0
        freq += 0.0005 * pe
        phase += 0.02 * pe + freq
        w += mu * (e * np.exp(1j * phase)) * np.conj(taps) / (np.vdot(taps, taps).real + 1e-9)
    if not out_data:
        return None, 0.0
    # map symbols back to bits
    nb = PSK_BITS[mode]
    inv = {complex(np.round(v, 6)): i for i, v in enumerate(pts)}
    vals = np.array([inv[complex(np.round(d, 6))] for d in out_data])
    bits = ((vals[:, None] >> np.arange(nb - 1, -1, -1)) & 1).astype(np.uint8).ravel()
    coded = bits_to_bytes(bits)[:n_coded_bytes]
    evm = 10 * np.log10(np.mean(errs) + 1e-9) if errs else 0.0
    return coded, float(evm)


# ---------------------------------------------------------------- whole transmissions

def leadin_bits(seconds):
    n = max(16, int(seconds * 1200))
    return np.array([(i & 1) for i in range(n)], dtype=np.uint8)


def build_transmission(header32, payload=b"", mode=UV1, leadin=0.4):
    """-> float32 audio at FS (peak about 0.95)."""
    hb = bytes_to_bits(encode_header(header32))
    bits = np.concatenate((leadin_bits(leadin), SYNC_BITS.astype(np.uint8), hb))
    if payload and mode == UV1:
        bits = np.concatenate((bits, bytes_to_bits(encode_payload(payload)), np.array([0, 1] * 8, dtype=np.uint8)))
        audio, _ = afsk_modulate(bits)
        return audio * 0.95
    audio, ph = afsk_modulate(np.concatenate((bits, np.array([0, 1, 0, 1], dtype=np.uint8))))
    audio = audio * 0.95
    if payload:
        psk = psk_modulate(mode, encode_payload(payload))
        audio = np.concatenate((audio, psk))
    else:
        audio = np.concatenate((audio, afsk_modulate(np.array([0, 1] * 4, dtype=np.uint8), ph)[0] * 0.95))
    return audio.astype(np.float32)


def airtime(payload_len=0, mode=UV1, leadin=0.4):
    """Seconds on the air for one transmission."""
    bits = len(leadin_bits(leadin)) + 32 + HDR_CODED * 8 + 4
    t = bits / 1200.0
    if payload_len:
        cl = coded_len(payload_len)
        if mode == UV1:
            t += (cl * 8 + 16) / 1200.0
        else:
            t += psk_total_symbols(mode, cl) * PSK_SPS[mode] / FS + RRC_SPAN / (1200 if mode == UV2 else 1600)
    else:
        t += 8 / 1200.0
    return t


# bit index (counted from sync start) where the PSK payload's first training symbol sits
_PSK_START_BITS = 32 + HDR_CODED * 8 + 4


class Decoded:
    __slots__ = ("header", "payload", "mode", "quality", "end", "ok_payload", "level")

    def __init__(self, header, payload, mode, quality, end, ok_payload):
        self.header, self.payload, self.mode = header, payload, mode
        self.quality, self.end, self.ok_payload = quality, end, ok_payload
        self.level = 0.0


def header_payload_info(hdr):
    """(mode, payload length) from a decoded 32-byte header (see protocol.py)."""
    return (hdr[3] >> 4) & 0x0F, int.from_bytes(hdr[16:18], "big")


def quality_from_margin(margin):
    """AFSK decision margin -> 0..100 score."""
    return int(max(0, min(100, (margin - 0.25) / (1.4 - 0.25) * 100)))


def quality_from_evm(evm_db):
    return int(max(0, min(100, (-evm_db - 8) / (24 - 8) * 100)))


def decode_at(x, soft, sync_idx):
    """Try to decode a transmission whose sync word starts at sync_idx.
    Returns Decoded, or 'wait' if more audio is needed, or None if it isn't a frame."""
    first_center = sync_idx + 32 * SPB + SPB / 2.0
    hb, margin, nxt = afsk_read_bits(soft, first_center, HDR_CODED * 8)
    if hb is None:
        return "wait"
    hdr = decode_header(bits_to_bytes(hb))
    if hdr is None or hdr[0] != 0xA5:
        return None
    mode, plen = header_payload_info(hdr)
    q = quality_from_margin(margin)
    if plen == 0 or mode == 0:
        end = int(nxt + 8 * SPB)
        return Decoded(hdr, b"", 0, q, end, True)
    cl = coded_len(plen)
    if mode == UV1:
        pb, m2, nxt2 = afsk_read_bits(soft, nxt, cl * 8)
        if pb is None:
            return "wait"
        data, _ = decode_payload(bits_to_bytes(pb), plen)
        q2 = quality_from_margin(m2)
        return Decoded(hdr, data or b"", UV1, min(q, q2), int(nxt2), data is not None)
    if mode in (UV2, UV3):
        start = sync_idx + _PSK_START_BITS * SPB
        nsym = psk_total_symbols(mode, cl)
        end = start + nsym * PSK_SPS[mode] + 6 * PSK_SPS[mode] * RRC_SPAN
        if end >= len(x):
            return "wait"
        seg_from = max(0, start - 200)
        coded, evm = psk_demodulate(mode, x[seg_from:end + 200], cl, start - seg_from)
        if coded is None:
            return Decoded(hdr, b"", mode, 0, end, False)
        data, _ = decode_payload(coded, plen)
        return Decoded(hdr, data or b"", mode, quality_from_evm(evm), end, data is not None)
    return None
