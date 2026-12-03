"""Self-test of dsi_check.py, on lines built here from Tridonic's DSI specification V2.0, sharing no code with it.

A frame is 4.2's: a start bit (logic 1, not coded), the data byte most significant bit first, each bit as two
transmission bits, the bit then its inverse (4.1, with its figure's logical 1 as high then low), then four stop bits
(logic 0); transmission bits of 1/1200 s (4.2; 3.1 writes 833.3 us +-10%), the line idling low (3.1), frames at least
5 ms apart (4.2). Good records must pass every rule and read back their values; each bad record changes one thing and
must fail exactly one rule. Three more lines check what a bench needs from the values it reads: a byte sent least
significant bit first, a byte with each bit's two halves swapped, and a frame without its start bit.

The line builder is meant for the benches too: Line(), frame_tbits().
"""
import dsi_check
from report import check
from rig import Wave

PROGRAMS = ('bench/dsi_check.py',)

TB = 1e6 / 1200                 # us, one transmission bit (4.2)
CYC = 50.0                      # cycles a microsecond


def frame_tbits(value, lsb=False, swapped=False, start=True, stop=4):
    """The transmission bits of one frame, 4.2: start bit 1, the byte most significant bit first, each bit then its
    inverse (4.1), stop bits 0."""
    bits = [(value >> (7 - k)) & 1 for k in range(8)]
    if lsb:
        bits.reverse()
    out = [1] if start else []
    for b in bits:
        out += [1 - b, b] if swapped else [b, 1 - b]
    return out + [0] * stop


class Line:
    """A line as levels held for given times, in microseconds; wave() gives the rig.Wave a recorder would give,
    one level per 20 ns cycle, each change at the cycle nearest its time."""

    def __init__(self, idle=0):
        self.t = 0.0
        self.ev = [(0.0, idle)]

    def hold(self, us, level):
        self.ev.append((self.t, level))
        self.t += us

    def tbits(self, levels, tbit_us=TB, durs=None):
        for k, lv in enumerate(levels):
            self.hold(durs[k] if durs else tbit_us, lv)

    def frame(self, value, gap_us=5500.0, tbit_us=TB, **kw):
        self.tbits(frame_tbits(value, **kw), tbit_us)
        self.hold(gap_us, 0)

    def wave(self, tail_us=0.0):
        if tail_us:
            self.hold(tail_us, 0)
        ts, vs = [], []
        for t, v in self.ev:
            c = int(round(t * CYC))
            if ts and ts[-1] == c:
                vs[-1] = v
            elif not vs or vs[-1] != v:
                ts.append(c)
                vs.append(v)
            if len(vs) >= 2 and vs[-1] == vs[-2]:
                ts.pop()
                vs.pop()
        return Wave(ts, vs, int(round(self.t * CYC)))


VALUES = (0x00, 0xFF, 0xA5, 0x3C, 0x80, 0x01, 0x7E)


def good(tbit_us=TB, gap_us=5500.0, values=VALUES):
    ln = Line()
    ln.hold(10000, 0)
    for v in values:
        ln.frame(v, gap_us, tbit_us)
    return ln.wave(10000)


def bad_cases():
    """(what, wave, the rule it must fail)"""
    out = []
    # bit: the start bit 12% long (D7 = 0, so the start bit is a run of its own)
    ln = Line()
    ln.hold(10000, 0)
    lv = frame_tbits(0x35)
    ln.tbits(lv, durs=[TB * 1.12] + [TB] * (len(lv) - 1))
    ln.hold(6000, 0)
    ln.frame(0x35)
    out.append(('a start bit 12% long', ln.wave(10000), 'bit'))
    # bit: a 2 us low glitch in the middle of a high transmission bit
    ln = Line()
    ln.hold(10000, 0)
    lv = frame_tbits(0xF0)                                  # D7a high: tbit 1 (the start bit and D7a are one run)
    ln.tbits(lv[:1], TB)
    ln.hold(TB / 2 - 1, 1)
    ln.hold(2, 0)
    ln.hold(TB / 2 - 1, 1)
    ln.tbits(lv[2:], TB)
    ln.hold(6000, 0)
    ln.frame(0xF0)
    out.append(('a 2 us glitch inside a transmission bit', ln.wave(10000), 'bit'))
    # coding: D6 sent as two low transmission bits, its neighbours keeping every run at 1 or 2
    ln = Line()
    ln.hold(10000, 0)
    lv = frame_tbits(0x20)                                  # D7 = 0, D6 = 0, D5 = 1
    lv[3], lv[4] = 0, 0                                     # D6: 0 then 0 (should be 0 then 1)
    ln.tbits(lv)
    ln.hold(6000, 0)
    ln.frame(0x20)
    out.append(('data bit D6 as two equal transmission bits', ln.wave(10000), 'coding'))
    # stop: 3 stop bits, then the next frame's start bit
    ln = Line()
    ln.hold(10000, 0)
    ln.tbits(frame_tbits(0x5A, stop=3))
    ln.frame(0x5A)
    out.append(('3 stop bits, then the next frame', ln.wave(10000), 'stop'))
    # stop: D0 = 0 ends high, and the line stays high one transmission bit into the stop bits
    ln = Line()
    ln.hold(10000, 0)
    lv = frame_tbits(0x5A)                                  # D0 = 0: low, then high
    lv[17] = 1
    ln.tbits(lv)
    ln.hold(6000, 0)
    ln.frame(0x5A)
    out.append(('the first stop bit high', ln.wave(10000), 'stop'))
    # settle: 4.5 ms from the end of the stop bits to the next start bit
    out.append(('frames 4.5 ms apart', good(gap_us=4500.0, values=(0x11, 0x22, 0x33)), 'settle'))
    # idle: the line high from cycle 0 for 2 ms
    ln = Line(idle=1)
    ln.hold(2000, 1)
    ln.hold(8000, 0)
    ln.frame(0x96)
    out.append(('the line high at the start', ln.wave(10000), 'idle'))
    # record: the record ends two transmission bits into the last frame's stop bits
    ln = Line()
    ln.hold(10000, 0)
    ln.tbits(frame_tbits(0x5A)[:-2])
    out.append(('the record ending inside the stop bits', ln.wave(), 'record'))
    # record: the record ends in the middle of the data, the line high
    ln = Line()
    ln.hold(10000, 0)
    ln.tbits(frame_tbits(0xC3)[:4])                      # ends in D6's first half, high
    out.append(('the record ending inside the data', ln.wave(), 'record'))
    return out


def main(log):
    log.group(*PROGRAMS, title='self-test on lines built from Tridonic DSI V2.0 (4.1, 4.2, 3.1)')
    for name, tb in (('transmission bits of 833.33 us', TB), ('9% short', TB * 0.91), ('9% long', TB * 1.09)):
        rep = dsi_check.check(good(tbit_us=tb))
        got = [v for _, v in rep.frames]
        check('a good record, %s, frames 5.5 ms apart: no finding, every value read' % name,
              rep.ok and got == list(VALUES), rep.first() or got)
    rep = dsi_check.check(good(gap_us=5000.2))
    check('frames 5.0002 ms apart: no finding', rep.ok and [v for _, v in rep.frames] == list(VALUES), rep.first())
    rep = dsi_check.check(good())
    check('the first rise is the first start bit, 10 ms in', rep.first_rise == 500000, rep.first_rise)
    for what, w, rule in bad_cases():
        rep = dsi_check.check(w)
        check('a bad record fails exactly one rule, %s: %s' % (rule, what), rep.failed() == [rule],
              '; '.join(rep.first()) or 'no finding')
    # what a bench needs from the values read
    for what, kw, want in (('least significant bit first', dict(lsb=True), 0xC8),
                           ('each bit\'s halves swapped (a 1 sent low then high)', dict(swapped=True), 0xEC)):
        ln = Line()
        ln.hold(10000, 0)
        ln.frame(0x13, **kw)
        rep = dsi_check.check(ln.wave(10000))
        got = [v for _, v in rep.frames]
        check('0x13 sent %s reads as 0x%02X, not 0x13' % (what, want), got == [want], got)
    ln = Line()
    ln.hold(10000, 0)
    ln.frame(0x80, start=False)
    rep = dsi_check.check(ln.wave(10000))
    check('0x80 sent without its start bit is not read as 0x80', not (rep.ok and [v for _, v in rep.frames] == [0x80]),
          '; '.join(rep.first()) or [v for _, v in rep.frames])
