"""NES gamepad, both roles: extra/nes_console.s reading a CD4021B pad, and extra/nes_pad.s standing in for the pad's
CD4021B. Judged at the pins by bench/nes_check.py, which was written from TI's CD4021B data sheet (SCHS024C) before
both programs were ported, and, for the console's own timing, which no first-hand public document gives, from the
secondary sources it names (the nesdev wiki's "Standard controller" and the nesdev BBS thread t12565).

Device models, from the same sources: the pad is nes_check.Cd4021 (Fig. 2's truth table) with its output Q8 delayed by
tPD; the console drives the latch and the clock with one of three timings (the 12 us / 6 us figures the thread quotes,
the console it reports measured, and the CD4021B's own minimum widths) and reads the data line at the end of each
clock low, where a NES reads $4016: the first read gives A. The pad's benches send a frame every 20,833 cycles, 40
times the console's 60 Hz, to save time: the pad waits for the latch either way and can't tell.
"""
from protolib import *  # noqa: F401,F403
import nes_check

PROGRAMS = ('extra/nes_console.s', 'extra/nes_pad.s')

LP, CP, STB = 1, 2, 4           # console: latch uo1, clock uo2, strobe uo4; data in ui3; byte read on io0..io7
LT, CK, Q = 3, 4, 1             # pad: latch ui3, clock ui4, data uo1
FRAME = CLK / 60.0
BUTTONS = (0xFF, 0xFE, 0x6D, 0x3B, 0x00, 0x81, 0xC4, 0x5A, 0x96)   # wire levels, A in bit 0; 0 is pressed


def src_extra(name):
    return report.src('extra/%s.s' % name)


class Pad(Device):
    """A CD4021B on the console's pins: P/S = uo1, CL = uo2, Q8 out on ui3 after tpd cycles. buttons(k) gives the
    parallel inputs for the k-th latch."""

    def __init__(self, buttons, tpd=16, broken=None):
        self.reg = nes_check.Cd4021()
        self.buttons = buttons
        self.tpd = tpd
        self.broken = broken
        self.ui_mask = 1 << 3
        self.ui_val = self.ui_mask
        self.pend = []
        self.k = -1
        self.pps = 0
        self.par = 0xFF

    def step(self, c, uo, io):
        ps, ck = (uo >> LP) & 1, (uo >> CP) & 1
        if ps and not self.pps:
            self.k += 1
            self.par = self.buttons(self.k)
            if self.broken == 'msb_first':
                self.par = int('{:08b}'.format(self.par)[::-1], 2)
        if self.broken == 'falling':                # shifts on the falling clock edge
            ck = 1 - ck
        q = self.reg.step(ps, ck, self.par)
        self.pps = ps
        if not self.pend or self.pend[-1][1] != q:
            self.pend.append((c + self.tpd, q))
        while self.pend and self.pend[0][0] <= c + 1:
            self.ui_val = self.pend.pop(0)[1] << 3


def console_case(thread=0, align=0, frames=3, tpd=16, text=None, broken=None, stated=None):
    pad = Pad(lambda k: BUTTONS[k % len(BUTTONS)], tpd=tpd, broken=broken)
    r = Rig(depth=128, devices=[pad])
    img = assemble(text or src_extra('nes_console'), depth=128)
    r.load(img, {thread: 'start'})
    r.start(align)
    r.run(int(FRAME * frames) + 20000)
    tr = r.board.trace
    rep = nes_check.console(r.wave('uo', LP), r.wave('uo', CP), stated=stated)
    # the bytes the program read: io0..io7 at each toggle of the strobe
    stb = r.wave('uo', STB)
    reads = []
    for t, v in stb.edges():
        reads.append(sum(tr.wave('ioout', b).at(t) << b for b in range(8)))
    return dict(r=r, rep=rep, reads=reads, img=img, pad=pad)


def console_judge(x, frames=3):
    rep, r = x['rep'], x['r']
    bad = rep.first()
    want = [BUTTONS[k % len(BUTTONS)] for k in range(len(x['reads']))]
    if x['reads'] != want or len(x['reads']) < frames:
        bad.append('read %s, wanted %s' % (['%02X' % v for v in x['reads']], ['%02X' % v for v in want]))
    bad += r.health()
    return not bad, '; '.join(map(str, bad))[:300]


# ---------------------------------------------------------------------------------------------------------------
# the pad: a console model on ui3 (latch) and ui4 (clock), reading uo1

class Console(Device):
    """Frames: latch high for `latch` cycles; `wait` cycles later the clock falls; `pulses` pulses, each `low` then
    `high` cycles; reads at the end of each low, the first read giving A; a frame every `period` cycles.
    Records the bits read per frame."""

    def __init__(self, latch, wait, low, high, period, pulses=10, start=2000, nframes=6, relatch=None, broken=None):
        self.ui_mask = (1 << LT) | (1 << CK)
        self.idle = 0 if broken == 'idle_low' else 1
        self.ui_val = self.idle << CK           # clock idles high, latch low
        self.sched = []
        self.bits_reset = []
        self.relatches = []
        self.reads = []                         # (cycle, frame)
        t = start
        for f in range(nframes):
            self.sched.append((t, 'L', 1))
            self.sched.append((t + latch, 'L', 0))
            u = t + latch + wait
            for p in range(pulses + (relatch or 0)):
                if relatch is not None and p == relatch:
                    # a second latch in the middle of the frame: its reads start again
                    self.sched.append((u, 'L', 1))
                    self.sched.append((u + latch, 'L', 0))
                    self.bits_reset.append((u, f))
                    self.relatches.append(u)
                    u += latch + wait
                self.sched.append((u, 'C', 1 - self.idle))
                self.reads.append((u + low + 5 if broken == 'late_read' else u + low - 1, f))
                self.sched.append((u + low, 'C', self.idle))
                u += low + high
            t += period
        self.end = t
        self.sched.sort()
        self.reads.sort()
        self.i = self.j = 0
        self.latch_at = []
        self.bits = {}

    def step(self, c, uo, io):
        while self.bits_reset and self.bits_reset[0][0] <= c:
            self.bits[self.bits_reset.pop(0)[1]] = []
        while self.j < len(self.reads) and self.reads[self.j][0] <= c:
            self.bits.setdefault(self.reads[self.j][1], []).append((uo >> Q) & 1)
            self.j += 1
        while self.i < len(self.sched) and self.sched[self.i][0] <= c + 1:
            t, w, v = self.sched[self.i]
            b = LT if w == 'L' else CK
            if w == 'L' and v:
                self.latch_at.append(t)
            self.ui_val = (self.ui_val & ~(1 << b)) | (v << b)
            self.i += 1


def pad_case(prof, thread=0, align=0, nframes=6, text=None, posts=None, ahead=None, relatch=None, broken=None):
    """prof: dict(latch, wait, low, high, period). The host posts frame k's buttons `ahead` cycles before its latch
    rises, by default a third of a period."""
    con = Console(nframes=nframes, relatch=relatch, broken=broken, **prof)
    r = Rig(depth=128, devices=[con])
    img = assemble(text or src_extra('nes_pad'), defines={'MBTN': thread}, depth=128)
    r.load(img, {thread: 'start'})
    seq = posts or [BUTTONS[(k + 1) % len(BUTTONS)] for k in range(nframes)]
    starts = [s for s, w, v in con.sched if w == 'L' and v]
    if relatch is not None:
        starts = starts[::2]
    when = []

    def agent():
        for k, b in enumerate(seq):
            t = starts[k] - (prof['period'] // 3 if ahead is None else ahead)
            if r.chip.c < t:
                yield t - r.chip.c
            yield from r.host.post(thread, b)       # the thread's own inbox word
            when.append((r.chip.c, b))
    r.board.agent(agent())
    r.start(align)
    r.run(con.end - r.chip.c + 2000)

    def buttons(c):
        last = [b for t, b in when if t < c]
        return last[-1] if last else 0xFF
    rep = nes_check.pad(r.wave('ui', LT), r.wave('ui', CK), r.wave('uo', Q), buttons, t_end=con.end)
    if relatch is not None:
        starts = [s for s, w, v in con.sched if w == 'L' and v][::2]
    reads = []
    for f in range(nframes):
        bits = con.bits.get(f, [])
        reads.append(sum(b << k for k, b in enumerate(bits[:8])) if len(bits) >= 8 else None)
    tails = [con.bits.get(f, [])[8:] for f in range(nframes)]
    return dict(r=r, rep=rep, reads=reads, tails=tails, want=[buttons(s) for s in starts], img=img, con=con)


def pad_judge(x):
    bad = x['rep'].first()
    if x['reads'] != x['want']:
        bad.append('read %s, wanted %s' % (x['reads'], ['%02X' % v for v in x['want']]))
    if any(any(t) for t in x['tails']):
        bad.append('a read after the eighth was not 0: %s' % x['tails'][:2])
    bad += x['r'].health()
    return not bad, '; '.join(map(str, bad))[:300]


QUOTED = dict(latch=600, wait=300, low=300, high=300, period=int(FRAME) // 40)         # 12 us, 6 us, 6 us
MEASURED = dict(latch=200, wait=250, low=25, high=475, period=int(FRAME) // 40)       # 4 us; fall 9 us after rise
MINIMUM = dict(latch=8, wait=9, low=9, high=491, period=int(FRAME) // 40)             # tWH, tW; first rise 360 ns


def main(log):
    log.group('extra/nes_console.s', title='NES console reading a CD4021B pad model, judged by bench/nes_check.py')
    x = console_case()
    ok, why = console_judge(x)
    per = [b['latch'][0] - a['latch'][0] for a, b in zip(x['rep'].frames, x['rep'].frames[1:])]
    log.check('3 frames at 60 Hz, tPD 320 ns: every byte read right (non-palindrome patterns), the latch, the clock '
              'and the frame period as the secondary source states and inside the CD4021B\'s limits', ok,
              why or '%d words; frame periods %s cycles; read %s' % (x['img'].size, per,
                                                                   ['%02X' % v for v in x['reads']]))
    n = good = 0
    for th in range(4):
        for al in (th, (th + 1) % 4):
            n += 1
            good += console_judge(console_case(thread=th, align=al, frames=2), 2)[0]
    log.check('2 frames each on 4 threads x 2 alignments', good == n, '%d of %d' % (good, n))
    for tpd in (0, 8, 590):
        x = console_case(frames=2, tpd=tpd)
        log.check('pad data %d cycles after each rising edge (tPD 160 ns typical, 320 maximum; the program samples '
                  '597 cycles after it)' % tpd, console_judge(x, 2)[0], console_judge(x, 2)[1])
    x = console_case(frames=2, tpd=598)
    log.check('pad data 598 cycles after each rising edge is past the program\'s sample, and the bytes show it',
              not console_judge(x, 2)[0], console_judge(x, 2)[1][:150])

    log.group('extra/nes_pad.s', title='NES pad (the CD4021B) against console models, judged by bench/nes_check.py')
    for name, prof in (('the quoted 12 us latch and 6 us half periods', QUOTED),
                       ('the measured console: 4 us latch, first clock fall 9 us after its rise, 10 us period, '
                        '0.5 us low', MEASURED),
                       ('the CD4021B\'s minimum widths: latch 160 ns, clock low 180 ns, the first rising clock edge '
                        '360 ns after the latch falls', MINIMUM)):
        x = pad_case(prof)
        ok, why = pad_judge(x)
        log.check('%s: Q8 follows a CD4021B within tPD at every edge, 6 frames read right, 0 after the eighth bit'
                  % name, ok, why or 'worst lag %d cycles' % x['rep'].worst)
    n = good = 0
    for th in range(4):
        for al in range(4):
            n += 1
            good += pad_judge(pad_case(MEASURED, thread=th, align=al, nframes=3))[0]
    log.check('the measured console on 4 threads x 4 alignments', good == n, '%d of %d' % (good, n))
    for rem in (14, 12, 9):
        x = pad_case(dict(latch=8, wait=rem - 9, low=9, high=491, period=20833))
        ok, why = pad_judge(x)
        log.check('latch 160 ns and the first rising clock edge %d cycles after it falls (tREM is 280 ns, 14 cycles), '
                  'clock low 180 ns: Q8 within tPD' % rem, ok, why or 'worst lag %d cycles' % x['rep'].worst)
    n = good = 0
    for th in range(4):
        for al in range(4):
            n += 1
            good += pad_judge(pad_case(dict(latch=24, wait=12, low=12, high=12, period=20833), thread=th, align=al,
                                       nframes=3))[0]
    log.check('clock half periods of 12 cycles, 2.08 MHz, the fastest the program follows, on 4 threads x 4 '
              'alignments (the part guarantees 3 MHz)', good == n, '%d of %d' % (good, n))
    x = pad_case(dict(latch=22, wait=11, low=11, high=11, period=20833), nframes=3)
    log.check('half periods of 11 cycles outrun the program, and the checker says so', not pad_judge(x)[0],
              pad_judge(x)[1][:120])
    worst, n, good = 0, 0, 0
    for th in range(4):
        for al in range(4):
            x = pad_case(MEASURED, relatch=3, thread=th, align=al, nframes=3)
            rl = x['con'].relatches
            near = all(any(0 <= t - u <= 40 for u in rl) for t, _ in x['rep'].found['data'])
            n += 1
            good += x['reads'] == x['want'] and not x['r'].health() and near
            worst = max(worst, x['rep'].worst)
    log.check('a second latch after the third clock pulse of each frame, 4 threads x 4 alignments: the frame starts '
              'over and reads right; the data line differs from a CD4021B only in the %d cycles after that latch (the '
              'header says up to 32)' % worst, good == n and worst <= 32, '%d of %d' % (good, n))
    x = pad_case(MEASURED, ahead=-100)
    shift = [BUTTONS[k % len(BUTTONS)] for k in range(6)]
    log.check('buttons posted while the latch is high count from the next latch', pad_judge(x)[0] and
              x['reads'] == shift, 'read %s, wanted %s' % (x['reads'], shift))
    teeth(log)


# ---------------------------------------------------------------------------------------------------------------
# teeth: broken copies of the programs, made in memory, and broken device models; each must fail this bench

CONSOLE_TEETH = [
    ('bits read most significant first', 'shr8  R0, DIN, -', 'shl8  R0, DIN, -'),
    ('frames at 59.5 Hz, 840,336 cycles', 'li    R2, 17876', 'li    R2, 24880'),
    ('a latch of 100 ns', 'li    R5, 600', 'li    R5, 5'),
    ('the clock idling low', '        put   CP, 1\n', '        put   CP, 0\n'),
    ('the byte read put out inverted', '        put8  R0, io\n        nott', '        not   R0\n        put8  R0, io\n'
     '        nott'),
]
PAD_TEETH = [
    ('serial in taken as 1', 'put   Q, 0            ; serial in is grounded', 'put   Q, 1            ; serial in'),
    ('A inverted', 'waitl:  bt    R3, 0', 'waitl:  bn    R3, 0'),
    ('the buttons taken after the latch rises, as before the port', '        until LT, 1, inbox    ; the latch rise',
     '        until LT, 1           ; the latch rise'),
    ('no wait for the latch to fall (caught with the quoted 12 us latch)', '        jf    newb\n        until LT, 0',
     '        jf    newb\n        idle'),
    ('seven bits shifted, not eight', '        ldi   R1, 7\n        until LT, 1, inbox',
     '        ldi   R1, 6\n        until LT, 1, inbox'),
]


def teeth(log):
    log.group('extra/nes_console.s', title='broken copies and broken pad models')
    base = src_extra('nes_console')
    for what, old, new in CONSOLE_TEETH:
        assert base.count(old) >= 1, old
        x = console_case(frames=2, text=base.replace(old, new))
        ok, why = console_judge(x, 2)
        log.check('a broken copy is caught: %s' % what, not ok, why[:200])
    for what, kw in (('a pad that loads its buttons in reverse order', dict(broken='msb_first')),
                     ('a pad that shifts on the falling clock edge', dict(broken='falling'))):
        x = console_case(frames=2, **kw)
        ok, why = console_judge(x, 2)
        log.check('a broken pad model is caught: %s' % what, not ok, why[:200])
    log.group('extra/nes_pad.s', title='broken copies and broken console models')
    base = src_extra('nes_pad')
    for what, old, new in PAD_TEETH:
        assert base.count(old) == 1, old
        text = base.replace(old, new)
        if 'after the latch rises' in what:     # the old program took the buttons from the mailbox after the rise
            text = text.replace('        jf    newb\n', '        tryrecv R2, MBTN\n        jf    old1\n        cp    R3, R2\n'
                                'old1:   bt    R3, 0\n        put   Q, T\n        now\n        cp    R0, R3\n'
                                '        shr8  R0, -, -\n')
        x = pad_case(QUOTED if 'quoted' in what else MINIMUM, text=text)
        ok, why = pad_judge(x)
        log.check('a broken copy is caught: %s' % what, not ok, why[:200])
    for what, kw in (('a console whose clock idles low and pulses high', dict(broken='idle_low')),
                     ('a console that reads just after each rising edge', dict(broken='late_read'))):
        x = pad_case(QUOTED, **kw)
        ok, why = pad_judge(x)
        log.check('a broken console model is caught: %s' % what, not ok, why[:200])
