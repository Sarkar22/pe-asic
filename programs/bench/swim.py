"""SWIM host, advanced/swim.s, against an STM8 SWIM target modelled from ST's UM0470 (DocID14024 Rev 4), judged at the
wire by bench/swim_check.py, which was written from UM0470 before the port (its later changes are named in it).
The target sees the wire only.

Target model, from UM0470: the entry sequence detected by its frequency ratio (3.2, Figure 5); a synchronization
frame of 128 SWIM clocks low after it and after a communication reset (3.2 step 4, 3.6); the wire sampled at its own
SWIM clock, 8 MHz (3.2 step 8), a phase and an error given; bits decoded by their count of low samples (3.3.1,
3.3.2); frames, parity and acknowledge (3.4); SRST, ROTF and WOTF with N and a 24-bit address (3.5), the device
resending a byte the host NACKs (3.5.2); SWIM_CSR at 7F80h with HSIT read as 1 and HS moving the next transfer to high
speed (3.10.1); a low over 64 SWIM clocks a communication reset (3.6). Not in UM0470, so chosen and swept: the
target's acknowledge delay (Table 3 says only tif >= 0), its delay before the first byte of a ROTF ("when the SWIM is
ready", 3.5) and its delay before a synchronization frame.
"""
from protolib import *  # noqa: F401,F403
import swim_check

PROGRAMS = ('advanced/swim.s',)

SW = 0                  # io0
MCMD, MRES = 7, 6
OP_ENTRY, OP_WOTF, OP_ROTF, OP_HS, OP_LS, OP_RESET, OP_SRST = range(1, 8)
CLK8 = CLK / 8e6        # cycles per 8 MHz SWIM clock
CSR = 0x7F80
DONE, TIMEOUT, NACKS = 0x8000, 0x8001, 0x8002      # the program's replies


class Target(Device):
    def __init__(self, mem=None, clk=CLK8, phase=0.0, ack_delay=2, resp_delay=20, sync_delay=100, nack=(),
                 corrupt=(), mute=(), broken=None):
        self.mem = dict(mem or {})
        self.csr = 0x02                     # HSIT: the clock is trimmed (3.10.1)
        self.clk, self.acc = clk, phase
        self.ack_delay, self.resp_delay, self.sync_delay = ack_delay, resp_delay, sync_delay
        self.nack = set(nack)               # host frames to NACK as "not ready", counted from 1
        self.corrupt = set(corrupt)         # ROTF bytes, counted from 1, sent once with the parity inverted
        self.mute = set(mute)               # host frames given no acknowledge at all
        self.broken = broken
        self.state = 'off'
        self.hs = False
        self.hs_next = None
        self.rises, self.fall = [], None
        self.prev = 1
        self.q = []                         # [drive_low, clocks] segments, one clock a tick
        self.after = None
        self.low = 0
        self.rel = 0
        self.rx = None
        self.expect_ack = None
        self.proto = 'CMD'
        self.frames = 0
        self.sent = 0
        self.viol = []
        self.log = []                       # what the target did: ('W', addr, val), ('R', addr, val), 'SRST', ...

    # -- the wire, every cycle
    def step(self, c, uo, io):
        wire = io & 1
        if self.state == 'off':
            self._entry(c, wire)
        else:
            self.acc += 1.0
            if self.acc >= self.clk:
                self.acc -= self.clk
                self._tick(c, wire)
        self.prev = wire
        self.io_low = (1 << SW) if (self.q and self.q[0][0]) else 0

    def _entry(self, c, wire):
        if self.prev and not wire:
            self.fall = c
        elif wire and not self.prev and self.fall is not None:
            self.rises.append((self.fall, c))
            r = self.rises[-9:]
            if len(r) == 9 and r[0][1] - r[0][0] >= 14 * CLK / 1e6:
                per = [r[k + 1][1] - r[k][1] for k in range(8)]
                a, b = per[:4], per[4:]
                ma, mb = sum(a) / 4, sum(b) / 4
                if 1.7 <= ma / mb <= 2.3 and max(abs(x - ma) for x in a) < 0.15 * ma and \
                        max(abs(x - mb) for x in b) < 0.15 * mb:
                    self.state = 'active'
                    self.log.append(('entry', c))
                    self._sync()

    def _sync(self):
        self.q = [[False, self.sync_delay], [True, 128]]
        self.after = self._idle
        self.hs = False

    def _idle(self):
        self.rx = None
        self.expect_ack = None
        self.proto = 'CMD'

    def _bit_segs(self, v):
        lo, hi = ((2, 8) if v else (8, 2)) if self.hs else ((2, 20) if v else (20, 2))
        return [[True, lo], [False, hi]]

    # -- one SWIM clock
    def _tick(self, c, wire):
        own = False
        if self.q:
            seg = self.q[0]
            if not seg[0] and not wire and not self.low and self.expect_ack is None and not self.rel:
                self.viol.append(('the host pulled the wire inside a target bit', c))
            seg[1] -= 1
            own = seg[0]
            if seg[1] <= 0:
                self.q.pop(0)
                if not self.q and self.after:
                    f, self.after = self.after, None
                    f()
        if own:
            self.rel = 2                    # the wire needs its rise time after we let go
            return
        if self.rel:
            self.rel -= 1
            if not wire:
                return
        if not wire:
            self.low += 1
            return
        if not self.low:
            return
        n, self.low = self.low, 0
        if n > 64:
            self.log.append(('reset', c))
            self.q = []
            self.hs = False
            self.hs_next = None
            self._sync()
            return
        lo1 = 4 if self.hs else 8
        self._bit(1 if n <= lo1 else 0, c)

    def _bit(self, v, c):
        if self.expect_ack is not None:     # the host's acknowledge of our byte
            byte = self.expect_ack
            self.expect_ack = None
            if v:
                self.log.append(('R', self.addr + self.idx, byte))
                self.idx += 1
                if self.idx < self.n:
                    self._send_byte(self.resp_delay)
                else:
                    self.proto = 'CMD'
            else:
                self.log.append(('host NACK', self.idx))
                if self.broken == 'no_resend':
                    self.idx += 1
                    if self.idx >= self.n:
                        self.proto = 'CMD'
                        return
                self._send_byte(self.resp_delay)
            return
        if self.rx is None:
            if v != 0:
                self.viol.append(('header 1 from the host', c))
            self.rx = []
            self.rx_n = 3 if self.proto == 'CMD' else 8
            return
        self.rx.append(v)
        if len(self.rx) < self.rx_n + 1:
            return
        bits, self.rx = self.rx, None
        val = int(''.join(map(str, bits[:-1])), 2)
        good = bits[-1] == (bin(val).count('1') & 1)
        self.frames += 1
        if self.frames in self.mute:
            return
        ack = good and self.frames not in self.nack
        self.q += [[False, self.ack_delay]] + self._bit_segs(ack)
        if not good:
            self.log.append(('parity error', val))
        if ack:
            self._accept(val)

    def _accept(self, v):
        p = self.proto
        if p == 'CMD':
            if v == 0:
                self.log.append('SRST')
            elif v in (1, 2):
                self.kind = 'R' if v == 1 else 'W'
                self.proto = 'N'
        elif p == 'N':
            self.n, self.proto, self.addr = v, 'E', 0
        elif p in ('E', 'H', 'L'):
            self.addr = (self.addr << 8) | v
            self.proto = {'E': 'H', 'H': 'L', 'L': 'D'}[p]
            self.idx = 0
            if self.proto == 'D' and self.kind == 'R':
                self.after = lambda: self._send_byte(self.resp_delay)
        elif p == 'D':
            a = self.addr + self.idx
            if a == CSR:
                self.csr = (v & 0xBD) | 0x02
                hs = bool(v & 0x10)
                self.after = lambda: setattr(self, 'hs', hs)        # "when the communication is IDLE"
            else:
                self.mem[a] = v
            self.log.append(('W', a, v))
            self.idx += 1
            if self.idx >= self.n:
                self.proto = 'CMD'

    def _read(self, a):
        return self.csr if a == CSR else self.mem.get(a, 0)

    def _send_byte(self, delay):
        v = self._read(self.addr + self.idx)
        self.sent += 1
        bits = [(v >> (7 - k)) & 1 for k in range(8)]
        if self.broken == 'lsb_first':
            bits = bits[::-1]
        par = sum(bits) & 1
        if self.sent in self.corrupt or self.broken == 'bad_parity':
            par ^= 1
        segs = [[False, delay]] + self._bit_segs(1)
        for b in bits + [par]:
            segs += self._bit_segs(b)
        self.q += segs
        self.after = lambda: setattr(self, 'expect_ack', v)


# ---------------------------------------------------------------------------------------------------------------
# the host and its scripts

def wotf(addr, data):
    s = [('post', (OP_WOTF << 8) | len(data)), ('post', addr >> 16), ('post', addr & 0xFFFF)]
    return s + [('post', d) for d in data] + [('take',)]


def rotf(addr, n):
    return [('post', (OP_ROTF << 8) | n), ('post', addr >> 16), ('post', addr & 0xFFFF)] + [('read',)] * n + \
        [('take',)]


def echo(addr, first, n):
    """Writes back what the program read, so that the read path is judged at the wire."""
    s = [('post', (OP_WOTF << 8) | n), ('post', addr >> 16), ('post', addr & 0xFFFF)]
    return s + [('echo', first + k) for k in range(n)] + [('take',)]


D1 = (0x12, 0x34, 0xA7, 0x01, 0xC8, 0x3E)          # no byte reads the same reversed
D2 = (0x9B, 0x2D, 0x61, 0xF4)


def scenario(hs=True):
    s, want = [('post', OP_ENTRY << 8), ('take',)], []
    s += wotf(CSR, [0xA0])
    want.append(('W', CSR, (0xA0,)))
    s += rotf(CSR, 1)
    want.append(('R', CSR, (0xA2,)))
    s += wotf(0x000100, D1)
    want.append(('W', 0x000100, D1))
    s += rotf(0x000100, len(D1))
    want.append(('R', 0x000100, D1))
    s += echo(0x000200, 1, len(D1))
    want.append(('W', 0x000200, D1))
    if hs:
        s += wotf(CSR, [0xB0])
        want.append(('W', CSR, (0xB0,)))
        s += [('post', OP_HS << 8)]
        s += wotf(0x00A300, D2)
        want.append(('W', 0x00A300, D2))
        s += rotf(0x00A300, len(D2))
        want.append(('R', 0x00A300, D2))
        s += echo(0x01C400, 1 + len(D1), len(D2))
        want.append(('W', 0x01C400, D2))
        s += [('post', OP_RESET << 8), ('take',)]
    s += [('post', OP_LS << 8)]
    s += wotf(CSR, [0xA4])
    want.append(('W', CSR, (0xA4,)))
    s += [('post', OP_SRST << 8), ('take',)]
    want.append(('SRST',))
    return s, want


def host_agent(r, script, got, saved, times=None):
    def gen():
        for a in script:
            if a[0] == 'post':
                yield from r.host.post(MCMD, a[1])
            elif a[0] == 'echo':
                yield from r.host.post(MCMD, saved[a[1]])
            elif a[0] in ('take', 'read'):
                b = []
                yield from r.host.take(MRES, b)
                (got if a[0] == 'take' else saved).append(b[0][1])
                if a[0] == 'take' and times is not None:
                    times.append(b[0][0])           # the cycle of the take, beside its word in got
            elif a[0] == 'wait':
                yield a[1]
    return gen()


def case(script=None, want=None, thread=0, align=0, rise=2, hs=True, cycles=3000000, text=None, **tkw):
    if script is None:
        script, want = scenario(hs)
    tgt = Target(**tkw)
    r = Rig(depth=512, devices=[tgt], pullups=1 << SW, rise=rise)
    img = assemble(text or src('swim'), depth=512)
    r.load(img, {thread: 'start'})
    got, saved, times = [], [], []
    r.board.agent(host_agent(r, script, got, saved, times))
    r.start(align)
    r.run(cycles, stop=r.agents_done)
    r.run(4000)
    rep = swim_check.check(r.wave('io', SW), r.board.trace.pull_low(SW), clk=CLK8, sample=tgt.clk)
    return dict(r=r, tgt=tgt, got=got, saved=saved, times=times, rep=rep, want=want, img=img,
                done=r.agents_done())


def judge(x, want=None):
    """The wire against the checker and the wanted transfers, the program's replies, the target's own record."""
    rep, tgt, r = x['rep'], x['tgt'], x['r']
    want = x['want'] if want is None else want
    bad = []
    if not x['done']:
        bad.append('host script stuck')
    if not rep.ok:
        bad += rep.first()
    if rep.transfers != want:
        bad.append('transfers %s, wanted %s' % (rep.transfers[:4], want[:4]))
    if any(v != DONE for v in x['got']):
        bad.append('replies %s' % ['%04X' % v for v in x['got']])
    if tgt.viol:
        bad.append('target saw %s' % tgt.viol[:2])
    bad += r.health()
    return not bad, '; '.join(map(str, bad))[:300]


def reset_cut_only(rep):
    """The checker's one finding is the frame that the communication reset cut short, which 3.6 allows: the host
    may reset the communication and the ongoing command."""
    f = rep.failed()
    return set(f) == {'frame'} and [x for _, x in f['frame']] == ['frame cut short by a communication reset']


def main(log):
    log.group('advanced/swim.s', title='SWIM host against an STM8 target model from UM0470, judged by '
              'bench/swim_check.py')
    x = case()
    ok, why = judge(x)
    ev = [e[0] for e in x['rep'].events]
    log.check('low then high speed, thread 0: entry, WOTF and ROTF of SWIM_CSR, 6 bytes written, read and written '
              'back from what was read, HS set, 4 bytes at high speed, communication reset, SRST; every bit, frame, '
              'gap and transfer as UM0470 has them', ok and ev == ['entry', 'sync', 'reset', 'sync'],
              why or '%d words, %d cycles, events %s' % (x['img'].size, x['r'].chip.c, ev))
    log.info('read back at low speed %s, at high speed %s' % (['%02X' % v for v in x['saved'][1:7]],
                                                              ['%02X' % v for v in x['saved'][7:11]]))
    n = good = 0
    for th in range(4):
        for al in (th, (th + 2) % 4):
            x = case(thread=th, align=al)
            n += 1
            good += judge(x)[0]
    log.check('the same on 4 threads x 2 alignments', good == n, '%d of %d' % (good, n))
    for rise in (0, 6):
        x = case(rise=rise)
        log.check('wire rise time %d cycles (%d ns; UM0470 3.9: under one sampling period, 125 ns at 8 MHz)' % (
            rise, rise * 20), judge(x)[0], judge(x)[1])
    for err in (-4, 4):
        x = case(clk=CLK8 * (1 + err / 100.0), phase=2.5)
        log.check('target SWIM clock %+d%% (the 4%% of 3.9)' % err, judge(x)[0], judge(x)[1])
    for ad, rd in ((0, 0), (1, 2), (40, 3000)):
        x = case(ack_delay=ad, resp_delay=rd)
        log.check('target acknowledges %d SWIM clocks after a frame and starts a ROTF byte %d clocks after the '
                  'request (UM0470 gives no number)' % (ad, rd), judge(x)[0], judge(x)[1])
    # NACKs and damaged frames
    x = case(nack=(1, 2, 5, 9, 14, 30))
    nk = sum(1 for f in x['rep'].frames if f[1] == 'host' and f[5] == 0)
    log.check('the target NACKs 6 host frames (command, N, @E, @L, data) as not ready: each is sent again, the same, '
              'and every transfer completes (3.4, 3.5.3)', judge(x)[0] and nk == 6, judge(x)[1] or '%d NACKs' % nk)
    x = case(corrupt=(1, 4, 9))
    hn = sum(1 for f in x['rep'].frames if f[1] == 'target' and f[5] == 0)
    bad_par = sum(1 for f in x['rep'].frames if f[1] == 'target' and not f[4])
    log.check('3 target bytes sent first with wrong parity: the program NACKs each and takes the byte sent again '
              '(3.4, 3.5.2)', judge(x)[0] and hn == 3 and bad_par == 3, judge(x)[1] or '%d NACKs of %d bad' % (
                  hn, bad_par))
    s = [('post', OP_ENTRY << 8), ('take',)] + wotf(CSR, [0xA0]) + wotf(0x000100, [0x5C]) + wotf(0x000101, [0x6E])
    w = [('W', CSR, (0xA0,)), ('W', 0x000101, (0x6E,))]
    reset = [('post', OP_RESET << 8), ('take',)]
    s2 = s[:-len(wotf(0x000101, [0x6E]))] + reset + wotf(0x000101, [0x6E])
    x = case(script=s2, want=w, hs=False, mute=(12,))
    log.check('no acknowledge from the target for a data byte: the program reports a time-out, a communication reset '
              'brings the two back in step (3.6), and the next command completes', x['got'] == [DONE, DONE, TIMEOUT,
              DONE, DONE] and x['rep'].transfers == w and not x['r'].health() and x['done'] and
              reset_cut_only(x['rep']), 'replies %s, transfers %s, checker %s'
              % (['%04X' % v for v in x['got']], x['rep'].transfers, x['rep'].first()))
    x = case(script=s, want=w, hs=False, nack=range(7, 39))
    # the NACKs of the command that fails: those before the host takes the give-up reply, after which it posts the
    # next command (the target's range would also NACK that one's first frame after fewer than 32 tries)
    t_out = x['times'][x['got'].index(NACKS)] if NACKS in x['got'] else -1
    nk = sum(1 for f in x['rep'].frames if f[1] == 'host' and f[5] == 0 and f[0] < t_out)
    log.check('a target that NACKs a command 32 times: the program gives up after %d tries, sent the same each time, '
              'reports it, takes the rest of that command\'s words, and the next command completes' % nk,
              x['got'] == [DONE, DONE, NACKS, DONE] and nk == 32 and x['rep'].ok
              and x['rep'].transfers == w and x['done'], 'replies %s, %d NACKs, transfers %s, checker %s' % (
                  ['%04X' % v for v in x['got']], nk, x['rep'].transfers, x['rep'].first()))
    s = [('post', OP_ENTRY << 8), ('take',)] + wotf(CSR, [0xA0]) + rotf(0x000100, 2) + reset + \
        wotf(0x000101, [0x6E])
    s = [a for a in s if a != ('read',)]
    x = case(script=s, want=w, hs=False, mute=(11,), mem={0x100: 0x5A, 0x101: 0x3C})
    log.check('no acknowledge for the last address byte of a ROTF: the program reports a time-out in place of the '
              'bytes, and after a communication reset the next command completes', x['got'] == [DONE, DONE, TIMEOUT,
              DONE, DONE] and x['rep'].transfers == w and x['done'] and not x['r'].health() and
              reset_cut_only(x['rep']), 'replies %s, transfers %s, checker %s' % (
                  ['%04X' % v for v in x['got']], x['rep'].transfers, x['rep'].first()))
    teeth(log)


# ---------------------------------------------------------------------------------------------------------------
# teeth: broken copies of the program, made in memory, and broken target models; each must fail this bench

TEETH = [
    ('the parity of every host frame seeded with 1', 'txf0:   now\n        ldi   R2, 0',
     'txf0:   now\n        ldi   R2, 1', 'main'),
    ('host bytes sent least significant bit first', 'txf1:   shl8  R0, -, -', 'txf1:   shr8  R0, -, -', 'main'),
    ('the low of a 1 two cycles short, 220 ns: inside Table 3 at low speed, under it at high speed',
     '.equ L1     13', '.equ L1     11', 'main'),
    ('a communication reset of 120 SWIM clocks for 128', 'doreset:\n        now\n        li    R1, 800',
     'doreset:\n        now\n        li    R1, 750', 'main'),
    ('a target byte with wrong parity ACKed', '        jt    rxnak\n        shr16 R0, -, -',
     '        idle\n        shr16 R0, -, -', 'corrupt'),
    ('the release after a parity bit of 0 left out, so the wire stays low where the target\'s acknowledge is due',
     'jt    txack           ; a 1 has',
     'goto  txack           ; a 1 has', 'main'),
]
MODEL_TEETH = [
    ('a target that sends its bytes least significant bit first', dict(broken='lsb_first'), 'main'),
    ('a target whose parity is always inverted', dict(broken='bad_parity'), 'main'),
    ('a target that sends the next byte after a NACK, not the same one', dict(broken='no_resend'), 'corrupt'),
]


def tooth_case(how, **kw):
    if how == 'corrupt':
        return case(hs=False, corrupt=(1, 4), **kw)
    return case(**kw)


def teeth(log):
    base = src('swim')
    for what, old, new, how in TEETH:
        assert base.count(old) == 1, old
        x = tooth_case(how, text=base.replace(old, new))
        ok, why = judge(x)
        log.check('a broken copy is caught: %s' % what, not ok, why[:200])
    for what, kw, how in MODEL_TEETH:
        x = tooth_case(how, **kw)
        ok, why = judge(x)
        log.check('a broken target model is caught: %s' % what, not ok, why[:200])

