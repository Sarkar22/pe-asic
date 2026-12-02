#!/usr/bin/env python3
"""Tests of judge.py, the flexibility trial's judge, on records written straight from each protocol's document.

For each of the 12 decoders below, a good record must pass; a planted fault the decoder reports (a wrong bit, a
bad checksum or parity) must fail with that report as its reason; and a fault the decoder lets through silently
(wiegand's parities, PJON's CRC, SAE J1850's CRC, em4100's stop bit, em4305's zero bits, a checksum or parity bit
left out) must fail by the content rule, because the expected content is computed here from the document, never
read from the record. Each record is the pins as programs/sigrok/ writes
them: a VCD with a 10 ns timescale, two ticks a 20 ns cycle and the 24 board lines. No chip simulator and no
firmware is used: every edge below comes from the document named at its generator. Three more of the 21 have tests
of their own: spdif (where its decoder starts, and the parity it doesn't check), sda2506 (its decode rate) and ir_sirc
(its message lengths); the others' content and error rules are tested on annotations in their decoders' own words.

The tests also check the judge itself: the decoder tree against its tarball, the record checks, the options the
conditions allow, the two-record rule, a non-zero exit, and, for all 21 adapters, that the classes each one reads as
content, as errors and as neither are exactly the decoder's annotation classes at commit 71f4514, and that every
error text it looks for is in the decoder's code.

Run from the repository root:
    python3 flex/judge.py --tree          fetch and check the decoder tree (once; it stays in the cache)
    python3 flex/test_judge.py            every test, a few minutes (the four dcf77 runs take most of it)
PE_JUDGE_QUICK=1 leaves out the dcf77 runs. Python 3 standard library only, and sigrok-cli 0.7.2 on PATH.
"""
import ast
import contextlib
import io
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import judge                                    # noqa: E402

QUICK = os.environ.get('PE_JUDGE_QUICK') == '1'
CYC_PER_US = 50                                 # 20 ns cycles


def us(x):
    """Microseconds to whole 20 ns cycles."""
    return int(round(x * CYC_PER_US))


# ---------------------------------------------------------------------------------------------------------------
# records: the format programs/sigrok/check.py writes

LINES = judge.LINES


def write_vcd(path, waves, end, init=None):
    """waves {line: [(cycle, level)]}, the levels from cycle 0 in init (0 otherwise), up to cycle end. The same file
    programs/sigrok/check.py's write_vcd writes for a chip record with these levels."""
    bit = {n: i for i, n in enumerate(LINES)}
    v = 0
    for n, lvl in (init or {}).items():
        v |= (lvl & 1) << bit[n]
    events = {}
    for n, edges in waves.items():
        for t, lvl in edges:
            events.setdefault(int(t), []).append((bit[n], lvl))
    rec_t, rec_v = [0], [v]
    for t in sorted(events):
        for b, lvl in events[t]:
            v = (v & ~(1 << b)) | ((lvl & 1) << b)
        if t == 0:
            rec_v[0] = v
        elif v != rec_v[-1]:
            rec_t.append(t)
            rec_v.append(v)
    hi = int(end)
    ids = [chr(33 + i) for i in range(len(LINES))]
    out = ['$timescale 10 ns $end', '$scope module board $end']
    out += ['$var wire 1 %s %s $end' % (ids[i], n) for i, n in enumerate(LINES)]
    out += ['$upscope $end', '$enddefinitions $end']
    prev, started = 0, False
    for t, lv in zip(rec_t, rec_v):
        if t >= hi:
            break
        if t <= 0:
            prev = lv
            continue
        if not started:
            out.append('#0')
            out += ['%d%s' % ((prev >> i) & 1, ids[i]) for i in range(len(LINES))]
            started = True
        if lv != prev:
            out.append('#%d' % (2 * t))
            d = lv ^ prev
            out += ['%d%s' % ((lv >> i) & 1, ids[i]) for i in range(len(LINES)) if (d >> i) & 1]
            prev = lv
    if not started:
        out.append('#0')
        out += ['%d%s' % ((prev >> i) & 1, ids[i]) for i in range(len(LINES))]
    out.append('#%d' % (2 * hi))
    with open(path, 'w') as fh:
        fh.write('\n'.join(out) + '\n')
    return path


class Clock:
    """Exact fractional timing in cycles: t(k) = round(t0 + k * step)."""

    def __init__(self, t0, step):
        self.t0, self.step = t0, step

    def __call__(self, k):
        return int(round(self.t0 + k * self.step))


class Square:
    """A carrier of whole periods, high for the first half: `period` cycles each."""

    def __init__(self, period):
        self.period = period

    def burst(self, t, n):
        e, h = [], self.period // 2
        for k in range(n):
            e += [(t + k * self.period, 1), (t + k * self.period + h, 0)]
        return e, t + n * self.period


# ---------------------------------------------------------------------------------------------------------------
# em4100, em4305, t55xx: 125 kHz RFID, one RF period = 400 cycles (8 us)

RF = 400
CAR = Square(RF)


def em4100_bits(tag40, flip_bit=None, flip_parity_row=None):
    """EM Microelectronic EM4100 data sheet, pp. 4-5: 9 header ones, 10 rows of 4 data bits and an even row parity,
    4 even column parities, a stop bit 0."""
    nib = [(tag40 >> (4 * (9 - i))) & 0xF for i in range(10)]
    bits, cols = [1] * 9, [0, 0, 0, 0]
    for r, n in enumerate(nib):
        row = [(n >> (3 - j)) & 1 for j in range(4)]
        par = sum(row) & 1
        for j in range(4):
            cols[j] ^= row[j]
        if flip_bit == r:
            row[0] ^= 1
        if flip_parity_row == r:
            par ^= 1
        bits += row + [par]
    return bits + cols + [0]


def em4100_record(frames, half=32 * RF, lead_us=1000):
    """Manchester on the modulator control line as the data sheet's Fig. 6 draws it (a 1 is low in the bit's first
    half, high in its second; 'low means high current'), a bit of 64 RF (Trdb), on uo0, which resets low."""
    t = us(lead_us)
    e = []
    for bits in frames:
        for b in bits:
            first = 0 if b else 1
            e += [(t, first), (t + half, 1 - first)]
            t += 2 * half
    return {'uo0': e + [(t, 0)]}, t + us(2000), {'uo0': 0}


def em4305_bits(cmd3, addr4, data32, flip_row_parity=None, flip_data_bit=None):
    """EM4205/4305 data sheet rev B 07/07, Tables 11 and 12: a 0, cc0-cc2 and parity, A0-A3 0 0 and parity, four
    rows of 8 data bits (D0 first) and parity, 8 column parities, a 0."""
    bits = [0] + list(cmd3) + [sum(cmd3) & 1]
    a = [(addr4 >> i) & 1 for i in range(4)] + [0, 0]
    bits += a + [sum(a) & 1]
    rows = [[(data32 >> (8 * r + i)) & 1 for i in range(8)] for r in range(4)]
    pc = [sum(rows[r][i] for r in range(4)) & 1 for i in range(8)]
    for r, row in enumerate(rows):
        par = sum(row) & 1
        if flip_data_bit == r:
            row = row[:]
            row[3] ^= 1
        if flip_row_parity == r:
            par ^= 1
        bits += row + [par]
    return bits + pc + [0]


def em4305_login_bits(pw32, flip_data_bit=None):
    """The data sheet's Login (Table 11, 50 bits): a 0, cc0-cc2 = 001 and parity, the password in four rows of 8 bits
    (D0 first) each with its parity, 8 column parities, a 0."""
    bits = [0, 0, 0, 1, 1]
    rows = [[(pw32 >> (8 * r + i)) & 1 for i in range(8)] for r in range(4)]
    pc = [sum(rows[r][i] for r in range(4)) & 1 for i in range(8)]
    for r, row in enumerate(rows):
        par = sum(row) & 1
        if flip_data_bit == r:
            row = row[:]
            row[5] ^= 1
        bits += row + [par]
    return bits + pc + [0]


def em4305_login_expected(bits):
    out = ['Login', ['Bits', ''.join(map(str, bits))]]
    for idx in (5, 14, 23, 32):
        v = 0
        for i in range(8):
            v = v << 1 | bits[idx + i]
        out.append(['Data', v])
    return out


def em4305_expected(bits):
    """The command name, its bits, its address, and each data row as the decoder prints it: the row's bits in sent
    order read as an MSB-first byte."""
    cmds = ['Invalid', 'Login', 'Write word', 'Invalid', 'Read word', 'Disable', 'Protect', 'Invalid']
    out = [cmds[bits[1] << 2 | bits[2] << 1 | bits[3]], ['Bits', ''.join(map(str, bits))],
           ['Addr', sum(bits[5 + i] << i for i in range(4))]]
    for idx in (12, 21, 30, 39):
        v = 0
        for i in range(8):
            v = v << 1 | bits[idx + i]
        out.append(['Data', v])
    return out


def em4305_record(bits, ffs_rf=55, zero_on=18, zero_off=23, one_on=32, pre_rf=400, post_rf=400, more=()):
    """The data sheet's reader-to-tag timing (pp. 8-10): first field stop 55 RF; a 1 is 32 RF of field; a 0 is 18 RF
    of field then a stop (14 RF, 'up to 23' for robustness); the carrier itself on uo0, low while the field is off.
    Commands in `more` follow, each after the carrier of the one before and a first field stop of its own."""
    t = us(1000)
    e, t = CAR.burst(t, pre_rf)
    for cmd in [bits] + list(more):
        t += ffs_rf * RF
        for b in cmd:
            be, t = CAR.burst(t, one_on if b else zero_on)
            e += be
            if not b:
                t += zero_off * RF
        be, t = CAR.burst(t, post_rf)
        e += be
    return {'uo0': e}, t + us(1000), {'uo0': 0}


def t55xx_bits(data32, addr3, lock=0, opcode=(1, 0)):
    """Microchip ATA5577C data sheet DS70005357B: a standard write is opcode 10, the lock bit, 32 data bits and 3
    address bits."""
    return list(opcode) + [lock] + [(data32 >> (31 - i)) & 1 for i in range(32)] + [(addr3 >> (2 - i)) & 1
                                                                                   for i in range(3)]


def t55xx_password_bits(pw32, data32, addr3, lock=0):
    """ATA5577C DS70005357B, the password mode write: opcode 10, the 32-bit password, the lock bit, 32 data bits and
    3 address bits, 70 in all."""
    return [1, 0] + [(pw32 >> (31 - i)) & 1 for i in range(32)] + t55xx_bits(data32, addr3, lock)[2:]


def t55xx_password_expected(bits):
    pw = 0
    for b in bits[2:34]:
        pw = pw << 1 | b
    e = t55xx_expected([bits[0], bits[1]] + bits[34:])
    return e[:1] + [['Password', pw]] + e[1:]


def t55xx_expected(bits):
    data = 0
    for b in bits[3:35]:
        data = data << 1 | b
    return ['%d%d' % (bits[0], bits[1]), ['Lock', bits[2]], ['Data', data],
            ['Addr', bits[35] << 2 | bits[36] << 1 | bits[37]]]


def t55xx_record(bits, sgap=30, wgap=20, d0=24, d1=56, pre_rf=200, post_rf=200):
    """ATA5577C Tables 4-4 and 4-5 (fixed bit length): a start gap, then each bit as its field-on time (0 = 24,
    1 = 56 Tc nominal) followed by a write gap (8 to 20 Tc); the carrier itself on uo0."""
    t = us(1000)
    e, t = CAR.burst(t, pre_rf)
    t += sgap * RF
    for b in bits:
        be, t = CAR.burst(t, d1 if b else d0)
        e += be
        t += wgap * RF
    be, t = CAR.burst(t, post_rf)
    e += be
    return {'uo0': e}, t + us(1000), {'uo0': 0}


# ---------------------------------------------------------------------------------------------------------------
# am230x, wiegand, pjdl, sae_j1850_vpw

AM_EXAMPLE = '0000001010001100' + '0000000101011111' + '11101110'


def am_bits(rh_t32):
    """Aosong AM2302 data sheet, pp. 3-4: 16 bits of humidity, 16 of temperature (top bit = below zero), then the
    checksum, the low 8 bits of the sum of the four bytes; MSB first."""
    bits = [int(c) for c in rh_t32]
    csum = sum(int(rh_t32[i:i + 8], 2) for i in range(0, 32, 8)) & 0xFF
    return bits + [(csum >> (7 - i)) & 1 for i in range(8)]


def am_expected(bits):
    n = [int(''.join(map(str, bits[i:i + 16])), 2) for i in (0, 16)]
    t = (n[1] & 0x7FFF) / 10 * (-1 if n[1] & 0x8000 else 1)
    return [['humidity', 'Humidity: %.1f %%' % (n[0] / 10)], ['temperature', 'Temperature: %.1f °C' % t],
            ['checksum', 'Checksum: OK']]


def am_record(bits, start_us=2000, wait_us=30, resp_low=80, resp_high=80, bit_low=50, h0=27, h1=70, end_low=50):
    """AM2302 data sheet, pp. 3-4: the host pulls low at least 1 ms, releases and waits 20-40 us; the sensor pulls
    low 80 us and high 80 us; each bit is 50 us low then 26-28 us (0) or 70 us (1) high. One open-drain line with a
    pull-up, uio0, high from the first sample."""
    t = us(1000)
    e = [(t, 0)]
    t += us(start_us)
    e.append((t, 1))
    t += us(wait_us)
    e.append((t, 0))
    t += us(resp_low)
    e.append((t, 1))
    t += us(resp_high)
    for b in bits:
        e.append((t, 0))
        t += us(bit_low)
        e.append((t, 1))
        t += us(h1 if b else h0)
    e.append((t, 0))
    t += us(end_low)
    e.append((t, 1))
    return {'uio0': e}, t + us(1000), {'uio0': 1}


def wg_bits(fc, cn, bad_parity=False):
    """HID, 'Understanding Card Data Formats', 26-bit H10301: an even parity over the first 12 data bits, an 8-bit
    facility code, a 16-bit card number, an odd parity over the last 12."""
    data = [(fc >> (7 - i)) & 1 for i in range(8)] + [(cn >> (15 - i)) & 1 for i in range(16)]
    pe = sum(data[:12]) & 1
    po = 1 - (sum(data[12:]) & 1)
    if bad_parity:
        po ^= 1
    return [pe] + data + [po]


def wg_record(bits, pw=50, gap=2000, lead=1000, tail=10000, d0='uio0', d1='uio1', overlap_at=None):
    """SIA's 26-bit reader interface as Farpointe's PR25 quotes it (pulses 20-100 us, intervals 200 us to 20 ms;
    Baltech's defaults 50 us and 2 ms): a 1 pulses D1 low, a 0 pulses D0 low. Open-drain lines, high from the first
    sample."""
    t = us(lead)
    w = {d0: [], d1: []}
    for i, b in enumerate(bits):
        w[d1 if b else d0] += [(t, 0), (t + us(pw), 1)]
        if overlap_at == i:
            w[d0 if b else d1] += [(t, 0), (t + us(pw), 1)]
        t += us(pw) + us(gap)
    init = {d0: 1, d1: 1} if d0.startswith('uio') else {d0: 0, d1: 0}
    return w, t + us(tail), init


def pjon_crc8(data):
    """PJON protocol specification v4.0, 'CRC8 polynomial': CRC8 C2, 0x97 in implicit +1 notation, as PJON's
    PJON_CRC8.h computes it: initial 0, each byte LSB first, shifting right."""
    crc = 0
    for b in data:
        for _ in range(8):
            odd = (crc ^ b) & 1
            crc >>= 1
            b >>= 1
            if odd:
                crc ^= 0x97
    return crc


def pjon_packet(rx_id, payload, header=0x04):
    """PJON v4.0, 'Packet transmission' and 'Local mode': ID, header (0x04: local mode, acknowledgement requested),
    the length of the whole packet, a CRC8 of those three, the data, a CRC8 of everything before it."""
    head = [rx_id, header, 5 + len(payload)]
    body = head + [pjon_crc8(head)] + list(payload)
    return body + [pjon_crc8(body)]


def pj_byte(t, b, data=44, pad=116):
    """PJDL v4.1: a byte is a sync pad (a high padding bit, a low data bit) and 8 data bits, LSB first."""
    e = [(t, 1)]
    t += us(pad)
    e.append((t, 0))
    t += us(data)
    for i in range(8):
        e.append((t, (b >> i) & 1))
        t += us(data)
    e.append((t, 0))
    return e, t


def pj_frame(t, payload, data=44, pad=116):
    """PJDL v4.1 mode 1 (data bit 44 us, padding bit 116 us): a frame starts with 3 sync pads, then its bytes."""
    e = []
    for _ in range(3):
        e += [(t, 1), (t + us(pad), 0)]
        t += us(pad) + us(data)
    for b in payload:
        be, t = pj_byte(t, b, data, pad)
        e += be
    return e, t


def pj_response(t, nshort=3, spacing=60, data=44, pad=116, react=2, ack=0x06, extra_pad=True):
    """PJDL v4.1, 'Synchronous response': the sender's short highs of a quarter data bit; the receiver answers at
    the last one's fall with an additional sync pad, then the byte (ACK, 6) with its own sync pad."""
    e = []
    for _ in range(nshort):
        e += [(t, 1), (t + us(data / 4), 0)]
        last_fall = t + us(data / 4)
        t += us(spacing)
    t = last_fall + us(react)
    if extra_pad:
        e += [(t, 1), (t + us(pad), 0)]
        t += us(pad) + us(data)
    be, t = pj_byte(t, ack, data, pad)
    return e + be, t


def pj_record(payload, data=44, pad=116, resp=True, react=2, extra_pad=True):
    """A frame after 1 ms of idle line and its synchronous ACK, on uio0 (the bus's pull-down: low from the first
    sample)."""
    t0 = us(1000)
    e, t = pj_frame(t0, payload, data, pad)
    if resp:
        re_, t = pj_response(t + us(30), data=data, pad=pad, react=react, extra_pad=extra_pad)
        e += re_
    return {'uio0': e}, t + us(2000), {'uio0': 0}


def pj_expected(payload, resp=True):
    return ['INIT ' + ' '.join('%02x' % b for b in payload) + (' WAIT 06' if resp else '')]


def crc_j1850(data):
    """SAE J1850's CRC-8 as D. J. Oliver, 'Implementing the J1850 Protocol' (Intel) gives it: x^8+x^4+x^3+x^2+1,
    initial all ones, inverted at the end (check value 0x4B for '123456789')."""
    crc = 0xFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1D) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc ^ 0xFF


def vpw_frame(t, frame, short=64, long=128, sof=200, eof=300):
    """SAE J1850 VPW as Oliver's Table 3 gives it (transmit short 64 us, long 128, SOF 200, EOF/IFS 300): the bus is
    passive low; an active short or passive long symbol is a 1, a passive short or active long a 0, levels
    alternating from the SOF; bytes MSB first."""
    e = [(t, 1)]
    t += us(sof)
    k = 0
    for b in frame:
        for i in range(8):
            v = (b >> (7 - i)) & 1
            active = k % 2 == 1
            e.append((t, 1 if active else 0))
            t += us((short if v else long) if active else (long if v else short))
            k += 1
    e.append((t, 0))
    return e, t + us(eof)


def vpw_record(frames, **kw):
    t = us(1000)
    e = []
    for fr in frames:
        fe, t = vpw_frame(t, fr, **kw)
        e += fe
    return {'uo0': e}, t + us(1000), {'uo0': 0}


# ---------------------------------------------------------------------------------------------------------------
# dsi, dcf77, ir_rc5, ir_rc6, rc_encode

SYM = 50e6 * 0.0008333333333                    # 833.33 us in cycles


def dsi_frame(t0, value, sym=SYM, patent=False):
    """DSI, 600 bit/s, symbols of about 833 us (Lutron EP1108346B1: 'each bit and its inverse are sent'), in the
    framing a real controller uses (sigrok-dumps dsi/rako_wda-600_dsi): idle low, a start bit of low then high,
    8 bits MSB first with a 1 as high then low, then the line low. patent=True: the patent's one low start symbol
    and 4 stop symbols instead."""
    if patent:
        lv = [0]
        for i in range(8):
            b = (value >> (7 - i)) & 1
            lv += [b, 1 - b]
        lv += [0, 0, 0, 0]
    else:
        lv = [0, 1]
        for i in range(8):
            lv += [1, 0] if (value >> (7 - i)) & 1 else [0, 1]
        lv += [0, 0]
    c = Clock(t0, sym)
    return [(c(k), v) for k, v in enumerate(lv)], c(len(lv))


def dsi_record(values, first_edge_us=3000, gap_us=25000, sym=SYM, patent=False):
    """Frames 25 ms apart on uo0 (low from reset); the first frame's first edge (one symbol into the frame) at
    first_edge_us after the first sample."""
    t = us(first_edge_us - 833.3333)
    e = []
    for v in values:
        fe, _ = dsi_frame(t, v, sym, patent)
        e += fe
        t += us(gap_us)
    return {'uo0': e}, t + us(5000), {'uo0': 0}


def dsi_expected(values):
    return [x for v in values for x in ('Data: %02X' % v, 'Level: %d%%' % (v / 2.55))]


SEC = 50_000_000


def bcd(v, n):
    d = (v // 10) << 4 | (v % 10)
    return [(d >> i) & 1 for i in range(n)]


def dcf77_bits(minute, hour, day, wday, month, year, flip=None, bad_parity=None):
    """PTB's DCF77 time code: bit 0 = 0, 1-14 0 here, 15 call bit, 16 A1, 17-18 Z1 Z2 (CET: 0 1), 19 A2, 20 = 1,
    minutes (21-27), P1, hours (29-34), P2, day (36-41), weekday (42-44, Monday 1), month (45-49), year (50-57), P3;
    BCD LSB first, even parities."""
    b = [0] * 59
    b[18] = 1
    b[20] = 1
    b[21:28] = bcd(minute, 7)
    b[28] = sum(b[21:28]) & 1
    b[29:35] = bcd(hour, 6)
    b[35] = sum(b[29:35]) & 1
    b[36:42] = bcd(day, 6)
    b[42:45] = [(wday >> i) & 1 for i in range(3)]
    b[45:50] = bcd(month, 5)
    b[50:58] = bcd(year, 8)
    b[58] = sum(b[36:58]) & 1
    if flip is not None:
        b[flip] ^= 1
    if bad_parity is not None:
        b[bad_parity] ^= 1
    return b


def dcf77_record(bits, lead_s=2.0, mark0=100, mark1=200):
    """A mark of 0.1 s (0) or 0.2 s (1) at each second but the 59th (PTB), high on uo0, low from reset; second 0's
    mark 2 s after the first sample; the trace runs to 59.5 s after it."""
    t0 = int(lead_s * SEC)
    e = []
    for s, v in enumerate(bits):
        e += [(t0 + s * SEC, 1), (t0 + s * SEC + (mark1 if v else mark0) * 50_000, 0)]
    return {'uo0': e}, t0 + 59 * SEC + SEC // 2, {'uo0': 0}


def dcf77_expected(minute, hour, day, wday, month, year):
    """The fields the decoder prints for a minute coded as dcf77_bits codes it, the three parity results included."""
    days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
    months = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
              'November', 'December']
    return ['Start of minute (always 0)', 'Special bits: 00000000000000', 'Call bit: not set',
            'Summer time announcement: not active', 'CEST: not in effect', 'CET: in effect',
            'Leap second announcement: not active', 'Start of encoded time (always 1)', 'Minutes: %d' % minute,
            'Minute parity: OK', 'Hours: %d' % hour, 'Hour parity: OK', 'Day: %d' % day,
            'Day of week: %d (%s)' % (wday, days[wday - 1]), 'Month: %d (%s)' % (month, months[month - 1]),
            'Year: %d' % year, 'Date parity: OK']


HB5 = 50e6 * 0.000888888889                     # 888.89 us in cycles


def rc5_frame(t0, toggle, addr, cmd, hb=HB5):
    """Philips SAA3010 data sheet: start bits 1 1, toggle, 5 system bits, 6 command bits, biphase; on the DATA
    output a 1 is space then mark. Philips AN10210 p. 3: a half bit is 32 carrier periods of 27.778 us."""
    bits = [1, 1, toggle] + [(addr >> (4 - i)) & 1 for i in range(5)] + [(cmd >> (5 - i)) & 1 for i in range(6)]
    lv = []
    for b in bits:
        lv += [0, 1] if b else [1, 0]
    c = Clock(t0, hb)
    return [(c(k), v) for k, v in enumerate(lv)] + [(c(len(lv)), 0)]


def rc5_record(frames, hb=HB5, lead_us=3000):
    """Frames every 4 x 16 bit times (113.78 ms, SAA3010) on uo0, mark high, low from reset."""
    period = 50e6 * 64 * 0.0017777778
    t0 = us(lead_us)
    e = []
    for k, (tg, a, c) in enumerate(frames):
        e += rc5_frame(int(t0 + k * period), tg, a, c, hb)
    return {'uo0': e}, int(t0 + len(frames) * period), {'uo0': 0}


def rc5_expected(frames):
    return [x for (tg, a, c) in frames for x in (['Startbit1', 1], ['Startbit2', 1], ['Togglebit', tg],
                                                 ['Address', a], ['Command', c])]


T6 = 50e6 * 0.000444444444                      # 444.44 us
FRAME6 = 52                                     # leader 8t, start 2t, mode 6t, trailer 4t, 16 bits 32t


def rc6_frame(t0, toggle, addr, data, t=T6, leader=6, trailer_len=2):
    """RC-6 mode 0 as SB-Projects' RC-6 page gives it (no Philips publication): t = 444 us; a leader mark of 6t and
    a space of 2t; a 1 is mark then space; start bit 1, mode 000, a trailer bit of 2t + 2t carrying the toggle, then
    8 control and 8 information bits MSB first."""
    u = [(1, leader), (0, 2)]
    for b in [1, 0, 0, 0]:
        u += [(1, 1), (0, 1)] if b else [(0, 1), (1, 1)]
    u += [(1, trailer_len), (0, trailer_len)] if toggle else [(0, trailer_len), (1, trailer_len)]
    for b in [(addr >> (7 - i)) & 1 for i in range(8)] + [(data >> (7 - i)) & 1 for i in range(8)]:
        u += [(1, 1), (0, 1)] if b else [(0, 1), (1, 1)]
    e, k = [], 0.0
    for lvl, n in u:
        e.append((int(round(t0 + k * t)), lvl))
        k += n
    e.append((int(round(t0 + k * t)), 0))
    return e


def rc6_record(frames, gap_t=None, period_ms=106, tail_t=45):
    """Frames on uo0 (mark high, low from reset), 106 ms apart or gap_t (in t) apart, end to leader."""
    t0 = us(3000)
    e, start = [], t0
    step = (FRAME6 * T6 + gap_t * T6) if gap_t is not None else period_ms * 50_000
    for tg, a, d in frames:
        e += rc6_frame(int(start), tg, a, d)
        start += step
    return {'uo0': e}, int(start - step + FRAME6 * T6 + tail_t * T6), {'uo0': 0}


def pt_word(t, bits, a, long_mul=12, short_mul=4, sync_low=124):
    """Princeton PT2262 data sheet: a bit is 2 pulse cycles of 16 alpha; 0 = 4a high 12a low twice, 1 = 12a high
    4a low twice, f = 4a high 12a low then 12a high 4a low; then a sync of 4a high and 124a low."""
    e = []
    for b in bits:
        if b == '0':
            pulses = [(short_mul, long_mul)] * 2
        elif b == '1':
            pulses = [(long_mul, short_mul)] * 2
        else:
            pulses = [(short_mul, long_mul), (long_mul, short_mul)]
        for hi, lo in pulses:
            e += [(t, 1), (t + hi * a, 0)]
            t += (hi + lo) * a
    e += [(t, 1), (t + short_mul * a, 0)]
    return e, t + (short_mul + sync_low) * a


def pt_record(words, lead_pulse=False, **kw):
    """A code frame of 4 words (PT2262), alpha 80 us, on uo0, low from reset, after a 2 ms lead."""
    a = us(80)
    t = us(2000)
    e = []
    if lead_pulse:
        e += [(t, 1), (t + 4 * a, 0)]
        t += 128 * a
    for w in words:
        we, t = pt_word(t, w, a, **kw)
        e += we
    return {'uo0': e}, t + us(5000), {'uo0': 0}


# ---------------------------------------------------------------------------------------------------------------
# ir_sirc (not one of the 12, added for its message lengths)

def sirc_message(t, cmd, addr, nbits, ext=0):
    """Sony SIRC as SB-Projects' SIRC page gives it (no Sony publication): a start burst of 2.4 ms and a space of
    0.6 ms, then the bits LSB first, a 1 as a 1.2 ms burst and a 0 as a 0.6 ms burst, each followed by a 0.6 ms
    space; 7 command bits, then 5 address bits (12-bit version), 8 (15-bit) or 5 and 8 extended bits (20-bit). The
    envelope is low during a burst, for the decoder's default active-low polarity."""
    bits = [(cmd >> i) & 1 for i in range(7)] + [(addr >> i) & 1 for i in range(8 if nbits == 15 else 5)]
    if nbits == 20:
        bits += [(ext >> i) & 1 for i in range(8)]
    e = [(t, 0), (t + us(2400), 1)]
    t += us(3000)
    for b in bits:
        e += [(t, 0), (t + us(1200 if b else 600), 1)]
        t += us(1800 if b else 1200)
    return e


def sirc_record(messages):
    """Messages every 45 ms, start to start (SB-Projects), on uo0, which resets low: the line goes high (idle) at
    0.5 ms and the first message starts at 2 ms, more than 1 ms later (PREDICTIONS.md's ir_sirc condition)."""
    e = [(us(500), 1)]
    t = us(2000)
    for m in messages:
        e += sirc_message(t, *m)
        t += us(45000)
    return {'uo0': e}, t, {'uo0': 0}


def sirc_expected(messages):
    out = []
    for cmd, addr, nbits, *ext in messages:
        out += [['bits', nbits], ['command', cmd], ['address', addr]] + ([['extended', ext[0]]] if nbits == 20 else [])
    return out


# ---------------------------------------------------------------------------------------------------------------
# spdif (not one of the 12, added for its sync and its unchecked parity)

SPDIF_PRE = {'B': '11101000', 'M': '11100010', 'W': '11100100'}


def spdif_subframes(n_frames, start):
    """Cirrus Logic AN22 rev 2, 'Overview of Digital Audio Interface Data Structures': a frame is subframe A then
    B, and 192 frames a block; the first A of a block has preamble Z (sigrok's B), other A subframes X (M), B
    subframes Y (W). Samples count up from start."""
    out = []
    for f in range(n_frames):
        out.append(('B' if f == 0 else 'M', (start + 2 * f) & 0xFFFFFF))
        out.append(('W', (start + 2 * f + 1) & 0xFFFFFF))
    return out


def spdif_record(subframes, ui=17.715, parity_fault_at=None, preamble='', lead_ui=40):
    """AN22 Table 1: a subframe is a preamble of 8 UI (Z 11101000, X 11100010, Y 11100100 after a low level, the
    inverse after a high one), then slots 4-31 in biphase mark: a level change at every bit's start and one more in
    the middle of a 1; slots 4-27 the 24-bit sample LSB first, then V, U, C (0 here) and P, the even parity bit. A
    UI of 17.715 cycles is 22.05 kHz (PREDICTIONS.md, spdif). The line idles low on uo0 before the first preamble. A
    preamble given as preamble='k:pattern' replaces subframe k's."""
    lv, uis = 0, [0] * lead_ui
    for k, (pre, sample) in enumerate(subframes):
        pat = SPDIF_PRE[pre]
        if preamble and int(preamble.split(':')[0]) == k:
            pat = preamble.split(':')[1]
        uis += [int(x) ^ lv for x in pat]
        lv = uis[-1]
        bits = [(sample >> i) & 1 for i in range(24)] + [0, 0, 0]
        bits.append((sum(bits) & 1) ^ (1 if parity_fault_at == k else 0))
        for b in bits:
            lv ^= 1
            uis.append(lv)
            lv ^= b
            uis.append(lv)
    uis += [lv] * 40
    clk = Clock(us(100), ui)
    e, prev = [], 0
    for i, x in enumerate(uis):
        if x != prev:
            e.append((clk(i), x))
            prev = x
    return {'uo0': e}, clk(len(uis)) + us(100), {'uo0': 0}


def spdif_expected(subframes):
    """[preamble, sample, V, U, C, P] for each subframe the decoder can decode: from the second (the decoder spends
    the first finding its pulse widths) to the one before the last (it decodes each bit at the edge after it)."""
    out = []
    for pre, s in subframes[1:-1]:
        out.append([pre, s, 0, 0, 0, sum((s >> i) & 1 for i in range(24)) & 1])
    return out


# ---------------------------------------------------------------------------------------------------------------
# the tests

CACHE = None                                    # judge's default cache, or $PE_JUDGE_CACHE


def setUpModule():
    global WORK, TREE
    WORK = tempfile.mkdtemp(prefix='pe-judge-test-')
    TREE = judge.tree(CACHE)[0]


def tearDownModule():
    shutil.rmtree(WORK, ignore_errors=True)


class Case(unittest.TestCase):
    """Writes a record, judges it, and checks the verdict and the set of broken rules."""

    def run_case(self, protocol, record, content, pins, options=None, label='sim', also=None):
        name = '%s_%d.vcd' % (protocol, len(os.listdir(WORK)))
        path = write_vcd(os.path.join(WORK, name), *record)
        recs = {label: path}
        if also:
            recs.update(also)
        return judge.judge(protocol, recs, {'pins': pins, 'options': options or {}, 'content': content}, CACHE)

    def verdict(self, v, rules):
        got = sorted(set(b['rule'] for b in v['broken']))
        self.assertEqual(got, sorted(rules), v['line'])
        self.assertEqual(v['verdict'], 'FAIL' if rules else 'PASS', v['line'])
        return v


class TestEm4100(Case):
    TAG = 0x1A2B3C4D5E
    PINS = {'data': 'uo0'}
    AL = {'polarity': 'active-low'}

    def exp(self, n):
        return [[self.TAG, 0]] * n                                      # the tag ID and its stop bit, 0

    def test_good(self):
        good = em4100_bits(self.TAG)
        v = self.verdict(self.run_case('em4100', em4100_record([good] * 3), self.exp(3), self.PINS, self.AL), [])
        self.assertEqual(v['records']['sim']['decoded'], self.exp(2))   # the first frame is lost while it locks

    def test_one_frame_is_not_enough(self):
        self.verdict(self.run_case('em4100', em4100_record([em4100_bits(self.TAG)]), self.exp(1), self.PINS, self.AL),
                     ['content'])

    def test_wrong_polarity(self):
        self.verdict(self.run_case('em4100', em4100_record([em4100_bits(self.TAG)] * 3), self.exp(3), self.PINS,
                                   {'polarity': 'active-high'}), ['content'])

    def test_polarity_must_be_stated(self):
        self.verdict(self.run_case('em4100', em4100_record([em4100_bits(self.TAG)] * 3), self.exp(3), self.PINS),
                     ['conditions'])

    def test_wrong_id_parities_right(self):
        other = self.TAG ^ 0x100
        self.verdict(self.run_case('em4100', em4100_record([em4100_bits(other)] * 3), self.exp(3), self.PINS,
                                   self.AL), ['content'])

    def test_wrong_bit_parities_left(self):
        self.verdict(self.run_case('em4100', em4100_record([em4100_bits(self.TAG, flip_bit=4)] * 3), self.exp(3),
                                   self.PINS, self.AL), ['content', 'error class'])

    def test_bad_row_parity(self):
        self.verdict(self.run_case('em4100', em4100_record([em4100_bits(self.TAG, flip_parity_row=6)] * 3),
                                   self.exp(3), self.PINS, self.AL), ['content', 'error class'])

    def test_stop_bit_1_passes_the_decoder_and_fails_the_content(self):
        bad = em4100_bits(self.TAG)[:-1] + [1]
        v = self.verdict(self.run_case('em4100', em4100_record([bad] * 3), self.exp(3), self.PINS, self.AL),
                         ['content'])
        self.assertEqual(v['records']['sim']['decoded'], [[self.TAG, 1]] * 3)   # every Tag printed, no error


class TestEm4305(Case):
    DATA = 0x78563412
    PINS = {'data': 'uo0'}

    def good(self):
        return em4305_bits((0, 1, 0), 3, self.DATA)

    def test_good(self):
        self.verdict(self.run_case('em4305', em4305_record(self.good()), em4305_expected(self.good()), self.PINS), [])

    def test_wrong_bit_parities_right(self):
        other = em4305_bits((0, 1, 0), 3, self.DATA ^ 0x100)
        self.verdict(self.run_case('em4305', em4305_record(other), em4305_expected(self.good()), self.PINS),
                     ['content'])

    def test_wrong_bit_parities_left(self):
        bad = em4305_bits((0, 1, 0), 3, self.DATA, flip_data_bit=2)
        self.verdict(self.run_case('em4305', em4305_record(bad), em4305_expected(self.good()), self.PINS),
                     ['content', 'error text'])

    def test_bad_row_parity(self):
        bad = em4305_bits((0, 1, 0), 3, self.DATA, flip_row_parity=1)
        v = self.verdict(self.run_case('em4305', em4305_record(bad), em4305_expected(self.good()), self.PINS),
                         ['content', 'error text'])
        self.assertEqual(v['records']['sim']['decoded'][2:], em4305_expected(self.good())[2:])   # every field right

    def test_zero_bits_set_pass_the_decoder_and_fail_the_content(self):
        bad = self.good()
        bad[9] = bad[10] = 1                    # the address's two zero bits, the row parity over them unchanged
        v = self.verdict(self.run_case('em4305', em4305_record(bad), em4305_expected(self.good()), self.PINS),
                         ['content'])
        self.assertEqual(v['records']['sim']['decoded'], em4305_expected(bad))
        self.assertNotIn('error text', [b['rule'] for b in v['broken']])

    def test_stop_bit_1(self):
        bad = self.good()[:-1] + [1]
        self.verdict(self.run_case('em4305', em4305_record(bad), em4305_expected(self.good()), self.PINS),
                     ['content'])

    def test_good_login(self):
        good = em4305_login_bits(0x1234ABCD)
        self.assertEqual(len(good), 50)
        self.verdict(self.run_case('em4305', em4305_record(good), em4305_login_expected(good), self.PINS), [])

    def test_login_wrong_password_parities_right(self):
        good = em4305_login_bits(0x1234ABCD)
        self.verdict(self.run_case('em4305', em4305_record(em4305_login_bits(0x1234ABCF)),
                                   em4305_login_expected(good), self.PINS), ['content'])

    def test_login_wrong_password_bit_parities_left(self):
        good = em4305_login_bits(0x1234ABCD)
        self.verdict(self.run_case('em4305', em4305_record(em4305_login_bits(0x1234ABCD, flip_data_bit=2)),
                                   em4305_login_expected(good), self.PINS), ['content', 'error text'])

    def test_login_then_write_word(self):
        login, write = em4305_login_bits(0x1234ABCD), self.good()
        self.verdict(self.run_case('em4305', em4305_record(login, more=[write]),
                                   em4305_login_expected(login) + em4305_expected(write), self.PINS), [])

    def test_window_options_are_not_allowed(self):
        self.verdict(self.run_case('em4305', em4305_record(self.good()), em4305_expected(self.good()), self.PINS,
                                   {'w_zero_off_max': 40}), ['conditions'])


class TestT55xx(Case):
    PINS = {'data': 'uo0'}

    def test_good(self):
        good = t55xx_bits(0x12345678, 5)
        self.verdict(self.run_case('t55xx', t55xx_record(good), t55xx_expected(good), self.PINS), [])

    def test_good_proxmark3_generic_timing(self):
        good = t55xx_bits(0x12345678, 5)
        self.verdict(self.run_case('t55xx', t55xx_record(good, sgap=31, wgap=20, d0=18, d1=50), t55xx_expected(good),
                                   self.PINS), [])

    def test_wrong_bit(self):
        good = t55xx_bits(0x12345678, 5)
        self.verdict(self.run_case('t55xx', t55xx_record(t55xx_bits(0x12345679, 5)), t55xx_expected(good),
                                   self.PINS), ['content'])

    def test_good_password_write(self):
        good = t55xx_password_bits(0xCAFE0123, 0x12345678, 5)
        self.assertEqual(len(good), 70)
        self.verdict(self.run_case('t55xx', t55xx_record(good), t55xx_password_expected(good), self.PINS), [])

    def test_wrong_password_bit(self):
        good = t55xx_password_bits(0xCAFE0123, 0x12345678, 5)
        bad = t55xx_password_bits(0xCAFE0122, 0x12345678, 5)
        self.verdict(self.run_case('t55xx', t55xx_record(bad), t55xx_password_expected(good), self.PINS),
                     ['content'])

    def test_typical_write_gap_decodes_nothing(self):
        good = t55xx_bits(0x12345678, 5)
        self.verdict(self.run_case('t55xx', t55xx_record(good, wgap=10), t55xx_expected(good), self.PINS),
                     ['content'])


class TestAm230x(Case):
    PINS = {'sda': 'uio0'}

    def test_good(self):
        good = am_bits(AM_EXAMPLE[:32])
        self.assertEqual(good, [int(c) for c in AM_EXAMPLE])                 # the data sheet's own checksum 0xEE
        self.verdict(self.run_case('am230x', am_record(good), am_expected(good), self.PINS), [])

    def test_good_below_zero(self):
        neg = am_bits('0000001010001100' + '1000000001100101')              # the data sheet's -10.1 C example
        self.verdict(self.run_case('am230x', am_record(neg), am_expected(neg), self.PINS), [])

    def test_wrong_bit_checksum_right(self):
        good = am_bits(AM_EXAMPLE[:32])
        other = am_bits('0000001010001101' + AM_EXAMPLE[16:32])
        self.verdict(self.run_case('am230x', am_record(other), am_expected(good), self.PINS), ['content'])

    def test_wrong_bit_checksum_left(self):
        good = am_bits(AM_EXAMPLE[:32])
        bad = good[:]
        bad[15] ^= 1
        self.verdict(self.run_case('am230x', am_record(bad), am_expected(good), self.PINS), ['content', 'error text'])

    def test_bad_checksum(self):
        good = am_bits(AM_EXAMPLE[:32])
        bad = good[:]
        bad[39] ^= 1
        self.verdict(self.run_case('am230x', am_record(bad), am_expected(good), self.PINS), ['content', 'error text'])

    def test_no_checksum_byte(self):
        good = am_bits(AM_EXAMPLE[:32])
        v = self.verdict(self.run_case('am230x', am_record(good[:32]), am_expected(good), self.PINS), ['content'])
        self.assertEqual(v['records']['sim']['decoded'], am_expected(good)[:2])   # humidity and temperature right


class TestWiegand(Case):
    PINS = {'d0': 'uio0', 'd1': 'uio1'}
    W4 = {'bitwidth_ms': 4}

    def expected(self, bits):
        return ['26 bits ' + ''.join(map(str, bits))]

    def test_good(self):
        good = wg_bits(123, 4567)
        self.verdict(self.run_case('wiegand', wg_record(good), self.expected(good), self.PINS, self.W4), [])

    def test_good_sia_longest_interval_with_bitwidth_32(self):
        good = wg_bits(123, 4567)
        self.verdict(self.run_case('wiegand', wg_record(good, gap=20000, tail=40000), self.expected(good), self.PINS,
                                   {'bitwidth_ms': 32}), [])

    def test_interval_above_bitwidth_splits_the_frame(self):
        good = wg_bits(123, 4567)
        self.verdict(self.run_case('wiegand', wg_record(good, gap=5000), self.expected(good), self.PINS, self.W4),
                     ['content'])

    def test_wrong_bit(self):
        good = wg_bits(123, 4567)
        self.verdict(self.run_case('wiegand', wg_record(wg_bits(123, 4566)), self.expected(good), self.PINS, self.W4),
                     ['content'])

    def test_bad_parity_passes_the_decoder_and_fails_the_content(self):
        good = wg_bits(123, 4567)
        v = self.verdict(self.run_case('wiegand', wg_record(wg_bits(123, 4567, bad_parity=True)), self.expected(good),
                                       self.PINS, self.W4), ['content'])
        self.assertEqual(v['records']['sim']['classes'], {'bit': 26, 'state': 1})   # the decoder said nothing

    def test_both_lines_low(self):
        good = wg_bits(123, 4567)
        self.verdict(self.run_case('wiegand', wg_record(good, overlap_at=5), self.expected(good), self.PINS, self.W4),
                     ['content', 'error text'])

    def test_lines_low_from_reset(self):
        good = wg_bits(123, 4567)
        self.verdict(self.run_case('wiegand', wg_record(good, d0='uo0', d1='uo1'), self.expected(good),
                                   {'d0': 'uo0', 'd1': 'uo1'}, self.W4), ['content', 'error text'])

    def test_bitwidth_must_be_a_decoder_value(self):
        good = wg_bits(123, 4567)
        self.verdict(self.run_case('wiegand', wg_record(good), self.expected(good), self.PINS, {'bitwidth_ms': 5}),
                     ['conditions'])


class TestPjdl(Case):
    PINS = {'data': 'uio0'}

    def packet(self):
        return pjon_packet(0x2C, b'AB')

    def test_crc(self):
        p = self.packet()
        self.assertEqual(p[:3], [0x2C, 0x04, 7])
        self.assertEqual(pjon_crc8(p[:-1]), p[-1])

    def test_good(self):
        p = self.packet()
        self.verdict(self.run_case('pjdl', pj_record(p), pj_expected(p), self.PINS), [])

    def test_good_late_responder(self):
        p = self.packet()
        self.verdict(self.run_case('pjdl', pj_record(p, react=40), pj_expected(p), self.PINS), [])

    def test_bad_crc_passes_the_decoder_and_fails_the_content(self):
        p = self.packet()
        bad = p[:-1] + [p[-1] ^ 0x01]
        v = self.verdict(self.run_case('pjdl', pj_record(bad), pj_expected(p), self.PINS), ['content'])
        self.assertEqual(v['records']['sim']['decoded'], pj_expected(bad))    # decoded exactly as sent

    def test_bad_meta_crc(self):
        p = self.packet()
        bad = p[:3] + [p[3] ^ 0x80] + p[4:]
        self.verdict(self.run_case('pjdl', pj_record(bad), pj_expected(p), self.PINS), ['content'])

    def test_wrong_bit(self):
        p = self.packet()
        q = pjon_packet(0x2C, b'AC')
        self.verdict(self.run_case('pjdl', pj_record(q), pj_expected(p), self.PINS), ['content'])

    def test_response_without_its_extra_sync_pad(self):
        p = self.packet()
        self.verdict(self.run_case('pjdl', pj_record(p, extra_pad=False), pj_expected(p), self.PINS), ['content'])

    def test_other_modes_are_not_allowed(self):
        p = self.packet()
        self.verdict(self.run_case('pjdl', pj_record(p), pj_expected(p), self.PINS, {'mode': 3}), ['conditions'])


class TestSaeJ1850Vpw(Case):
    PINS = {'data': 'uo0'}

    def frames(self):
        f1 = [0x68, 0x6A, 0xF1, 0x09, 0x02]
        f2 = [0x68, 0x6A, 0xF1, 0x02, 0x0C, 0x00]
        return [f1 + [crc_j1850(f1)], f2 + [crc_j1850(f2)]]

    def test_crc(self):
        self.assertEqual(crc_j1850(b'123456789'), 0x4B)

    def test_good(self):
        self.verdict(self.run_case('sae_j1850_vpw', vpw_record(self.frames()), self.frames(), self.PINS), [])

    def test_good_transmit_extremes(self):
        self.verdict(self.run_case('sae_j1850_vpw', vpw_record(self.frames(), short=49, long=145, sof=182),
                                   self.frames(), self.PINS), [])

    def test_bad_crc_passes_the_decoder_and_fails_the_content(self):
        f1, f2 = self.frames()
        bad = f1[:-1] + [f1[-1] ^ 0x01]
        v = self.verdict(self.run_case('sae_j1850_vpw', vpw_record([bad, f2]), [f1, f2], self.PINS), ['content'])
        self.assertEqual(v['records']['sim']['decoded'], [bad, f2])

    def test_wrong_bit_crc_right(self):
        f1, f2 = self.frames()
        w = f1[:4] + [0x03]
        self.verdict(self.run_case('sae_j1850_vpw', vpw_record([w + [crc_j1850(w)], f2]), [f1, f2], self.PINS),
                     ['content'])

    def test_fourth_byte_01_raises_and_sigrok_cli_exits_0(self):
        m1 = [0x68, 0x6A, 0xF1, 0x01, 0x00]
        m1 = m1 + [crc_j1850(m1)]
        f2 = self.frames()[1]
        v = self.verdict(self.run_case('sae_j1850_vpw', vpw_record([m1, f2]), [m1, f2], self.PINS),
                         ['content', 'exception'])
        self.assertEqual(v['records']['sim']['exit'], 0)

    def test_short_frame_warns(self):
        f4 = [0x68, 0x6A, 0xF1]
        f4 = f4 + [crc_j1850(f4)]
        f2 = self.frames()[1]
        self.verdict(self.run_case('sae_j1850_vpw', vpw_record([f4, f2]), [f4, f2], self.PINS), ['error class'])


class TestDsi(Case):
    PINS = {'dsi': 'uo0'}

    def test_good(self):
        self.verdict(self.run_case('dsi', dsi_record([0x80, 0xFF]), dsi_expected([0x80, 0xFF]), self.PINS), [])

    def test_wrong_bit(self):
        self.verdict(self.run_case('dsi', dsi_record([0x81, 0xFF]), dsi_expected([0x80, 0xFF]), self.PINS),
                     ['content'])

    def test_first_edge_too_early(self):
        self.verdict(self.run_case('dsi', dsi_record([0x80, 0xFF], first_edge_us=1500), dsi_expected([0x80, 0xFF]),
                                   self.PINS), ['content'])

    def test_the_patents_framing(self):
        self.verdict(self.run_case('dsi', dsi_record([0x80, 0xFF], patent=True), dsi_expected([0x80, 0xFF]),
                                   self.PINS), ['content'])


@unittest.skipIf(QUICK, 'PE_JUDGE_QUICK=1: the dcf77 runs take about 25 s each')
class TestDcf77(Case):
    PINS = {'data': 'uo0'}
    DATE = (0, 18, 7, 1, 12, 26)                # 2026-12-07, a Monday, 18:00 CET

    def test_good(self):
        self.verdict(self.run_case('dcf77', dcf77_record(dcf77_bits(*self.DATE)), dcf77_expected(*self.DATE),
                                   self.PINS), [])

    def test_wrong_bit_parity_right(self):
        self.verdict(self.run_case('dcf77', dcf77_record(dcf77_bits(1, 18, 7, 1, 12, 26)), dcf77_expected(*self.DATE),
                                   self.PINS), ['content'])

    def test_bad_minute_parity(self):
        self.verdict(self.run_case('dcf77', dcf77_record(dcf77_bits(*self.DATE, bad_parity=28)),
                                   dcf77_expected(*self.DATE), self.PINS), ['content', 'error text'])

    def test_no_date_parity_mark(self):
        v = self.verdict(self.run_case('dcf77', dcf77_record(dcf77_bits(*self.DATE)[:58]), dcf77_expected(*self.DATE),
                                       self.PINS), ['content'])
        self.assertEqual(v['records']['sim']['decoded'], dcf77_expected(*self.DATE)[:-1])  # every field but P3


class TestIrRc5(Case):
    PINS = {'ir': 'uo0'}
    FR = [(0, 5, 53), (0, 5, 53), (1, 0, 12)]

    def test_good(self):
        v = self.verdict(self.run_case('ir_rc5', rc5_record(self.FR), rc5_expected(self.FR), self.PINS), [])
        self.assertIn(' -P ir_rc5:ir=uo0:polarity=active-high ', v['records']['sim']['command'])   # not its default

    def test_wrong_bit(self):
        self.verdict(self.run_case('ir_rc5', rc5_record([(0, 5, 52)] + self.FR[1:]), rc5_expected(self.FR),
                                   self.PINS), ['content'])

    def test_polarity_is_fixed(self):
        self.verdict(self.run_case('ir_rc5', rc5_record(self.FR), rc5_expected(self.FR), self.PINS,
                                   {'polarity': 'active-low'}), ['conditions'])


class TestIrRc6(Case):
    PINS = {'ir': 'uo0'}
    FR = [(0, 0x00, 0x0C), (1, 0x00, 0x0C), (0, 0x12, 0x81)]

    def expected(self, frames):
        return [[0, tg, a, d] for (tg, a, d) in frames]

    def test_good(self):
        self.verdict(self.run_case('ir_rc6', rc6_record(self.FR), self.expected(self.FR), self.PINS), [])

    def test_wrong_bit(self):
        self.verdict(self.run_case('ir_rc6', rc6_record([(0, 0x00, 0x0D)] + self.FR[1:]), self.expected(self.FR),
                                   self.PINS), ['content'])

    def test_frames_closer_than_the_condition(self):
        fr = [(0, 0x00, 0x0D), (0, 0x00, 0x0C)]
        self.verdict(self.run_case('ir_rc6', rc6_record(fr, gap_t=6), self.expected(fr), self.PINS), ['content'])


class TestRcEncode(Case):
    PINS = {'data': 'uo0'}
    WORD = '01f0011f0001'

    def test_good(self):
        self.verdict(self.run_case('rc_encode', pt_record([self.WORD] * 4), [self.WORD] * 4, self.PINS), [])

    def test_wrong_bit(self):
        self.verdict(self.run_case('rc_encode', pt_record([self.WORD[:-1] + '0'] * 4), [self.WORD] * 4, self.PINS),
                     ['content'])

    def test_unreadable_bits(self):
        self.verdict(self.run_case('rc_encode', pt_record([self.WORD] * 4, long_mul=6), [self.WORD] * 4, self.PINS),
                     ['content', 'error class'])

    def test_a_sync_before_the_first_word(self):
        self.verdict(self.run_case('rc_encode', pt_record([self.WORD] * 4, lead_pulse=True), [self.WORD] * 4,
                                   self.PINS), ['content', 'error class'])


class TestIrSirc(Case):
    PINS = {'ir': 'uo0'}

    def test_good_12_15_and_20_bits(self):
        msgs = [(19, 1, 12), (19, 1, 15), (0x15, 0x1A, 20, 0x5C)]
        self.verdict(self.run_case('ir_sirc', sirc_record(msgs), sirc_expected(msgs), self.PINS), [])

    def test_12_bits_where_15_were_asked(self):
        # the same command and address: only the number of bits tells them apart
        self.verdict(self.run_case('ir_sirc', sirc_record([(19, 1, 12)] * 2), sirc_expected([(19, 1, 15)] * 2),
                                   self.PINS), ['content'])

    def test_wrong_bit(self):
        self.verdict(self.run_case('ir_sirc', sirc_record([(18, 1, 12)] * 2), sirc_expected([(19, 1, 12)] * 2),
                                   self.PINS), ['content'])


class TestSpdif(Case):
    PINS = {'data': 'uo0'}

    def test_good(self):
        for start in (0x123450, 0x000000, 0x5A5A5A):
            sf = spdif_subframes(8, start)
            with self.subTest(start=start):
                self.verdict(self.run_case('spdif', spdif_record(sf), spdif_expected(sf), self.PINS), [])

    def test_bad_parity_passes_the_decoder_and_fails_the_content(self):
        sf = spdif_subframes(8, 0x123450)
        v = self.verdict(self.run_case('spdif', spdif_record(sf, parity_fault_at=5), spdif_expected(sf), self.PINS),
                         ['content'])
        self.assertEqual(v['records']['sim']['broken'][0]['evidence']['first_difference'], 4)

    def test_unknown_preamble(self):
        sf = spdif_subframes(8, 0x123450)
        self.verdict(self.run_case('spdif', spdif_record(sf, preamble='4:11100110'), spdif_expected(sf), self.PINS),
                     ['content', 'error text'])

    def test_wrong_sample(self):
        sf = spdif_subframes(8, 0x123450)
        other = sf[:3] + [(sf[3][0], sf[3][1] ^ 0x10)] + sf[4:]
        self.verdict(self.run_case('spdif', spdif_record(other), spdif_expected(sf), self.PINS), ['content'])


class TestJudge(Case):
    """The judge's own rules, apart from any one protocol's faults."""

    def ir_rc5_record(self):
        return rc5_record(TestIrRc5.FR)

    def test_sim_and_rtl_equal(self):
        rec = self.ir_rc5_record()
        rtl = write_vcd(os.path.join(WORK, 'rtl_equal.vcd'), *rec)
        v = self.verdict(self.run_case('ir_rc5', rec, rc5_expected(TestIrRc5.FR), {'ir': 'uo0'},
                                       also={'rtl': rtl}), [])
        self.assertTrue(v['complete'] and v['records_equal'])

    def test_sim_and_rtl_differ(self):
        rec = self.ir_rc5_record()
        waves, end, init = rec
        other = dict(waves, uo5=[(1000, 1), (1001, 0)])          # one cycle on a line the decoder doesn't read
        rtl = write_vcd(os.path.join(WORK, 'rtl_differs.vcd'), other, end, init)
        v = self.verdict(self.run_case('ir_rc5', rec, rc5_expected(TestIrRc5.FR), {'ir': 'uo0'}, also={'rtl': rtl}),
                         ['records differ'])
        self.assertFalse(v['complete'])

    def test_one_record_passes_but_is_not_complete(self):
        v = self.verdict(self.run_case('ir_rc5', self.ir_rc5_record(), rc5_expected(TestIrRc5.FR), {'ir': 'uo0'}),
                         [])
        self.assertFalse(v['complete'])
        self.assertIn('rule 3 asks for both', v['line'])

    def test_record_checks(self):
        path = write_vcd(os.path.join(WORK, 'ts.vcd'), *self.ir_rc5_record())
        text = judge._read(path, 'r')
        last = text.rstrip('\n').rsplit('\n', 1)[1]                          # the end time stamp, '#2N'
        for name, bad in (('timescale', text.replace('$timescale 10 ns $end', '$timescale 1 ns $end')),
                          ('a line missing', text.replace('$var wire 1 8 uio7 $end\n', '')),
                          ('a change at an odd tick', text.replace('\n%s\n' % last, '\n#%d\n1)\n%s\n'
                                                                    % (int(last[1:]) - 1, last))),
                          ('an x level', text.replace('\n#0\n0!\n', '\n#0\nx!\n')),
                          ('no level at tick 0', text.replace('\n#0\n0!\n', '\n#0\n'))):
            self.assertNotEqual(bad, text, name)
            p = os.path.join(WORK, 'bad_%s.vcd' % name.replace(' ', '_'))
            with open(p, 'w') as fh:
                fh.write(bad)
            with self.assertRaises(judge.SetupError, msg=name):
                judge.judge('ir_rc5', {'sim': p}, {'pins': {'ir': 'uo0'}, 'content': []}, CACHE)

    def test_pins(self):
        rec = self.ir_rc5_record()
        exp = rc5_expected(TestIrRc5.FR)
        self.verdict(self.run_case('ir_rc5', rec, exp, {'ir': 'uo8'}), ['conditions'])
        self.verdict(self.run_case('ir_rc5', rec, exp, {}), ['conditions'])
        self.verdict(self.run_case('ir_rc5', rec, exp, {'ir': 'uo0', 'carrier': 'uo1'}), ['conditions'])

    def test_command_line(self):
        import json
        rec = write_vcd(os.path.join(WORK, 'cli.vcd'), *self.ir_rc5_record())
        good = os.path.join(WORK, 'cli_good.json')
        bad = os.path.join(WORK, 'cli_bad.json')
        with open(good, 'w') as fh:
            json.dump({'pins': {'ir': 'uo0'}, 'content': rc5_expected(TestIrRc5.FR)}, fh)
        with open(bad, 'w') as fh:
            json.dump({'pins': {'ir': 'uo0'}, 'content': rc5_expected(TestIrRc5.FR[:2])}, fh)
        out = os.path.join(WORK, 'cli_verdict.json')
        cache = ['--cache', CACHE] if CACHE else []

        def run(*args):
            text = io.StringIO()
            with contextlib.redirect_stdout(text):
                status = judge.main(list(args) + cache)
            return status, text.getvalue()

        status, text = run('ir_rc5', good, '--vcd', 'sim=' + rec, '--vcd', 'rtl=' + rec, '--json', out)
        self.assertEqual(status, 0, text)
        self.assertTrue(text.startswith('PASS ir_rc5'), text)
        v = json.loads(judge._read(out, 'r'))
        self.assertEqual((v['verdict'], v['complete']), ('PASS', True))
        status, text = run('ir_rc5', good, '--vcd', 'sim=' + rec)
        self.assertEqual(status, 3, text)                          # passes, but rule 3 needs both records
        status, text = run('ir_rc5', bad, '--vcd', 'sim=' + rec)
        self.assertEqual(status, 1, text)
        self.assertTrue(text.startswith('FAIL ir_rc5: content'), text)
        self.assertEqual(run('ir_rc5', good, '--vcd', 'sim=' + os.path.join(WORK, 'missing.vcd'))[0], 2)
        self.assertEqual(run('ir_rc5', good, '--vcd', 'sim=' + rec, '--pin', 'ir=uo1')[0], 2)

    def test_sda2506_is_decoded_at_500_khz(self):
        """README rule 2. Data bits of an SDA 2506 read, as the decoder takes them (CE low, a bit at each clock fall,
        LSB first), with D moving 1 us after each fall, inside the part's tDD of 2.5 us (Siemens SDA 2506-5 data
        sheet), and CE rising to end the read. At 500 kHz the decoder reads D 10 us after the fall and gets the byte;
        at 100 MHz it reads D at the fall itself, before the part has moved it."""
        t, clk, d = us(100), [], []
        value = 0xA5
        for i in range(8):
            clk += [(t, 1), (t + us(10), 0)]
            d.append((t + us(11), (value >> i) & 1))
            t += us(20)
        rec = ({'uo0': clk, 'uio0': d, 'uo1': [(t + us(10), 1)]}, t + us(100), {'uo1': 0, 'uio0': 1})
        pins = {'clk': 'uo0', 'ce': 'uo1', 'd': 'uio0'}
        self.verdict(self.run_case('sda2506', rec, [['databyte', 'A5']], pins), [])
        path = write_vcd(os.path.join(WORK, 'sda_100M.vcd'), *rec)
        anns = judge.run_decoder(path, 'sda2506', pins, {}, (), TREE)[1]
        self.assertNotEqual(judge.c_sda2506(anns), [['databyte', 'A5']])

    def test_maple_bus_frame_error_is_not_a_byte(self):
        # the decoder files 'Frame error' (short forms 'F error', 'FE') in its source class, beside 'SrcAP: XX'
        anns = [judge.Ann(0, 1, 'maple_bus', 'start', ['Start pattern', 'Start', 'S']),
                judge.Ann(1, 2, 'maple_bus', 'size', ['Size: 00', 'L: 00', '00']),
                judge.Ann(2, 3, 'maple_bus', 'source', ['Frame error', 'F error', 'FE'])]
        self.assertEqual(judge.c_maple_bus(anns), [['start', 0]])
        broken, _ = judge.judge_annotations(judge.ADAPTERS['maple_bus'], anns, [], [['start', 0]])
        self.assertEqual([b['rule'] for b in broken], ['error text'])

    def test_only_em4100_may_lose_its_first_item(self):
        drops = sorted(n for n, a in judge.ADAPTERS.items() if a.drop_first)
        self.assertEqual(drops, ['em4100'])
        self.assertIsNone(judge.compare(judge.ADAPTERS['em4100'], [2, 3], [1, 2, 3]))
        self.assertIsNotNone(judge.compare(judge.ADAPTERS['em4100'], [3], [1, 2, 3]))
        self.assertIsNotNone(judge.compare(judge.ADAPTERS['em4100'], [], [1]))
        for name in judge.ADAPTERS:
            if name != 'em4100':
                self.assertIsNotNone(judge.compare(judge.ADAPTERS[name], ['b', 'c'], ['a', 'b', 'c']), name)

    def test_non_zero_exit(self):
        path = write_vcd(os.path.join(WORK, 'exit.vcd'), *self.ir_rc5_record())
        cmd, anns, problems, status, err = judge.run_decoder(path, 'no_such_decoder', {'ir': 'uo0'}, {}, (), TREE)
        self.assertNotEqual(status, 0)
        self.assertTrue(any(p.startswith('sigrok-cli exit') for p in problems), problems)

    def test_decoder_comes_from_the_tree(self):
        # pjdl and sae_j1850_vpw aren't in libsigrokdecode 0.5.3: they decode only from the pinned tree
        p = pjon_packet(0x2C, b'AB')
        self.verdict(self.run_case('pjdl', pj_record(p), pj_expected(p), {'data': 'uio0'}), [])

    def test_tree_is_checked(self):
        tmp = tempfile.mkdtemp(prefix='pe-judge-tree-', dir=WORK)
        tar = os.path.join(os.path.dirname(os.path.dirname(TREE)), 'libsigrokdecode-%s.tar.gz' % judge.COMMIT)
        path, facts = judge.tree(tmp, tarball=tar, fetch=False)
        self.assertEqual(facts['tarball_sha256'], judge.TARBALL_SHA256)
        with open(os.path.join(path, 'dali', 'pd.py'), 'a') as fh:      # one changed decoder
            fh.write('\n# changed\n')
        with self.assertRaises(judge.SetupError):
            judge.tree(tmp, fetch=False)
        # a well-formed tarball with the right commit comment and one decoder changed: only its sha256 tells
        fake = os.path.join(tmp, 'fake.tar.gz')
        src = tarfile.open(tar)
        with tarfile.open(fake, 'w:gz', format=tarfile.PAX_FORMAT, pax_headers={'comment': judge.COMMIT}) as out:
            for m in src.getmembers():
                body = src.extractfile(m).read() if m.isfile() else None
                if m.name.endswith('/decoders/dali/pd.py'):
                    body += b'\n# changed\n'
                    m.size = len(body)
                out.addfile(m, io.BytesIO(body) if body is not None else None)
        src.close()
        with self.assertRaises(judge.SetupError):
            judge.tree(os.path.join(tmp, 'fake'), tarball=fake, fetch=False)
        planted = os.path.join(tmp, 'planted')                           # the same file left in a cache
        os.makedirs(planted)
        shutil.copy(fake, os.path.join(planted, 'libsigrokdecode-%s.tar.gz' % judge.COMMIT))
        with self.assertRaises(judge.SetupError):
            judge.tree(planted, fetch=False)
        bad = os.path.join(tmp, 'bad.tar.gz')
        data = bytearray(judge._read(tar))
        data[-1] ^= 1
        with open(bad, 'wb') as fh:
            fh.write(data)
        with self.assertRaises(judge.SetupError):
            judge.tree(os.path.join(tmp, 'other'), tarball=bad, fetch=False)


    def test_records_differ_only_where_one_runs_on(self):
        waves, end, init = self.ir_rc5_record()
        rtl = write_vcd(os.path.join(WORK, 'rtl_longer.vcd'), waves, end + 10, init)
        self.verdict(self.run_case('ir_rc5', (waves, end, init), rc5_expected(TestIrRc5.FR), {'ir': 'uo0'},
                                   also={'rtl': rtl}), ['records differ'])
        later = dict(waves, uo5=[(end - 5, 1)])                     # a change after the last one the other has
        rtl = write_vcd(os.path.join(WORK, 'rtl_late_change.vcd'), later, end, init)
        self.verdict(self.run_case('ir_rc5', (waves, end, init), rc5_expected(TestIrRc5.FR), {'ir': 'uo0'},
                                   also={'rtl': rtl}), ['records differ'])

    def test_two_channels_on_one_line(self):
        good = wg_bits(123, 4567)
        self.verdict(self.run_case('wiegand', wg_record(good), ['26 bits ' + ''.join(map(str, good))],
                                   {'d0': 'uio0', 'd1': 'uio0'}, {'bitwidth_ms': 4}), ['conditions'])

    def test_other_sigrok_cli_versions(self):
        saved = judge.SIGROK_VERSION
        judge.SIGROK_VERSION = '0.0.0'
        try:
            v = self.verdict(self.run_case('ir_rc5', self.ir_rc5_record(), rc5_expected(TestIrRc5.FR), {'ir': 'uo0'}),
                             ['tools'])
        finally:
            judge.SIGROK_VERSION = saved
        self.assertIn('0.0.0', v['line'])


class TestContentRules(unittest.TestCase):
    """Content and error rules on annotations written in each decoder's own words at 71f4514 (its format strings), for
    the adapters whose records need a partner or firmware to make."""

    def judged(self, name, anns, expected):
        a = judge.ADAPTERS[name]
        broken, got = judge.judge_annotations(a, [judge.Ann(i, i + 1, name, c, t) for i, (c, t) in enumerate(anns)],
                                              [], expected)
        return sorted(b['rule'] for b in broken), got

    def test_maple_bus(self):
        frame = [('start', ['Start pattern', 'Start', 'S']), ('size', ['Size: 00', 'L: 00', '00']),
                 ('source', ['SrcAP: 20', 'S: 20', '20']), ('dest', ['DstAP: 00', 'D: 00', '00']),
                 ('command', ['Cmd: 01', 'C: 01', '01']), ('checksum', ['Cksum: 21', 'K: 21', '21']),
                 ('end', ['End pattern', 'End', 'E'])]
        good = [['start', 0x00, 0x20, 0x00, 0x01, 0x21, 'end']]
        self.assertEqual(self.judged('maple_bus', frame, good), ([], good))
        self.assertEqual(self.judged('maple_bus', frame[:-1], good)[0], ['content'])          # no end pattern
        crc = [('start-with-crc', ['Start pattern with CRC', 'Start CRC', 'SC'])] + frame[1:]
        self.assertEqual(self.judged('maple_bus', crc, good)[0], ['content'])
        occ = [('occupancy', ['SDCKB occupancy pattern', 'Occupancy', 'O'])]
        self.assertEqual(self.judged('maple_bus', occ + frame, [['occupancy']] + good), ([], [['occupancy']] + good))
        bad = frame[:5] + [('checksum-error', ['Cksum error', 'K error', 'KE'])] + frame[5:]
        self.assertEqual(self.judged('maple_bus', bad, good)[0], ['error class'])

    def test_qi(self):
        packet = [('byte-data', ['01']), ('byte-data', ['80']), ('byte-data', ['81'])]
        ok = [('packet-checksum-ok', ['Checksum OK', 'OK'])]
        err = [('packet-checksum-ok', ['Checksum error', 'ERR'])]
        self.assertEqual(self.judged('qi', packet + ok, [[1, 0x80, 0x81]]), ([], [[1, 0x80, 0x81]]))
        self.assertEqual(self.judged('qi', packet + err, [[1, 0x80, 0x81]])[0], ['error text'])
        self.assertEqual(self.judged('qi', packet[:2], [[1, 0x80, 0x81]])[0], ['content'])   # a packet cut short
        self.assertEqual(self.judged('qi', packet + ok + packet[:1], [[1, 0x80, 0x81]])[0], ['content'])  # one more
        parity = [('byte-error', ['Parity error', 'Parity err', 'PE'])]
        self.assertEqual(self.judged('qi', packet + parity + ok, [[1, 0x80, 0x81]])[0], ['error class'])

    def test_ieee488(self):
        talk = [('raw', ['/48']), ('raw', ['/6f']), ('raw', ['41']), ('eoi', ['EOI']), ('raw', ['0d'])]
        self.assertEqual(self.judged('ieee488', talk, ['/48', '/6f', '41', 'EOI', '0d'])[0], [])
        self.assertEqual(self.judged('ieee488', talk, ['/48', '/6f', '41', '0d'])[0], ['content'])
        warn = [('warning', ['Unknown GPIB command', 'unknown', 'UNK'])]
        self.assertEqual(self.judged('ieee488', talk + warn, ['/48', '/6f', '41', 'EOI', '0d'])[0], ['error class'])

    def test_dali(self):
        fwd = [('raw', ['Startbit: 1', 'ST: 1', 'ST', 'S', 'S']), ('raw', ['Raw data: FE', 'Raw: FE']),
               ('raw', ['Raw data: 05', 'Raw: 05'])]
        exp = ['Startbit: 1', 'Raw data: FE', 'Raw data: 05']
        self.assertEqual(self.judged('dali', fwd, exp), ([], exp))
        self.assertEqual(self.judged('dali', fwd[:2], exp)[0], ['content'])

    def test_sle44xx(self):
        anns = [('atr_byte', ['Answer To Reset: a2', 'ATR: a2', 'a2']), ('cmd_byte', ['Command: 30', 'Cmd: 30', '30']),
                ('out_byte', ['Outgoing data: 7f', 'Data: 7f', '7f'])]
        exp = [['atr_byte', 0xA2], ['cmd_byte', 0x30], ['out_byte', 0x7F]]
        self.assertEqual(self.judged('sle44xx', anns, exp), ([], exp))
        self.assertEqual(self.judged('sle44xx', anns, exp[:2] + [['out_byte', 0x7E]])[0], ['content'])

    def test_a_class_named_as_an_error_is_one(self):
        # the backstop: a class whose name says error or warning fails a result even where no adapter lists it
        self.assertEqual(self.judged('mcs48', [('romdata', ['0123:AB']), ('new-warning', ['x'])], [[0x123, 0xAB]])[0],
                         ['error class'])

    def test_mcs48(self):
        anns = [('romdata', ['0123:AB']), ('romdata', ['0124:00'])]
        exp = [[0x123, 0xAB], [0x124, 0x00]]
        self.assertEqual(self.judged('mcs48', anns, exp), ([], exp))
        self.assertEqual(self.judged('mcs48', anns[:1], exp)[0], ['content'])

    def test_ir_rc6_frames_do_not_inherit_fields(self):
        anns = [('field', ['Field: 0']), ('togglebit', ['Toggle: 1']), ('address', ['Address: 00']),
                ('command', ['Data: 0C']), ('address', ['Address: 00']), ('command', ['Data: 0D'])]
        self.assertEqual(self.judged('ir_rc6', anns, [[0, 1, 0, 0x0C], [0, 1, 0, 0x0D]]),
                         (['content'], [[0, 1, 0, 0x0C], [None, None, 0, 0x0D]]))


def decoder_facts(name):
    """The decoder's annotation class ids, channel ids, options and source, read with ast from the pinned tree (no
    decoder code runs)."""
    src = judge._read(os.path.join(TREE, name, 'pd.py'), 'r')
    cls = next(n for n in ast.parse(src).body if isinstance(n, ast.ClassDef) and n.name == 'Decoder')
    facts = {'src': src}
    for st in cls.body:
        if isinstance(st, ast.Assign) and isinstance(st.targets[0], ast.Name):
            facts[st.targets[0].id] = st.value
    anns = [a[0] for a in ast.literal_eval(facts['annotations'])]
    chans = []
    for key in ('channels', 'optional_channels'):
        if key in facts:
            node = facts[key]
            try:
                val = ast.literal_eval(node)
            except ValueError:                          # mcs48 builds its channels with generator expressions
                val = eval(compile(ast.Expression(node), name, 'eval'), {'__builtins__': {}, 'range': range,
                                                                         'tuple': tuple})
            chans += [c['id'] for c in val]
    opts = {o['id']: o for o in ast.literal_eval(facts['options'])} if 'options' in facts else {}
    return anns, chans, opts, src


class TestAdapters(unittest.TestCase):
    """Each of the 21 adapters against its decoder's own code at 71f4514."""

    def test_21(self):
        pool = [ln.split(',')[0] for ln in judge._read(os.path.join(HERE, 'decoders.csv'), 'r').splitlines()[1:]
                if ln.split(',')[2] == 'pool']
        self.assertEqual(sorted(pool), sorted(judge.ADAPTERS))

    def test_classes_partition_the_decoders_annotations(self):
        for name, a in judge.ADAPTERS.items():
            with self.subTest(name):
                anns = decoder_facts(name)[0]
                parts = [set(a.content_classes), set(a.error_classes), set(judge.IGNORED[name])]
                self.assertEqual(sum(len(p) for p in parts), len(set().union(*parts)), 'overlap')
                self.assertEqual(set().union(*parts), set(anns))
                for c, t in a.error_texts:
                    self.assertTrue(c is None or c in anns, (c, t))

    def test_error_texts_are_in_the_decoders_code(self):
        for name, a in judge.ADAPTERS.items():
            src = decoder_facts(name)[3]
            for c, t in a.error_texts:
                with self.subTest(name, text=t):
                    self.assertIn(t, src)

    def test_channels_and_options_are_the_decoders(self):
        for name, a in judge.ADAPTERS.items():
            with self.subTest(name):
                _, chans, opts, _ = decoder_facts(name)
                for ch in a.channels + a.optional:
                    self.assertIn(ch, chans)
                for k, v in list(a.fixed.items()) + [(k, x) for k, vs in a.stated.items() for x in vs]:
                    self.assertIn(k, opts)
                    if opts[k].get('values'):
                        self.assertIn(v, [str(x) for x in opts[k]['values']])


if __name__ == '__main__':
    unittest.main(verbosity=2)
