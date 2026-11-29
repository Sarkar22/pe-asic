"""NES gamepad checker, written from TI's CD4021B data sheet (SCHS024C, revised October 2003) and, for the console's
own timing, which no first-hand public document gives, from secondary sources, before extra/nes_console.s and
extra/nes_pad.s were ported to today's instruction set, though after their first versions of 2026-10-31. Python 3
standard library.

First-hand: the CD4021B's truth table (Fig. 2, p. 3-38): a high parallel/serial control (P/S) loads the parallel
inputs at once, whatever the clock does, so Q8 shows PI-8; with P/S low each rising clock edge shifts, Q1 taking the
serial input; a falling edge changes nothing. Its dynamic characteristics at VDD = 5 V, the column of guaranteed
values (p. 3-40):
  tPD   propagation delay, 320 ns            tW    minimum clock pulse width, 180 ns
  fCL   maximum clock frequency, 3 MHz       tWH   minimum P/S pulse width, 160 ns
  tREM  minimum P/S removal time before the clock, 280 ns
  ts    minimum setup of a parallel input before P/S, 50 ns; tH, hold, 0
A pad's wiring, from the nesdev wiki page "Standard controller" (secondary): the console's latch drives P/S, its clock
drives the clock input, idling high and going low for each read, and its data line reads Q8; serial in is grounded,
so the line reads 0 after the eighth bit; buttons pull their inputs low, so a pressed button is a 0 on the line, read
in the order A, B, Select, Start, Up, Down, Left, Right, A on PI-8.
Console timing (secondary): the archived nesdev BBS thread "NES (vs. SNES) controller timing?" (t12565, 2015) quotes a
description of a 12 us latch pulse, the clock 6 us after it, 8 pulses at 12 us a cycle, every 60 Hz, and reports
one console measured at about 4 us of latch, the first clock fall about 9 us after the latch rises, and a clock
period of about 10 us with about 0.5 us low; a reply there says the latch lasts at least 4 CPU cycles, about 2 us.

    import nes_check
    rep = nes_check.console(latch, clk, stated=STATED)              the chip drives the latch and the clock
    rep = nes_check.pad(latch, clk, q, buttons)                     the chip is the shift register

latch, clk and q are rig.Wave records at the pins, one level per 20 ns cycle.

console() checks, each a list of findings with their cycles:
  part     every frame against the CD4021B's limits: latch high at least tWH, its fall at least tREM before the
           next rising clock edge, clock high and low each at least tW, clock periods of 1/fCL or more
  frame    each frame as stated: the latch high for `latch` cycles, the first clock fall `wait` cycles after the latch
           falls, `bits` clock pulses low and high for `half` cycles each, the clock idling high and the latch low
           outside them, every frame period within `slack` cycles of `period` (a float)
pad() checks:
  data     Q8 of a CD4021B run on the same latch and clock, its parallel inputs from `buttons` (a function of the
           cycle at which the latch rises), against the chip's q at every cycle: q may lag Q8 by at most tPD after
           each change of Q8, and never changes before it. Returns the worst lag too
"""

TPD, TW, TWH, TREM = 320.0, 180.0, 160.0, 280.0      # ns, VDD 5 V, p. 3-40, guaranteed column
FCL = 3e6                                             # Hz, the guaranteed minimum of the maximum clock frequency

# The timing quoted in thread t12565: 12 us latch, 6 us to the clock, 6 us half periods, 8 pulses, 60 Hz.
STATED = dict(latch=600, wait=300, half=300, bits=8, period=50e6 / 60, slack=2.0)


class Report:
    def __init__(self, names):
        self.found = {n: [] for n in names}
        self.frames = []
        self.worst = 0

    def fail(self, name, t, text):
        self.found[name].append((t, text))

    @property
    def ok(self):
        return not any(self.found.values())

    def failed(self):
        return {n: f for n, f in self.found.items() if f}

    def first(self, n=3):
        out = []
        for name, f in self.found.items():
            out += ['%s at %d: %s' % (name, t, x) for t, x in f[:n]]
        return out[:n * 2]


def _edges(w):
    return [(t, v) for t, v in zip(w.t, w.v)][1:] if w.t and w.t[0] == 0 else [(t, v) for t, v in zip(w.t, w.v)]


def console(latch, clk, stated=None, cycle_ns=20.0):
    """Frames start at each rising edge of the latch."""
    st = dict(STATED, **(stated or {}))
    rep = Report(('part', 'frame'))
    ns = lambda x: x / cycle_ns
    le = _edges(latch)
    ce = _edges(clk)
    rises = [t for t, v in le if v == 1]
    for k, r in enumerate(rises):
        f = min([t for t, v in le if v == 0 and t > r], default=None)
        nxt = rises[k + 1] if k + 1 < len(rises) else min(latch.end, clk.end)
        if f is None:
            rep.fail('frame', r, 'latch never falls')
            break
        ck = [(t, v) for t, v in ce if r <= t < nxt]
        lows = [t for t, v in ck if v == 0]
        highs = [t for t, v in ck if v == 1]
        fr = {'latch': (r, f), 'falls': lows, 'rises': highs}
        rep.frames.append(fr)
        # the part's limits
        if f - r < ns(TWH):
            rep.fail('part', r, 'latch high %d cycles, under tWH %.0f ns' % (f - r, TWH))
        first_rise = min([t for t in highs if t > f], default=None)
        if first_rise is not None and first_rise - f < ns(TREM):
            rep.fail('part', f, 'first rising clock %d cycles after the latch falls, under tREM %.0f ns' % (
                first_rise - f, TREM))
        seq = sorted([(t, 0) for t in lows] + [(t, 1) for t in highs])
        prev_rise = None
        for (t1, v1), (t2, v2) in zip(seq, seq[1:]):
            if t2 - t1 < ns(TW):
                rep.fail('part', t1, 'clock %s for %d cycles, under tW %.0f ns' % ('high' if v1 else 'low', t2 - t1,
                                                                                TW))
        for a, b in zip(highs, highs[1:]):
            if b - a < ns(1e9 / FCL):
                rep.fail('part', a, 'clock period %d cycles, above fCL %.0f MHz' % (b - a, FCL / 1e6))
        # as stated
        if f - r != st['latch']:
            rep.fail('frame', r, 'latch high %d cycles, stated %d' % (f - r, st['latch']))
        if len(lows) != st['bits'] or len(highs) != st['bits']:
            rep.fail('frame', r, '%d clock falls and %d rises, stated %d pulses' % (len(lows), len(highs),
                                                                                 st['bits']))
        else:
            if lows[0] - f != st['wait']:
                rep.fail('frame', f, 'first clock fall %d cycles after the latch falls, stated %d' % (
                    lows[0] - f, st['wait']))
            for j in range(st['bits']):
                if highs[j] - lows[j] != st['half']:
                    rep.fail('frame', lows[j], 'clock low %d cycles, stated %d' % (highs[j] - lows[j], st['half']))
                if j + 1 < st['bits'] and lows[j + 1] - highs[j] != st['half']:
                    rep.fail('frame', highs[j], 'clock high %d cycles, stated %d' % (lows[j + 1] - highs[j],
                                                                                    st['half']))
        if any(t < f for t in lows + highs):
            rep.fail('frame', r, 'clock moved while the latch was high')
        if k + 1 < len(rises):
            p = rises[k + 1] - r
            if abs(p - st['period']) > st['slack']:
                rep.fail('frame', r, 'frame period %d cycles, stated %.2f' % (p, st['period']))
    if not rises:
        rep.fail('frame', 0, 'no latch pulse')
    # idle levels between frames
    for t, v in ce:
        if v == 0 and not any(fr['latch'][1] <= t for fr in rep.frames):
            rep.fail('frame', t, 'clock low before any frame')
            break
    return rep


class Cd4021:
    """The shift register as Fig. 2 has it, with zero delay. Inputs per cycle: P/S, clock, the 8 parallel inputs as a
    byte with PI-8 in bit 0 (the first bit out), serial in. q is Q8."""

    def __init__(self, parallel=0xFF, serial=0):
        self.reg = parallel & 0xFF      # bit 0 is Q8
        self.serial = serial
        self.pck = 1
        self.q = self.reg & 1

    def step(self, ps, ck, parallel):
        if ps:
            self.reg = parallel & 0xFF
        elif ck and not self.pck:
            self.reg = (self.reg >> 1) | (self.serial << 7)
        self.pck = ck
        self.q = self.reg & 1
        return self.q


def pad(latch, clk, q, buttons, cycle_ns=20.0, t_end=None, t_start=None):
    """buttons(c): the parallel inputs, as wire levels with A in bit 0, for a latch that rises at cycle c. The
    comparison starts at t_start, by default the first rising edge of the latch."""
    rep = Report(('data',))
    ns = lambda x: x / cycle_ns
    import bisect
    end = t_end or min(latch.end, clk.end, q.end)
    marks = sorted(set(latch.t) | set(clk.t))
    ref = Cd4021()
    par = buttons(0)
    want = []                         # (cycle, Q8) at each change of the reference
    lv = lambda w, c: w.v[bisect.bisect_right(w.t, c) - 1] if bisect.bisect_right(w.t, c) else 0
    for c in marks:
        if c >= end:
            break
        ps, ck = lv(latch, c), lv(clk, c)
        if ps and not lv(latch, c - 1):
            par = buttons(c)
        v = ref.step(ps, ck, par)
        if not want or want[-1][1] != v:
            want.append((c, v))
    # q must reach each value of Q8 within tPD, and hold it until Q8 changes again
    if t_start is None:
        t_start = min([t for t, v in zip(latch.t, latch.v) if v == 1], default=end)
    before = [x for x in want if x[0] <= t_start]
    want = ([(t_start, before[-1][1])] if before else []) + [x for x in want if x[0] > t_start]
    lag_max = 0
    for k, (c, v) in enumerate(want):
        nxt = want[k + 1][0] if k + 1 < len(want) else end
        # first cycle from c at which q == v
        t = c
        while t < nxt and lv(q, t) != v:
            i = bisect.bisect_right(q.t, t)
            t = q.t[i] if i < len(q.t) else nxt
        lag = t - c
        if t >= nxt:
            rep.fail('data', c, 'Q8 went to %d and the chip\'s q never followed before the next change' % v)
            continue
        lag_max = max(lag_max, lag)
        if lag > ns(TPD):
            rep.fail('data', c, 'q followed Q8 to %d after %d cycles, past tPD %.0f ns' % (v, lag, TPD))
        # no change of q until nxt
        i = bisect.bisect_right(q.t, t)
        if i < len(q.t) and q.t[i] < nxt:
            rep.fail('data', q.t[i], 'q moved to %d while Q8 holds %d' % (q.v[i], v))
    rep.worst = lag_max
    return rep
