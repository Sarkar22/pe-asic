"""AVR PDI programmer, advanced/avr_pdi.s, against an ATxmega PDI modelled from Atmel's XMEGA AU manual (8331F),
chapter 32, judged at the pins by bench/pdi_check.py, which was written from the same chapter before the port (its
later changes are named in it). The model sees the pins only.

Target model, from 8331F: disabled until the enable sequence (32.3.1: PDI_DATA high for longer than tEXT, 1 us, from
the A4U datasheet's Table 36-18, then 16 PDI_CLK cycles with PDI_DATA high, the first within 100 us), and again after
a PDI_CLK period over 100 us (32.3.2, "approximately 10 kHz" taken as 100 us); frames of a start bit, 8 data bits
least significant first, even parity and two stop bits (32.3.3), sampled at rising edges and set up after falling
ones (32.3.4); a parity or frame error, or a BREAK while it sends, puts it in ERROR until the next BREAK (32.3.6,
32.5.4); GUARDTIME IDLE bits before it answers, 128 after the enable (32.3.7, Table 32-1); its output driven only when
the level changes and held by a bus keeper after (32.3.8), which the board's pull-up and the model's own pull stand
for; a collision when the line differs from what it holds; the instructions of Figure 32-14 with little-endian
operands (32.6.2), REPEAT (32.5.6.8), KEY 0x1289AB45CDD888FF least significant byte first (32.5.3), STATUS.NVMEN,
RESET and its 0x59 signature, CTRL.GUARDTIME (32.7). Not in the manual, so chosen and swept: the PDI's clock-to-out
after a falling edge (tco).
"""
from protolib import *  # noqa: F401,F403
import pdi_check

PROGRAMS = ('advanced/avr_pdi.s',)

DATA, CLKP = 0, 1       # io0, uo1
MCMD, MRES = 7, 6
OP_EN, OP_TX, OP_RX, OP_IDLE, OP_BRK = range(1, 6)
KEY = (0xFF, 0x88, 0xD8, 0xCD, 0x45, 0xAB, 0x89, 0x12)    # 0x1289AB45CDD888FF, least significant byte first
GUARD = {0: 128, 1: 64, 2: 32, 3: 16, 4: 8, 5: 4, 6: 2, 7: 2}
US = CLK // 1000000


class Pdi(Device):
    def __init__(self, tco=2, corrupt=None, broken=None, mem=None):
        self.tco = tco
        self.corrupt = dict(corrupt or {})  # response frame number (from 1): 'parity', 'stop1', 'stop2'
        self.broken = broken
        self.mem = dict(mem or {})
        self.enabled = False
        self.pck = 1
        self.pdat = 0
        self.high_since = None
        self.enable_cycles = None
        self.last_rise = None
        self.mode = 'rx'                    # rx, error, tx
        self.bits = []
        self.zeros = 0
        self.out = []                       # bits to send, one a clock
        self.drive = None                   # level we are putting on PDI_DATA, or None
        self.pend = []                      # (cycle, level or None)
        self.low = 0
        self.ptr = 0
        self.rep = 0
        self.status, self.reset, self.ctrl = 0, 0, 0
        self.insn = None
        self.need = []
        self.ops, self.wr = [], []
        self.key = []
        self.sent = 0
        self.log = []
        self.errors = 0
        self.collisions = 0

    def step(self, c, uo, io):
        ck = (uo >> CLKP) & 1
        d = (io >> DATA) & 1
        if not self.enabled:
            self._enable_watch(c, ck, d)
        else:
            if ck and not self.pck:
                if self.last_rise is not None and c - self.last_rise > 100 * US:
                    self.enabled = False
                    self.log.append(('disabled', c))
                    self._release()
                    self.high_since, self.enable_cycles = None, None     # a new sequence starts at a new rise
                    self._enable_watch(c, ck, d)
                    self.pck, self.pdat = ck, d
                    return
                self.last_rise = c
                self._rise(c, d)
            elif not ck and self.pck:
                self._fall(c)
        self.pck, self.pdat = ck, d
        while self.pend and self.pend[0][0] <= c + 1:
            self.drive = self.pend.pop(0)[1]
        self.io_low = (1 << DATA) if self.drive == 0 else 0

    def _release(self):
        self.out, self.drive, self.pend = [], None, []

    def _enable_watch(self, c, ck, d):
        if d and not self.pdat:
            self.high_since = c
            self.enable_cycles = None
        elif not d:
            self.high_since = None
            self.enable_cycles = None
        if self.high_since is None:
            return
        if ck and not self.pck and self.enable_cycles is not None:
            self.enable_cycles += 1
            if self.enable_cycles >= 16:
                self.enabled = True
                self.last_rise = c
                self.mode, self.bits, self.ctrl, self.status, self.rep = 'rx', [], 0, 0, 0
                self.insn, self.need = None, []
                self.log.append(('enabled', c))
        elif not ck and self.pck and self.enable_cycles is None:
            held = c - self.high_since
            if 1 * US < held <= 101 * US:
                self.enable_cycles = 0

    # -- bit level
    def _fall(self, c):
        if self.out:
            v = self.out.pop(0)
            if v != self.drive:
                self.pend.append((c + self.tco, v))
            if not self.out:
                # last bit set up; let go once it has been sampled, the keeper holds a 1
                self.after_tx = True
        elif self.drive is not None and getattr(self, 'after_tx', False):
            self.after_tx = False
            self.pend.append((c + self.tco, None))
            self.mode = 'rx'
            self.bits = []

    def _rise(self, c, d):
        if self.mode == 'tx':
            if self.drive is not None and self.out_level_ok(d) is False:
                self.collisions += 1
                self.log.append(('collision', c))
                self._release()
                self.mode, self.bits = 'error', []
            return
        # rx and error: the BREAK search runs in both
        self.zeros = self.zeros + 1 if d == 0 else 0
        if self.zeros == 12:
            self.log.append(('break', c))
            self.mode, self.bits = 'rx', []
            self.insn, self.need, self.rep = None, [], 0
            return
        if self.zeros > 12:
            return
        if self.mode == 'error':
            return
        if not self.bits and d == 1:
            return
        self.bits.append(d)
        if len(self.bits) < 12:
            return
        b, self.bits = self.bits, []
        if b == [0] * 12:
            return
        val = sum(b[1 + k] << k for k in range(8))
        if (sum(b[1:9]) + b[9]) % 2 or not b[10] or not b[11]:
            self.errors += 1
            self.log.append(('frame error', c, val))
            self.mode = 'error'
            self.insn, self.need = None, []
            return
        self._byte(c, val)

    def out_level_ok(self, d):
        return d == self.drive

    def _send(self, data):
        """Queues the response frames after the guard time."""
        bits = [1] * GUARD[self.ctrl & 7] if self.broken != 'no_guard' else []
        for v in data:
            self.sent += 1
            fb = [(v >> k) & 1 for k in range(8)]
            if self.broken == 'msb_first':
                fb = fb[::-1]
            par = sum(fb) & 1
            if self.broken == 'odd_parity':
                par ^= 1
            kind = self.corrupt.get(self.sent)
            stops = [1, 1]
            if kind == 'parity':
                par ^= 1
            elif kind == 'stop1':
                stops = [0, 1]
            elif kind == 'stop2':
                stops = [1, 0]
            if self.broken == 'one_stop':
                stops = [1]
            bits += [0] + fb + [par] + stops
        self.out = bits
        self.after_tx = False
        self.mode = 'tx'

    # -- instruction level (Figure 32-14)
    def _byte(self, c, v):
        if self.insn is None:
            op, a, s = v >> 5, (v >> 2) & 3, v & 3
            name = pdi_check.OPS[op]
            self.insn, self.arg, self.ops, self.wr = name, v, [], []
            self.pk = 0
            times = 1
            if name in ('LD', 'ST'):
                times, self.rep = self.rep + 1, 0
            self.size = s + 1
            if name == 'LDS':
                self.need = [('op', a + 1), ('rd', s + 1)]
            elif name == 'STS':
                self.need = [('op', a + 1), ('wr', s + 1)]
            elif name == 'LD':
                self.need = [('rd', (s + 1) * times)]
            elif name == 'ST':
                self.need = [('wr', (s + 1) * times)]
            elif name == 'LDCS':
                self.need = [('rd', 1)]
            elif name == 'STCS':
                self.need = [('wr', 1)]
            elif name == 'REPEAT':
                self.need = [('op', s + 1)]
            else:
                self.need = [('op', 8)]
            self._next(c)
            return
        kind, n = self.need[0]
        (self.ops if kind == 'op' else self.wr).append(v)
        self.need[0] = (kind, n - 1)
        if kind == 'wr':
            self._write(v)
        self._next(c)

    def _next(self, c):
        while self.need and self.need[0][1] == 0:
            self.need.pop(0)
            if self.insn in ('LDS', 'STS') and self.need and self.need[0][0] != 'op':
                self.ptr = sum(x << (8 * k) for k, x in enumerate(self.ops))
        if self.need and self.need[0][0] == 'rd':
            n = self.need[0][1]
            self.need = []
            self._send([self._read() for _ in range(n)])
            self.log.append((self.insn, c))
            self.insn = None
            return
        if not self.need:
            if self.insn == 'REPEAT':
                self.rep = sum(x << (8 * k) for k, x in enumerate(self.ops))
            elif self.insn == 'KEY':
                if tuple(self.ops) == KEY:
                    self.status |= 2
            self.log.append((self.insn, c))
            self.insn = None

    def _read(self):
        name, a = self.insn, (self.arg >> 2) & 3
        if name == 'LDCS':
            r = self.arg & 15
            return {0: self.status, 1: 1 if self.reset == 0x59 else 0, 2: self.ctrl}.get(r, 0)
        if name == 'LD' and a == 2:
            v = (self.ptr >> (8 * self.pk)) & 255
            self.pk += 1
            return v
        v = self.mem.get(self.ptr, 0)
        if name == 'LDS' or (name == 'LD' and a == 1):
            self.ptr += 1
        return v

    def _write(self, v):
        name, a = self.insn, (self.arg >> 2) & 3
        if name == 'STCS':
            r = self.arg & 15
            if r == 0 and v & 2:
                self.status &= ~2          # writing NVMEN disables the NVM interface (32.7.1)
            elif r == 1:
                self.reset = v
            elif r == 2:
                self.ctrl = v & 7
            return
        if name == 'ST' and a == 2:
            k = len(self.wr) - 1
            self.ptr = (self.ptr & ~(255 << (8 * k))) | (v << (8 * k))
            return
        self.mem[self.ptr] = v
        if name == 'STS' or (name == 'ST' and a == 1):
            self.ptr += 1


# ---------------------------------------------------------------------------------------------------------------

def tx(*bs):
    return [('post', (OP_TX << 8) | b) for b in bs]


def rx(n):
    return [('post', (OP_RX << 8) | n)] + [('take',)] * n


def a3(a):
    return [a & 255, (a >> 8) & 255, (a >> 16) & 255]


D = (0x12, 0x34, 0xA7, 0x01, 0xC8, 0x3E, 0x9B, 0x2D)       # no byte reads the same reversed


def scenario(data=D):
    """Uses LDCS, STCS, KEY, STS, LDS, ST to the pointer, REPEAT, ST *(ptr++), LD *(ptr++), LD ptr and three guard
    times, and writes back what it read, so the read path is judged at the pins."""
    n = len(data)
    s, want = [('post', OP_EN << 8)], [('ENABLE',)]
    s += tx(0x82) + rx(1)                       # LDCS CTRL: guard 128 after the enable
    want.append(('LDCS', (), (), (0,)))
    s += tx(0xC2, 0x06)                         # STCS CTRL := 6, guard 2
    want.append(('STCS', (), (6,), ()))
    s += tx(0x82) + rx(1)
    want.append(('LDCS', (), (), (6,)))
    s += tx(0xE0, *KEY)
    want.append(('KEY', KEY, (), ()))
    s += tx(0x80) + rx(1)                       # LDCS STATUS: NVMEN
    want.append(('LDCS', (), (), (2,)))
    s += tx(0x48, *a3(0x80A1C4), 0x5D)          # STS, 3-byte address, 1 byte
    want.append(('STS', tuple(a3(0x80A1C4)), (0x5D,), ()))
    s += tx(0x08, *a3(0x80A1C4)) + rx(1)        # LDS
    want.append(('LDS', tuple(a3(0x80A1C4)), (), (0x5D,)))
    s += tx(0x6A, *a3(0x802310))                # ST ptr, 3 bytes
    want.append(('ST', (), tuple(a3(0x802310)), ()))
    s += tx(0xA0, n - 1)                        # REPEAT n - 1
    want.append(('REPEAT', (n - 1,), (), ()))
    s += tx(0x64, *data)                        # ST *(ptr++)
    want.append(('ST', (), tuple(data), ()))
    s += tx(0x6A, *a3(0x802310))
    want.append(('ST', (), tuple(a3(0x802310)), ()))
    s += tx(0xA0, n - 1)
    want.append(('REPEAT', (n - 1,), (), ()))
    s += tx(0x24)                               # LD *(ptr++)
    first = sum(1 for a in s if a[0] == 'take')
    s += rx(n)
    want.append(('LD', (), (), tuple(data)))
    s += tx(0x6A, *a3(0x80F0E7))
    want.append(('ST', (), tuple(a3(0x80F0E7)), ()))
    s += tx(0x29) + rx(2)                       # LD ptr, 2 bytes: the pointer's low bytes
    want.append(('LD', (), (), (0xE7, 0xF0)))
    s += tx(0xA0, n - 1)
    want.append(('REPEAT', (n - 1,), (), ()))
    s += [('post', OP_TX << 8 | 0x64)] + [('echo', first + k) for k in range(n)]
    want.append(('ST', (), tuple(data), ()))
    s += tx(0xC2, 0x05)                         # guard 4
    want.append(('STCS', (), (5,), ()))
    s += tx(0x82) + rx(1)
    want.append(('LDCS', (), (), (5,)))
    s += [('post', (OP_IDLE << 8) | 20)]
    return s, want


def host_agent(r, script, got):
    def gen():
        for a in script:
            if a[0] == 'post':
                yield from r.host.post(MCMD, a[1])
            elif a[0] == 'echo':
                yield from r.host.post(MCMD, (OP_TX << 8) | (got[a[1]] & 255))
            elif a[0] == 'take':
                b = []
                yield from r.host.take(MRES, b)
                got.append(b[0][1])
            elif a[0] == 'wait':
                yield a[1]
    return gen()


def case(script=None, want=None, thread=0, align=0, cycles=3000000, text=None, **tkw):
    if script is None:
        script, want = scenario()
    tgt = Pdi(**tkw)
    r = Rig(depth=512, devices=[tgt], pullups=1 << DATA, rise=0)
    img = assemble(text or src('avr_pdi'), depth=512)
    r.load(img, {thread: 'start'})
    got = []
    r.board.agent(host_agent(r, script, got))
    r.start(align)
    r.run(cycles, stop=r.agents_done)
    r.run(3000)
    tr = r.board.trace
    rep = pdi_check.check(r.wave('uo', CLKP), r.wave('io', DATA), tr.wave('iooe', DATA), tr.wave('ioout', DATA))
    return dict(r=r, tgt=tgt, got=got, rep=rep, want=want, img=img, done=r.agents_done())


def flags_ok(x):
    """Every word the program returned against the PDI's frame at the pins: data, parity flag (8), stop flag (9)."""
    pdi = [f for f in x['rep'].frames if f[0] == 'pdi']
    words = [w for w in x['got'] if w != 0x8000]
    if len(pdi) != len(words):
        return False, '%d PDI frames at the pins, %d words returned' % (len(pdi), len(words))
    for f, w in zip(pdi, words):
        want = f[2] | ((not f[3]) << 8) | ((not (f[4] and f[5])) << 9)
        if w != want:
            return False, 'frame %02X parity %s stops %d %d returned as %04X' % (f[2], f[3], f[4], f[5], w)
    return True, ''


def pdi_guard(x):
    """The IDLE bits the PDI put before each answer: rising edges of PDI_CLK after the last bit of the programmer's
    frame and before the PDI's start bit. 32.3.7: at least 2, always."""
    rises = [t for t, v in x['r'].wave('uo', CLKP).edges() if v == 1]
    import bisect
    out, prev = [], None
    for f in x['rep'].frames:
        if f[0] == 'pdi' and prev is not None and prev[0] == 'prog' and prev[2] is not None:
            last = rises[bisect.bisect_left(rises, prev[1]) + 11]
            out.append(bisect.bisect_left(rises, f[1]) - bisect.bisect_right(rises, last))
        prev = f
    return out


def judge(x, want=None, allow=(), collisions=0, flagged=0):
    rep, tgt, r = x['rep'], x['tgt'], x['r']
    want = x['want'] if want is None else want
    bad = []
    nf = sum(1 for w in x['got'] if w & 0x300 and w != 0x8000)
    if nf != flagged:
        bad.append('%d words returned with flags, %d expected' % (nf, flagged))
    if not x['done']:
        bad.append('host script stuck')
    fails = {k: v for k, v in rep.failed().items() if k not in allow}
    if fails:
        bad += ['%s at %d: %s' % (k, v[0][0], v[0][1]) for k, v in fails.items()]
    if rep.insns != want:
        bad.append('instructions %s, wanted %s' % (rep.insns[:6], want[:6]))
    ok, why = flags_ok(x)
    if not ok:
        bad.append(why)
    g = pdi_guard(x)
    if g and min(g) < 2:
        bad.append('the PDI answered after %d IDLE bits, 32.3.7 wants 2 at least' % min(g))
    if tgt.errors or tgt.collisions != collisions:
        bad.append('the PDI saw %d frame errors and %d collisions' % (tgt.errors, tgt.collisions))
    bad += r.health()
    return not bad, '; '.join(map(str, bad))[:300]


def main(log):
    log.group('advanced/avr_pdi.s', title='PDI programmer against an ATxmega PDI model from 8331F chapter 32, judged '
              'by bench/pdi_check.py')
    x = case()
    ok, why = judge(x)
    reads = [w for w in x['got']]
    log.check('enable, LDCS, STCS (guard 2 and 4), KEY, STATUS, STS and LDS with a 3-byte address, ST to the pointer, '
              'REPEAT, 8 bytes by ST *(ptr++), read back by LD *(ptr++) and written back from what was read, LD ptr; '
              'every frame, edge, guard bit and instruction as chapter 32 has them', ok,
              why or '%d words, %d cycles' % (x['img'].size, x['r'].chip.c))
    log.info('words returned %s' % ['%03X' % w for w in reads])
    n = good = 0
    for th in range(4):
        for al in range(4):
            x = case(thread=th, align=al)
            n += 1
            good += judge(x)[0]
    log.check('the same on 4 threads x 4 alignments', good == n, '%d of %d' % (good, n))
    good_words = x['got']
    for tco in (0, 3, 5):
        x = case(tco=tco)
        log.check('the PDI\'s data %d cycles after the falling edge, at the rising edge for 32.3.4 (the manual gives '
                  'no number)' % tco, judge(x)[0], judge(x)[1])
    x = case(tco=9)
    log.check('the PDI\'s data 9 cycles after the falling edge, after the rising edge and outside 32.3.4: the program '
              'still reads every byte, as its header says (2H - 3)', x['got'] == good_words and x['done'],
              ['%03X' % w for w in x['got']][:8])
    x = case(tco=10)
    log.check('the PDI\'s data 10 cycles after the falling edge is past the program\'s sample point, and the words '
              'show it', x['got'] != good_words, ['%03X' % w for w in x['got']][:8])
    # damaged frames from the PDI: the program's flags (32.3.6)
    for kind, flag in (('parity', 0x100), ('stop1', 0x200), ('stop2', 0x200)):
        x = case(corrupt={9: kind, 11: kind})
        bad = [w for w in x['got'] if w >> 8 and w != 0x8000]
        ok, why = judge(x, flagged=2)
        log.check('LD frames 2 and 4 from the PDI with %s: the program returns their data with flag %03X, every '
                  'other word clean (32.3.6)' % ({'parity': 'the parity bit inverted', 'stop1': 'stop bit 1 low',
                                                  'stop2': 'stop bit 2 low'}[kind], flag),
                  ok and len(bad) == 2 and all(w & 0x300 == flag for w in bad), why or ['%03X' % w for w in bad])
    # a double BREAK during the PDI's answer, then normal work (32.3.6, 32.5.4)
    s = [('post', OP_EN << 8)] + tx(0xC2, 0x07) + tx(0x08, *a3(0x80A1C4)) + \
        [('post', (OP_BRK << 8) | 12), ('post', (OP_BRK << 8) | 12)] + tx(0x82) + rx(1) + \
        [('post', (OP_IDLE << 8) | 20)]
    w = [('ENABLE',), ('STCS', (), (7,), ()), ('BREAK',), ('LDCS', (), (), (7,))]
    x = case(script=s, want=w)
    ok, why = judge(x, allow=('sequence',), collisions=1)
    log.check('two BREAKs in place of the reads of an LDS: the first collides with the PDI\'s answer, the second '
              'brings it back, and an LDCS then works', ok, why)
    # the clock: a pause of the host
    s1 = [('post', OP_EN << 8)] + tx(0x82) + rx(1) + [('wait', 80 * US)] + tx(0x82) + rx(1) + \
        [('post', (OP_IDLE << 8) | 20)]
    x = case(script=s1, want=[('ENABLE',), ('LDCS', (), (), (0,)), ('LDCS', (), (), (0,))])
    log.check('the host pauses 80 us between two commands: PDI_CLK stays inside 32.3.2 and the PDI stays enabled',
              judge(x)[0], judge(x)[1])
    s2 = [('post', OP_EN << 8)] + tx(0x82) + rx(1) + [('wait', 300 * US)] + tx(0x82) + rx(1) + \
        [('post', OP_EN << 8)] + tx(0x82) + rx(1) + [('post', (OP_IDLE << 8) | 20)]
    x = case(script=s2, want=None)
    gone = ('disabled' in [e[0] for e in x['tgt'].log]) and x['got'][1] == 0x8000 and x['got'][2] == 0
    log.check('the host pauses 300 us: the PDI disables (32.3.2), the next read finds no start bit (0x8000), and '
              'after a new enable an LDCS works', gone and x['rep'].insns[-1] == ('LDCS', (), (), (0,)),
              'words %s, PDI %s' % (['%04X' % v for v in x['got']], [e[0] for e in x['tgt'].log][:8]))
    s3 = [('wait', 600 * US), ('post', OP_EN << 8)] + tx(0x82) + rx(1) + [('post', (OP_IDLE << 8) | 20)]
    x = case(script=s3, want=[('ENABLE',), ('LDCS', (), (), (0,))])
    log.check('the host sends the enable 600 us after the program starts, with PDI_DATA high all that time: the '
              'enable starts afresh with PDI_DATA low, and an LDCS then works (32.3.1)', judge(x)[0], judge(x)[1])
    teeth(log)


# ---------------------------------------------------------------------------------------------------------------
# teeth: broken copies of the program, made in memory, and broken PDI models; each must fail this bench

TEETH = [
    ('the first stop bit not judged, as before the port', 'bt    R1, 6           ; stop bit 1',
     'bt    R1, 7           ; stop bit 1', 'stop1'),
    ('no IDLE bit before a frame', 'ori   R0, 1           ; the IDLE bit', 'idle', 'main'),
    ('frames sent most significant bit first', 'or    R0, R3          ; stop bits\n        oe    DATA, 1\n        now\n'
     '        shr16', 'or    R0, R3          ; stop bits\n        oe    DATA, 1\n        now\n        shl16', 'main'),
    ('the parity of a frame sent without bit 7', '        bx    R0, 7\n        add   R0, R0',
     '        idle\n        add   R0, R0', 'main'),
    ('an enable with no low first, as before the port', 'doen:   put   CLK, 1\n        put   DATA, 0',
     'doen:   put   CLK, 1\n        put   DATA, 1', 'late_enable'),
    ('a received frame\'s parity not folded with its parity bit', '        bx    R1, 5\n        andi  R0, 255',
     '        idle\n        andi  R0, 255', 'main'),
]
MODEL_TEETH = [
    ('a PDI that sends its data most significant bit first', dict(broken='msb_first'), 'main'),
    ('a PDI that sends odd parity', dict(broken='odd_parity'), 'main'),
    ('a PDI that sends one stop bit', dict(broken='one_stop'), 'main'),
    ('a PDI that inserts no guard time before it answers', dict(broken='no_guard'), 'main'),
]


def tooth_case(how, **kw):
    if how == 'stop1':
        x = case(corrupt={9: 'stop1', 11: 'stop1'}, **kw)
        return x, judge(x, flagged=2)
    if how == 'late_enable':
        s3 = [('wait', 600 * US), ('post', OP_EN << 8)] + tx(0x82) + rx(1) + [('post', (OP_IDLE << 8) | 20)]
        x = case(script=s3, want=[('ENABLE',), ('LDCS', (), (), (0,))], **kw)
        return x, judge(x)
    x = case(**kw)
    return x, judge(x)


def teeth(log):
    base = src('avr_pdi')
    for what, old, new, how in TEETH:
        assert base.count(old) == 1, old
        x, (ok, why) = tooth_case(how, text=base.replace(old, new))
        log.check('a broken copy is caught: %s' % what, not ok, why[:200])
    for what, kw, how in MODEL_TEETH:
        x, (ok, why) = tooth_case(how, **kw)
        log.check('a broken PDI model is caught: %s' % what, not ok, why[:200])
