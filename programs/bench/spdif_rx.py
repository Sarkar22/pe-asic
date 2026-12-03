"""An S/PDIF receiver: the partner of a transmitter's line, written from public documents before any firmware for the
protocol existed, and sharing no code with spdif_check.py. Python 3 standard library.

It works as the receivers the documents describe do, on the intervals between transitions:
  - ST AN5073 rev 2, 1.3.1 and Figure 8 (the STM32 SPDIFRX): "The synchronization and decoding is based on
    measurements of the time intervals between consecutive edges." A COARSE phase finds the shortest and longest
    interval among 70 transitions and sets two thresholds from them; a FINE phase looks for a preamble within the
    next 70 transitions, decodes on to check that the next preamble comes where it should, and sets the thresholds
    from a longer measurement; a failed attempt starts again, up to NBTR attempts. After that every interval is
    decoded by the thresholds, and the fine measurement is made "on every frame, in order to remain locked".
    AN5073 gives no formulas; the ones below are this model's: the shortest interval is 1 UI and the longest 3 UI
    (biphase mark has pulses of 1 and 2 UI, and every preamble one of 3 UI: TI DIX4192 SBFS031F, Figure 10), so
    UI = (shortest + longest) / 4 for COARSE; the fine UI is a subframe's length, preamble to preamble, over 64.
    The thresholds sit half way, at 1.5 and 2.5 UI.
  - TI DIX4192 data sheet SBFS031F, 9.3.4 and 9.3.6: the preambles X 3-3-1-1, Y 3-2-1-2 and Z 3-1-1-3 UI (the
    runs of Figure 10's patterns), a 0 bit one interval of 2 UI and a 1 bit two of 1 UI; "The DIR checks the parity
    of bits 4 though 31 and generates a parity error if odd parity is detected"; a biphase encoding error status
    (BPERR, register 0x13); channel status and user data gathered per block of 192 frames from the Z preamble.
  - Cirrus Logic AN22 rev 2: Figure 1 (audio LSB first in slots 4-27, then V, U, C, P), Figure 2 (Z at frame 0 of a
    block, X on channel A elsewhere, Y on channel B).

A subframe is known only when the transition that ends its parity bit arrives, so the last subframe of a stream,
which no transition ends, is never delivered. A gap of more than 4 UI with no transition loses the lock (a line
gone idle), as does a preamble that isn't X, Y or Z, an interval that is not 1, 2 or 3 UI, a 3 UI interval among
the data bits, a 1 UI interval not followed by another, or a preamble out of place (two of one channel in a row);
the receiver then starts its synchronization again.

    import spdif_rx
    rx = spdif_rx.receive(line)            # line: .t, .v, .end, one level per cycle (a rig.Wave)
    rx.subframes   [(pre, audio, v, u, c, p, parity_ok)], in order, each decoded after the receiver locked
    rx.frames      [(left, right)] audio of the frames whose two subframes were both delivered, Z or X then Y
    rx.blocks      {'A': [[192 C bits]], 'B': [...]}: every whole block, from a Z the receiver was locked at
    rx.ublocks     the same for the U bits
    rx.events      [(cycle, text)]: 'lock', 'unlock: <reason>', 'parity error', 'sync failure'
    rx.parity_errors, rx.biphase_errors, rx.locks
"""

NTRANS = 70             # transitions per COARSE and per preamble search (AN5073 Figure 8)
NBTR = 3                # attempts before a sync failure (AN5073's NBTR, here fixed)
PREAMBLE_RUNS = {(3, 3, 1, 1): 'X', (3, 2, 1, 2): 'Y', (3, 1, 1, 3): 'Z'}


class Result:
    def __init__(self):
        self.subframes = []
        self.frames = []
        self.blocks = {'A': [], 'B': []}
        self.ublocks = {'A': [], 'B': []}
        self.events = []
        self.parity_errors = 0
        self.biphase_errors = 0
        self.locks = 0
        self.sync_failures = 0


def intervals(line):
    """(transition cycles, intervals between them)."""
    t, v = list(line.t), list(line.v)
    tr = [t[k] for k in range(1, len(v)) if v[k] != v[k - 1]]
    return tr, [b - a for a, b in zip(tr, tr[1:])]


class Receiver:
    def __init__(self):
        self.res = Result()
        self.ui = None
        self.seg = []               # the lock each delivered subframe was decoded in

    def classify(self, d):
        """1, 2 or 3 UI by the thresholds at 1.5 and 2.5 UI, or None for an interval below 0.5 or above 3.5 UI."""
        u = d / self.ui
        if u < 0.5 or u > 3.5:
            return None
        return 1 if u < 1.5 else 2 if u < 2.5 else 3

    def coarse(self, ds, i):
        """COARSE: the UI from the shortest and longest of NTRANS intervals from i, or None if they aren't about 1
        and 3 UI apart."""
        w = ds[i:i + NTRANS]
        if len(w) < NTRANS:
            return None
        lo, hi = min(w), max(w)
        if not 2.5 <= hi / lo <= 3.5:
            return None
        return (lo + hi) / 4.0

    def preamble_at(self, ds, i):
        """The preamble whose four intervals start at i, or None."""
        if i + 4 > len(ds):
            return None
        runs = tuple(self.classify(d) for d in ds[i:i + 4])
        return PREAMBLE_RUNS.get(runs)

    def subframe_at(self, ds, i):
        """Decodes the subframe whose preamble starts at interval i: (preamble, bits, the index of the interval after
        it, cells counted) or (None, reason, index, 0). The 28 bits end at the transition that ends slot 31."""
        pre = self.preamble_at(ds, i)
        if pre is None:
            return None, 'preamble', i, 0
        j = i + 4
        bits = []
        while len(bits) < 28:
            if j >= len(ds):
                return None, 'end', j, 0
            k = self.classify(ds[j])
            if k == 2:
                bits.append(0)
                j += 1
            elif k == 1:
                if j + 1 >= len(ds):
                    return None, 'end', j, 0
                if self.classify(ds[j + 1]) != 1:
                    return None, 'biphase', j, 0
                bits.append(1)
                j += 2
            else:
                return None, 'biphase', j, 0
        return pre, bits, j, 64

    def run(self, line):
        tr, ds = intervals(line)
        res = self.res
        i = 0
        attempts = 0
        locked = False
        expect = None               # the channel the next subframe must be
        while i < len(ds):
            if not locked:
                # COARSE, then FINE: a preamble within NTRANS transitions, a whole subframe, and the next preamble
                ui = self.coarse(ds, i)
                if ui is None:
                    i += 1
                    if i + NTRANS > len(ds):
                        break
                    continue
                self.ui = ui
                found = None
                for p in range(i + NTRANS, min(i + 2 * NTRANS, len(ds))):
                    if self.classify(ds[p]) == 3 and self.preamble_at(ds, p):
                        pre, bits, nxt, _ = self.subframe_at(ds, p)
                        if pre is not None and self.preamble_at(ds, nxt):
                            found = (p, nxt)
                            break
                if found is None:
                    attempts += 1
                    if attempts >= NBTR:
                        res.sync_failures += 1
                        res.events.append((tr[min(i, len(tr) - 1)], 'sync failure'))
                        attempts = 0
                    i += NTRANS
                    continue
                p, nxt = found
                self.ui = (tr[nxt] - tr[p]) / 64.0
                locked = True
                attempts = 0
                expect = None
                res.locks += 1
                res.events.append((tr[nxt], 'lock'))
                i = nxt             # decoding starts at the preamble after the one used to measure
                continue
            # locked: one subframe from interval i; an interval of more than 4 UI in it ends the lock
            pre, bits, nxt, cells = self.subframe_at(ds, i)
            gap = next((k for k in range(i, min(nxt + 2, len(ds))) if ds[k] / self.ui > 4), None)
            if gap is not None:
                res.events.append((tr[gap], 'unlock: line idle'))
                locked = False
                i = gap + 1
                continue
            if pre is None:
                if bits == 'end':
                    break
                if bits == 'biphase':
                    res.biphase_errors += 1
                res.events.append((tr[min(nxt, len(tr) - 1)], 'unlock: %s' % bits))
                locked = False
                i = nxt + 1
                continue
            ch = 'B' if pre == 'Y' else 'A'
            if expect is not None and ch != expect:
                res.events.append((tr[i], 'unlock: two subframes of channel %s' % ch))
                locked = False
                i += 1
                continue
            expect = 'A' if ch == 'B' else 'B'
            ok = sum(bits) % 2 == 0
            if not ok:
                res.parity_errors += 1
                res.events.append((tr[i], 'parity error'))
            audio = sum(b << k for k, b in enumerate(bits[:24]))
            res.subframes.append((pre, audio, bits[24], bits[25], bits[26], bits[27], ok))
            self.seg.append(res.locks)
            # the fine measurement on every subframe: its length, preamble to preamble, over 64 UI
            if nxt < len(tr):
                self.ui = (tr[nxt] - tr[i]) / 64.0
            i = nxt
        self.gather()
        return res

    def gather(self):
        res = self.res
        subs, seg = res.subframes, self.seg
        for k in range(len(subs) - 1):
            if subs[k][0] in 'XZ' and subs[k + 1][0] == 'Y' and seg[k] == seg[k + 1]:
                res.frames.append((subs[k][1], subs[k + 1][1]))
        # blocks: the C and U bits of 192 frames from a Z, for each channel, all in one lock; only whole blocks
        k = 0
        while k < len(subs):
            if subs[k][0] != 'Z':
                k += 1
                continue
            frame = subs[k:k + 384]
            if len(frame) < 384 or seg[k] != seg[k + 383] or any(
                    frame[2 * f][0] != ('Z' if f == 0 else 'X') or frame[2 * f + 1][0] != 'Y' for f in range(192)):
                k += 1
                continue
            for ch, off in (('A', 0), ('B', 1)):
                res.blocks[ch].append([frame[2 * f + off][4] for f in range(192)])
                res.ublocks[ch].append([frame[2 * f + off][3] for f in range(192)])
            k += 384


def receive(line):
    return Receiver().run(line)
