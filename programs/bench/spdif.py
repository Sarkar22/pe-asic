"""S/PDIF transmitter: advanced/spdif_tx.s, IEC 60958 consumer format, 24-bit stereo at 22.05 kHz on uo6.

Judged at the pin by bench/spdif_check.py, written from Cirrus Logic's AN22, TI's DIX4192 data sheet (SBFS031F), ST's
AN5073, the WM8804 data sheet and Linux's asoundef.h before the program existed, and received by bench/spdif_rx.py, a
receiver written from AN5073 and the DIX4192 data sheet, also before it, and sharing no code with the checker. The
expected subframes come from the documents (spdif_check.expected: preambles by frame, the table's samples, V and U 0,
the channel status bit of the frame, even parity) and from what the host gave the program: the sample table and the
channel status block it wrote, or the image's block, which this bench rebuilds from the documents' fields
(consumer_status) instead of reading the image.

The rest of each check: LATE and ILL stay clear on every thread; MOUT answers 0 (no underrun, ISA 5.9.4) once per
stream; and the checker's own rules (start, rate, jitter, preamble, coding, parity, order, end, status, wordlen) find
nothing. The checker and the receiver are tested first on lines made here from the DIX4192 data sheet's Figure 10,
with a fault planted for each rule. The bench ends with broken copies of the program, of the receiver and of the
checker, each of which must fail.

Run as a script, it runs the whole bench on the RTL in lockstep with the simulator, every chip of every check made
twice and their pads compared on every cycle, or it writes the records of the run the flexibility trial judges (sim
and RTL, as programs/sigrok's recorder writes them) and the statement for flex/judge.py:
    python3 programs/bench/spdif.py --rtl VERILATOR_BUILD
    python3 programs/bench/spdif.py --records DIR [--build VERILATOR_BUILD]
The Verilator build is verif/Makefile's stub models (verif/build by default).
"""
import os
import random
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))


def _lockstep(build):
    """Makes report.Chip a pair, sim/sim.py's chip and the RTL's, driven by the same calls: pads() compares the two
    chips' pads (uo, uio_out, uio_oe) in every cycle, and every host call compares their answers. The bench reads the
    simulator's state."""
    import report
    import sim
    os.environ['PE_BUILD'] = os.path.abspath(build)
    sys.path.insert(0, os.path.normpath(os.path.join(HERE, '..', '..', 'verif')))
    import rtl_chip

    class Lockstep:
        cycles = 0
        chips = 0
        diffs = []

        def __init__(self, depth=128, seed=1):
            self.__dict__['s'] = sim.Chip(depth, seed)
            self.__dict__['r'] = rtl_chip.Chip(depth, seed)
            Lockstep.chips += 1

        def __getattr__(self, name):
            return getattr(self.s, name)

        def _cmp(self, what, a, b):
            if a != b and len(Lockstep.diffs) < 20:
                Lockstep.diffs.append('%s at cycle %d: simulator %s, RTL %s' % (what, self.s.c, a, b))
            return a

        def pads(self, ui):
            Lockstep.cycles += 1
            return self._cmp('pads', self.s.pads(ui), self.r.pads(ui))

        def cycle(self, ui, uio, *fall):
            self.s.cycle(ui, uio, *fall)
            self.r.cycle(ui, uio, *fall)

        def _host(name):
            def call(self, *a):
                return self._cmp(name, getattr(self.s, name)(*a), getattr(self.r, name)(*a))
            return call

        host_wrmem = _host('host_wrmem')
        host_setpc = _host('host_setpc')
        host_run = _host('host_run')
        host_post = _host('host_post')
        host_take = _host('host_take')

    report.Chip = Lockstep
    return Lockstep


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    if '--records' in sys.argv:
        # the recorder of programs/sigrok/ must replace report.Chip before simple is imported
        sys.path.insert(0, os.path.normpath(os.path.join(HERE, '..', 'sigrok')))
        import check as sigrok_check                # noqa: E402,F401
    elif '--rtl' in sys.argv:
        LOCKSTEP = _lockstep(sys.argv[sys.argv.index('--rtl') + 1])

from report import assemble, check, src            # noqa: E402
from simple import Chip                             # noqa: E402
import spdif_check                                  # noqa: E402
import spdif_rx                                     # noqa: E402

PROG = 'advanced/spdif_tx.s'
PROGRAMS = (PROG, 'bench/spdif_check.py', 'bench/spdif_rx.py')
CLK = 50_000_000
PIN = 6                                             # uo6
TABLE, CSB = 256, 232                               # the program's header: the sample table and the status block
MIN, MOUT = 0, 1
NTAB = 64                                           # frames in the table
RATES = {22050: (17, 183), 32000: (12, 53), 44100: (8, 220), 48000: (8, 35), 96000: (4, 18)}   # TPER, TFRAC


# ---------------------------------------------------------------------------------------------------------------
# the channel status block, from the documents' fields

def consumer_status(fs=22050, copy=1, level=(0, 0), maxwl=1, wl=5, category=0, emphasis=(0, 0, 0)):
    """192 bits of a consumer channel status block (AN22 Tables 4 and 5; WM8804 Tables 33 to 38): bit 0 = 0 consumer,
    bit 1 = 0 PCM audio, bit 2 = copy (1: copy permitted), bits 3-5 emphasis, bits 6-7 mode 0, bits 8-15 the category
    (0 general), bits 16-23 source and channel number unspecified, bits 24-27 the sampling frequency code (AN22 Table
    5, asoundef.h), bits 28-29 the clock accuracy (00 Level II), bit 32 the maximum word length (1: 24 bits), bits
    33-35 the word length (WM8804's TXWL, bit 33 its bit 0: 5 is 24 bits with a maximum of 24), the rest 0."""
    b = [0] * 192
    b[2] = copy
    b[3:6] = list(emphasis)
    for k in range(8):
        b[8 + k] = (category >> k) & 1
    code = next(c for c, f in spdif_check.FS_CODES.items() if f == fs)
    b[24:28] = list(code)
    b[28:30] = list(level)
    b[32] = maxwl
    b[33], b[34], b[35] = wl & 1, (wl >> 1) & 1, (wl >> 2) & 1
    return b


def cs_words(bits):
    """The 12 words the program reads: block bit k in bit k mod 16 of word k / 16."""
    return [sum(bits[16 * w + k] << k for k in range(16)) for w in range(12)]


CS_IMAGE = consumer_status()                        # what the image's block must be


# ---------------------------------------------------------------------------------------------------------------
# sample tables

def table_random(seed):
    rng = random.Random(seed)
    return [(rng.getrandbits(24), rng.getrandbits(24)) for _ in range(NTAB)]


def table_sine():
    """One period of a sine (left) and a cosine (right) over the table's 64 frames, 24-bit two's complement at
    -1 dBFS: 344.5 Hz at 22.05 kHz."""
    import math
    a = int(0.891 * (2 ** 23 - 1))
    return [(int(round(a * math.sin(2 * math.pi * f / NTAB))) & 0xFFFFFF,
             int(round(a * math.cos(2 * math.pi * f / NTAB))) & 0xFFFFFF) for f in range(NTAB)]


def table_walk():
    """Frame f holds bit f mod 24 alone on the left and every bit but it on the right: every bit position at 1 among
    0s and at 0 among 1s, on both channels across the table."""
    return [((1 << (f % 24)), 0xFFFFFF ^ (1 << ((f + 7) % 24))) for f in range(NTAB)]


def table_const(left, right):
    return [(left, right)] * NTAB


# ---------------------------------------------------------------------------------------------------------------
# runs

class Line:
    """The board: logs uo6, the S/PDIF line, as .t, .v and .end (a rig.Wave's fields); every input idles high."""

    def __init__(self):
        self.t, self.v, self.end, self.lv = [0], [0], 0, 0

    def step(self, chip, c, uo, en, val):
        x = (uo >> PIN) & 1
        if x != self.lv:
            self.t.append(c)
            self.v.append(x)
            self.lv = x
        self.end = c + 1
        return 0xFF, 0xFF


class Run:
    pass


def frame_cycles(defs):
    tper, tfrac = (defs or {}).get('TPER', 17), (defs or {}).get('TFRAC', 183)
    return 128 * (tper + tfrac / 256.0)


def write_mem(chip, addr, words):
    for k, w in enumerate(words):
        if not chip.sim.host_wrmem(addr + k, w & 0xFFFF):
            raise RuntimeError('memory write refused at %d' % (addr + k))


def table_words(table):
    out = []
    for l, r in table:
        out += [l & 0xFFFF, (l >> 16) & 0xFF, r & 0xFFFF, (r >> 16) & 0xFF]
    return out


def spdif_run(streams, tid=0, align=0, defs=None, text=None, gap=3000, setup=1500, slack=20000):
    """streams: [(N frames, table, channel status bits or None for the image's)]. The host writes each stream's table,
    and its channel status block when one is given, while the thread waits on MIN, then posts N, then waits for MOUT.
    Returns a Run: .line, .mout (one answer per stream, None for one that never came), .late, .ill, .chip, .img."""
    img = assemble(text or src(PROG), defines=dict(defs) if defs else None, depth=512)
    chip = Chip(img.words, 512)
    line = Line()
    while chip.c % 4 != align:
        chip.cycle(line)
    chip.start(tid)
    chip.run(setup, line)
    mout = []
    for n, table, cs in streams:
        write_mem(chip, TABLE, table_words(table))
        if cs is not None:
            write_mem(chip, CSB, cs_words(cs))
        if not chip.post(MIN, n):
            raise RuntimeError('MIN refused the count')
        deadline = chip.c + int(n * frame_cycles(defs)) + slack
        got = None
        while chip.c < deadline:
            chip.cycle(line)
            got = chip.take(MOUT)
            if got is not None:
                break
        mout.append(got)
        chip.run(gap, line)
        if got is None:
            break
    r = Run()
    r.line, r.mout, r.chip, r.img, r.streams = line, mout, chip, img, streams
    r.late = [t.id for t in chip.t if t.late]
    r.ill = [t.id for t in chip.t if t.th.ILL]
    return r


def expected_of(streams):
    """Per stream, the subframes a transmitter sends from a block start (spdif_check.expected), with the table's frames
    in order from frame 0, wrapping, and the stream's channel status block (the image's unless the host wrote one;
    a block the host wrote stays in memory for the streams after it)."""
    out, cs_now = [], CS_IMAGE
    for n, table, cs in streams:
        if cs is not None:
            cs_now = cs
        out.append(spdif_check.expected([table[f % NTAB] for f in range(n)], cs_now))
    return out, cs_now


def judge(r, fs=22050, chk=spdif_check, rx=spdif_rx, lock_by=8):
    """(ok, reasons, report, receiver result) of one run against the documents."""
    bad = []
    if r.late or r.ill:
        bad.append('LATE on %s, ILL on %s' % (r.late, r.ill))
    if r.mout != [0] * len(r.streams):
        bad.append('MOUT answered %s, not 0 for each of %d streams' % (r.mout, len(r.streams)))
    rep = chk.check(r.line, fs=fs)
    if not rep.ok:
        bad.append('checker: %s' % '; '.join(rep.first(2)))
    want, cs_last = expected_of(r.streams)
    if len(rep.streams) != len(want):
        bad.append('%d streams on the line, %d sent' % (len(rep.streams), len(want)))
    for k, (st, w) in enumerate(zip(rep.streams, want)):
        got = [(s.pre, s.audio, s.v, s.u, s.c, s.p) for s in st.subframes]
        if got != w:
            i = next((i for i, (a, b) in enumerate(zip(got, w)) if a != b), min(len(got), len(w)))
            bad.append('stream %d: subframe %d decoded %s, expected %s (%d decoded, %d expected)' % (
                k, i, got[i] if i < len(got) else None, w[i] if i < len(w) else None, len(got), len(w)))
    res = rx.receive(r.line)
    if res.parity_errors or res.biphase_errors or res.sync_failures:
        bad.append('receiver: %d parity, %d biphase errors, %d sync failures' % (res.parity_errors,
                                                                               res.biphase_errors, res.sync_failures))
    # per stream, the receiver delivers every subframe after it locks but the last, which no transition ends; it
    # locks within lock_by frames of a stream's start, and a stream shorter than that may give it nothing
    got = [x[:6] for x in res.subframes]
    pos = 0
    for k, w in enumerate(want):
        w = w[:-1]
        top = len(w) if len(w) < 2 * lock_by + 2 else 2 * lock_by
        found = next((skip for skip in range(top + 1) if got[pos:pos + len(w) - skip] == w[skip:]), None)
        if found is None:
            bad.append('receiver: stream %d not delivered as sent from within its first %d frames: %s' % (
                k, lock_by, res.events[:3]))
            break
        pos += len(w) - found
    if not bad and pos != len(got):
        bad.append('receiver delivered %d subframes more than the streams hold' % (len(got) - pos))
    sent = [CS_IMAGE] + [cs for _, _, cs in r.streams if cs is not None]
    if any(blk not in sent for ch in 'AB' for blk in res.blocks[ch]):
        bad.append('receiver: a whole channel status block differs from every block sent')
    return not bad, bad, rep, res


def case(streams, **kw):
    fs = kw.pop('fs', 22050)
    r = spdif_run(streams, **kw)
    ok, bad, rep, res = judge(r, fs=fs)
    return r, ok, bad, rep, res


# ---------------------------------------------------------------------------------------------------------------
# lines made from the documents, for testing the checker and the receiver

PATTERNS = {'X': '11100010', 'Y': '11100100', 'Z': '11101000'}     # DIX4192 Figure 10, preceding state 0


def ref_line(subs, ui=17.715, lead=600, idle=0, tail=600, move=None):
    """A line built straight from DIX4192 Figure 10: each subframe's preamble as its pattern after the level before it
    (inverted after a 1), then slots 4-31 in biphase mark. subs is [(preamble, 28 bits)]; a preamble may also be
    given as its eight cells after a 0, such as '11100110'. Edges land on the cycle
    grid, cell n at lead + floor(n x ui). move {cell: cycles} shifts the edge at a cell."""
    cells, lv = [], idle
    for pre, bits in subs:
        p = [int(x) ^ lv for x in PATTERNS.get(pre, pre)]
        cells += p
        lv = p[-1]
        for b in bits:
            lv ^= 1
            cells.append(lv)
            lv ^= b
            cells.append(lv)
    t, v, prev = [0], [idle], idle
    for n, x in enumerate(cells):
        if x != prev:
            t.append(lead + int(n * ui) + (move or {}).get(n, 0))
            v.append(x)
            prev = x
    w = Line()
    w.t, w.v, w.end = t, v, lead + int(len(cells) * ui) + tail
    return w


def subs_of(exp):
    return [(pre, [(a >> k) & 1 for k in range(24)] + [v, u, c, p]) for pre, a, v, u, c, p in exp]


def join(a, b, gap):
    """Line b after line a, with gap cycles between a's end and b's start."""
    off = a.end + gap
    w = Line()
    w.t = a.t + [x + off for x in b.t[1:]]
    w.v = a.v + b.v[1:]
    w.end = off + b.end
    return w


def drop(w, cycle):
    """Line w with its transition at cycle left out: the level before it holds until the next transition."""
    k = w.t.index(cycle)
    out = Line()
    out.t = w.t[:k] + w.t[k + 1:]
    out.v = w.v[:k] + [1 - x for x in w.v[k + 1:]]
    out.end = w.end
    return out


def in_order(got, sent):
    """Every subframe in got is one of sent, each at a later place than the one before it."""
    k = 0
    for x in got:
        while k < len(sent) and tuple(sent[k]) != tuple(x):
            k += 1
        if k == len(sent):
            return False
        k += 1
    return True


def ref_cases():
    """[(name, line, the rules the checker must report: an empty set for a good line)], the expected subframes of the
    good line, and its samples. The same stream underneath: 200 frames of random samples from a block start, with the
    image's channel status."""
    rng = random.Random(11)
    smp = [(rng.getrandbits(24), rng.getrandbits(24)) for _ in range(200)]
    good = spdif_check.expected(smp, CS_IMAGE)
    out = [('good', ref_line(subs_of(good)), set()), ('idle high', ref_line(subs_of(good), idle=1), set())]
    s = subs_of(good)
    s[9] = (s[9][0], s[9][1][:27] + [1 - s[9][1][27]])
    out.append(('a wrong parity bit in subframe 9', ref_line(s), {'parity'}))
    s = subs_of(good)
    s[20] = ('Y', s[20][1])
    s[21] = ('X', s[21][1])
    out.append(('channels swapped in frame 10', ref_line(s), {'order'}))
    s = subs_of(good)
    s[384] = ('X', s[384][1])
    out.append(('X for Z at frame 192', ref_line(s), {'order'}))
    s = subs_of(good)
    out.append(('a stream that starts at frame 1, X', ref_line(s[2:]), {'start'}))
    w = ref_line(subs_of(good))
    del w.t[300], w.v[300]                       # one transition gone: the next level stays
    w.v[300:] = [1 - x for x in w.v[300:]]
    out.append(('one transition left out', w, {'coding'}))
    out.append(('a UI of 17.0 cycles: +4.2%', ref_line(subs_of(good), ui=17.0), {'rate'}))
    out.append(('one transition moved by 4 cycles, 0.23 UI', ref_line(subs_of(good), move={1000: 4}), {'jitter'}))
    cs = list(CS_IMAGE)
    cs[40] = 1
    out.append(('reserved channel status bit 40 set', ref_line(subs_of(spdif_check.expected(smp, cs))), {'status'}))
    csb = list(CS_IMAGE)
    csb[2] = 0
    out.append(('channel B\'s copy bit differs from A\'s', ref_line(subs_of(spdif_check.expected(smp, CS_IMAGE, csb))),
                {'status'}))
    cs20 = consumer_status(maxwl=1, wl=1)        # a 20-bit word in a 24-bit field: slots 4-7 must be 0
    out.append(('a 20-bit word length declared, samples using slot 4',
                ref_line(subs_of(spdif_check.expected(smp, cs20))), {'wordlen'}))
    cs32 = consumer_status(fs=32000)
    out.append(('32 kHz declared, sent at 22.05 kHz', ref_line(subs_of(spdif_check.expected(smp, cs32))), {'rate'}))
    s = subs_of(good)
    s[-1] = (s[-1][0], s[-1][1][:12])
    out.append(('the last subframe cut after slot 15', ref_line(s), {'end'}))
    s = subs_of(good)
    s[41] = ('11100110', s[41][1])
    out.append(('a preamble that is none of X, Y and Z: 11100110', ref_line(s), {'preamble'}))
    return out, good, smp


# ---------------------------------------------------------------------------------------------------------------
# checks

def check_words(log):
    log.group(PROG, title='word count')
    try:
        got, err = assemble(src(PROG), depth=512).size, ''
    except Exception as e:      # an assembler error is a failed check, not a crash
        got, err = None, str(e)
    check('%s assembles to 138 words (126 of code, 12 of channel status) and fits 512' % PROG, got == 138,
          err or '%d words' % got)


def checker_selftest(chk=spdif_check):
    """The checker on ref_cases(): the good lines pass with every subframe decoded as sent, and each planted fault is
    reported by its rule. Returns the failures."""
    cases, good, _ = ref_cases()
    bad = []
    for name, w, want in cases:
        rep = chk.check(w, fs=22050)
        got = set(rep.failed())
        if not want:
            dec = [(s.pre, s.audio, s.v, s.u, s.c, s.p) for s in rep.subframes]
            if got or dec != good:
                bad.append('%s: %s' % (name, rep.first(2) or 'content differs'))
        elif not want <= got:
            bad.append('%s: reported %s, not %s' % (name, sorted(got), sorted(want)))
    return bad


def receiver_selftest(rx=spdif_rx):
    """The receiver on ref_cases()' lines. Returns the failures."""
    cases, good, smp = ref_cases()
    bad = []
    long = spdif_check.expected(smp + smp, CS_IMAGE)         # 400 frames: the receiver locks after the first Z
    res = rx.receive(ref_line(subs_of(long)))
    got = [x[:6] for x in res.subframes]
    k = len(long) - 1 - len(got)
    if not (0 <= k <= 16 and got == long[k:-1] and res.locks == 1 and not res.parity_errors and
            not res.biphase_errors and res.blocks['A'] == [CS_IMAGE] and res.blocks['B'] == [CS_IMAGE]):
        bad.append('good line: locked at subframe %d, %s, events %s, blocks A %d B %d' % (
            k, 'content as sent' if got == long[k:-1] else 'content differs', res.events[:3], len(res.blocks['A']),
            len(res.blocks['B'])))
    res = rx.receive(cases[2][1])                # a wrong parity bit in subframe 9
    pe = [x for x in res.subframes if not x[6]]
    if res.parity_errors != 1 or len(pe) != 1 or pe[0][:6] != tuple(good[9][:5]) + (1 - good[9][5],):
        bad.append('parity fault: %d parity errors, flagged %s' % (res.parity_errors, pe[:1]))
    res = rx.receive(cases[6][1])                # one transition left out
    if not res.biphase_errors and not any('unlock' in e for _, e in res.events):
        bad.append('a transition left out: no biphase error or unlock (%s)' % res.events[:3])
    two = join(ref_line(subs_of(good[:100])), ref_line(subs_of(good[:100])), 5000)
    res = rx.receive(two)
    if res.locks != 2 or res.biphase_errors or res.parity_errors:
        bad.append('two streams: %d locks, %d biphase errors, events %s' % (res.locks, res.biphase_errors,
                                                                         res.events[:4]))
    res = rx.receive(ref_line(subs_of(good), idle=1))
    if [x[:6] for x in res.subframes] != good[len(good) - 1 - len(res.subframes):-1]:
        bad.append('idle high: content differs')
    res = rx.receive(cases[3][1])                # channels swapped in frame 10: two channel B subframes in a row
    if not any('two subframes of channel' in e for _, e in res.events):
        bad.append('two subframes of one channel in a row: not reported (%s)' % res.events[:3])
    # a 3 UI interval where a data bit starts is a biphase error (DIX4192 9.3.4, BPERR), not a 0: first an X
    # preamble and such an interval as intervals, then a line with the transition that starts subframe 41's first 1
    # after a 0 left out, which makes one
    rcv = rx.Receiver()
    rcv.ui = 17.715
    pre, why, _, _ = rcv.subframe_at([53, 53, 18, 18, 53] + [35] * 27 + [53, 53, 18, 18], 0)
    bits = subs_of(good)[41][1]
    slot = next(4 + i for i in range(27) if bits[i] == 0 and bits[i + 1] == 1)
    res = rx.receive(drop(ref_line(subs_of(good)), 600 + int((64 * 41 + 2 * (slot + 1)) * 17.715)))
    if pre is not None or why != 'biphase' or not res.biphase_errors or not in_order(
            [x[:6] for x in res.subframes], good):
        bad.append('a 3 UI interval where a data bit starts: decoded %s, %s; on a line %d biphase errors, %s' % (
            pre, why if pre is None else 'a subframe', res.biphase_errors, res.events[:3]))
    s = subs_of(long)                            # 400 frames with a stray Z at frame 300: the block from frame 192
    s[600] = ('Z', s[600][1])                    # isn't whole, and the one from frame 300 is cut off
    res = rx.receive(ref_line(s))
    if res.blocks['A'] or res.blocks['B']:
        bad.append('a stray Z inside a block: %d and %d blocks gathered' % (len(res.blocks['A']), len(res.blocks['B'])))
    csb = list(CS_IMAGE)                         # 400 frames, channel B's block with copyright asserted
    csb[2] = 0
    res = rx.receive(ref_line(subs_of(spdif_check.expected(smp + smp, CS_IMAGE, csb))))
    if res.blocks['A'] != [CS_IMAGE] or res.blocks['B'] != [csb]:
        bad.append('channel B\'s block differs from A\'s: each channel\'s block not as sent')
    return bad


def check_checker(log):
    log.group('bench/spdif_check.py', title='the checker on lines made from DIX4192 Figure 10, one fault per rule')
    bad = checker_selftest()
    check('the checker passes the good lines (idle low and high) with every subframe decoded as sent, and reports '
          'each planted fault by its rule: parity, order (twice), start, coding, rate (twice), jitter, status '
          '(twice), wordlen, end, preamble', not bad, '; '.join(bad[:3]))


def check_receiver(log):
    log.group('bench/spdif_rx.py', title='the receiver on lines made from DIX4192 Figure 10')
    bad = receiver_selftest()
    check('the receiver locks within 8 frames and delivers every later subframe but the last as sent, with the whole '
          'channel status block of both channels; flags exactly the planted parity error; loses and regains lock '
          'across a missing transition and between two streams; reports two subframes of one channel in a row; '
          'takes a 3 UI interval where a data bit starts as a biphase error and delivers no wrong subframe; gathers '
          'no block with a stray Z inside it; and keeps each channel\'s block apart', not bad, '; '.join(bad[:3]))


def check_program(log):
    log.group(PROG, title='S/PDIF transmitter, uo6, 24-bit stereo at 22.05 kHz, judged by bench/spdif_check.py and '
              'received by bench/spdif_rx.py')
    n, good, det = 0, 0, []
    for tid in range(4):
        for al in range(4):
            n += 1
            r, ok, bad, rep, res = case([(24, table_random(100 + 4 * tid + al), None)], tid=tid, align=al)
            good += ok
            if not ok:
                det.append('t%d a%d: %s' % (tid, al, bad[0]))
    check('24 frames of random samples on 4 threads x 4 alignments: the line passes every rule of the checker, '
          'decodes to the subframes sent, and the receiver takes them; MOUT 0, no LATE or ILL', good == n,
          '%d of %d %s' % (good, n, det[:1]))
    r, ok, bad, rep, res = case([(194, table_sine(), None)], tid=2, align=1)
    st = rep.streams[0] if rep.streams else None
    zs = [j // 2 for j, s in enumerate(st.subframes) if s.pre == 'Z'] if st else []
    check('194 frames of a sine and cosine (the run the flexibility trial judges, thread 2): Z at frames 0 and 192 '
          'only, the block of both channels equal to the image\'s consumer block, every subframe as sent', ok and
          zs == [0, 192] and st.blocks['A'][0] == CS_IMAGE and st.blocks['B'][0] == CS_IMAGE, (bad or [''])[0]
          + ' Z at %s' % zs)
    if st:
        log.info('22.05 kHz: UI %.4f cycles, frame rate %.2f Hz (%+.1f ppm), largest distance of a transition from '
                 'the grid %.4f UI; channel status %s' % (st.ui, st.fs, st.ppm, st.jitter, st.status))
    r, ok, bad, rep, res = case([(400, table_random(7), None)], tid=1, align=3)
    check('400 frames: the receiver, which locks after the first Z, gathers the second block whole on both channels, '
          'equal to the image\'s; the table wraps 6 times', ok and res.blocks['A'] == [CS_IMAGE] and
          res.blocks['B'] == [CS_IMAGE], (bad or [''])[0] + ' blocks A %d B %d' % (len(res.blocks['A']),
                                                                              len(res.blocks['B'])))
    det = []
    for k, nfr in enumerate((1, 2, 3, 15, 16, 17, 63, 64, 65, 191, 192, 193)):
        r, ok, bad, rep, res = case([(nfr, table_random(200 + nfr), None)], tid=k % 4, align=(k // 4) % 4)
        if not ok:
            det.append('%d frames: %s' % (nfr, bad[0]))
    check('streams of 1, 2, 3, 15, 16, 17, 63, 64, 65, 191, 192 and 193 frames: each starts with Z, ends after its '
          'last subframe with the line low and no further edge, and decodes as sent', not det, '; '.join(det[:2]))
    det = []
    for name, tab in (('zeros', table_const(0, 0)), ('ones', table_const(0xFFFFFF, 0xFFFFFF)),
                      ('alternating', table_const(0xAAAAAA, 0x555555)), ('walking bits', table_walk())):
        r, ok, bad, rep, res = case([(70, tab, None)], tid=3, align=2)
        if not ok:
            det.append('%s: %s' % (name, bad[0]))
    check('tables of all zeros, all ones, 0xAAAAAA and 0x555555, and walking bits on both channels, 70 frames each',
          not det, '; '.join(det[:2]))
    cs2 = consumer_status(copy=0)
    r, ok, bad, rep, res = case([(5, table_random(31), None), (200, table_sine(), cs2), (3, table_random(32), None)],
                                tid=0, align=1)
    check('three streams back to back, the host writing a new table each time and a new channel status block '
          '(copyright asserted) before the second: each stream starts again with Z and frame 0 of the table, the '
          'second and third carry the new block', ok and len(rep.streams) == 3, (bad or [''])[0])


def check_rates(log):
    log.group(PROG, title='other sampling rates: TPER and TFRAC only, with the block declaring the rate')
    for fs in (32000, 44100, 48000):
        tper, tfrac = RATES[fs]
        n, good, det = 0, 0, []
        st = None
        for tid in range(4):
            for al in range(4):
                n += 1
                r, ok, bad, rep, res = case([(24, table_random(300 + tid), consumer_status(fs=fs))], tid=tid,
                                            align=al, defs={'TPER': tper, 'TFRAC': tfrac}, fs=fs)
                good += ok
                st = rep.streams[0] if rep.streams else st
                if not ok:
                    det.append('t%d a%d: %s' % (tid, al, bad[0]))
        check('%.2f kHz (TPER %d, TFRAC %d), 24 frames on 4 threads x 4 alignments: every check of the 22.05 kHz '
              'runs, the rate judged against the declared one' % (fs / 1000.0, tper, tfrac), good == n,
              '%d of %d; %.2f Hz (%+.0f ppm), %.4f UI from the grid %s' % (good, n, st.fs, st.ppm, st.jitter,
                                                                           det[:1]))
    tper, tfrac = RATES[96000]
    r, ok, bad, rep, res = case([(24, table_random(5), consumer_status(fs=96000))], defs={'TPER': tper,
                                                                                         'TFRAC': tfrac}, fs=96000)
    check('96 kHz (TPER 4, TFRAC 18) is past the feed: the send runs out of words, the line breaks off and the '
          'bench sees it', not ok, (bad or [''])[0][:160])


def feed(fs, n=70, tid=1, align=2):
    """The feed at rate fs, from the simulator's state in every cycle of a 70-frame stream: the shortest time a word
    waited in the buffer before the unit took it at a word boundary (the first two words left out: they wait for the
    start), and the share of the thread's slots it spent blocked on a full buffer while the send ran."""
    tper, tfrac = RATES[fs]
    img = assemble(src(PROG), defines={'TPER': tper, 'TFRAC': tfrac}, depth=512)
    chip = Chip(img.words, 512)
    line = Line()
    while chip.c % 4 != align:
        chip.cycle(line)
    chip.start(tid)
    chip.run(1500, line)
    write_mem(chip, TABLE, table_words(table_random(9)))
    write_mem(chip, CSB, cs_words(consumer_status(fs=fs)))
    chip.post(MIN, n)
    th = chip.sim.th[tid]
    u = th.u
    filled, waits, prev = None, [], 0
    blocked = slots = 0
    limit = chip.c + int(n * 128 * (tper + tfrac / 256.0)) + 20000
    while chip.c < limit:
        full = u.TXFULL
        if full and not prev:
            filled = chip.c
        if prev and not full and filled is not None and u.TXRUN:
            waits.append(chip.c - filled)
        prev = full
        if u.TXRUN and chip.c % 4 == tid:
            slots += 1
            blocked += (th.IR >> 11) == 0b11010 and full        # a txw, encoding 1101 0..., facing a full buffer
        chip.cycle(line)
        if chip.take(MOUT) is not None:
            break
    return min(waits[2:]) if len(waits) > 2 else None, len(waits), blocked, slots


def check_feed(log):
    log.group(PROG, title='the feed: the riskiest point PREDICTIONS.md names, keeping the send half fed')
    out, ok = [], True
    for fs in (22050, 32000, 44100, 48000):
        wait, words, blocked, slots = feed(fs)
        word = 16 * (RATES[fs][0] + RATES[fs][1] / 256.0)
        out.append('%.2f kHz: %s of %.0f cycles a word, %d%% of slots blocked' % (
            fs / 1000.0, wait, word, round(100.0 * blocked / max(1, slots))))
        ok = ok and wait is not None and wait >= 0.9 * word and words >= 4 * 70
    check('70 frames at 22.05, 32, 44.1 and 48 kHz: every word is in the buffer at least 90% of a word\'s time before '
          'the boundary that takes it, so the thread stays a word ahead', ok, '; '.join(out))


# broken copies of the program; each must fail this bench, on a run of 70 frames, past the table's wrap
TEETH = [
    ('odd parity: CXOR set in CODING', 'li    R0, 0x0280', 'li    R0, 0x02C0'),
    ('X preambles with Y\'s toggles', '.equ PX    0x55C9', '.equ PX    0x5569'),
    ('no Z: X at every block start', '        li    R0, PZ\n', '        li    R0, PX\n'),
    ('the C bit from bit 1 of the status word', 'bt    R3, 0', 'bt    R3, 1'),
    ('sample bits 5 and 6 swapped (the parity still holds)', '        bt    R1, 5\n        bs    R0, 3\n'
     '        bt    R1, 6\n', '        bt    R1, 6\n        bs    R0, 3\n        bt    R1, 5\n'),
    ('word 3 of channel A one bit short', 'txw   R0, 15, fcs\n        li    R0, PY',
     'txw   R0, 14, fcs\n        li    R0, PY'),
    ('word 3 of channel A of kind crc: no parity bit appended', 'txw   R0, 15, fcs\n        li    R0, PY',
     'txw   R0, 15, crc\n        li    R0, PY'),
    ('no fraction: TFRAC 0, 17 cycles a UI', '.equ TFRAC 183', '.equ TFRAC 0'),
    ('the table wrapping to 0, not 256', '        lui   R4, 1\n', '        idle\n'),
    ('the first frame not a block start', 'ldi   R5, CSB + 12', 'ldi   R5, CSB + 11'),
    ('the validity bit set', 'li    R0, 0x5555        ; slots 24-30', 'li    R0, 0x5755        ; slots 24-30'),
    ('the channel status bit moved on twice a frame', '        shr16 R3, -, -          ; the next frame\'s C bit\n',
     '        shr16 R3, -, -\n        shr16 R3, -, -\n'),
    ('the last word not marked last: the send underruns at its end', 'txw   R0, 15, fcs, last',
     'txw   R0, 15, fcs'),
]

# broken copies of the receiver (a mutated copy of spdif_rx.py, loaded as its own module)
MODEL_TEETH = [
    ('a receiver that checks no parity', 'ok = sum(bits) % 2 == 0', 'ok = True'),
    ('a receiver that reads the sample MSB first', 'audio = sum(b << k for k, b in enumerate(bits[:24]))',
     'audio = sum(b << (23 - k) for k, b in enumerate(bits[:24]))'),
    ('a receiver whose 1 UI threshold sits at 1.0 UI', 'return 1 if u < 1.5 else', 'return 1 if u < 1.0 else'),
    ('a receiver that gathers each block one frame late', 'frame = subs[k:k + 384]', 'frame = subs[k + 2:k + 386]'),
    ('a receiver that never loses lock on an idle line',
     'gap = next((k for k in range(i, min(nxt + 2, len(ds))) if ds[k] / self.ui > 4), None)', 'gap = None'),
    ('a receiver with no channel order check', '            if expect is not None and ch != expect:\n',
     '            if False:\n'),
    ('a receiver that reads a 3 UI interval where a data bit starts as a 0', '            if k == 2:\n',
     '            if k in (2, 3):\n'),
    ('a receiver that takes a block with a Z inside it', "frame[2 * f][0] != ('Z' if f == 0 else 'X')",
     "frame[2 * f][0] not in 'XZ'"),
    ('a receiver that files channel B\'s C bits as channel A\'s', "(('A', 0), ('B', 1))", "(('A', 0), ('B', 0))"),
]

# broken copies of the checker
CHECKER_TEETH = [
    ('a checker that checks no parity', "            if sum(bits) & 1:\n", "            if False:\n"),
    ('a checker that skips the slot-start rule', '        if levels(c0) == levels(c0 - 1):\n',
     '        if False:\n'),
    ('a checker that matches a preamble on its first four cells',
     '                if got == tuple(x ^ before for x in pat):\n',
     '                if got[:4] == tuple(x ^ before for x in pat)[:4]:\n'),
    ('a checker that never judges the rate', '    if tol is not None and abs(st.fs / want - 1) > tol:\n',
     '    if False:\n'),
]


def mutant(rel, old, new):
    path = os.path.join(HERE, rel)
    with open(path) as fh:
        text = fh.read()
    assert text.count(old) == 1, (rel, old)
    m = types.ModuleType(os.path.splitext(rel)[0] + '_tooth')
    exec(compile(text.replace(old, new), path, 'exec'), m.__dict__)
    return m


def tooth_case(text=None, rx=spdif_rx, chk=spdif_check):
    r = spdif_run([(70, table_random(77), None)], tid=1, align=2, text=text)
    return judge(r, chk=chk, rx=rx)


def check_teeth(log):
    log.group(PROG, title='broken copies of the program')
    base = src(PROG)
    for what, old, new in TEETH:
        assert base.count(old) == 1, old
        ok, bad, rep, res = tooth_case(text=base.replace(old, new))
        check('a broken copy is caught: %s' % what, not ok, (bad or [''])[0][:200])
    log.group('bench/spdif_rx.py', title='broken copies of the receiver')
    for what, old, new in MODEL_TEETH:
        m = mutant('spdif_rx.py', old, new)
        selfbad = receiver_selftest(m)
        ok, bad, rep, res = tooth_case(rx=m)
        check('a broken receiver is caught: %s' % what, selfbad or not ok,
              'self-test %s; program run %s' % ((selfbad or ['passes'])[0][:100], (bad or ['passes'])[0][:100]))
    log.group('bench/spdif_check.py', title='broken copies of the checker')
    for what, old, new in CHECKER_TEETH:
        m = mutant('spdif_check.py', old, new)
        selfbad = checker_selftest(m)
        check('a broken checker is caught: %s' % what, bool(selfbad), (selfbad or ['its self-test passes'])[0][:200])


def main(log):
    check_words(log)
    check_checker(log)
    check_receiver(log)
    check_program(log)
    check_rates(log)
    check_feed(log)
    check_teeth(log)


# ---------------------------------------------------------------------------------------------------------------
# the records the flexibility trial judges

JUDGED = dict(n=194, tid=2, align=1)
LETTER = {'Z': 'B', 'X': 'M', 'Y': 'W'}                 # sigrok's names (ST AN5073 1.2.1)


def judged_streams():
    return [(JUDGED['n'], table_sine(), None)]


def judged_run():
    """The run the trial judges: 194 frames of the sine table from a block start, on thread 2, alignment 1."""
    return spdif_run(judged_streams(), tid=JUDGED['tid'], align=JUDGED['align'])


def judged_statement():
    """flex/judge.py's statement: the pin, the role, the partner, and the content from the documents and the stimulus:
    every subframe from the second sent to the one before the last (flex/PREDICTIONS.md, spdif's conditions), as
    [preamble in sigrok's letters, 24-bit audio, V, U, C, P]."""
    want = expected_of(judged_streams())[0][0]
    return {
        'pins': {'data': 'uo%d' % PIN},
        'role': 'transmitter: programs/advanced/spdif_tx.s sends %d frames of 24-bit stereo PCM (a sine and a cosine '
                'from its sample table) at 22.05 kHz from a block start, with a consumer channel status block, on '
                'uo6, thread %d' % (JUDGED['n'], JUDGED['tid']),
        'partner': 'programs/bench/spdif_rx.py, a receiver written from ST AN5073 (1.3.1, Figure 8) and the TI DIX4192 '
                   'data sheet SBFS031F (9.3.4, 9.3.6); the line is also judged by programs/bench/spdif_check.py, '
                   'written from Cirrus Logic AN22, the DIX4192 data sheet, AN5073, the WM8804 data sheet and Linux '
                   'asoundef.h, both before the firmware',
        'content': [[LETTER[p], a, v, u, c, par] for p, a, v, u, c, par in want[1:-1]],
    }


def write_records(out, build=None):
    """Runs the judged scenario on sim/sim.py and, with a Verilator build, on the RTL, records both as programs/sigrok's
    recorder does, and writes sim.vcd, rtl.vcd and statement.json in out."""
    import json
    if build:
        os.environ['PE_BUILD'] = os.path.abspath(build)
    runner = sigrok_check.Runner(os.path.abspath(out), rtl=bool(build))
    if build:
        runner.rtl_cls = sigrok_check.load_rtl(None)
    ctx = runner.run(judged_run)
    os.makedirs(out, exist_ok=True)
    paths = {}
    if build:
        a = [sigrok_check.record(c) for c in ctx.sim_chips]
        b = [sigrok_check.record(c) for c in ctx.chips]
        print('RTL record equal to the simulator\'s on every cycle: %s (%d changes, %d cycles)' % (
            a == b, len(b[0][0]), b[0][1]))
        paths['rtl'] = sigrok_check.write_vcd(os.path.join(out, 'rtl.vcd'), ctx.chips[-1])
        paths['sim'] = sigrok_check.write_vcd(os.path.join(out, 'sim.vcd'), ctx.sim_chips[-1])
    else:
        paths['sim'] = sigrok_check.write_vcd(os.path.join(out, 'sim.vcd'), ctx.chips[-1])
    r = ctx.value
    print('MOUT %s, LATE %s, ILL %s' % (r.mout, r.late, r.ill))
    with open(os.path.join(out, 'statement.json'), 'w') as fh:
        json.dump(judged_statement(), fh, indent=1)
        fh.write('\n')
    print('python3 flex/judge.py spdif %s %s' % (os.path.join(out, 'statement.json'), ' '.join(
        '--vcd %s=%s' % (k, paths[k]) for k in ('sim', 'rtl') if k in paths)))
    return paths


if __name__ == '__main__':
    args = sys.argv[1:]
    if '--records' in args:
        out = args[args.index('--records') + 1]
        build = args[args.index('--build') + 1] if '--build' in args else None
        write_records(out, build)
    elif '--rtl' in args:
        import report
        main(report.LOG)
        rows = report.LOG.rows
        n_bad = sum(not ok for _, ok, _ in rows)
        print('=== %d checks: %d PASS, %d FAIL, on the RTL in lockstep with the simulator: %d chips, %d cycles '
              'compared, %d differences%s' % (len(rows), len(rows) - n_bad, n_bad, LOCKSTEP.chips, LOCKSTEP.cycles,
                                               len(LOCKSTEP.diffs),
                                               ('; first: ' + LOCKSTEP.diffs[0]) if LOCKSTEP.diffs else ''))
        sys.exit(1 if n_bad or LOCKSTEP.diffs else 0)
    else:
        print(__doc__)
        sys.exit(2)
