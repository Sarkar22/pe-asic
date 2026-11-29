"""Line decoders for check.py, written from the standards, sharing no code with programs/bench/.

10BASE-T (manchester_frames): IEEE 802.3 7.3.1.1 (every bit cell has a transition at its middle, and the second half
carries the bit), 14.2.1.1 (on the pair a 1 is LO then HI; the first bit may be lost or corrupt), 3.2.2 (a preamble of
alternating bits ending in 0, then the SFD 10101011) and 3.3 (each octet least significant bit first). Each bit is
decided by the line's level a quarter bit before and a quarter bit after the cell's middle, where
programs/bench/eth_check.py takes the direction of the nearest transition. The input is the pair as
[(time_ns, level)], level > 0 HI, < 0 LO, 0 silent, sorted, silent before the first change.

USB low speed (usb_packets): USB 2.0 Table 7-2 (J is D- high and D+ low, K the reverse, SE0 both low), 7.1.4.1 (an SE0
or SE1 no longer than TLST, 210 ns, between J and K is part of the transition), 7.1.7.4.1 (start of packet: idle J to
K; end of packet: SE0 then J), 7.1.8 (NRZI: a 0 is a change), 7.1.9 (a 0 stuffed after six 1s, counted from the
SYNC), 7.1.10 (SYNC KJKJKJKK) and 8.1 (bytes least significant bit first). The bit time is taken from the SYNC's
first six bits, as a receiver locks to it, and each run between transitions is counted in whole bit times, where
programs/bench/usb_check.py fits the period by least squares. The input is D+ and D- as [(time_ns, 0 or 1)], D+ 0
and D- 1 before the first change.
"""
INF = float('inf')
BT = 100.0                      # ns, 10 Mb/s (802.3 7.3.2)
USB_BIT = 1e9 / 1.5e6           # ns, low speed (USB 2.0 7.1.11)
TLST = 210.0                    # ns (USB 2.0 Table 7-10)


# ---------------------------------------------------------------------------------------------------------------
# 10BASE-T

def _norm(line):
    out = []
    for t, v in sorted(line, key=lambda e: e[0]):
        v = 1 if v > 0 else -1 if v < 0 else 0
        if out and out[-1][0] == t:
            out[-1] = (t, v)
            if len(out) > 1 and out[-2][1] == v:
                out.pop()
            continue
        if (out[-1][1] if out else 0) != v:
            out.append((float(t), v))
    return out


def bursts(line):
    """[(start, stop, [(t, level), ...])]: every run of non-zero level."""
    out, cur = [], None
    for t, v in _norm(line):
        if cur is None:
            if v:
                cur = [t, None, [(t, v)]]
        elif v == 0:
            cur[1] = t
            out.append(cur)
            cur = None
        else:
            cur[2].append((t, v))
    if cur is not None:
        cur[1] = INF
        out.append(cur)
    return out


class _Levels:
    def __init__(self, changes, stop):
        self.t = [c[0] for c in changes]
        self.v = [c[1] for c in changes]
        self.stop = stop

    def at(self, t):
        if t < self.t[0] or t >= self.stop:
            return 0
        lo, hi = 0, len(self.t)
        while hi - lo > 1:
            m = (lo + hi) // 2
            if self.t[m] <= t:
                lo = m
            else:
                hi = m
        return self.v[lo]


def _cells(changes, stop, anchor):
    """Bits from a cell middle: the levels at middle - BT/4 and middle + BT/4 must differ, and the second is the
    bit. The next middle is one bit on, pulled half way (then an eighth of the way, after 16 bits) toward the sign
    change nearest it within BT/4. Stops at the first cell without a transition at its middle."""
    lv = _Levels(changes, stop)
    tt = [c[0] for c in changes[1:]]
    bits = []
    m, j = anchor, 0
    while True:
        a, b = lv.at(m - BT / 4), lv.at(m + BT / 4)
        if a == 0 or b == 0 or a == b:
            break
        while j < len(tt) and tt[j] < m - BT / 4:
            j += 1
        best, k = None, j
        while k < len(tt) and tt[k] <= m + BT / 4:
            if best is None or abs(tt[k] - m) < abs(best - m):
                best = tt[k]
            k += 1
        bits.append(1 if b > 0 else 0)
        g = 0.5 if len(bits) <= 16 else 0.125
        m = m + BT + (g * (best - m) if best is not None else 0.0)
    return bits


def manchester_frame(start, stop, changes):
    """One burst: its bits from the anchor that decodes the most (each of the first three sign changes is tried as a
    cell middle, since the first bit may be corrupt), then the SFD and the octets after it. Returns a dict."""
    tt = [c[0] for c in changes[1:]]
    lv = _Levels(changes, stop)
    best = []
    for a in range(min(3, len(tt))):
        back, m = [], tt[a] - BT
        while m - BT / 4 > start:
            x, y = lv.at(m - BT / 4), lv.at(m + BT / 4)
            if x == 0 or y == 0 or x == y:
                break
            back.append(1 if y > 0 else 0)
            m -= BT
        bits = back[::-1] + _cells(changes, stop, tt[a])
        if len(bits) > len(best):
            best = bits
    out = dict(start=start, stop=stop, nbits=len(best), octets=None, extra=0, preamble=None)
    for i in range(len(best) - 1):
        if best[i] == 1 and best[i + 1] == 1:
            pre, sfd, data = best[:max(0, i - 6)], best[max(0, i - 6):i + 2], best[i + 2:]
            out['preamble'] = len(pre)
            out['preamble_ok'] = sfd == [1, 0, 1, 0, 1, 0, 1, 1] and all(
                pre[q] != pre[q + 1] for q in range(len(pre) - 1)) and (not pre or pre[-1] == 0)
            n = len(data) // 8
            out['octets'] = bytes(sum(data[8 * q + b] << b for b in range(8)) for q in range(n))
            out['extra'] = len(data) - 8 * n
            break
    return out


def manchester_frames(line, pulse_ns=300.0):
    """(frames, pulses): every burst longer than pulse_ns decoded, and the start and width of the shorter ones."""
    fr, pu = [], []
    for start, stop, ch in bursts(line):
        if stop - start <= pulse_ns:
            pu.append((start, stop - start))
        else:
            fr.append(manchester_frame(start, stop, ch))
    return fr, pu


def pads_line(di, de):
    """The pair from the chip's DI and DE pads alone, by the RS-485 driver's truth table (DE high drives the pair to
    DI's sign; DE low leaves it undriven), with no delays. di, de: [(time_ns, 0 or 1)], 0 before the first."""
    ev = sorted([(t, 0, v) for t, v in di] + [(t, 1, v) for t, v in de])
    cur, out = [0, 0], []
    for t, k, v in ev:
        cur[k] = 1 if v else 0
        out.append((t, (1 if cur[0] else -1) if cur[1] else 0))
    return _norm(out)


# ---------------------------------------------------------------------------------------------------------------
# USB low speed

def usb_states(dp, dm):
    ev = sorted([(t, 0, v) for t, v in dp] + [(t, 1, v) for t, v in dm])
    lv = [0, 1]
    raw = [(float('-inf'), 'J')]
    name = {(0, 1): 'J', (1, 0): 'K', (0, 0): 'SE0', (1, 1): 'SE1'}
    for t, k, v in ev:
        lv[k] = 1 if v else 0
        s = name[(lv[0], lv[1])]
        if raw[-1][0] == t:
            raw[-1] = (t, s)
            if len(raw) > 1 and raw[-2][1] == s:
                raw.pop()
        elif raw[-1][1] != s:
            raw.append((t, s))
    out, i = [], 0
    while i < len(raw):
        t, s = raw[i]
        if s in ('SE0', 'SE1') and 0 < i < len(raw) - 1:
            t2 = raw[i + 1][0]
            a, b = out[-1][1] if out else 'J', raw[i + 1][1]
            if t2 - t <= TLST and a in ('J', 'K') and b in ('J', 'K') and a != b:
                out.append(((t + t2) / 2, b))
                i += 2
                continue
        if not out or out[-1][1] != s:
            out.append((t, s))
        i += 1
    return out


def usb_packets(dp, dm):
    """Every packet: dict(sop, se0, end, octets, extra (bits after the last whole byte), sync_ok, stuff_errors)."""
    st = usb_states(dp, dm)
    out, i = [], 1
    while i < len(st):
        t, s = st[i]
        if not (s == 'K' and st[i - 1][1] == 'J'):
            i += 1
            continue
        times, j = [t], i + 1
        while j < len(st) and st[j][1] in ('J', 'K'):
            times.append(st[j][0])
            j += 1
        if j >= len(st) or st[j][1] != 'SE0':
            i = j
            continue
        se0 = st[j][0]
        per = (times[6] - times[0]) / 6 if len(times) >= 7 else USB_BIT
        if not 0.8 * USB_BIT <= per <= 1.2 * USB_BIT:
            per = USB_BIT
        raw = [0]
        for k in range(1, len(times)):
            n = max(1, int(round((times[k] - times[k - 1]) / per)))
            raw += [1] * (n - 1) + [0]
        raw += [1] * max(0, int(round((se0 - times[-1]) / per)) - 1)
        bits, ones, k, errs = [], 0, 0, 0
        while k < len(raw):
            bits.append(raw[k])
            ones = ones + 1 if raw[k] else 0
            k += 1
            if ones == 6:
                if k < len(raw):
                    errs += raw[k] != 0
                    k += 1
                ones = 0
        data = bits[8:]
        n = len(data) // 8
        out.append(dict(sop=t, se0=se0, end=st[j + 1][0] if j + 1 < len(st) else None,
                        octets=bytes(sum(data[8 * q + b] << b for b in range(8)) for q in range(n)),
                        extra=data[8 * n:], sync_ok=bits[:8] == [0, 0, 0, 0, 0, 0, 0, 1], stuff_errors=errs))
        i = j + 1
    return out


def usb_sender(pk, dev, host):
    """Who drives the bus half a bit after the packet's start: 'dev', 'host', 'both' or None."""
    t = pk['sop'] + USB_BIT / 2

    def at(ch):
        v = 0
        for tt, lv in ch:
            if tt > t:
                break
            v = lv
        return v
    d, h = at(dev or []), at(host or [])
    return 'dev' if d and not h else 'host' if h and not d else 'both' if d and h else None
