"""The scenarios, one group per bench module, and what sigrok must decode from each.

Each scenario runs a bench's own case function or scenario code, with its device models, on the recording chip of
check.py. The expected payload is built from the scenario's stimulus: the words the host posts, the replies a
device model is given, a target's memory, the frames a sender model is told to send. The benches' decoders run on
the same record only as a cross-check. sigrok's options come from the protocol and from the rate the scenario
sets on the wire, never from a program's constants.
"""
import os

import check
from check import CLK, LOG, State, decode, trace_of

NOBENCH = object()


# ---------------------------------------------------------------------------------------------------------------
# a batch of runs reported as one line per kind of check

class Batch:
    """Runs of one setting. close() prints one line for sigrok against the stimulus, one for the bench's decoder
    against sigrok, and under --rtl one for the RTL's record against the simulator's."""

    def __init__(self, runner, title, unit='bytes'):
        self.runner, self.title, self.unit = runner, title, unit
        self.n = self.items = self.nbad = 0         # nbad: decodes that failed, of the n made
        self.bad, self.xn, self.xbad, self.pn, self.pbad = [], 0, [], 0, []
        self.known = []
        self.changes = self.cycles = 0

    def run(self, name, fn, *a, **k):
        """One bench scenario. Under --rtl, also its records against the simulator's."""
        ctx = self.runner.run(fn, *a, **k)
        ctx.name = name
        ctx.same = True
        for p in LOG.progs:
            LOG.row(p).scenarios += 1
        if self.runner.rtl:
            self.pn += 1
            a = [check.record(c) for c in ctx.sim_chips]
            b = [check.record(c) for c in ctx.chips]
            if a != b:
                ctx.same = False
                self.pbad.append('%s: %s' % (name, check.first_difference(a, b)))
            self.changes += sum(len(r[0]) for r in b)
            self.cycles += sum(r[1] for r in b)
        return ctx

    def judge(self, d, extract, want, known=None):
        got, errs = extract(d)
        if callable(want):
            ok, detail = want(got, errs)
            ok = ok and not d.problems
        else:
            ok = got == want and not errs and not d.problems
            detail = 'decoded %s, wanted %s' % (short(got), short(want)) if got != want else ''
            if errs:
                detail += ' sigrok errors %s' % short(errs)
        if d.problems:
            detail += ' sigrok-cli: %s' % short(d.problems)
        reason = known(got, errs) if known and not ok and not d.problems else None
        return got, errs, ok, detail.strip(), reason

    def sigrok(self, ctx, stack, extract, want, bench=NOBENCH, chip=None, tag='', lo=0, hi=None, known=None,
               prog=None, fmt='vcd'):
        """Decodes one record with one decoder stack. want is the expected payload, or a function of (payload,
        errors) giving (ok, detail) for runs where the stimulus plants a fault that sigrok must see. known, for a
        documented difference between sigrok and the protocol document, is a function of (payload, errors) that
        gives the reason when the run differs in exactly that way; such a run is reported apart, not failed. prog
        names the one program of a shared image whose bus this is (default: every program of the group)."""
        progs = ((prog,) if isinstance(prog, str) else tuple(prog)) if prog else LOG.progs
        name = ctx.name + (('_' + tag) if tag else '')
        chip = chip or ctx.chip
        vcd = self.runner.vcd(ctx, name, chip, lo, hi, fmt=fmt)
        d = decode(vcd, stack)
        got, errs, ok, detail, reason = self.judge(d, extract, want, known)
        if reason:
            self.known.append((os.path.basename(vcd), reason))
            LOG.known(os.path.relpath(vcd, self.runner.work), reason, detail, progs)
            ok = True
        mode = 'rtl' if self.runner.rtl else 'sim'
        LOG.outcome(mode, ok, progs)
        if self.runner.rtl:             # the simulator's run: the same file if the records are equal
            if ctx.same:
                LOG.outcome('sim', ok, progs)
            else:
                sc = ctx.sim_chips[ctx.chips.index(chip)] if len(ctx.sim_chips) == len(ctx.chips) else None
                if sc is None:
                    LOG.outcome('sim', False, progs)
                else:
                    ds = decode(self.runner.vcd(ctx, name, sc, lo, hi, sim_side=True, fmt=fmt), stack)
                    _, _, ok_s, det_s, why = self.judge(ds, extract, want, known)
                    ok_s = ok_s or bool(why)
                    LOG.outcome('sim', ok_s, progs)
                    if not ok_s:
                        self.bad.append('%s on the simulator: %s' % (name, det_s))
        for p in progs:
            r = LOG.row(p)
            r.stacks.append(stack)
            r.unit = self.unit
            r.items += count(got)
        self.n += 1
        self.items += count(got)
        if not ok:
            self.bad.append('%s: %s' % (name, detail))
            self.nbad += 1
        if bench is not NOBENCH:
            self.xn += 1
            if bench != got:
                self.xbad.append('%s: bench decoder %s, sigrok %s' % (name, short(bench), short(got)))
        return got, errs, d

    def cross(self, name, bench, got, known=None):
        """The bench's own decoder, run on the same record, against sigrok. known(bench, got) names a documented
        sigrok difference."""
        self.xn += 1
        if bench != got and not (known and known(bench, got)):     # a known difference is reported with the run
            self.xbad.append('%s: bench decoder %s, sigrok %s' % (name, short(bench), short(got)))

    def fail(self, name, detail):
        """A failure found outside sigrok, such as the firmware's own result."""
        self.bad.append('%s: %s' % (name, detail))

    def close(self):
        if self.known:
            reasons = list(dict.fromkeys(r for _, r in self.known))
            LOG.info('%s: %d run(s) differ from the stimulus where sigrok reads the protocol document differently, '
                     'not counted as failures: %s; files %s' % (self.title, len(self.known), ' / '.join(reasons),
                                                                ', '.join(v for v, _ in self.known[:4])))
        if self.n:
            LOG.check('%s: sigrok decodes what the stimulus says, no error annotations' % self.title, not self.bad,
                      '%d of %d runs, %d %s' % (self.n - self.nbad, self.n, self.items, self.unit)
                      + ('; ' + ' | '.join(self.bad[:3]) if self.bad else ''))
        if self.xn:
            LOG.check('%s: the bench\'s decoder agrees with sigrok' % self.title, not self.xbad,
                      '%d of %d' % (self.xn - len(self.xbad), self.xn) + ('; ' + ' | '.join(self.xbad[:3])
                                                                            if self.xbad else ''))
        if self.pn:
            ok = LOG.check('%s: RTL pads and board levels equal the simulator\'s, cycle for cycle' % self.title,
                           not self.pbad, '%d of %d runs, %d changes over %d cycles' % (
                               self.pn - len(self.pbad), self.pn, self.changes, self.cycles)
                           + ('; ' + ' | '.join(self.pbad[:2]) if self.pbad else ''))
            if not ok:
                LOG.outcome('rtl', False)


def count(got):
    if isinstance(got, (list, tuple)):
        return sum(count(x) if isinstance(x, (list, tuple)) else 1 for x in got)
    return 1 if got is not None else 0


def short(x, n=160):
    s = repr(x)
    return s if len(s) <= n else s[:n] + '...'


def hexs(seq):
    return [('%02X' % x) if isinstance(x, int) else x for x in seq]


# ---------------------------------------------------------------------------------------------------------------
# decoder stacks and what to take from them

def uart(line, baud, **o):
    opt = dict(baudrate=int(round(baud)), format='hex')
    opt.update(o)
    return [('uart', {'rx': line}, opt)]


def uart_bytes(d):
    data = [int(a.text, 16) for a in d.of('uart', 'rx-data')]
    errs = ['%s at %d' % (a.text, a.cycle) for a in d.of('uart', 'rx-warnings', 'rx-parity-err', 'rx-break')]
    return data, errs


def uart_tokens(d):
    """Data bytes and error annotations in time order, for runs that plant faults: a byte is an int, a framing
    error 'FE', a parity error 'PE', a break 'BRK'."""
    tag = {'rx-warnings': 'FE', 'rx-parity-err': 'PE', 'rx-break': 'BRK'}
    ev = [(a.ss, int(a.text, 16) if a.cls == 'rx-data' else tag[a.cls])
          for a in d.of('uart', 'rx-data', 'rx-warnings', 'rx-parity-err', 'rx-break')]
    return [x for _, x in sorted(ev, key=lambda e: e[0])], []


def spi(clk, mosi, miso, cs, mode):
    return [('spi', {'clk': clk, 'mosi': mosi, 'miso': miso, 'cs': cs}, dict(cpol=mode >> 1, cpha=mode & 1))]


def spi_transfers(d):
    """[(MOSI bytes, MISO bytes)] per CS-low transfer. A transfer with no whole byte (CS low from reset until the
    program raises it) is left out."""
    mo = [a for a in d.of('spi', 'mosi-transfer')]
    mi = [a for a in d.of('spi', 'miso-transfer')]
    out = []
    for a, b in zip(mo, mi):
        if a.text or b.text:
            out.append((list(bytes.fromhex(a.text)), list(bytes.fromhex(b.text))))
    errs = ['%s at %d' % (a.text, a.cycle) for a in d.of('spi', 'warnings')]
    return out, errs


I2C_TOKEN = {'start': 'S', 'repeat-start': 'Sr', 'stop': 'P', 'ack': 'ACK', 'nack': 'NACK'}
I2C_BYTE = {'address-write': 'AW', 'address-read': 'AR', 'data-write': 'DW', 'data-read': 'DR'}


def i2c(scl, sda, *above):
    return [('i2c', {'scl': scl, 'sda': sda}, {})] + list(above)


def i2c_events(d):
    """The bus as sigrok's i2c decoder reads it: S, Sr, P, ACK, NACK, AW:aa and AR:aa (7-bit address), DW:dd and
    DR:dd. sigrok 0.5.3's i2c decoder gives no warnings, so a missing STOP shows as Sr in place of P S."""
    out = []
    for a in sorted(d.of('i2c'), key=lambda a: a.ss):
        if a.cls in I2C_TOKEN:
            out.append(I2C_TOKEN[a.cls])
        elif a.cls in I2C_BYTE and ':' in a.text:
            out.append('%s:%s' % (I2C_BYTE[a.cls], a.text.split(':')[1].strip().upper()))
    return out, ['%s at %d' % (a.text, a.cycle) for a in d.of('i2c', 'warnings')]


def i2c_expect(txs, addr, nack=(), last_nack=False):
    """Bus events for transactions given as byte lists (the first byte is the address byte), against a target at
    addr (None: one that answers any address) that ACKs its address and every data byte except those numbered in
    nack (0 is the address byte). The controller ends each transaction with a STOP; after a NACK it stops at
    once."""
    out = []
    for tx in txs:
        out.append('S')
        for i, b in enumerate(tx):
            out.append(('AR:%02X' if b & 1 else 'AW:%02X') % (b >> 1) if i == 0 else 'DW:%02X' % b)
            acked = (i > 0 or addr is None or (b >> 1) == addr) and i not in nack
            out.append('ACK' if acked else 'NACK')
            if not acked:
                break
        out.append('P')
    return out


def bench_i2c_events(txs):
    """rig.i2c_decode's transactions as i2c_events tokens. That decoder reads every ninth bit as the ACK and doesn't
    know read from write, so only write transactions compare."""
    out = []
    for k, tx in enumerate(txs):
        out.append('Sr' if k and not txs[k - 1]['stop'] else 'S')
        for i, (b, ack) in enumerate(zip(tx['bytes'], tx['acks'])):
            out.append(('AR:%02X' if b & 1 else 'AW:%02X') % (b >> 1) if i == 0 else 'DW:%02X' % b)
            out.append('ACK' if ack else 'NACK')
        if tx['stop']:
            out.append('P')
    return out


def ws281x(din):
    return [('rgb_led_ws281x', {'din': din}, {})]


def ws281x_frames(d):
    """Bits per frame, frames split at sigrok's RESET; and the #rrggbb colour of every 24 bits."""
    frames, cur = [], []
    for a in sorted(d.of('rgb_led_ws281x', 'bit', 'reset'), key=lambda a: a.ss):
        if a.cls == 'bit':
            cur.append(int(a.text))
        else:
            frames.append(cur)
            cur = []
    if cur:
        frames.append(cur)
    rgb = [a.text for a in sorted(d.of('rgb_led_ws281x', 'rgb'), key=lambda a: a.ss)]
    return (frames, rgb), []


def ws281x_expect(frames):
    """GRB bytes on the wire, MSB first; sigrok prints each LED as #rrggbb."""
    bits = [[(b >> (7 - i)) & 1 for b in fr for i in range(8)] for fr in frames]
    rgb = ['#%02x%02x%02x' % (fr[k + 1], fr[k], fr[k + 2]) for fr in frames for k in range(0, len(fr) - 2, 3)]
    return bits, rgb


def onewire(owr):
    return [('onewire_link', {'owr': owr}, {}), ('onewire_network', {}, {})]


def onewire_events(d):
    """The network layer's view: RP:1 or RP:0 (reset, presence), ROM:cc (a ROM command), D:dd (data); and the link
    layer's bytes, LSB first, eight bits after each reset."""
    net = []
    for a in sorted(d.of('onewire_network'), key=lambda a: a.ss):
        t = a.text
        if t.startswith('Reset/presence'):
            net.append('RP:%d' % (t.endswith('true')))
        elif t.startswith('ROM command'):
            net.append('ROM:%s' % t.split()[2][2:])
        elif t.startswith('Data'):
            net.append('D:%s' % t.split()[1][2:])
        else:
            net.append(t)
    errs = ['%s at %d' % (a.text, a.cycle) for a in d.of('onewire_link', 'warnings')]
    return net, errs


def onewire_expect(data, present=True):
    out = ['RP:%d' % present]
    for i, b in enumerate(data):
        out.append(('ROM:%02x' if i == 0 else 'D:%02x') % b)
    return out


# ---------------------------------------------------------------------------------------------------------------
# basic/: bench/basic.py

def jtag(tck, tms, tdi, tdo):
    return [('jtag', {'tck': tck, 'tms': tms, 'tdi': tdi, 'tdo': tdo}, {})]


def jtag_scans(d):
    """[(IR or DR, bits, TDI value, TDO value)] per shift, the first bit shifted as bit 0."""
    tdi = sorted(d.of('jtag', 'bitstring-tdi'), key=lambda a: a.ss)
    tdo = sorted(d.of('jtag', 'bitstring-tdo'), key=lambda a: a.ss)
    out = []
    for a, b in zip(tdi, tdo):
        kind = a.text.split()[0]
        n = int(a.text.split(',')[-1].split()[0])
        out.append((kind, n, int(a.text.split('(')[1].split(')')[0], 16), int(b.text.split('(')[1].split(')')[0], 16)))
    return out, []


def jtag_match(want):
    """want: [(kind, bits, TDI or None for don't care, TDO or None)]."""
    def f(got, errs):
        ok = len(got) == len(want) and all(g[0] == w[0] and g[1] == w[1] and (w[2] is None or g[2] == w[2]) and
                                           (w[3] is None or g[3] == w[3]) for g, w in zip(got, want))
        return ok, '' if ok else 'decoded %s, wanted %s' % (short(got), short(want))
    return f


def cec(line):
    return [('cec', {'cec': line}, {})]


def cec_frames(d):
    """[[(byte, EOM, ACK or NACK)] per frame], from sigrok's bytes, EOM and ACK annotations."""
    frames, cur, last = [], [], None
    for a in sorted(d.of('cec', 'st', 'bytes', 'eom-0', 'eom-1', 'ack', 'nack'), key=lambda a: a.ss):
        if a.cls == 'st':
            if cur:
                frames.append(cur)
            cur = []
        elif a.cls == 'bytes':
            last = [int(a.text, 16), None, None]
            cur.append(last)
        elif a.cls in ('eom-0', 'eom-1') and last:
            last[1] = int(a.cls == 'eom-1')
        elif last:
            last[2] = a.text
    if cur:
        frames.append(cur)
    frames = [[tuple(x) for x in fr] for fr in frames]
    errs = ['%s at %d' % (a.text, a.cycle) for a in d.of('cec', 'warnings')]
    return frames, errs


def eeprom_ops(d):
    """sigrok's 24xx EEPROM operations in time order, such as 'Byte write (addr=10, 1 byte): 5A', with its warnings
    among them: a 'No reply from slave!' is what the stimulus wants where it addresses a device that isn't there."""
    ops = [a.text for a in sorted(d.of('eeprom24xx'), key=lambda a: a.ss)
           if a.cls in ('byte-write', 'page-write', 'cur-addr-read', 'random-read', 'seq-random-read',
                        'seq-cur-addr-read', 'ack-polling', 'warnings')]
    return ops, []


def i2c_eeprom_events(d):
    """i2c_events and eeprom_ops together, for a stack of i2c and eeprom24xx."""
    ev, e1 = i2c_events(d)
    ops, e2 = eeprom_ops(d)
    return (ev, ops), e1 + e2


def eeprom_expect(ops, mem, dev=0x50):
    """Bus events and sigrok's 24xx operation texts for (device byte, register, data) operations of the
    host-driven controllers (a write of one byte, or a random read of one byte with a repeated START), against
    an EEPROM model holding mem (a dict) at device address dev."""
    ev, texts = [], []
    mem = dict(mem)
    for devb, reg, data in ops:
        a = devb >> 1
        ev += ['S', 'AW:%02X' % a]
        if a != dev:
            ev += ['NACK', 'P']
            texts.append('Warning: No reply from slave!')
            continue
        ev += ['ACK', 'DW:%02X' % reg, 'ACK']
        if devb & 1:
            v = mem.get(reg, 0xFF)
            ev += ['Sr', 'AR:%02X' % a, 'ACK', 'DR:%02X' % v, 'NACK', 'P']
            texts.append('Random access read (addr=%02X, 1 byte): %02X' % (reg, v))
        else:
            mem[reg] = data
            ev += ['DW:%02X' % data, 'ACK', 'P']
            texts.append('Byte write (addr=%02X, 1 byte): %02X' % (reg, data))
    return ev, texts


def swd(swclk, swdio):
    return [('swd', {'swclk': swclk, 'swdio': swdio}, {})]


def swd_events(d):
    """RESET, JTAG->SWD, R:<register> and W:<register> requests, ACK:OK/WAIT/FAULT/NOREPLY, D:0x........ and
    PE:<computed><received> for a data parity error, in time order."""
    tag = {'reset': lambda t: 'RESET', 'enable': lambda t: t, 'read': lambda t: 'R:' + t, 'write': lambda t: 'W:' + t,
           'ack': lambda t: 'ACK:' + t, 'data': lambda t: 'D:' + t, 'parity': lambda t: 'PE:' + t}
    out = [tag[a.cls](a.text) for a in sorted(d.of('swd'), key=lambda a: a.ss) if a.cls in tag]
    return out, []


def lin_stack(line, baud):
    return [('uart', {'rx': line}, dict(baudrate=int(round(baud)), format='hex')), ('lin', {}, {})]


def lin_events(d):
    """BRK, SYNC and ID:ii/ok or ID:ii/bad (sigrok's LIN 2 parity check), in time order. The UART's framing error
    on the break's own null character is part of the break, not an error."""
    out = []
    for a in sorted(d.of('lin'), key=lambda a: a.ss):
        t = a.text
        if a.cls == 'control' and t.startswith('Break'):
            out.append('BRK')
        elif t == 'Sync':
            out.append('SYNC')
        elif t.startswith('ID:'):
            out.append('ID:%s/%s' % (t.split()[1], 'ok' if t.endswith('(ok)') else 'bad'))
        elif t.startswith('Sync is not'):
            out.append('SYNC?')
    brk = [(a.ss, a.es) for a in d.of('uart', 'rx-break')]
    errs = ['%s at %d' % (a.text, a.cycle) for a in d.of('uart', 'rx-warnings', 'rx-parity-err')
            if not any(lo <= a.ss <= hi for lo, hi in brk)]
    errs += ['%s at %d' % (a.text, a.cycle) for a in d.of('lin', 'error') if not a.text.startswith('P != ')]
    return out, errs


def nec(line):
    return [('ir_nec', {'ir': line}, {'polarity': 'active-high', 'cd_freq': 38000})]


def nec_events(d):
    keep = ('leader-code', 'addr', 'addr-inv', 'cmd', 'cmd-inv', 'repeat-code')
    out = [a.text for a in sorted(d.of('ir_nec'), key=lambda a: a.ss) if a.cls in keep]
    return out, ['%s at %d' % (a.text, a.cycle) for a in d.of('ir_nec', 'warnings')]


def parallel(clk, data):
    ch = {'clk': clk}
    ch.update({'d%d' % i: n for i, n in enumerate(data)})
    return [('parallel', ch, {'clock_edge': 'rising'})]


def parallel_items(d):
    return [int(a.text, 16) for a in sorted(d.of('parallel', 'items'), key=lambda a: a.ss)], []


def dmx_stack(line):
    return [('dmx512', {'dmx': line}, {})]


def dmx_packets(d):
    """[[start code, slot 1, ...] per packet], from sigrok's break, start code and data annotations."""
    out, cur = [], None
    for a in sorted(d.of('dmx512', 'break', 'data'), key=lambda a: a.ss):
        if a.cls == 'break':
            cur = []
            out.append(cur)
        elif cur is not None:
            cur.append(int(a.text.split('/')[0]))
    return out, ['%s at %d' % (a.text, a.cycle) for a in d.of('dmx512', 'error')]


def long_lows(chip, sig, n, at_least):
    """Cycles where a line falls into a low lasting at least at_least cycles (DMX breaks, CAN idle ends)."""
    w = trace_of(chip).wave(sig, n)
    out = []
    ed = w.edges()
    for (t, v), nxt in zip(ed, ed[1:] + [(w.end, None)]):
        if v == 0 and nxt[0] - t >= at_least:
            out.append(t)
    return out


def mdio_stack(mdc, line):
    return [('mdio', {'mdc': mdc, 'mdio': line}, {})]


def mdio_frames(d):
    """sigrok's frame summaries, such as 'READ: 0141 PHYAD: 17 REGAD: 02', spaces folded."""
    out = [' '.join(a.text.split()) for a in sorted(d.of('mdio', 'decode'), key=lambda a: a.ss)]
    return out, ['%s at %d' % (a.text, a.cycle) for a in d.of('mdio', 'frame-error')]


def bench_mdio(chip):
    import mdio
    tr = trace_of(chip)
    frames, errs, m = mdio.mdio_decode(tr.wave('uo', 1), tr.wave('io', 0), tr.wave('iooe', 0))
    return ['%s: %04X PHYAD: %02d REGAD: %02d' % ('READ' if op == 2 else 'WRITE', data, pa, ra)
            for op, pa, ra, data in frames]


def mdio_expect(ops, regs, phy=0x11):
    """Frame summaries for (header word, [data]) operations of the MDIO station program."""
    out, regs = [], dict(regs)
    for op in ops:
        h = op[0]
        kind, pa, ra = (h >> 12) & 3, (h >> 7) & 31, (h >> 2) & 31
        if kind == 1:
            regs[ra] = op[1]
            out.append('WRITE: %04X PHYAD: %02d REGAD: %02d' % (op[1], pa, ra))
        else:
            out.append('READ: %04X PHYAD: %02d REGAD: %02d' % (regs.get(ra, 0) if pa == phy else 0xFFFF, pa, ra))
    return out


def ps2(clk, data):
    return [('ps2', {'clk': clk, 'data': data}, {})]


def ps2_words(d):
    """(byte, parity ok) per device-to-host frame. sigrok's ps2 0.5.3 reports a frame at the twelfth clock fall
    after its start bit, so it is run on one window per frame (see ps2_windows)."""
    words = sorted(d.of('ps2', 'word'), key=lambda a: a.ss)
    par = sorted(d.of('ps2', 'parity-ok', 'parity-err'), key=lambda a: a.ss)
    return [(int(w.text.split()[1], 16), p.cls == 'parity-ok') for w, p in zip(words, par)], []


def can_stack(line, bitrate, sp):
    return [('can', {'can_rx': line}, {'nominal_bitrate': bitrate, 'sample_point': sp})]


def crc15(bits):
    """CRC-15/CAN, polynomial 0x4599, init 0 (Bosch CAN 2.0 part A, 3.1.1); check value 0x059E for '123456789'."""
    reg = 0
    for b in bits:
        fb = ((reg >> 14) & 1) ^ b
        reg = (reg << 1) & 0x7FFF
        if fb:
            reg ^= 0x4599
    return reg


assert crc15([(c >> (7 - i)) & 1 for c in b'123456789' for i in range(8)]) == 0x059E


def can_frames(d):
    """(id, data, CRC field, ACK) per frame from sigrok's fields; sigrok's warnings are the errors (0.5.3 does
    not check the CRC itself: the expected CRC field is computed from the frame, see can_expect)."""
    out, cur = [], None
    for a in sorted(d.of('can'), key=lambda a: a.ss):
        t = a.text
        if a.cls == 'sof':
            cur = dict(id=None, data=[], crc=None, ack=None)
            out.append(cur)
        elif cur is None:
            continue
        elif a.cls == 'id':
            cur['id'] = int(t.split('(')[1].split(')')[0], 16)
        elif a.cls == 'data':
            cur['data'].append(int(t.split(':')[1], 16))
        elif a.cls == 'crc-sequence':
            cur['crc'] = int(t.split(':')[1], 16)
        elif a.cls == 'ack-slot':
            cur['ack'] = t.split(':')[1].strip() == 'ACK'
    frames = [(f['id'], f['data'], f['crc'], f['ack']) for f in out]
    return frames, ['%s at %d' % (a.text, a.cycle) for a in d.of('can', 'warnings')]


def can_expect(ident, data, ack=True):
    bits = [0] + [(ident >> (10 - i)) & 1 for i in range(11)] + [0, 0, 0] + \
        [(len(data) >> (3 - i)) & 1 for i in range(4)] + [(x >> (7 - i)) & 1 for x in data for i in range(8)]
    return (ident, list(data), crc15(bits), ack)


def bus_integrated(chip, sig, n, bit):
    """The first cycle after which a CAN line has been recessive for 11 bit times: where a node joins the bus
    (Bosch CAN 2.0 part B, 9.1, bus integration). Before it the TX pad is still low from reset."""
    w = trace_of(chip).wave(sig, n)
    t_hi = 0 if w.at(0) else None
    for t, v in w.edges():
        if v == 1:
            t_hi = t
        elif t_hi is not None and t - t_hi >= 11 * bit:
            return t_hi + 11 * bit
        else:
            t_hi = None
    return t_hi + 11 * bit if t_hi is not None else 0


USB_PID = {0xE1: 'OUT', 0x69: 'IN', 0xA5: 'SOF', 0x2D: 'SETUP', 0xC3: 'DATA0', 0x4B: 'DATA1', 0xD2: 'ACK',
           0x5A: 'NAK', 0x1E: 'STALL'}


def usb_stack(dp, dm):
    return [('usb_signalling', {'dp': dp, 'dm': dm}, {'signalling': 'low-speed'}),
            ('usb_packet', {}, {'signalling': 'low-speed'})]


def usb_packets(d):
    """sigrok's packet summaries ('DATA1 [ 01 02 ]', 'IN ADDR 21 EP 1', 'ACK'). Errors: a CRC5 or CRC16 error, a
    bad SYNC, an invalid or reserved PID, and usb_signalling's errors."""
    out = [a.text for a in sorted(d.of('usb_packet'), key=lambda a: a.ss) if a.cls.startswith('packet-')]
    bad = ('crc5-err', 'crc16-err', 'sync-err', 'packet-invalid', 'packet-reserved')
    errs = ['%s %s at %d' % (a.cls, a.text, a.cycle) for a in d.of('usb_packet', *bad)]
    errs += ['%s at %d' % (a.text, a.cycle) for a in d.of('usb_signalling', 'error')]
    return out, errs


def usb_expect(packet):
    """sigrok's summary for a packet given as bytes, PID first (USB 2.0, 8.3 and 8.4)."""
    name = USB_PID[packet[0]]
    if name in ('OUT', 'IN', 'SETUP'):
        v = packet[1] | (packet[2] & 7) << 8
        return '%s ADDR %d EP %d' % (name, v & 0x7F, v >> 7)
    if name.startswith('DATA'):
        return '%s [%s ]' % (name, ''.join(' %02X' % x for x in packet[1:-2]))
    return name


# Decoder findings: where sigrok 0.5.3 reads a bus differently from the protocol document.
DECODER = {
    'jtag_pause': 'sigrok 0.5.3 jtag takes a bit on the Exit1-DR to Pause-DR clock, where IEEE 1149.1 shifts '
                  'nothing: the scan through Pause-DR shows one bit too many',
    'dmx_88': 'ANSI E1.11 has receivers take a break of 88 us; sigrok 0.5.3 dmx512 wants a break of more than 88 us, '
              'so it never finds this one and decodes nothing in the window',
    'usb_dribble': 'USB 2.0 7.1.9.1 has a receiver accept a dribble bit before the EOP; sigrok 0.5.3 usb_packet takes '
                   'a data packet\'s CRC16 from its last 16 bits, so a dribbled data packet reads one bit longer, the '
                   'first CRC bit as an extra data byte, and its CRC16 fails',
}


def presence_at_limit(want):
    """The DS18B20 data sheet gives the presence pulse 15 to 60 us after the reset pulse ends (tPDHIGH). A device
    model that starts it at exactly 60 us is inside that range; sigrok's onewire_link reports no presence when the
    fall comes at its 60 us timeout."""
    def f(got, errs):
        if got == ['RP:0'] + want[1:] and not errs:
            return 'presence pulse starts at exactly 60 us, the tPDHIGH maximum: sigrok reports no presence'
    return f


def g_basic_uart(runner, log):
    import basic
    log.group('basic/uart_tx.s', title='UART 8N1 transmit on uo0, bench/basic.py uart_tx_case')
    t = basic.src('uart_tx')
    data = [0x55, 0xAA, 0x00, 0xFF, 0x31, 0x80]
    for baud in (115200, 1_000_000):
        b = Batch(runner, '%d baud, 4 threads x 4 alignments, 6 bytes' % baud)
        for th in range(4):
            for al in range(4):
                ctx = b.run('basic_uart_tx_%d_t%d_a%d' % (baud, th, al), basic.uart_tx_case, t, baud, th, al)
                b.sigrok(ctx, uart('uo0', baud), uart_bytes, data, bench=ctx.value[1])
        b.close()
    for name, baud, d in (('12 cycles per bit (4.17 Mbaud)', CLK / 12, (0x55, 0xAA, 0x00, 0xFF, 0x31, 0x80)),
                          ('9600 baud', 9600, (0x41, 0x7E)), ('32767 cycles per bit', CLK / 32767, (0x5A,))):
        b = Batch(runner, name)
        ctx = b.run('basic_uart_tx_%d' % round(baud), basic.uart_tx_case, t, baud, data=d)
        b.sigrok(ctx, uart('uo0', baud), uart_bytes, list(d), bench=ctx.value[1])
        b.close()

    log.group('basic/uart_rx.s', title='UART 8N1 receive on ui3, bench/basic.py uart_rx_case: the sender model')
    t = basic.src('uart_rx')
    data = [0x55, 0xAA, 0x00, 0xFF, 0x31, 0x80, 0x0F, 0xF0]
    long_data = [(i * 37 + 11) & 255 for i in range(64)]
    for baud in (115200, 1_000_000):
        b = Batch(runner, '%d baud, abutting frames, 8 start phases over the 4 threads' % baud)
        for ph in range(8):
            ctx = b.run('basic_uart_rx_%d_p%d' % (baud, ph), basic.uart_rx_case, t, baud, ph, data, thread=ph % 4)
            got, r, snd = ctx.value
            tr = trace_of(ctx.chip)
            bench, _ = rig_uart_decode(tr.wave('ui', 3), baud)
            b.sigrok(ctx, uart('ui3', baud), uart_bytes, data, bench=bench)
            if got != data:
                b.fail(ctx.name, 'the firmware read %s' % short(got))
        b.close()
        for err in (-0.02, 0.02):
            b = Batch(runner, '%d baud, sender %+.0f%%, 64 abutting bytes' % (baud, err * 100))
            ctx = b.run('basic_uart_rx_%d_e%s2' % (baud, 'm' if err < 0 else 'p'), basic.uart_rx_case, t, baud, 3,
                        long_data, err=err)
            b.sigrok(ctx, uart('ui3', baud), uart_bytes, long_data)
            b.close()
    b = Batch(runner, 'a 10-cycle glitch, a byte, a byte with its stop bit low, a byte')
    ctx = b.run('basic_uart_rx_faults', basic.uart_rx_case, t, 115200, 0, None,
                frames=[('glitch', 10), 0x5A, ('badstop', 0xC3), ('gap', 5000), 0x3C])
    want = ['FE', 0x5A, 0xC3, 'FE', 0x3C]
    b.sigrok(ctx, uart('ui3', 115200), uart_tokens,
             lambda got, errs: (got == want, 'sigrok %s, wanted %s (the glitch and the low stop bit as framing '
                                'errors)' % (hexs(got), hexs(want))))
    b.close()
    State.thread = 0


def g_basic_spi(runner, log):
    import basic
    import random
    import rig
    log.group('basic/spi.s', title='SPI controller, SCK uo1, MOSI uo2, MISO ui4, CS uo5, bench/basic.py spi_case')
    t = basic.src('spi')
    frames = ((0xA5,), (0x3C, 0xFF, 0x00))
    for half in (9, 25, 250):
        b = Batch(runner, 'half period %d, modes 0 to 3 x 4 threads x 2 alignments' % half)
        for mode in range(4):
            rng = random.Random(7 + mode)                       # spi_case's target replies
            replies = [rng.getrandbits(8) for _ in range(4)]
            want = [(list(frames[0]), replies[:1]), (list(frames[1]), replies[1:])]
            for th in range(4):
                for al in ((th + mode) % 4, (th + mode + 2) % 4):
                    ctx = b.run('basic_spi_h%d_m%d_t%d_a%d' % (half, mode, th, al), basic.spi_case, t, mode, half,
                                th, al)
                    tr = trace_of(ctx.chip)
                    fr, _ = rig.spi_decode(tr.wave('uo', 1), tr.wave('uo', 2), tr.wave('ui', 4), tr.wave('uo', 5),
                                           mode >> 1, mode & 1, tsu=half // 2, thd=half // 2)
                    b.sigrok(ctx, spi('uo1', 'uo2', 'ui4', 'uo5', mode), spi_transfers, want,
                             bench=[(list(x), list(y)) for x, y in fr])
                    if not ctx.value[0]:
                        b.fail(ctx.name, 'the bench fails it: %s' % short(ctx.value[1]))
        b.close()


def g_basic_i2c(runner, log):
    import basic
    import rig
    log.group('basic/i2c_write.s', title='I2C controller, write only, SCL io2, SDA io1, bench/basic.py i2c_case')
    t = basic.src('i2c_write')
    write = [0xA0, 0x10, 0x5A, 0xC3]

    def one(b, name, mode, txs, want, **kw):
        ctx = b.run(name, basic.i2c_case, t, mode, txs, **kw)
        dec, st, tgt, m, p = ctx.value
        tr = trace_of(ctx.chip)
        bdec, _, _ = rig.i2c_decode(tr.wave('io', 2), tr.wave('io', 1), mode)
        b.sigrok(ctx, i2c('uio2', 'uio1'), i2c_events, want, bench=bench_i2c_events(bdec))
        if p:
            b.fail(name, 'the bench fails it: %s' % short(p))
    for mode in ('Sm', 'Fm'):
        b = Batch(runner, '%s: write and a short write, rise 0 and %d cycles' % (mode, 50 if mode == 'Sm' else 15),
                  'events')
        for rise in (0, 50 if mode == 'Sm' else 15):
            one(b, 'basic_i2c_%s_rise%d' % (mode, rise), mode, [write, write[:2]],
                i2c_expect([write, write[:2]], 0x50), rise=rise)
        b.close()
        b = Batch(runner, '%s: 4 threads x 2 alignments' % mode, 'events')
        for th in range(4):
            for al in (th, (th + 2) % 4):
                one(b, 'basic_i2c_%s_t%d_a%d' % (mode, th, al), mode, [write], i2c_expect([write], 0x50),
                    thread=th, align=al)
        b.close()
        b = Batch(runner, '%s: target stretches every clock; after each ACK' % mode, 'events')
        one(b, 'basic_i2c_%s_stretch_all' % mode, mode, [write], i2c_expect([write], 0x50),
            target=dict(stretch=lambda byte, n: 1000 + 37 * (n + byte)))
        one(b, 'basic_i2c_%s_stretch_ack' % mode, mode, [write], i2c_expect([write], 0x50),
            target=dict(stretch=lambda byte, n: 5000 if n == 8 else 0))
        b.close()
        b = Batch(runner, '%s: NACK of the second data byte; wrong address; three transactions' % mode, 'events')
        one(b, 'basic_i2c_%s_nack' % mode, mode, [write], i2c_expect([write], 0x50, nack={2}), target=dict(nack={2}))
        one(b, 'basic_i2c_%s_addr51' % mode, mode, [write], i2c_expect([write], 0x51), addr=0x51)
        one(b, 'basic_i2c_%s_three' % mode, mode, [write[:2]] * 3, i2c_expect([write[:2]] * 3, 0x50))
        b.close()


def g_basic_ws(runner, log):
    import basic
    import rig
    log.group('basic/ws2812.s', title='WS2812 on uo6, bench/basic.py ws_case')
    t = basic.src('ws2812')
    frames = [[0x12, 0x34, 0x56, 0xFF, 0x00, 0xA5, 0x80, 0x01, 0x7E]]
    b = Batch(runner, '3 LEDs, 72 bits, 4 threads x 2 alignments', 'bits')
    for th in range(4):
        for al in (th, (th + 2) % 4):
            ctx = b.run('basic_ws_t%d_a%d' % (th, al), basic.ws_case, t, frames, th, al)
            dec, errs, m = rig.ws2812_decode(trace_of(ctx.chip).wave('uo', 6))
            got, _, _ = b.sigrok(ctx, ws281x('uo6'), ws281x_frames, ws281x_expect(frames))
            b.xn += 1
            if dec != got[0]:
                b.xbad.append('%s: bench %s, sigrok %s' % (ctx.name, short(dec), short(got[0])))
    b.close()
    b = Batch(runner, 'two frames with the latch gap', 'bits')
    two = [[0xF0, 0x0F, 0x55], [0xAA, 0x01, 0x80]]
    ctx = b.run('basic_ws_two', basic.ws_case, t, two)
    b.sigrok(ctx, ws281x('uo6'), ws281x_frames, ws281x_expect(two))
    b.close()


def g_basic_ow(runner, log):
    import basic
    log.group('basic/onewire.s', title='1-Wire controller on io4, bench/basic.py ow_case')
    t = basic.src('onewire')
    data = [0xCC, 0x44, 0xA5, 0x00, 0xFF]
    b = Batch(runner, 'reset, presence, 5 bytes; no device', 'events')
    ctx = b.run('basic_ow_5', basic.ow_case, t, data)
    b.sigrok(ctx, onewire('uio4'), onewire_events, onewire_expect(data),
             bench=onewire_expect([e[2] for e in ctx.value[0][1:]], ctx.value[0][0][2]))
    ctx = b.run('basic_ow_absent', basic.ow_case, t, [0x33], present=False)
    b.sigrok(ctx, onewire('uio4'), onewire_events, onewire_expect([0x33], False))
    b.close()
    b = Batch(runner, 'device timing corners: sample 15/30/60 us, presence wait and length', 'events')
    for s_ in (15, 30, 60):
        for wait, low in ((15, 60), (30, 120), (60, 60), (60, 240)):
            ctx = b.run('basic_ow_s%d_w%d_l%d' % (s_, wait, low), basic.ow_case, t, data[:2], sample_us=s_,
                        pd_wait=wait, pd_low=low)
            want = onewire_expect(data[:2])
            b.sigrok(ctx, onewire('uio4'), onewire_events, want,
                     known=presence_at_limit(want) if wait == 60 else None)
    b.close()
    b = Batch(runner, '4 threads x 2 alignments', 'events')
    for th in range(4):
        for al in (th, (th + 2) % 4):
            ctx = b.run('basic_ow_t%d_a%d' % (th, al), basic.ow_case, t, [0x5A], thread=th, align=al)
            b.sigrok(ctx, onewire('uio4'), onewire_events, onewire_expect([0x5A]))
    b.close()


# ---------------------------------------------------------------------------------------------------------------
# standard/: bench/standard.py

BAUD = {434: 115200, 5208: 9600, 100: 500000, 50: 1000000}     # cycles per bit at 50 MHz to the nominal rate


def baud_of(period):
    return BAUD.get(period, CLK / period)


def std_uart_tx(period, tid, data=(0x55, 0xA3)):
    """standard.py test_uart_tx's run: post the bit time, then each byte when the word is free."""
    import standard
    chip, b, n = standard.boot('uart_tx', tid)
    chip.post(7, period)
    chip.run(60, b)
    starts = []
    for byte in data:
        while not chip.post(0, byte):
            chip.run(4, b)
        starts.append(chip.c)
        chip.run(12 * period + 60, b)
    bench = []
    for since in starts:                    # the bench's decoder, per byte, as test_uart_tx runs it
        e = b.edges('uo0', since)
        bench.append(standard.decode_uart(e, period, e[0][0])[1] if e else None)
    return bench


def std_uart_rx(period, tid, data, faults=()):
    import standard
    from devices import UartSource
    chip, b, n = standard.boot('uart_rx', tid)
    chip.post(7, period)
    src = UartSource(3, period, data, 200 if not faults else 300)
    b.devs.append(src)
    b.devs += list(faults)
    got = []
    for _ in range(src.end + 300 if not faults else 1700):
        chip.cycle(b)
        v = chip.take(1)
        if v is not None:
            got.append(v)
    return got


def std_spi(cpol, cpha, half, tid, skew):
    import standard
    chip, b, dev, got, n, since = standard.spi_once(cpol, cpha, half, tid, skew)
    chip.run(4 * half + 40, b)
    return dev.got, got


def std_i2c(mode, word, tid=0, **kw):
    import standard
    from devices import I2cTarget
    dev = I2cTarget(**kw)
    chip, b, n, res, since = standard.i2c_run(mode, word, dev, tid)
    return res, dev.bytes


def std_ws(tid, byte):
    import standard
    chip, b, n = standard.boot('ws2812', tid)
    chip.run(40, b)
    chip.post(0, byte)
    for _ in range(20000):
        chip.cycle(b)
        if chip.take(1):
            break
    chip.run(5000, b)                       # the line idles past sigrok's 50 us reset before the capture ends
    return None


def std_ow(tid, present=True):
    import standard
    from devices import OneWireSlave
    chip, b, n = standard.boot('onewire', tid)
    dev = OneWireSlave(present=present)
    b.devs.append(dev)
    chip.run(40, b)
    chip.post(0, 0xCC)
    res = None
    for _ in range(200000):
        chip.cycle(b)
        res = chip.take(1)
        if res is not None:
            break
    chip.run(5000, b)                       # the time slot of the last bit ends inside the capture
    return res, dev.got


def std_cec_four():
    import standard
    r = standard.cec_four(4)
    r[0].run(5 * standard.MS, r[1])         # sigrok closes the last ACK bit after 4.1 ms of idle line
    return r[3]


def std_cec_alone():
    """cec_run(9, 0): no follower at 4, so the header is not acknowledged. The bench's host posts both blocks at
    once, and the program must take the second unsent. The run goes on past 7 bit periods and a start bit, the
    soonest the program could start another frame, to show that it starts none."""
    import standard
    chip, b, dev, res, n = standard.cec_run(9, 0)
    got = [res]
    for _ in range(int(21.5 * standard.MS)):
        chip.cycle(b)
        v = chip.take(1)
        if v is not None:
            got.append(v)
    chip.run(5 * standard.MS, b)
    return got, chip.full[0]


def std_cec_frames(frames, refuse=(), other=None, more=()):
    """bench/standard.py cec_frames: four threads at once, a follower at 4 on each line (and more). The tail lets
    sigrok close the last ACK bit (4.1 ms of idle line)."""
    import standard
    chip, b, nodes, ans, queue, n = standard.cec_frames(frames, refuse=refuse, other=other, more=more)
    return ans, [chip.full[t] for t in range(4)]


CEC_BIT = 120000                        # HDMI CEC's nominal data bit period, 2.4 ms, in cycles at 50 MHz
CEC_FREE7, CEC_FREE5 = 7 * CEC_BIT, 5 * CEC_BIT


def cec_free_time(chip, line, d, got, mine):
    """HDMI CEC 1.4, CEC 9.1, signal free time, measured on the record (the VCD's samples), not by a bench decoder.
    For each start bit sigrok's cec decoder found in a frame from initiator mine (the high nibble of its header):
    how long the line had been high before it fell (from the start of the record if it never fell before), and how
    long after the nominal end of the frame before it (the fall of sigrok's last ACK annotation before it, plus one
    bit period). Returns (start, line high, after, needed after) per start bit: 7 bit periods of high line always,
    and after a frame, 7 bit periods if it was the same initiator's and 5 if another's."""
    w = trace_of(chip).wave('io' if line.startswith('uio') else line[:-1], int(line[-1]))   # VCD name to record
    rises = [t for t, v in w.edges() if v == 1]
    first = chip.rec_t[0] if chip.rec_t else 0
    acks = sorted(a.cycle for a in d.of('cec', 'ack', 'nack'))
    out = []
    for k, st in enumerate(sorted(a.cycle for a in d.of('cec', 'st'))):
        if k >= len(got) or not got[k] or got[k][0][0] >> 4 != mine:
            continue
        before = [r for r in rises if r < st]
        prev = [a for a in acks if a < st]
        same = k > 0 and got[k - 1] and got[k - 1][0][0] >> 4 == mine
        out.append((st, st - (before[-1] if before else first), st - (prev[-1] + CEC_BIT) if prev else None,
                    CEC_FREE7 if same else CEC_FREE5))
    return out


def cec_check(b, ctx, line, want, free, mine=1, tag=''):
    """sigrok's frames on line against want; the signal free time of the frames from initiator mine goes into
    free, for cec_free_check."""
    got, errs, d = b.sigrok(ctx, cec(line), cec_frames, want, tag=tag)
    for st, high, after, need in cec_free_time(ctx.chip, line, d, got, mine):
        free.append(('%s%s' % (ctx.name, '_' + tag if tag else ''), st, high, after, need))
    return got


def cec_free_check(title, free, starts):
    bad = [x for x in free if x[2] < CEC_FREE7 or (x[3] is not None and x[3] < x[4])]
    ms = lambda c: None if c is None else round(c / 50000.0, 2)
    LOG.check('%s: signal free time on the record: each of the program\'s start bits after 7 bit periods (16.8 '
              'ms) of high line, and 7 after its own last frame or 5 after another initiator\'s' % title,
              not bad and len(free) == starts,
              '%d of %d start bits; line high at least %s ms, after the last frame at least %s ms' % (
                  len(free) - len(bad), starts, ms(min(x[2] for x in free)) if free else None,
                  ms(min(x[3] for x in free if x[3] is not None)) if any(x[3] is not None for x in free) else None)
              + ('; ' + ' | '.join('%s start %d: high %s ms, after %s ms' % (n, st, ms(h), ms(a))
                                   for n, st, h, a, _ in bad[:3]) if bad else ''))


def std_feed(name, msg, answers, tid=0):
    import standard
    chip, b, n = standard.boot(name, tid)
    return standard.feed(chip, b, msg, answers=answers)


def g_standard(runner, log):
    import binascii
    import random
    import standard
    import zlib
    log.group('standard/uart_tx.s', title='UART 8N1 transmit on uo0, bench/standard.py test_uart_tx')
    for period in (434, 5208, 12):
        b = Batch(runner, '%d cycles per bit, 4 threads' % period)
        for tid in range(4):
            ctx = b.run('std_uart_tx_%d_t%d' % (period, tid), std_uart_tx, period, tid)
            b.sigrok(ctx, uart('uo0', baud_of(period)), uart_bytes, [0x55, 0xA3], bench=ctx.value)
        b.close()

    log.group('standard/uart_rx.s', title='UART 8N1 receive on ui3, bench/standard.py test_uart_rx: the sender')
    data = [0x00, 0xFF, 0x5A, 0xC3]
    for period in (434, 50):
        b = Batch(runner, '%d cycles per bit, 4 threads' % period)
        for tid in range(4):
            ctx = b.run('std_uart_rx_%d_t%d' % (period, tid), std_uart_rx, period, tid, data)
            b.sigrok(ctx, uart('ui3', baud_of(period)), uart_bytes, data)
            if ctx.value != data:
                b.fail(ctx.name, 'firmware read %s' % short(ctx.value))
        b.close()
    from devices import Force
    b = Batch(runner, 'a 10-cycle glitch before a frame; a frame with its stop bit forced low')
    ctx = b.run('std_uart_rx_glitch', std_uart_rx, 100, 0, [0x41], faults=[Force(3, 100, 110, 0)])
    b.sigrok(ctx, uart('ui3', 500000), uart_tokens,
             lambda got, errs: (got == ['FE', 0x41], 'sigrok %s, wanted the glitch as a framing error, then 41'
                                % hexs(got)))
    ctx = b.run('std_uart_rx_badstop', std_uart_rx, 100, 0, [0x41], faults=[Force(3, 1190, 1300, 0)])
    b.sigrok(ctx, uart('ui3', 500000), uart_tokens,
             lambda got, errs: (got[:2] == [0x41, 'FE'], 'sigrok %s, wanted 41 with a framing error' % hexs(got)))
    b.close()

    log.group('standard/spi.s', title='SPI controller, SCK uo1, MOSI uo2, MISO ui4, CS uo5, bench/standard.py '
              'spi_once')
    for half in (25, 10, 9):
        b = Batch(runner, 'half period %d, modes 0 to 3 x 4 threads' % half)
        for mode in range(4):
            for tid in range(4):
                skew = (tid + mode) % 4
                ctx = b.run('std_spi_h%d_m%d_t%d' % (half, mode, tid), std_spi, mode >> 1, mode & 1, half, tid,
                            skew)
                b.sigrok(ctx, spi('uo1', 'uo2', 'ui4', 'uo5', mode), spi_transfers, [([0xD2], [0xB7])])
                if ctx.value != ([0xD2], 0xB7):
                    b.fail(ctx.name, 'target model %s, firmware read %s' % ctx.value)
        b.close()

    log.group('standard/i2c_write.s', title='I2C controller, write only, SDA io0, SCL io1, bench/standard.py i2c_run')
    w = [0xA0, 0x3C]
    for mode in ('Sm', 'Fm'):
        b = Batch(runner, '%s, 4 threads' % mode, 'events')
        for tid in range(4):
            ctx = b.run('std_i2c_%s_t%d' % (mode, tid), std_i2c, mode, 0xA03C, tid)
            b.sigrok(ctx, i2c('uio1', 'uio0'), i2c_events, i2c_expect([w], 0x50))
        b.close()
    b = Batch(runner, 'Sm, stretching at four points; NACK on the address and on the data', 'events')
    for k, st in enumerate(({0: 3000}, {7: 5000}, {8: 1234}, {12: 777, 17: 20000})):
        ctx = b.run('std_i2c_stretch%d' % k, std_i2c, 'Sm', 0xA03C, stretch=st)
        b.sigrok(ctx, i2c('uio1', 'uio0'), i2c_events, i2c_expect([w], 0x50))
    ctx = b.run('std_i2c_nack_addr', std_i2c, 'Sm', 0xA03C, ack=(False,))
    b.sigrok(ctx, i2c('uio1', 'uio0'), i2c_events, i2c_expect([w], 0x50, nack={0}))
    ctx = b.run('std_i2c_nack_data', std_i2c, 'Sm', 0xA03C, ack=(True, False))
    b.sigrok(ctx, i2c('uio1', 'uio0'), i2c_events, i2c_expect([w], 0x50, nack={1}))
    b.close()

    log.group('standard/ws2812.s', title='WS2812 on uo6, one byte, bench/standard.py test_ws2812')
    b = Batch(runner, '0xB2 on 4 threads', 'bits')
    for tid in range(4):
        ctx = b.run('std_ws_t%d' % tid, std_ws, tid, 0b10110010)
        b.sigrok(ctx, ws281x('uo6'), ws281x_frames, ([[1, 0, 1, 1, 0, 0, 1, 0]], []))
    b.close()

    log.group('standard/onewire.s', title='1-Wire controller on io2, bench/standard.py test_onewire')
    b = Batch(runner, 'reset, presence, 0xCC on 4 threads; no device', 'events')
    for tid in range(4):
        ctx = b.run('std_ow_t%d' % tid, std_ow, tid)
        b.sigrok(ctx, onewire('uio2'), onewire_events, onewire_expect([0xCC]))
    ctx = b.run('std_ow_absent', std_ow, 0, False)
    b.sigrok(ctx, onewire('uio2'), onewire_events, ['RP:0'])
    b.close()

    log.group('standard/jtag.s', title='JTAG controller, TCK uo1, TMS uo2, TDI uo5, TDO ui4, bench/standard.py '
              'jtag_once')
    ident, pattern = 0x4BA00477, 0xB3C5
    want = [('DR', 32, None, ident), ('IR', 4, 0xF, 0x1), ('DR', 16, pattern, (pattern << 1) & 0xFFFF)]
    for half in (25, 16):
        b = Batch(runner, 'half period %d, 4 threads: IDCODE, IR to BYPASS, a pattern through BYPASS' % half,
                  'scans')
        for tid in range(4):
            ctx = b.run('std_jtag_h%d_t%d' % (half, tid), standard.jtag_once, half, tid, ident, pattern)
            b.sigrok(ctx, jtag('uo1', 'uo2', 'uo5', 'ui4'), jtag_scans, jtag_match(want))
        b.close()

    log.group('standard/cec.s', title='HDMI CEC initiator, bench/standard.py cec_four, cec_run and cec_frames')
    free = []
    b = Batch(runner, 'four threads at once, each on its own pin io0 to io3, follower at 4 on each', 'frames')
    ctx = b.run('std_cec_four', std_cec_four)
    one = [[(0x14, 0, 'ACK'), (0x36, 1, 'ACK')]]
    for tid in range(4):
        cec_check(b, ctx, 'uio%d' % tid, one, free, tag='io%d' % tid)
    if ctx.value != [0] * 4:
        b.fail(ctx.name, 'the firmware answered %s' % short(ctx.value))
    b.close()
    b = Batch(runner, 'no follower at the destination: the header is not acknowledged, the frame\'s second block is '
              'taken unsent, and no other frame follows', 'frames')
    ctx = b.run('std_cec_alone', std_cec_alone)
    cec_check(b, ctx, 'uio3', [[(0x14, 0, 'NACK')]], free)
    if ctx.value != ([1], 0):
        b.fail(ctx.name, 'the firmware answered %s, MIN full %s' % ctx.value)
    b.close()
    b = Batch(runner, 'four threads: the follower refuses the second block of three, then a frame of two goes out '
              'whole', 'frames')
    a = [0x14 << 8 | 0x40, 0x36 << 8 | 0x40, 0x55 << 8 | 0xC0]
    ctx = b.run('std_cec_refused', std_cec_frames, [a, [0x14 << 8 | 0x40, 0x83 << 8 | 0xC0]], {(0, 1)})
    want = [[(0x14, 0, 'ACK'), (0x36, 0, 'NACK')], [(0x14, 0, 'ACK'), (0x83, 1, 'ACK')]]
    for tid in range(4):
        cec_check(b, ctx, 'uio%d' % tid, want, free, tag='io%d' % tid)
    if ctx.value != ([[1, 0]] * 4, [0] * 4):
        b.fail(ctx.name, 'the firmware answered %s, MIN full %s' % ctx.value)
    b.close()
    b = Batch(runner, 'four threads, followers at 4 and 5: a broadcast both accept; a broadcast 5 rejects in its second '
              'block, then a direct frame (sigrok inverts the ACK bit for a broadcast, as HDMI CEC 1.4 does)', 'frames')
    ctx = b.run('std_cec_bcast', std_cec_frames, [[0x1F << 8 | 0x40, 0x36 << 8 | 0xC0]], (), None, [(5, ())])
    for tid in range(4):
        cec_check(b, ctx, 'uio%d' % tid, [[(0x1F, 0, 'ACK'), (0x36, 1, 'ACK')]], free, tag='io%d' % tid)
    if ctx.value != ([[0]] * 4, [0] * 4):
        b.fail(ctx.name, 'the firmware answered %s, MIN full %s' % ctx.value)
    a = [0x1F << 8 | 0x40, 0x36 << 8 | 0x40, 0x55 << 8 | 0xC0]
    ctx = b.run('std_cec_bcast_rejected', std_cec_frames, [a, [0x14 << 8 | 0x40, 0x83 << 8 | 0xC0]], (), None,
                [(5, {(0, 1)})])
    want = [[(0x1F, 0, 'ACK'), (0x36, 0, 'NACK')], [(0x14, 0, 'ACK'), (0x83, 1, 'ACK')]]
    for tid in range(4):
        cec_check(b, ctx, 'uio%d' % tid, want, free, tag='io%d' % tid)
    if ctx.value != ([[1, 0]] * 4, [0] * 4):
        b.fail(ctx.name, 'the firmware answered %s, MIN full %s' % ctx.value)
    b.close()
    b = Batch(runner, 'four threads: another initiator\'s frame, from 3 to 5, starts 5 ms into the program\'s count',
              'frames')
    ctx = b.run('std_cec_other', std_cec_frames, [[0x14 << 8 | 0x40, 0x36 << 8 | 0xC0]], (), (5 * 50000, [(0x35, 1)]))
    want = [[(0x35, 1, 'NACK')], [(0x14, 0, 'ACK'), (0x36, 1, 'ACK')]]
    for tid in range(4):
        cec_check(b, ctx, 'uio%d' % tid, want, free, tag='io%d' % tid)
    if ctx.value != ([[0]] * 4, [0] * 4):
        b.fail(ctx.name, 'the firmware answered %s, MIN full %s' % ctx.value)
    b.close()
    cec_free_check('standard/cec.s', free, 4 + 1 + 8 + 4 + 4 + 8)

    log.group('standard/crc16.s', title='CRC-16/CCITT-FALSE: no sigrok decoder, checked against binascii.crc_hqx')
    LOG.row('standard/crc16.s').note = 'no decoder: binascii.crc_hqx'
    rng = random.Random(16)
    msgs = [b'123456789', bytes(rng.getrandbits(8) for _ in range(40)), b'\x00' * 8, b'\xff' * 8]
    crc_runs(runner, 'crc16', msgs, 1, lambda m: [binascii.crc_hqx(m, 0xFFFF)], 'binascii.crc_hqx(msg, 0xFFFF)')
    log.group('standard/crc8.s', title='CRC-8/MAXIM: no sigrok decoder, no standard library entry')
    LOG.row('standard/crc8.s').note = 'no decoder: catalogue check value 0xA1'
    crc_runs(runner, 'crc8', [b'123456789'], 1, lambda m: [0xA1], 'the catalogue\'s check value 0xA1')
    log.group('standard/crc32.s', title='CRC-32: no sigrok decoder, checked against zlib.crc32')
    LOG.row('standard/crc32.s').note = 'no decoder: zlib.crc32'
    crc_runs(runner, 'crc32', msgs, 2, lambda m: [zlib.crc32(m) & 0xFFFF, zlib.crc32(m) >> 16], 'zlib.crc32(msg)')


def crc_runs(runner, name, msgs, answers, want, how):
    ok, bad = 0, []
    for k, m in enumerate(msgs):
        for tid in range(4):
            ctx = runner.run(std_feed, name, m, answers, tid)
            LOG.row(LOG.progs[0]).scenarios += 1
            same = True
            if runner.rtl:
                same = [check.record(c) for c in ctx.sim_chips] == [check.record(c) for c in ctx.chips]
            good = ctx.value == want(m) and same
            LOG.outcome('rtl' if runner.rtl else 'sim', good)
            if runner.rtl:
                LOG.outcome('sim', good)
            ok += good
            if not good:
                bad.append('message %d thread %d: %s, wanted %s%s' % (k, tid, ctx.value, want(m),
                                                                       '' if same else ', RTL differs'))
    LOG.check('%d messages x 4 threads: the result equals %s%s' % (len(msgs), how,
                                                                  ', RTL and simulator equal' if runner.rtl else ''),
              not bad, '%d of %d' % (ok, 4 * len(msgs)) + ('; ' + ' | '.join(bad[:3]) if bad else ''))


def g_standard_pairs(runner, log):
    """standard/i2c.s against standard/i2c_target.s on another thread, and the shared-image scenarios."""
    import standard
    log.group('standard/i2c.s', 'standard/i2c_target.s',
              title='I2C controller (io0, io1) and target (io2, io3) on two threads, wired together, '
                    'bench/standard.py run')
    ops = [[0xA010, 0x5A00], [0xA110], [0xA120], [0xB010, 0x5A00]]
    ops2 = [[0xB010, 0x5A00], [0xA010, 0x5A00], [0xA110]]
    mem = {r: 0xEE for r in range(256)}
    mem[0x20] = 0x3C
    want = eeprom_expect([(0xA0, 0x10, 0x5A), (0xA1, 0x10, 0), (0xA1, 0x20, 0), (0xB0, 0x10, 0x5A)], mem)
    want2 = eeprom_expect([(0xB0, 0x10, 0x5A), (0xA0, 0x10, 0x5A), (0xA1, 0x10, 0)], mem)
    for name, cfg in (('100 kHz', (250, 210)), ('400 kHz', (45, 37))):
        b = Batch(runner, '%s: write, random read of it, random read of a stored byte, wrong address; then a wrong '
                  'address first' % name, 'events')
        ctx = b.run('std_i2c_pair_%s' % name.split()[0], std_i2c_pair, cfg, ops)
        b.sigrok(ctx, i2c('uio1', 'uio0', ('eeprom24xx', {}, {})), i2c_eeprom_events, want)
        ctx = b.run('std_i2c_pair_bad_%s' % name.split()[0], std_i2c_pair, cfg, ops2)
        b.sigrok(ctx, i2c('uio1', 'uio0', ('eeprom24xx', {}, {})), i2c_eeprom_events, want2)
        if [r[:1] for r in ctx.value] != [[1], [0], [0]] or ctx.value[2][1:] != [0x5A]:
            b.fail(ctx.name, 'the firmware answered %s' % ctx.value)
        b.close()

    log.group('standard/uart_tx.s', 'standard/uart_rx.s', 'standard/spi.s', 'standard/i2c_write.s',
              title='the four in one 128-word image, one thread each, bench/standard.py scenario')
    b = Batch(runner, 'UART TX, UART RX, SPI mode 0 and I2C on four threads at once', 'items')
    ctx = b.run('std_four', standard.scenario, ('tx', 'rx', 'spi', 'i2c'))
    b.sigrok(ctx, uart('uo0', 115200), uart_bytes, [0x55, 0xA3], tag='uart_tx', prog='standard/uart_tx.s')
    b.sigrok(ctx, uart('ui3', 500000), uart_bytes, [0x31, 0xC7, 0x05], tag='uart_rx', prog='standard/uart_rx.s')
    b.sigrok(ctx, spi('uo1', 'uo2', 'ui4', 'uo5', 0), spi_transfers, [([0xD2], [0x96]), ([0x3C], [0x96])],
             tag='spi', prog='standard/spi.s')
    b.sigrok(ctx, i2c('uio1', 'uio0'), i2c_events, i2c_expect([[0xA0, 0x3C], [0x7E, 0x81]], None),
             tag='i2c', prog='standard/i2c_write.s')
    b.close()

    log.group('standard/memstress.s', 'standard/uart_tx.s',
              title='a thread hammering memory next to the UART transmitter: no decoder for the memory load, '
                    'the UART decoded')
    LOG.row('standard/memstress.s').note = 'no decoder for itself; uart for its neighbour'
    b = Batch(runner, 'UART at 115200 next to ld/st on thread 3')
    ctx = b.run('std_memstress', std_memstress)
    b.sigrok(ctx, uart('uo0', 115200), uart_bytes, [0x55])
    b.close()


def std_i2c_pair(cfg, ops):
    import standard
    chip, env, res = standard.run(cfg, ops)
    chip.run(20000, env)                    # until the program has taken every word the host posted
    return res


def std_memstress():
    import standard
    from simple import Board, Chip
    words = standard.image()
    a = standard.assemble(standard.read('standard/memstress.s'), base=102, depth=128)
    words.update(a.words)
    chip, b = Chip(words, 128), Board()
    chip.start(0, standard.ORG['tx'])
    chip.start(3, 102)
    chip.post(7, 434)
    chip.run(300, b)
    chip.post(0, 0x55)
    chip.run(6000, b)
    return None


# ---------------------------------------------------------------------------------------------------------------
# trimmed/ and extra/: bench/trimmed.py, bench/extra.py, bench/i2c_eeprom.py

EEPROM = {0x10: 0xC3, 0x20: 0x3C}           # what the EEPROM models hold before a run


def eeprom_run(rel, ops, **kw):
    import i2c_eeprom
    res, dev, r, tr, bus = i2c_eeprom.run(rel, ops, **kw)
    return res


def eeprom_words(case, rel):
    """bench/i2c_eeprom.py after_nack (a wrong address, then a write and a read) or after_fault (SDA held low past
    the bus-free timeout under a write, then a write once it is let go): (ok, detail) of the bench's own check."""
    import i2c_eeprom
    return getattr(i2c_eeprom, case)(rel)


def g_eeprom_controller(runner, log, rel):
    """The host-driven I2C controllers against bench/i2c_eeprom.py's EEPROM: SDA io0, SCL io1."""
    W, RD, BAD = (0xA0, 0x10, 0x5A), (0xA1, 0x20, 0), (0xB0, 0x10, 0x5A)
    st = i2c('uio1', 'uio0', ('eeprom24xx', {}, {}))
    b = Batch(runner, '100 kHz: write, then two random reads with repeated START, 4 threads', 'events')
    for tid in range(4):
        State.thread = tid
        ops = [W, (0xA1, 0x10, 0), RD]
        ctx = b.run('%s_wrr_t%d' % (rel.split('/')[0], tid), eeprom_run, rel, ops)
        b.sigrok(ctx, st, i2c_eeprom_events, eeprom_expect(ops, EEPROM))
    State.thread = 0
    b.close()
    b = Batch(runner, '100 kHz: wrong address; data NACKed; 8 us stretch after every SCL fall; SDA stuck low; '
              'what follows a wrong address and a bus fault', 'events')
    ctx = b.run('%s_bad' % rel.split('/')[0], eeprom_run, rel, [BAD])
    want = eeprom_expect([BAD], EEPROM)
    b.sigrok(ctx, st, i2c_eeprom_events, want)
    ctx = b.run('%s_bad_then' % rel.split('/')[0], eeprom_words, 'after_nack', rel)
    b.sigrok(ctx, st, i2c_eeprom_events, eeprom_expect([BAD, W, RD], EEPROM))
    if not ctx.value[0]:
        b.fail(ctx.name, 'the firmware answered %s' % ctx.value[1])
    ctx = b.run('%s_fault_then' % rel.split('/')[0], eeprom_words, 'after_fault', rel)
    b.sigrok(ctx, st, i2c_eeprom_events, eeprom_expect([(0xA0, 0x11, 0xA5)], EEPROM))
    if not ctx.value[0]:
        b.fail(ctx.name, 'the firmware answered %s' % ctx.value[1])
    ctx = b.run('%s_nack_data' % rel.split('/')[0], eeprom_run, rel, [W], nack_data=True)
    b.sigrok(ctx, st, i2c_eeprom_events, (['S', 'AW:50', 'ACK', 'DW:10', 'ACK', 'DW:5A', 'NACK', 'P'], []))
    ctx = b.run('%s_stretch' % rel.split('/')[0], eeprom_run, rel, [RD], stretch=400)
    b.sigrok(ctx, st, i2c_eeprom_events, eeprom_expect([RD], EEPROM))

    def stuck(c, bus, dv, lvl):
        bus.ext_low |= 1
    ctx = b.run('%s_sda_stuck' % rel.split('/')[0], eeprom_run, rel, [W], hook=stuck)
    b.sigrok(ctx, st, i2c_eeprom_events, ([], []))
    b.close()
    b = Batch(runner, '400 kHz: write and random read', 'events')
    ops = [W, RD]
    ctx = b.run('%s_fast' % rel.split('/')[0], eeprom_run, rel, ops, fast=True)
    b.sigrok(ctx, st, i2c_eeprom_events, eeprom_expect(ops, EEPROM))
    b.close()


def trimmed_four(files, org, size, rx_cfg):
    import trimmed
    words = trimmed.image(files, org, size)
    return trimmed.scenario(('tx', 'rx', 'spi', 'i2c'), words, org, size, rx_cfg)[2:5]


def g_trimmed(runner, log):
    import trimmed
    log.group('trimmed/uart_tx.s', title='UART 8N1 transmit on uo0, bench/trimmed.py uart_tx_alone')
    for rel, per in (('trimmed/uart_tx.s', 434), ('trimmed/uart_tx.s', 13)):
        b = Batch(runner, '%d cycles per bit, 4 threads' % per)
        for tid in range(4):
            ctx = b.run('trim_uart_tx_%d_t%d' % (per, tid), trimmed.uart_tx_alone, rel, per, tid)
            b.sigrok(ctx, uart('uo0', baud_of(per)), uart_bytes, [0x55, 0xA3, 0x00, 0xFF])
        b.close()
    log.group('standard/uart_tx.s', title='UART 8N1 transmit, bench/trimmed.py uart_tx_alone at 13 cycles per bit')
    b = Batch(runner, '13 cycles per bit (3.85 Mbaud), 4 threads')
    for tid in range(4):
        ctx = b.run('trim_std_uart_tx_13_t%d' % tid, trimmed.uart_tx_alone, 'standard/uart_tx.s', 13, tid)
        b.sigrok(ctx, uart('uo0', baud_of(13)), uart_bytes, [0x55, 0xA3, 0x00, 0xFF])
    b.close()
    log.group('trimmed/uart_rx.s', title='UART 8N1 receive on ui3, bench/trimmed.py uart_rx_alone: the sender')
    for per in (434, 50):
        b = Batch(runner, '%d cycles per bit, 4 threads' % per)
        for tid in range(4):
            ctx = b.run('trim_uart_rx_%d_t%d' % (per, tid), trimmed.uart_rx_alone, 'trimmed/uart_rx.s', per, True, tid)
            b.sigrok(ctx, uart('ui3', baud_of(per)), uart_bytes, [0x00, 0xFF, 0x5A, 0xC3])
            if not ctx.value[0]:
                b.fail(ctx.name, 'the firmware read the bytes wrong')
        b.close()
    log.group('trimmed/i2c.s', title='I2C controller, trimmed, against bench/i2c_eeprom.py')
    g_eeprom_controller(runner, log, 'trimmed/i2c.s')
    for files, org, size, rx_cfg, progs, tag in (
            (trimmed.FILES, trimmed.ORG, 128, 2, ('trimmed/uart_tx.s', 'trimmed/uart_rx.s', 'standard/spi.s',
                                                  'trimmed/i2c.s'), '128'),
            (dict(tx='standard/uart_tx.s', rx='standard/uart_rx.s', spi='standard/spi.s', i2c='standard/i2c.s'),
             dict(tx=0, rx=15, spi=37, i2c=59), 512, 1,
             ('standard/uart_tx.s', 'standard/uart_rx.s', 'standard/spi.s', 'standard/i2c.s'), '512')):
        log.group(*progs, title='the four in one %d-word image, one thread each, bench/trimmed.py scenario' % size)
        b = Batch(runner, 'UART TX, UART RX, SPI mode 0 and I2C to the EEPROM at once', 'items')
        ctx = b.run('trim_four_%s' % tag, trimmed_four, files, org, size, rx_cfg)
        b.sigrok(ctx, uart('uo0', 115200), uart_bytes, [0x55, 0xA3], tag='uart_tx', prog=progs[0])
        b.sigrok(ctx, uart('ui3', 500000), uart_bytes, [0x31, 0xC7, 0x05], tag='uart_rx', prog=progs[1])
        b.sigrok(ctx, spi('uo1', 'uo2', 'ui4', 'uo5', 0), spi_transfers, [([0xD2], [0x96]), ([0x3C], [0x96])],
                 tag='spi', prog=progs[2])
        b.sigrok(ctx, i2c('uio1', 'uio0', ('eeprom24xx', {}, {})), i2c_eeprom_events,
                 eeprom_expect([(0xA0, 0x10, 0x5A), (0xA1, 0x20, 0)], EEPROM), tag='i2c', prog=progs[3])
        b.close()


def ex_lin(frames, bits, tail=60000):
    """extra.py lin_run, run on past the last header so that sigrok's lin decoder closes it (it reports a header
    at the next break, or after two idle character times)."""
    import extra
    r = extra.Run(extra.read('extra/lin.s'))
    e, t = [], 3000
    for p in frames:
        f, t = extra.lin_frame(p, bits, round(t))
        e += f
        t += 5 * bits
    st = [0, 1]
    out = []

    def w(c, uo, o, oe):
        while st[0] < len(e) and e[st[0]][0] <= c:
            st[1] = e[st[0]][1]
            st[0] += 1
        return (0xFF & ~(1 << 3)) | st[1] << 3, 0xFF
    while r.c < t + 4000 + tail:
        r.step(w)
        v = r.take()
        if v is not None:
            out.append(v)
    return out


def g_extra(runner, log):
    import extra
    log.group('extra/spi_target.s', title='SPI target, mode 0: CS ui3, SCK ui4, MOSI ui5, MISO uo2, '
              'bench/extra.py spi_target')
    data = [0xA5, 0x3C, 0xFF, 0x00, 0x81, 0x7E]
    want = [([x], [y]) for x, y in zip(data, [0] + data[:-1])]
    for half in (10, 25, 250):
        b = Batch(runner, 'half period %d, 6 bytes, 4 threads at 3 start phases each' % half)
        for tid in range(4):
            for ph in (tid, tid + 4, tid + 8):
                State.thread = tid
                ctx = b.run('ex_spi_target_h%d_t%d_p%d' % (half, tid, ph), extra.spi_target, half, ph, data)
                b.sigrok(ctx, spi('ui4', 'ui5', 'uo2', 'ui3', 0), spi_transfers, want)
                if ctx.value[0] != data:
                    b.fail(ctx.name, 'the firmware read %s' % short(ctx.value[0]))
        b.close()
    State.thread = 0

    log.group('extra/parallel.s', title='8-bit parallel capture: strobe ui4, data io0-7, bench/extra.py par_run')
    LOG.row('extra/parallel.s').note = 'parallel'
    data = [0xA5, 0x3C, 0xFF, 0x00, 0x81, 0x7E, 0x55, 0xAA]
    st = parallel('ui4', ['uio%d' % i for i in range(8)])
    for title, step, args in (('IEEE 1284 minimums, a byte every 75 cycles', 75, (-50, 24, -25)),
                              ('data good from 20 cycles before the strobe rise to the rise', 2000, (-20, 0, -1000)),
                              ('a byte every 28 cycles', 28, (-14, 13, -14))):
        b = Batch(runner, title + ', 4 threads (sigrok shows each byte at the next strobe edge: the last of a run '
                  'is not shown)')
        for tid in range(4):
            State.thread = tid
            rises = [400 + tid + step * i for i in range(len(data))]
            ctx = b.run('ex_parallel_%d_t%d' % (step, tid), extra.par_run,
                        extra.par_events(data, rises, *args), rises[-1] + 2000)
            b.sigrok(ctx, st, parallel_items, data[:-1])
            if ctx.value[0] != data:
                b.fail(ctx.name, 'the firmware captured %s' % short(ctx.value[0]))
        b.close()
    State.thread = 0

    log.group('extra/swd.s', title='SWD read of DPIDR: SWCLK uo1, SWDIO io0, bench/extra.py swd_run')
    b = Batch(runner, 'ACK OK, ACK WAIT, bad read parity, each on 4 threads', 'events')
    for mode, want in (('ok', ['RESET', 'R:IDCODE', 'ACK:OK', 'D:0x2ba01477']),
                       ('wait', ['RESET', 'R:IDCODE', 'ACK:WAIT']),
                       ('badpar', ['RESET', 'R:IDCODE', 'ACK:OK', 'D:0x2ba01477', 'PE:01'])):
        for tid in range(4):
            State.thread = tid
            ctx = b.run('ex_swd_%s_t%d' % (mode, tid), extra.swd_run, mode)
            b.sigrok(ctx, swd('uo1', 'uio0'), swd_events, want)
    State.thread = 0
    b.close()

    log.group('extra/i2c.s', title='I2C controller against bench/i2c_eeprom.py')
    g_eeprom_controller(runner, log, 'extra/i2c.s')

    log.group('extra/lin.s', title='LIN responder header on ui3: the commander model, bench/extra.py lin_run')
    ids = [0x00, 0x3C, 0x3D, 0x15, 0x2A, 0x3F, 0x01, 0x20]
    frames = [extra.lin_pid(x) for x in ids] + [extra.lin_pid(0x15) ^ 0x40, extra.lin_pid(0x2A) ^ 0x80]
    want = []
    for k, p in enumerate(frames):
        want += ['BRK', 'SYNC', 'ID:%02X/%s' % (p & 0x3F, 'ok' if k < len(ids) else 'bad')]
    reply = [extra.lin_pid(x) for x in ids] + [0xFF, 0xFF]
    for err, threads in ((-0.14, (0,)), (0.0, (0, 1, 2, 3)), (0.14, (3,))):
        b = Batch(runner, 'commander bit time %+d%% from 19200 baud: 8 headers, 2 with bad parity (sigrok at the '
                  'commander\'s rate), thread%s %s' % (round(err * 100), 's' if len(threads) > 1 else '',
                                                       ', '.join(map(str, threads))), 'events')
        for tid in threads:
            State.thread = tid
            ctx = b.run('ex_lin_%s%d_t%d' % ('m' if err < 0 else 'p', abs(round(err * 100)), tid), ex_lin, frames,
                        2604 * (1 + err))
            b.sigrok(ctx, lin_stack('ui3', CLK / (2604 * (1 + err))), lin_events, want)
            if ctx.value != reply:
                b.fail(ctx.name, 'the firmware answered %s' % hexs(ctx.value))
        State.thread = 0
        b.close()

    log.group('extra/nec_tx.s', title='NEC IR transmit on uo2, 38 kHz carrier, bench/extra.py nec_run')
    b = Batch(runner, 'address 0x59, command 0x16, threads 0 and 3', 'fields')
    want = ['Leader code', 'Address: 0x59', 'Address#: 0xA6', 'Command: 0x16', 'Command#: 0xE9']
    for tid in (0, 3):
        State.thread = tid
        ctx = b.run('ex_nec_t%d' % tid, extra.nec_run, 0x59, 0x16)
        b.sigrok(ctx, nec('uo2'), nec_events, want)
    State.thread = 0
    b.close()


# ---------------------------------------------------------------------------------------------------------------
# advanced/: bench/dmx.py, ps2.py, mdio.py, jtag_chain.py, swd_host.py, i2c_target.py, usb_*.py, can.py

def windows(chip, starts, back=2):
    """[(lo, hi)]: from just before each start to just before the next one, the last to the end of the run."""
    out = []
    for k, t in enumerate(starts):
        hi = starts[k + 1] - back if k + 1 < len(starts) else chip.c
        out.append((max(0, t - back), hi))
    return out


def dmx_by_packet(b, ctx, line, want, known_at=None):
    """sigrok's dmx512 0.5.3 goes back to its break search only after slot 512 (or a bad second stop bit), so a
    run with shorter packets is decoded one window per packet, each from just before its break. known_at(lo, hi),
    for a run that differs in a documented way, gives each window's known function."""
    sig, n = line[:-1], int(line[-1])
    brk = long_lows(ctx.chip, sig, n, 88 * CLK // 1000000)
    got = []
    for k, (lo, hi) in enumerate(windows(ctx.chip, brk)):
        g, _, _ = b.sigrok(ctx, dmx_stack(line), dmx_packets, want[k:k + 1] if k < len(want) else [], tag='p%d' % k,
                           lo=lo, hi=hi, known=known_at(lo, hi) if known_at else None)
        got += g
    if len(brk) != len(want):
        b.fail(ctx.name, '%d breaks on the line, %d packets wanted' % (len(brk), len(want)))
    if not known_at:
        b.cross(ctx.name, bench_dmx(ctx.chip, sig, n), got)
    return got


def dmx_88_missed(chip, line, lo, hi):
    """The one way sigrok 0.5.3's dmx512 misreads the bench's own receive timing. The window's break lasts exactly
    88 us on the record, 4400 cycles; sigrok wants more than 88 us, never leaves its break search, and so gives no
    break, no slot and no error in the whole window. Any other difference fails."""
    ed = trace_of(chip).wave(line[:-1], int(line[-1])).edges(lo, hi)
    lows = [nxt - t for (t, v), (nxt, _) in zip(ed, ed[1:]) if v == 0]

    def f(got, errs):
        if got == [] and not errs and lows[:1] == [88 * CLK // 1000000]:
            return DECODER['dmx_88']
    return f


def bench_dmx(chip, sig, n):
    import dmx
    frames, errs, m = dmx.dmx_decode(trace_of(chip).wave(sig, n))
    return [[f['start']] + f['slots'] for f in frames]


def dmx_tx(frames, thread=0, align=0, slow=0):
    import dmx
    r, img = dmx.tx_case(frames, thread, align, slow)
    return None


def dmx_rx(frames, first, count, marks=None, **kw):
    """marks: (seed, choices) for random marks between slots, drawn afresh on each call so that the simulator's
    run and the RTL's see the same line."""
    import dmx
    import random
    if marks:
        rr = random.Random(marks[0])
        kw['mbb'] = lambda: rr.choice(marks[1])
    w, r, img = dmx.rx_case(frames, first, count, **kw)
    return w


def g_dmx(runner, log):
    import random
    log.group('advanced/dmx_tx.s', title='DMX512 transmit on uo5, bench/dmx.py tx_case')
    rng = random.Random(7)                  # dmx.py main's draws, in its order
    uni = [0] + [rng.randrange(256) for _ in range(512)]
    b = Batch(runner, 'a full universe: start code and 512 slots', 'slots')
    ctx = b.run('dmx_tx_universe', dmx_tx, [uni])
    b.sigrok(ctx, dmx_stack('uo5'), dmx_packets, [uni], bench=bench_dmx(ctx.chip, 'uo', 5))
    b.close()
    short16 = [[0, 1, 2, 3, 4, 5], [0x17, 9, 8], [0] + list(range(16))]
    b = Batch(runner, '3 short packets, one with start code 0x17, 4 threads x 2 alignments', 'slots')
    for th in range(4):
        for al in (th, (th + 2) % 4):
            ctx = b.run('dmx_tx_short_t%d_a%d' % (th, al), dmx_tx, short16, th, al)
            dmx_by_packet(b, ctx, 'uo5', short16)
    b.close()
    short = [[0, 1, 2, 3, 4, 5], [0x17, 9, 8], [0] + list(range(64))]
    b = Batch(runner, 'a host that stalls 1.4 ms in the middle of a packet', 'slots')
    ctx = b.run('dmx_tx_stall', dmx_tx, short, slow=70000)
    dmx_by_packet(b, ctx, 'uo5', short)
    b.close()

    log.group('advanced/dmx_rx.s', title='DMX512 receive on ui4: the sender model, bench/dmx.py rx_case, with '
              'a 92 us break and 40 ns of mark between slots, which sigrok 0.5.3 needs')
    u = [0] + [rng.randrange(256) for _ in range(512)]
    b = Batch(runner, 'a full universe, windows 1..4, 509..512, 250..257', 'slots')
    for first, cnt in ((1, 4), (509, 4), (250, 8)):
        ctx = b.run('dmx_rx_universe_%d' % first, dmx_rx, [u], first, cnt, brk=4600, mbb=2.0)
        b.sigrok(ctx, dmx_stack('ui4'), dmx_packets, [u], bench=bench_dmx(ctx.chip, 'ui', 4))
        if ctx.value != u[first:first + cnt]:
            b.fail(ctx.name, 'the firmware read %s' % short(ctx.value))
    b.close()
    cases = [('MAB 8 us, the shortest', dict(mab=400)), ('long break 1 ms, MAB 100 us', dict(brk=50000, mab=5000)),
             ('sender +2%', dict(err=0.02)), ('sender -2% with a quarter bit of mark between slots', dict(err=-0.02,
                                                                                                           mbb=50.0)),
             ('marks between slots up to 1 ms', dict(marks=(11, (2.0, 2.0, 400.0, 2000.0, 50000.0))))]
    b = Batch(runner, '3 packets of 24 slots: ' + '; '.join(n for n, _ in cases), 'slots')
    for k, (name, kw) in enumerate(cases):
        f = [[0] + [rng.randrange(256) for _ in range(24)] for _ in range(3)]
        kw = dict(kw)
        kw.setdefault('brk', 4600)
        if 'marks' not in kw:
            kw.setdefault('mbb', 2.0)
        ctx = b.run('dmx_rx_case%d' % k, dmx_rx, f, 3, 4, **kw)
        dmx_by_packet(b, ctx, 'ui4', f)
        if ctx.value != sum((x[3:7] for x in f), []):
            b.fail(ctx.name, 'the firmware read %s' % short(ctx.value))
    f = [[0] + [1] * 10, [0x55] + [2] * 10, [0] + [3] * 10]
    ctx = b.run('dmx_rx_startcode', dmx_rx, f, 2, 2, brk=4600, mbb=2.0)
    dmx_by_packet(b, ctx, 'ui4', f)
    b.close()
    b = Batch(runner, '3 packets of 24 slots on threads 1, 2 and 3', 'slots')
    for tid in (1, 2, 3):
        f = [[0] + [rng.randrange(256) for _ in range(24)] for _ in range(3)]
        ctx = b.run('dmx_rx_t%d' % tid, dmx_rx, f, 3, 4, thread=tid, brk=4600, mbb=2.0)
        dmx_by_packet(b, ctx, 'ui4', f)
        if ctx.value != sum((x[3:7] for x in f), []):
            b.fail(ctx.name, 'the firmware read %s' % short(ctx.value))
    b.close()
    b = Batch(runner, 'the bench\'s own timing: an 88 us break, no mark between slots', 'slots')
    f = [[0] + [rng.randrange(256) for _ in range(24)] for _ in range(3)]
    ctx = b.run('dmx_rx_brk88', dmx_rx, f, 3, 4)
    dmx_by_packet(b, ctx, 'ui4', f, known_at=lambda lo, hi: dmx_88_missed(ctx.chip, 'ui4', lo, hi))
    if ctx.value != sum((x[3:7] for x in f), []):
        b.fail(ctx.name, 'the firmware read %s' % short(ctx.value))
    b.close()


def ps2_run(script, posts=(), thread=0, align=0, cycles=2000000, rise=100):
    """ps2.py case(), then the host inhibits (holds clock low 200 us, Chapweske), which gives sigrok the clock fall
    it needs after the last frame."""
    import ps2
    h = ps2.Ps2Host(script)
    r = ps2.Rig(devices=[h], pullups=(1 << ps2.CK) | (1 << ps2.DT), rise=rise)
    img = ps2.assemble(ps2.src('ps2_dev'), defines={'MIN': thread, 'MOUT': 5}, depth=128)
    r.load(img, {thread: 'start'})
    got = []

    def agent():
        for p in posts:
            if isinstance(p, tuple):
                yield p[0]
                yield from r.host.post(thread, p[1])
            else:
                yield from r.host.post(thread, p)
        while True:
            yield from r.host.take(5, got, tries=1)
    r.board.agent(agent())
    r.start(align)
    r.run(cycles)
    h.script = None
    h.lck = 1
    r.run(200 * ps2.US)
    h.lck = 0
    r.run(100 * ps2.US)
    return [w for _, w in got]


def ps2_device_frames(chip):
    """Device-to-host frames: bursts of 11 clock falls the chip makes, split where the clock rests longer than
    110 us (a PS/2 clock period is 60 to 100 us), with the chip pulling data low at the first (the start bit; in a
    host-to-device frame the host pulls it). Each frame's window runs to the next clock fall on the bus, whoever
    makes it."""
    tr = trace_of(chip)
    ck_chip = [t for t, v in tr.pull_low(3).edges() if v == 1]
    dt_chip = tr.pull_low(2)
    bus = [t for t, v in tr.wave('io', 3).edges() if v == 0]
    bursts, cur = [], []
    for t in ck_chip:
        if cur and t - cur[-1] > 110 * 50:
            bursts.append(cur)
            cur = []
        cur.append(t)
    if cur:
        bursts.append(cur)
    out = []
    for g in bursts:
        if len(g) == 11 and dt_chip.at(g[0]):
            nxt = [t for t in bus if t > g[-1]]
            out.append((g[0], nxt[0] if nxt else None))
    return out


def ps2_check(b, ctx, want):
    got = []
    for k, (t0, t12) in enumerate(ps2_device_frames(ctx.chip)):
        if t12 is None:
            b.fail(ctx.name, 'no clock fall after frame %d' % k)
            continue
        g, _, _ = b.sigrok(ctx, ps2('uio3', 'uio2'), ps2_words, [want[k]] if k < len(want) else [],
                           tag='f%d' % k, lo=t0 - 2, hi=t12 + 2)
        got += g
    if len(got) != len(want):
        b.fail(ctx.name, 'sigrok saw %d device frames, wanted %d' % (len(got), len(want)))


def g_ps2(runner, log):
    log.group('advanced/ps2_dev.s', title='PS/2 device, clock io3, data io2: sigrok 0.5.3 decodes device-to-host '
              'frames only, one window per frame')

    def idle(h):
        yield
    b = Batch(runner, 'the device sends 1C F0 1C', 'frames')
    ctx = b.run('ps2_1c_f0_1c', ps2_run, idle, [0x1C, 0xF0, 0x1C], cycles=300000)
    ps2_check(b, ctx, [(0x1C, True), (0xF0, True), (0x1C, True)])
    b.close()
    b = Batch(runner, '55 80 (parity bits 1 and 0), 4 threads x 2 alignments', 'frames')
    for th in range(4):
        for al in (th, (th + 2) % 4):
            ctx = b.run('ps2_55_80_t%d_a%d' % (th, al), ps2_run, idle, [0x55, 0x80], th, al, 220000)
            ps2_check(b, ctx, [(0x55, True), (0x80, True)])
    b.close()

    import ps2

    def cmds(*seq):
        def s(h):
            yield from h.wait(1000 * ps2.US)
            for c in seq:
                if isinstance(c, tuple):
                    yield from h.tx(c[0], flip_parity=True)
                else:
                    yield from h.tx(c)
                yield from h.wait(6000 * ps2.US)
        return s
    b = Batch(runner, 'the device\'s answers to host commands FF, F2, ED 02, EE F4 FE, and to bad parity', 'frames')
    for name, seq, cyc, want in (('ff', (0xFF,), 350000, [0xFA, 0xAA]), ('f2', (0xF2,), 400000, [0xFA, 0xAB, 0x83]),
                                 ('ed02', (0xED, 0x02), 650000, [0xFA, 0xFA]),
                                 ('ee_f4_fe', (0xEE, 0xF4, 0xFE), 1000000, [0xEE, 0xFA, 0xFA]),
                                 ('badpar', ((0x42,),), 300000, [0xFE])):
        ctx = b.run('ps2_cmd_%s' % name, ps2_run, cmds(*seq), cycles=cyc)
        ps2_check(b, ctx, [(x, True) for x in want])
    b.close()
    b = Batch(runner, 'slow bus, 10 us clock and data rise', 'frames')
    ctx = b.run('ps2_slow', ps2_run, idle, [0xA5, 0x5A], cycles=260000, rise=500)
    ps2_check(b, ctx, [(0xA5, True), (0x5A, True)])
    b.close()


def mdio_sta(half, ops, tco, thread=0, align=0, regs=None):
    import mdio
    r, phy, got, img = mdio.sta_case(half, ops, tco, thread, align, regs)
    return got


def mdio_phy(half, ops, regs, align=0, thread=0):
    import mdio
    r, st, img = mdio.phy_case(half, ops, regs, thread=thread, align=align)
    return st.got


def g_mdio(runner, log):
    import mdio
    log.group('advanced/mdio_sta.s', title='MDIO station: MDC uo1, MDIO io0, bench/mdio.py sta_case')
    ops = [(mdio.hdr(2, 0x11, 2),), (mdio.hdr(1, 0x11, 4), 0xA5C3), (mdio.hdr(2, 0x11, 4),), (mdio.hdr(2, 0x11, 3),)]
    regs = {2: 0x0141, 3: 0x0CC2}
    want = mdio_expect(ops, regs)
    b = Batch(runner, 'read, write, read back, read: half periods 20, 50, 250, PHY output 0 to 300 ns', 'frames')
    for half, tco in ((20, 15), (20, 0), (50, 15), (250, 15)):
        ctx = b.run('mdio_sta_h%d_tco%d' % (half, tco), mdio_sta, half, ops, tco, regs=regs)
        b.sigrok(ctx, mdio_stack('uo1', 'uio0'), mdio_frames, want, bench=bench_mdio(ctx.chip))
    b.close()
    b = Batch(runner, '1.25 MHz, 4 threads x 2 alignments', 'frames')
    for th in range(4):
        for al in (th, (th + 2) % 4):
            ctx = b.run('mdio_sta_t%d_a%d' % (th, al), mdio_sta, 20, ops, 15, th, al, regs=regs)
            b.sigrok(ctx, mdio_stack('uo1', 'uio0'), mdio_frames, want, bench=bench_mdio(ctx.chip))
    b.close()
    log.group('advanced/mdio_phy.s', title='MDIO PHY: MDC ui5 from the station model, MDIO io0, '
              'bench/mdio.py phy_case')
    regs = {2: 0x0141, 3: 0x0CC2, 31: 0xFFFF, 0: 0x8000}
    ops2 = [(mdio.hdr(2, 0x11, 2),), (mdio.hdr(1, 0x11, 5), 0x1234), (mdio.hdr(2, 0x11, 5),),
            (mdio.hdr(2, 0x11, 31),), (mdio.hdr(2, 0x11, 0),)]
    want = mdio_expect(ops2, regs)
    b = Batch(runner, 'half periods 100, 50, 30, 20, 2 alignments each, a station that drives garbage after its hold',
              'frames')
    for half in (100, 50, 30, 20):
        for al in (half % 4, (half + 2) % 4):
            ctx = b.run('mdio_phy_h%d_a%d' % (half, al), mdio_phy, half, ops2, regs, al)
            b.sigrok(ctx, mdio_stack('ui5', 'uio0'), mdio_frames, want)
    b.close()
    b = Batch(runner, 'half period 20 on threads 1, 2 and 3', 'frames')
    for tid in (1, 2, 3):
        ctx = b.run('mdio_phy_t%d' % tid, mdio_phy, 20, ops2, regs, tid, tid)
        b.sigrok(ctx, mdio_stack('ui5', 'uio0'), mdio_frames, want)
    b.close()


def jtag_chain_run(half, thread=0, align=0):
    import jtag_chain
    r, res, pat, img, taps = jtag_chain.case(half, thread, align)
    return pat


def jtag_chain_want(pat):
    """Two TAPs, IR 4 and 5 bits (1149.1: IR capture ends in 01), IDCODE 0x4BA00477 and 0x0BB11477, the second
    nearest TDO; BYPASS in both after the IR scan, so data comes out two bits late."""
    val = lambda b: sum(x << i for i, x in enumerate(b))
    m = lambda n: (1 << n) - 1
    return [('DR', 64, 0, 0x0BB11477 | 0x4BA00477 << 32), ('IR', 9, 0x1FF, 0b000100001),
            ('DR', 40, val(pat), (val(pat) << 2) & m(40)),
            ('DR', 20, val(pat[:20]), (val(pat[:18]) << 2) & m(20))]


def pause_extra_bit(want):
    """sigrok's view of the last scan, which goes through Pause-DR after 10 bits: one more bit after the first 10."""
    def f(got, errs):
        if len(got) != len(want) or got[:-1] != want[:-1]:
            return None
        k, n, tdi, tdo = got[-1]
        drop = lambda v: (v & 0x3FF) | (v >> 11) << 10
        if (k, n) == ('DR', 21) and (drop(tdi), drop(tdo)) == want[-1][2:]:
            return DECODER['jtag_pause']
    return f


def bench_jtag(chip):
    import jtag_chain
    tr = trace_of(chip)
    scans, errs, st, sh = jtag_chain.tap_decode(tr.wave('uo', 1), tr.wave('uo', 2), tr.wave('uo', 5),
                                                tr.wave('ui', 4))
    val = lambda bits: sum(x << i for i, x in enumerate(bits))
    return [('DR' if k == 'D' else 'IR', len(di), val(di), val(do)) for k, di, do in scans]


def g_jtag_chain(runner, log):
    log.group('advanced/jtag.s', title='JTAG scan engine against a two-TAP chain, bench/jtag_chain.py case')
    for title, runs in (('half periods 250, 25, 12, 10, 9', [(h, 0, 0) for h in (250, 25, 12, 10, 9)]),
                        ('half 12, 4 threads x 2 alignments', [(12, th, al) for th in range(4)
                                                                for al in (th, (th + 2) % 4)])):
        b = Batch(runner, title + ': IDCODEs, IR to BYPASS, 40 bits through BYPASS x2, a scan through Pause-DR',
                  'scans')
        for half, th, al in runs:
            ctx = b.run('jtag_chain_h%d_t%d_a%d' % (half, th, al), jtag_chain_run, half, th, al)
            want = jtag_chain_want(ctx.value)
            got, _, _ = b.sigrok(ctx, jtag('uo1', 'uo2', 'uo5', 'ui4'), jtag_scans, jtag_match(want),
                                 known=pause_extra_bit(want))
            b.cross(ctx.name, bench_jtag(ctx.chip), got,
                    known=lambda bench, got: pause_extra_bit(bench)(got, []))
        b.close()


def swd_name(kind, apdp, a):
    """The register names sigrok's swd decoder prints (ADIv5.2 tables 2-4 and 2-5; AP registers by address)."""
    if apdp:
        return '%s:%s AP%d' % ('R' if kind == 'r' else 'W', 'R' if kind == 'r' else 'W', a)
    if kind == 'r':
        return 'R:' + {0: 'IDCODE', 4: 'R CTRL/STAT', 8: 'RESEND', 12: 'RDBUFF'}[a]
    return 'W:' + {0: 'W ABORT', 4: 'W CTRL/STAT', 8: 'W SELECT', 12: 'W RDBUFF'}[a]


def swd_want(ops, results, waits=0):
    """Line reset, JTAG-to-SWD, line reset, then each operation with its ACK and data. results: the host's
    (status, value) per op from the stimulus (the target model's registers)."""
    out = ['RESET', 'JTAG->SWD', 'RESET']
    for op, (st, val) in zip(ops, results):
        req = swd_name(op[0], op[1], op[2])
        for _ in range(waits):
            out += [req, 'ACK:WAIT']
            waits = 0
        out += [req, 'ACK:OK', 'D:0x%08x' % (val if op[0] == 'r' else op[3])]
    return out


def bench_swd(chip):
    """bench/swd_host.py's swd_decode, in swd_events' tokens."""
    import swd_host
    tr = trace_of(chip)
    tx, errs = swd_host.swd_decode(tr.wave('uo', 1), tr.wave('io', 0), tr.wave('iooe', 0))
    acks = {1: 'OK', 2: 'WAIT', 4: 'FAULT', 7: 'NOREPLY'}
    out = []
    for t in tx:
        if t[0] == 'reset':
            out.append('RESET')
        elif t[0] == 'jtag2swd':
            out.append('JTAG->SWD')
        elif t[0] == 'ack':
            out += [swd_name('r' if t[3] else 'w', t[2], t[4]), 'ACK:' + acks.get(t[1], 'ERROR')]
        elif t[0] == 'r':
            out += [swd_name('r', t[1], t[2]), 'ACK:OK', 'D:0x%08x' % t[3]]
            if t[4]:
                p = bin(t[3]).count('1') & 1
                out.append('PE:%d%d' % (p, p ^ 1))
        else:
            out += [swd_name('w', t[1], t[2]), 'ACK:OK', 'D:0x%08x' % t[3]]
    return out


def swd_host_run(half, ops=None, inject=(), tco=3, thread=0, align=0):
    import swd_host
    r, t, got, tx, er, img = swd_host.case(half, ops or swd_host.OPS, inject, tco, thread, align)
    return got


def g_swd_host(runner, log):
    import swd_host
    log.group('advanced/swd.s', title='SWD host: SWCLK uo1, SWDIO io0, bench/swd_host.py case')
    want = swd_want(swd_host.OPS, swd_host.WANT)
    st = swd('uo1', 'uio0')
    b = Batch(runner, 'reset, JTAG-to-SWD, DPIDR, writes, posted AP reads: half 250, 25, 24; target clock-to-out '
              '0, 3, 15', 'events')
    for half, tco in ((250, 3), (25, 3), (24, 3), (25, 0), (25, 15)):
        ctx = b.run('swd_host_h%d_tco%d' % (half, tco), swd_host_run, half, tco=tco)
        b.sigrok(ctx, st, swd_events, want, bench=bench_swd(ctx.chip))
    b.close()
    b = Batch(runner, '1 MHz, 4 threads x 2 alignments', 'events')
    for th in range(4):
        for al in (th, (th + 2) % 4):
            ctx = b.run('swd_host_t%d_a%d' % (th, al), swd_host_run, 25, thread=th, align=al)
            b.sigrok(ctx, st, swd_events, want, bench=bench_swd(ctx.chip))
    b.close()
    b = Batch(runner, 'WAIT 3 times then OK; FAULT then OK; bad read parity then OK', 'events')
    one = [('r', 0, 0)]
    ctx = b.run('swd_host_wait3', swd_host_run, 25, one, [('wait', 3)])
    b.sigrok(ctx, st, swd_events, ['RESET', 'JTAG->SWD', 'RESET'] + ['R:IDCODE', 'ACK:WAIT'] * 3 +
             ['R:IDCODE', 'ACK:OK', 'D:0x2ba01477'])
    ctx = b.run('swd_host_fault', swd_host_run, 25, one * 2, ['fault'])
    b.sigrok(ctx, st, swd_events, ['RESET', 'JTAG->SWD', 'RESET', 'R:IDCODE', 'ACK:FAULT', 'R:IDCODE', 'ACK:OK',
                                   'D:0x2ba01477'])
    ctx = b.run('swd_host_parity', swd_host_run, 25, one * 2, ['parity'])
    b.sigrok(ctx, st, swd_events, ['RESET', 'JTAG->SWD', 'RESET', 'R:IDCODE', 'ACK:OK', 'D:0x2ba01477', 'PE:01',
                                   'R:IDCODE', 'ACK:OK', 'D:0x2ba01477'])
    b.close()


def i2c_tgt_run(mode, script, rise=0, thread=0, align=0, name='i2c_tgt', cycles=None):
    import i2c_target
    r, c, img = i2c_target.run(mode, script, rise, thread, align, name=name, cycles=cycles)
    return c.log


def g_i2c_target(runner, log):
    import i2c_target as T
    data = [0xA5, 0x3C, 0xFF, 0x00, 0x81]

    def s1(c):
        yield from T.write_read(c, 0x50, 4, data, len(data))
    # The controller model writes 5 bytes at 4, then reads them back with a repeated START: the target's memory
    # and its ACKs are the stimulus.
    want = (['S', 'AW:50', 'ACK', 'DW:04', 'ACK'] + sum((['DW:%02X' % x, 'ACK'] for x in data), []) + ['P'] +
            ['S', 'AW:50', 'ACK', 'DW:04', 'ACK', 'Sr', 'AR:50', 'ACK'] +
            sum((['DR:%02X' % x, 'ACK' if i < len(data) - 1 else 'NACK'] for i, x in enumerate(data)), []) + ['P'])
    st = i2c('uio3', 'uio2')
    log.group('advanced/i2c_tgt.s', title='I2C target, 32 bytes: SDA io2, SCL io3, bench/i2c_target.py run')
    b = Batch(runner, 'write 5 bytes, stop, random read with repeated START: Sm, SmH, Fm, FmH, with rise times',
              'events')
    for mode, rises in (('Sm', (0, 50)), ('SmH', (0,)), ('Fm', (0, 15)), ('FmH', (0, 15))):
        for rise in rises:
            ctx = b.run('i2c_tgt_%s_r%d' % (mode, rise), i2c_tgt_run, mode, s1, rise, cycles=3000000)
            b.sigrok(ctx, st, i2c_events, want)
    b.close()
    b = Batch(runner, 'Fm, 4 threads x 2 alignments', 'events')
    for th in range(4):
        for al in (th, (th + 2) % 4):
            ctx = b.run('i2c_tgt_Fm_t%d_a%d' % (th, al), i2c_tgt_run, 'Fm', s1, 10, th, al, cycles=3000000)
            b.sigrok(ctx, st, i2c_events, want)
    b.close()
    log.group('advanced/i2c_fp.s', title='I2C target, 1 MHz build, bench/i2c_target.py run')
    b = Batch(runner, 'Fast-mode Plus minimums Fp and FpH, rise 0 to 120 ns, 2 alignments; Fp on threads 1 to 3',
              'events')
    for mode in ('Fp', 'FpH'):
        for rise in (0, 3, 6):
            for al in (0, 2):
                ctx = b.run('i2c_fp_%s_r%d_a%d' % (mode, rise, al), i2c_tgt_run, mode, s1, rise, 0, al, 'i2c_fp',
                            500000)
                b.sigrok(ctx, st, i2c_events, want)
    for tid in (1, 2, 3):
        ctx = b.run('i2c_fp_t%d' % tid, i2c_tgt_run, 'Fp', s1, 3, tid, tid, 'i2c_fp', 500000)
        b.sigrok(ctx, st, i2c_events, want)
    b.close()


def bench_usb(chip, bit):
    import usb_wire as U
    tr = trace_of(chip)
    pk, errs = U.decode(tr.wave('io', 0), tr.wave('io', 1), bit=bit)
    return [usb_expect(p['bytes']) if p['bytes'] and p['bytes'][0] in USB_PID else 'bytes %s' % hexs(p['bytes'])
            for p in pk]


def usb_tx_run(packets, thread=0, align=0):
    import usb_tx
    r, img = usb_tx.case(packets, thread=thread, align=align)
    return None


def usb_rx_run(packets, **kw):
    import usb_rx
    w, r, img = usb_rx.case(packets, **kw)
    return w


def usb_dev_run(script, packet=None, align=0, run=None):
    import usb_dev
    r, h, w, img = usb_dev.case(script, packet=packet, align=align, run=run)
    return w


def g_usb(runner, log):
    import random
    import usb_rx
    import usb_wire as U
    st = usb_stack('uio0', 'uio1')
    log.group('advanced/usb_tx.s', title='USB low-speed transmit: D+ io0, D- io1, bench/usb_tx.py case')
    rng = random.Random(3)                  # usb_tx.py main's draws, in its order
    cases = [[U.PID['ACK']], U.data_packet('DATA1', [rng.randrange(256) for _ in range(8)]),
             U.data_packet('DATA0', [0xFF] * 8), U.data_packet('DATA0', [0] * 8), U.data_packet('DATA1', []),
             U.data_packet('DATA1', [1, 2, 3, 4, 5, 6, 7]), U.token('IN', 0x15, 1)]
    b = Batch(runner, 'ACK, DATA1 random, DATA0 all ones and all zeros, zero length, odd length, IN', 'packets')
    for k, p in enumerate(cases):
        ctx = b.run('usb_tx_%d' % k, usb_tx_run, [p])
        b.sigrok(ctx, st, usb_packets, [usb_expect(p)], bench=bench_usb(ctx.chip, 33))
    b.close()
    b = Batch(runner, 'stuffing-heavy DATA1, 4 threads x 2 alignments', 'packets')
    for th in range(4):
        for al in (th, (th + 2) % 4):
            p = U.data_packet('DATA1', [rng.choice((0xFF, 0xFF, 0x3F, 0x7E, 0xFC, rng.randrange(256)))
                                        for _ in range(8)])
            ctx = b.run('usb_tx_t%d_a%d' % (th, al), usb_tx_run, [p], th, al)
            b.sigrok(ctx, st, usb_packets, [usb_expect(p)], bench=bench_usb(ctx.chip, 33))
    b.close()

    log.group('advanced/usb_rx.s', title='USB low-speed receive: the sender model on io0 and io1, bench/usb_rx.py')
    b = Batch(runner, 'handshake, token, data at 1.5 Mb/s; random 6-packet runs; skew, rate error, jitter, gaps',
              'packets')
    ps = [[U.PID['ACK']], U.token('IN', 0x15, 1), U.data_packet('DATA1', [1, 2, 3, 4, 5, 6, 7, 8])]
    ctx = b.run('usb_rx_three', usb_rx_run, ps)
    b.sigrok(ctx, st, usb_packets, [usb_expect(p) for p in ps])
    for k, kw in enumerate((dict(), dict(align=2), dict(skew=3), dict(skew=8), dict(err=0.015), dict(err=-0.015),
                            dict(jitter=3), dict(gap=2.0))):
        rr = random.Random(k + 100)
        ps = usb_rx.mix(rr)
        ctx = b.run('usb_rx_mix%d' % k, usb_rx_run, ps, seed=k, **kw)
        b.sigrok(ctx, st, usb_packets, [usb_expect(p) for p in ps])
        if usb_rx.norm(ctx.value) != usb_rx.expect(ps):
            b.fail(ctx.name, 'the firmware read %s' % short(ctx.value))
    b.close()

    log.group('advanced/usb_dev.s', title='USB low-speed device link: the host model and the device on io0, io1, '
              'bench/usb_dev.py')
    rng = random.Random(9)
    payload = [rng.randrange(256) for _ in range(8)]
    ADDR = 0x15

    def s_setup(h):
        yield from h.wait(1500)
        yield from h.send(U.token('SETUP', ADDR, 0))
        yield from h.wait(3 * h.bit)
        yield from h.send(U.data_packet('DATA0', payload))
        yield from h.expect()

    def s_in_nak(h):
        yield from h.wait(1500)
        yield from h.send(U.token('IN', ADDR, 0))
        yield from h.expect()
    dpk = U.data_packet('DATA1', [0x12, 0x01, 0x10, 0x01, 0xFF, 0x00, 0xFF, 0x08])

    def s_in_data(h):
        yield from h.wait(4000)
        yield from h.send(U.token('IN', ADDR, 0))
        yield from h.expect()
        yield from h.send([U.PID['ACK']])
        yield from h.wait(1000)

    def s_other(h):
        yield from h.wait(1500)
        yield from h.send(U.token('IN', 0x16, 0))
        yield from h.expect(limit_bits=16)
        yield from h.wait(800)
        yield from h.send(U.token('OUT', 0x14, 0))
        yield from h.wait(3 * h.bit)
        yield from h.send(U.data_packet('DATA0', [1, 2]))
        yield from h.expect(limit_bits=16)
    bad = U.data_packet('DATA0', [1, 2, 3, 4])
    bad[3] ^= 1

    def s_bad(h):
        yield from h.wait(1500)
        yield from h.send(U.token('OUT', ADDR, 0))
        yield from h.wait(3 * h.bit)
        yield from h.send(bad)
        yield from h.expect(limit_bits=14)

    def s_seq(h):
        yield from h.wait(4000)
        for k in range(3):
            yield from h.send(U.token('SETUP', ADDR, 0))
            yield from h.wait(2.5 * h.bit)
            yield from h.send(U.data_packet('DATA0', [0xFF] * 8 if k == 1 else [k] * 8))
            yield from h.expect()
            yield from h.wait(3 * h.bit)
            yield from h.send(U.token('IN', ADDR, 0))
            yield from h.expect()
            yield from h.wait(3 * h.bit)
    E = usb_expect
    b = Batch(runner, 'SETUP and DATA0 then ACK; IN then NAK; IN then DATA1 and ACK; other addresses; a bad CRC',
              'packets')
    for name, script, packet, want in (
            ('setup', s_setup, None, [E(U.token('SETUP', ADDR, 0)), E(U.data_packet('DATA0', payload)), 'ACK']),
            ('in_nak', s_in_nak, None, [E(U.token('IN', ADDR, 0)), 'NAK']),
            ('in_data', s_in_data, dpk, [E(U.token('IN', ADDR, 0)), E(dpk), 'ACK']),
            ('other', s_other, None, [E(U.token('IN', 0x16, 0)), E(U.token('OUT', 0x14, 0)),
                                      E(U.data_packet('DATA0', [1, 2]))])):
        ctx = b.run('usb_dev_%s' % name, usb_dev_run, script, packet)
        b.sigrok(ctx, st, usb_packets, want, bench=bench_usb(ctx.chip, 33))
    ctx = b.run('usb_dev_bad_crc', usb_dev_run, s_bad)
    wb = [E(U.token('OUT', ADDR, 0)), 'DATA0 [ 01 02 02 04 ]']
    b.sigrok(ctx, st, usb_packets, lambda got, errs: (
        got == wb and len(errs) == 1 and errs[0].startswith('crc16-err'),
        'sigrok %s %s, wanted %s with a CRC16 error and no reply' % (got, errs, wb)))
    b.close()
    b = Batch(runner, 'three SETUP/IN rounds back to back, 4 alignments', 'packets')
    want = []
    for k in range(3):
        want += [E(U.token('SETUP', ADDR, 0)), E(U.data_packet('DATA0', [0xFF] * 8 if k == 1 else [k] * 8)), 'ACK',
                 E(U.token('IN', ADDR, 0)), 'NAK']
    for al in range(4):
        ctx = b.run('usb_dev_seq_a%d' % al, usb_dev_run, s_seq, align=al, run=60000)
        b.sigrok(ctx, st, usb_packets, want, bench=bench_usb(ctx.chip, 33))
    b.close()


# advanced/usb_enum.s: bench/usb_enum.py's host model and the device, with sigrok's usb_request on the transfers

def usb_req_stack(dp, dm):
    return usb_stack(dp, dm) + [('usb_request', {}, {})]


def usb_enum_items(d):
    """(packets, completed control transfers) as sigrok's usb_packet and usb_request print them. Errors: those of
    usb_packets(), and usb_request's ERR lines."""
    pk, errs = usb_packets(d)
    req = [a.text for a in sorted(d.of('usb_request'), key=lambda a: a.ss) if a.cls.startswith('request-setup')]
    errs = errs + ['%s %s at %d' % (a.cls, a.text, a.cycle) for a in d.of('usb_request', 'errors')]
    return (pk, req), errs


def ue_setup(addr, req, ep=0):
    return ['SETUP ADDR %d EP %d' % (addr, ep), usb_expect([0xC3] + list(req) + [0, 0])]


def ue_read(addr, req, desc, lose=(), cut=None):
    """A control read as the packets on the bus (USB 2.0 8.5.3): SETUP, its DATA0 and ACK; INs, each answered by
    the next piece of min(wLength, len(desc)) bytes, DATA1 first, and the host's ACK, the IN and data packet twice
    where the host lost its first ACK (8.6.4); then the status OUT, a zero-length DATA1 and the ACK. cut: the data
    packets after which a new SETUP comes, with no status stage."""
    out = ue_setup(addr, req) + ['ACK']
    n = min(req[6] | req[7] << 8, len(desc))
    tog = 0x4B
    for k, i in enumerate(range(0, n, 8)):
        if cut is not None and k == cut:
            return out
        pk = ['IN ADDR %d EP 0' % addr, usb_expect([tog] + list(desc[i:i + 8]) + [0, 0])]
        out += pk * (2 if k in lose else 1) + ['ACK']
        tog ^= 0x88
    return out + ['OUT ADDR %d EP 0' % addr, 'DATA1 [ ]', 'ACK']


def ue_stall(addr, req):
    """A request the device refuses (USB 2.0 9.2.7): SETUP, DATA0, ACK, and a STALL for the IN of its data stage,
    or of its status stage when it has none."""
    return ue_setup(addr, req) + ['ACK', 'IN ADDR %d EP 0' % addr, 'STALL']


def ue_nodata(addr, req, lose=0):
    """A request with no data stage: SETUP, DATA0, ACK; the status IN, a zero-length DATA1 (sent again after each
    lost ACK) and the host's ACK."""
    return ue_setup(addr, req) + ['ACK'] + ['IN ADDR %d EP 0' % addr, 'DATA1 [ ]'] * (lose + 1) + ['ACK']


def ue_dribbled(name, payload):
    """sigrok 0.5.3's summary of a host data packet with one dribble bit (DECODER['usb_dribble']): the payload, then
    the CRC16's first bit on the wire as one more byte, 00 or 01."""
    import usb_check_test as G
    bits = G.data(name, list(payload))
    return '%s [%s ]' % (name, ''.join(' %02X' % x for x in list(payload) + [bits[8 + 8 * len(payload)]]))


def ue_hosts(items):
    """items with each host data packet, the one after a SETUP or OUT token, marked as ('host', item)."""
    return [('host', x) if k and x.startswith('DATA') and items[k - 1].split()[0] in ('SETUP', 'OUT') else x
            for k, x in enumerate(items)]


def ue_drib_host(x):
    """A marked host data packet as sigrok reads it with one dribble bit; any other item as it is."""
    if not isinstance(x, tuple):
        return x
    name, rest = x[1].split(' ', 1)
    return ue_dribbled(name, [int(v, 16) for v in rest.strip('[] ').split()])


def ue_request(req, data):
    kind = 'SETUP in' if req[0] & 0x80 else 'SETUP out'
    return '%s: [%s ][%s ] : ACK' % (kind, ''.join(' %02X' % b for b in req), ''.join(' %02X' % b for b in data))


def bench_usb_enum(r):
    """The packets bench/usb_check.py found in the same record, in sigrok's summary form."""
    return [usb_expect(list(pk.octets)) if pk.octets and pk.octets[0] in USB_PID else 'bytes %s' % hexs(pk.octets)
            for pk in r.rep.packets]


def usb_enum_run(script, t_end, **kw):
    import usb_enum
    return usb_enum.run(script, t_end, **kw)


def g_usb_enum(runner, log):
    import usb_enum as U
    D = U.DESC
    log.group('advanced/usb_enum.s', title='USB low-speed device on endpoint 0, enumerated by bench/usb_enum.py\'s '
              'host model: D+ io0, D- io1')
    st = usb_req_stack('uio0', 'uio1')
    b = Batch(runner, 'power-up enumeration: GET_DESCRIPTOR at 0, SET_ADDRESS(9), GET_DESCRIPTOR at 9; 4 thread '
              'placements, alignments and sampling phases, the host 0.05% fast and slow', 'packets and transfers')
    want = (ue_read(0, U.GET_DEV(18), D) + ue_nodata(0, U.SET_ADDR(9)) + ue_read(9, U.GET_DEV(18), D),
            [ue_request(U.GET_DEV(18), D), ue_request(U.SET_ADDR(9), b''), ue_request(U.GET_DEV(18), D)])
    for k, (th, al, ph, kw) in enumerate((((0, 1, 2), 0, 0.0, {}), ((3, 0, 1), 3, 7.5, dict(period=U.BIT / 1.0005)),
                                          ((2, 1, 0), 2, 15.0, dict(period=U.BIT / 0.9995)),
                                          ((1, 2, 3), 1, 5.0, dict(gap_data=2.0, gap_hs=2.0, gap_tr=2.0)))):
        ctx = b.run('usb_enum_quick_%d' % k, usb_enum_run, U.quick, 12e6, threads=th, align=al, phase=ph, host_kw=kw)
        got, errs, d = b.sigrok(ctx, st, usb_enum_items, want)
        b.cross(ctx.name, bench_usb_enum(ctx.value), got[0])
        if U.verdict(ctx.value):
            b.fail(ctx.name, 'bench/usb_check.py: %s' % U.verdict(ctx.value))
    b.close()
    b = Batch(runner, 'enumeration with two 10 ms resets and keep-alives; a SETUP to the old address left unanswered',
              'packets and transfers')
    want = (ue_read(0, U.GET_DEV(64), D) + ue_nodata(0, U.SET_ADDR(5)) + ue_read(5, U.GET_DEV(18), D) +
            ue_setup(0, U.GET_DEV(8)),
            [ue_request(U.GET_DEV(64), D), ue_request(U.SET_ADDR(5), b''), ue_request(U.GET_DEV(18), D)])
    ctx = b.run('usb_enum_resets', usb_enum_run, U.enumerate_, 40e6)
    got, errs, d = b.sigrok(ctx, st, usb_enum_items, want)
    b.cross(ctx.name, bench_usb_enum(ctx.value), got[0])
    n_rst = len(d.of('usb_signalling', 'reset'))
    if n_rst != 2 or U.verdict(ctx.value):
        b.fail(ctx.name, 'usb_signalling resets %d (want 2); %s' % (n_rst, U.verdict(ctx.value)))
    b.close()
    # usb_request has no time-out after a data packet: after a lost ACK or a corrupted packet it prints ERR lines and
    # reports later transfers as BULK, so these runs are judged on usb_packet's packets alone
    b = Batch(runner, 'lost ACKs; faults (NAK, other addresses and endpoints, a corrupted SETUP data packet, '
              'corrupted SETUP, IN and OUT tokens, STALL); a SETUP and a reset in the middle of transfers', 'packets')
    want = ue_read(0, U.GET_DEV(18), D, lose=(1,)) + ue_nodata(0, U.SET_ADDR(6), lose=1) + \
        ue_read(6, U.GET_DEV(18), D, lose=(0, 2))
    ctx = b.run('usb_enum_lost', usb_enum_run, U.lost, 20e6)
    b.sigrok(ctx, usb_stack('uio0', 'uio1'), usb_packets, want, bench=bench_usb_enum(ctx.value))
    req = list(U.GET_DEV(18))
    want = (['IN ADDR 0 EP 0', 'NAK'] + ue_setup(3, req) + ['IN ADDR 3 EP 0'] + ue_setup(0, req, ep=1) +
            ['IN ADDR 0 EP 2'] + ue_setup(0, req) * 2 + ue_read(0, req, D)[:3] + ['IN ADDR 0 EP 0'] +
            ue_read(0, req, D)[3:-3] + ['IN ADDR 0 EP 0', 'NAK', 'OUT ADDR 0 EP 0', 'DATA1 [ ]', 'OUT ADDR 0 EP 0',
                                        'DATA1 [ ]', 'ACK'] +
            ue_setup(0, [0x80, 6, 0, 3, 0, 0, 9, 0]) + ['ACK', 'IN ADDR 0 EP 0', 'STALL', 'OUT ADDR 0 EP 0', 'DATA1 [ ]',
                                                         'STALL'] +
            ue_setup(0, U.SET_CONF(2)) + ['ACK', 'IN ADDR 0 EP 0', 'STALL'] + ue_read(0, req, D))
    ctx = b.run('usb_enum_faults', usb_enum_run, U.faults, 30e6)
    b.sigrok(ctx, usb_stack('uio0', 'uio1'), usb_packets, lambda got, errs: (
        got == want and len(errs) == 4 and errs[0].startswith('crc16-err') and
        all(e.startswith('crc5-err') for e in errs[1:]),
        'sigrok %s %s, wanted %s with a CRC16 error on the corrupted SETUP data and CRC5 errors on the corrupted SETUP, '
        'IN and OUT tokens' % (short(got), errs, short(want))), bench=bench_usb_enum(ctx.value))
    want = (ue_read(0, U.GET_DEV(64), D, cut=1) + ue_read(0, req, D) + ue_nodata(0, U.SET_ADDR(7)) +
            ue_read(7, req, D, cut=1) + ue_read(0, req, D) + ue_setup(7, U.GET_DEV(8)))
    ctx = b.run('usb_enum_interrupted', usb_enum_run, U.interrupted, 30e6)
    b.sigrok(ctx, usb_stack('uio0', 'uio1'), usb_packets, want, bench=bench_usb_enum(ctx.value))
    b.close()
    # the configuration descriptor (USB 2.0 9.4.3, 9.6.3, 9.6.5), the bytes the bench takes from the tables
    b = Batch(runner, 'GET_DESCRIPTOR(CONFIGURATION) with wLength 9, 255 and 18, around a SET_ADDRESS; '
              'SET_CONFIGURATION(1)', 'packets')
    want = (ue_read(0, U.GET_CONF(9), U.CONF[:9]) + ue_read(0, U.GET_CONF(255), U.CONF) + ue_nodata(0, U.SET_ADDR(3)) +
            ue_read(3, U.GET_CONF(18), U.CONF) + ue_nodata(3, U.SET_CONF(1)) + ue_read(3, req, D))
    ctx = b.run('usb_enum_conf', usb_enum_run, U.conf, 20e6)
    b.sigrok(ctx, usb_stack('uio0', 'uio1'), usb_packets, want, bench=bench_usb_enum(ctx.value))
    b.close()
    # the requests of USB 2.0 9.4 to the Configured state and back (bench/usb_enum.py's configure and requests): a
    # request error is a STALL in the next data stage or in the status stage (9.2.7)
    b = Batch(runner, 'to the Configured state and back: GET_CONFIGURATION, SET_CONFIGURATION(1), (0), (2) and (255); '
              '22 requests in the Address and the Configured state', 'packets')
    want = (ue_read(0, U.GET_DEV(64), D) + ue_nodata(0, U.SET_ADDR(4)) + ue_read(4, U.GET_DEV(18), D) +
            ue_read(4, U.GET_CONF(9), U.CONF[:9]) + ue_read(4, U.GET_CONF(18), U.CONF) + ue_read(4, U.GET_CFG, b'\x00') +
            ue_nodata(4, U.SET_CONF(1)) + ue_read(4, U.GET_CFG, b'\x01') + ue_nodata(4, U.SET_CONF(0)) +
            ue_read(4, U.GET_CFG, b'\x00') + ue_stall(4, U.SET_CONF(2)) + ue_stall(4, U.SET_CONF(255)) +
            ue_read(4, U.GET_CFG, b'\x00') + ue_nodata(4, U.SET_CONF(1)) + ue_read(4, U.GET_CFG, b'\x01'))
    ctx = b.run('usb_enum_configure', usb_enum_run, U.configure, 30e6)
    b.sigrok(ctx, usb_stack('uio0', 'uio1'), usb_packets, want, bench=bench_usb_enum(ctx.value))
    if U.verdict(ctx.value) or not U.good_configure(ctx.value):
        b.fail(ctx.name, 'bench: %s %s' % (U.verdict(ctx.value), ctx.value.value))
    want = ue_nodata(0, U.SET_ADDR(7))
    for k in (2, 3):
        if k == 3:
            want = want + ue_nodata(7, U.SET_CONF(1))
        for name, rq, *ans in U.REQUESTS:
            a = ans[k - 2]
            want = want + (ue_stall(7, rq) if a in (None, False) else ue_nodata(7, rq) if a is True else
                           ue_read(7, rq, a))
    want = want + ue_nodata(7, U.SET_CONF(1)) + ue_read(7, U.GET_CFG, b'\x01')
    ctx = b.run('usb_enum_requests', usb_enum_run, U.requests, 50e6, threads=(1, 0, 3), align=1, phase=5.0)
    b.sigrok(ctx, usb_stack('uio0', 'uio1'), usb_packets, want, bench=bench_usb_enum(ctx.value))
    if U.verdict(ctx.value) or (ctx.value.value or {}) != U.REQUESTS_WANT:
        b.fail(ctx.name, 'bench: %s %s' % (U.verdict(ctx.value), ctx.value.value))
    b.close()
    # bit-stuff errors from the host (USB 2.0 7.1.9): usb_signalling reports each one and drops the packet, and the
    # device must not answer it
    b = Batch(runner, 'bit-stuff errors from the host: a SETUP data packet with seven 1s, one with eight 1s, each '
              'followed by the same SETUP sent clean', 'packets')
    # usb_packet prints a broken packet cut at the error, its last two bytes taken as the CRC16, which then fails
    cut = 'DATA0 [ 80 06 00 01 00 ]'
    want = (['SETUP ADDR 0 EP 0', cut] + ue_setup(0, U.REQ7) + ['ACK'] + ['SETUP ADDR 0 EP 0', cut] +
            ue_read(0, U.REQ8, D))
    ctx = b.run('usb_enum_stuff_errors', usb_enum_run, U.stuff_errors, 16e6)
    b.sigrok(ctx, usb_stack('uio0', 'uio1'), usb_packets, lambda got, errs: (
        got == want and len(errs) == 4 and sum(e.startswith('Bit stuff error') for e in errs) == 2 and
        sum(e.startswith('crc16-err') for e in errs) == 2,
        'sigrok %s %s, wanted %s with a bit stuff error (and the cut packet\'s CRC16 error) on each broken SETUP '
        'data packet, and no handshake after either' % (short(got), errs, short(want))))
    v = ctx.value
    if (v.value or {}) != U.STUFF_WANT or v.health:
        b.fail(ctx.name, 'bench: %s %s' % ({k: x for k, x in (v.value or {}).items() if k != 'read8'}, v.health))
    b.close()
    # a dribble bit before the host's EOP (USB 2.0 7.1.9.1): sigrok reads the tokens and handshakes as sent, and each
    # dribbled data packet one bit long with a CRC16 error (DECODER['usb_dribble']), so the runs are judged by the
    # packets the device sends in answer, which are the clean runs' packets
    b = Batch(runner, 'one dribble bit before the host\'s EOP (USB 2.0 7.1.9.1), on one packet at a time and on every '
              'host packet of a power-up enumeration: the device answers as it does without it', 'packets')
    want = ([ue_setup(0, U.GET_DEV(18))[0], ue_dribbled('DATA0', U.GET_DEV(18)), 'ACK'] +
            ue_read(0, U.GET_DEV(18), D)[3:-3] + ['OUT ADDR 0 EP 0', 'DATA1 [ ]', 'ACK'] +
            ue_read(0, U.GET_DEV(18), D)[:-3] + ['OUT ADDR 0 EP 0', ue_dribbled('DATA1', []), 'ACK'] +
            ue_nodata(0, U.SET_ADDR(12)) + ue_read(12, U.GET_DEV(18), D))
    ctx = b.run('usb_enum_dribble', usb_enum_run, U.dribble, 20e6)
    b.sigrok(ctx, usb_stack('uio0', 'uio1'), usb_packets, lambda got, errs: (
        got == want and len(errs) == 2 and all(e.startswith('crc16-err') for e in errs),
        'sigrok %s %s, wanted %s with a CRC16 error on each of the 2 dribbled data packets (%s)' % (
            short(got), errs, short(want), DECODER['usb_dribble'])))
    if U.verdict(ctx.value) or (ctx.value.value or {}) != U.DRIBBLE_WANT:
        b.fail(ctx.name, 'bench: %s %s' % (U.verdict(ctx.value), ctx.value.value))
    want = [ue_drib_host(x) for x in ue_hosts(ue_read(0, U.GET_DEV(18), D) + ue_nodata(0, U.SET_ADDR(9)) +
                                              ue_read(9, U.GET_DEV(18), D))]
    for k, (th, al, ph) in enumerate((((1, 2, 3), 1, 2.5), ((3, 0, 1), 3, 7.5))):
        ctx = b.run('usb_enum_dribble_all_%d' % k, usb_enum_run, U.quick, 12e6, threads=th, align=al, phase=ph,
                    host_kw=dict(dribble=1))
        b.sigrok(ctx, usb_stack('uio0', 'uio1'), usb_packets, lambda got, errs: (
            got == want and len(errs) == 5 and all(e.startswith('crc16-err') for e in errs),
            'sigrok %s %s, wanted %s with a CRC16 error on each of the 5 host data packets (%s)' % (
                short(got), errs, short(want), DECODER['usb_dribble'])))
        if U.verdict(ctx.value) or not U.good_quick(ctx.value):
            b.fail(ctx.name, 'bench: %s %s' % (U.verdict(ctx.value), ctx.value.value))
    b.close()


def can_rx_run(frames, **kw):
    import can
    r, img, w, sched = can.rx_case(frames, **kw)
    return w


def can_tx_run(ident, data, nodes=None, **kw):
    """nodes: a function that makes the other nodes, called afresh on each run: they keep state."""
    import can
    r, img, st, got = can.tx_case(ident, data, nodes=nodes() if nodes else None, **kw)
    return st


def can_check(b, ctx, want, bit=100, err=0.0, tag=''):
    """sigrok from bus integration on, and bench/can_wire.py's decoder on the same line as a cross-check: id, data,
    ACK, and whether the CRC field is right (sigrok's field against the frame's CRC-15)."""
    import can_wire as C
    lo = bus_integrated(ctx.chip, 'ui', 6, bit)
    got, errs, d = b.sigrok(ctx, can_stack('ui6', round(CLK / (bit * (1 + err))), 75.0), can_frames, want, lo=lo,
                            tag=tag)
    fr = C.decode(trace_of(ctx.chip).wave('ui', 6), bit * (1 + err), lo=2000)
    bench = [(f['id'], f['data'], f['ack'], f['crc_ok']) for f in fr]
    mine = [(i, dd, a, c == can_expect(i, dd)[2]) for i, dd, c, a in got]
    b.cross(ctx.name, bench, mine)
    return got, errs, d


def g_can(runner, log):
    import can
    import can_wire as C
    log.group('advanced/can.s', title='CAN 2.0A node: TX uo5, RX ui6 (the bus through the transceiver model), '
              'bench/can.py; sigrok from bus integration on')
    frames = [(0x555, [0xAA]), (0x123, [1, 2, 3, 4, 5, 6, 7, 8]), (0x000, [0] * 8), (0x7EF, [0xFF] * 8), (0x2A5, [])]
    want = [can_expect(i, d) for i, d in frames]
    b = Batch(runner, 'receive 5 frames, all-zero and all-one stuffing: the sender model\'s frames and the chip\'s '
              'ACK', 'frames')
    ctx = b.run('can_rx5', can_rx_run, frames)
    can_check(b, ctx, want)
    b.close()
    b = Batch(runner, 'receive: 8 start phases; sender +-0.5, 1, 2%; transceiver loops 80 to 440 ns', 'frames')
    for al in range(8):
        ctx = b.run('can_rx_phase%d' % al, can_rx_run, frames[:3], align=al % 4, t_start=4000 + al)
        can_check(b, ctx, want[:3])
    for e in (0.005, -0.005, 0.01, -0.01, 0.02, -0.02):
        ctx = b.run('can_rx_err%s%d' % ('m' if e < 0 else 'p', abs(e * 1000)), can_rx_run, frames, err=e)
        can_check(b, ctx, want, err=e)
    for d in ((2, 2), (11, 11)):
        ctx = b.run('can_rx_loop%d' % (d[0] + d[1]), can_rx_run, frames, d1=d[0], d2=d[1])
        can_check(b, ctx, want)
    b.close()
    b = Batch(runner, 'receive a frame with a corrupted CRC: no ACK from the chip', 'frames')
    ctx = b.run('can_rx_badcrc', can_rx_run, frames[:3], flip=1)
    bits, crc = C.with_crc(*frames[1])
    w2 = list(want[:3])
    w2[1] = (frames[1][0], frames[1][1], crc ^ 4, False)
    can_check(b, ctx, w2)
    b.close()
    b = Batch(runner, 'transmit 6 frames, ACKed by another node; 4 alignments x 3 loop delays', 'frames')
    for ident, data in [(0x555, [0xAA]), (0x123, [1, 2, 3, 4, 5, 6, 7, 8]), (0x000, [0] * 8), (0x7EF, [0xFF] * 8),
                        (0x2A5, []), (0x0F0, [0xF0, 0x0F, 0xFF, 0x00])]:
        ctx = b.run('can_tx_%03x_%d' % (ident, len(data)), can_tx_run, ident, data)
        can_check(b, ctx, [can_expect(ident, data)])
        if ctx.value != [0]:
            b.fail(ctx.name, 'the firmware reported %s' % ctx.value)
    for al in range(4):
        for d in ((2, 2), (5, 5), (11, 11)):
            ctx = b.run('can_tx_a%d_loop%d' % (al, d[0] + d[1]), can_tx_run, 0x2F1, [0x5A, 0xFF, 0x00], align=al,
                        d1=d[0], d2=d[1])
            can_check(b, ctx, [can_expect(0x2F1, [0x5A, 0xFF, 0x00])])
    b.close()
    b = Batch(runner, 'transmit with nobody to ACK; arbitration lost and won', 'frames')
    ctx = b.run('can_tx_noack', can_tx_run, 0x123, [1, 2], acked=False)
    can_check(b, ctx, lambda got, errs: (got[:1] == [can_expect(0x123, [1, 2], ack=False)],
                                         'sigrok %s %s' % (short(got), short(errs))))
    mine, theirs = (0x246, [1, 2]), (0x244, [9])
    rb = C.frame_bits(*theirs)
    ctx = b.run('can_arb_lost', can_tx_run, *mine, nodes=lambda: [can.Rival(rb, 100.0), can.Acker([len(rb) - 9],
                                                                                                  100.0)], run=30000)
    can_check(b, ctx, [can_expect(*theirs)])
    mine2, theirs2 = (0x244, [7, 8]), (0x246, [9])
    b2 = C.frame_bits(*mine2)
    ctx = b.run('can_arb_won', can_tx_run, *mine2, nodes=lambda: [can.Rival(C.frame_bits(*theirs2), 100.0),
                                                               can.Acker([len(b2) - 9], 100.0)], run=30000)
    can_check(b, ctx, [can_expect(*mine2)])
    b.close()


# ---------------------------------------------------------------------------------------------------------------
# the shift units of section 5.9: test/test.py's UNIT_UART and UNIT_USB programs on a board like its own (a uio pin
# reads its own drive, or 1 through a pull-up)

def unit_programs():
    """The assembly sources of test/test.py, read as text: that file needs cocotb to import."""
    import ast
    path = os.path.join(check.ROOT, 'test', 'test.py')
    if not os.path.exists(path):
        return {}
    tree = ast.parse(open(path).read())
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and \
                isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            out[node.targets[0].id] = node.value.value
    return out


def unit_uart(src, bursts, bit=40):
    import protolib
    img = protolib.assemble(src, depth=512)
    r = protolib.Rig(depth=512, pullups=0xFF)
    r.load(img, {0: 'start'})
    seen = []

    def agent():
        yield 60
        yield from r.host.post(7, bit)
        for burst in bursts:
            for i, x in enumerate(burst):
                yield from r.host.post(0, x | (0x100 if i == len(burst) - 1 else 0))
            yield from r.host.take(4, seen)
            yield 4 * bit
    r.board.agent(agent())
    r.start()
    r.run(400000, stop=r.agents_done)
    r.run(20 * bit)
    return [w for _, w in seen]


def unit_usb(src, labels):
    import protolib
    img = protolib.assemble(src, depth=512)
    r = protolib.Rig(depth=512, pullups=0xFF)
    r.load(img, {0: 'start', 1: 'rx'})
    got = []

    def agent():
        yield 600
        for lab in labels:
            yield from r.host.post(0, img.labels[lab])
            for n in (4, 5, 6, 7):
                yield from r.host.take(n, got)
            yield 200
    r.board.agent(agent())
    r.start()
    r.run(400000, stop=r.agents_done)
    r.run(400)
    return img


def g_units(runner, log):
    progs = unit_programs()
    log.group('test/test.py', title='the shift units (ISA section 5.9): UNIT_UART and UNIT_USB of test/test.py')
    if 'UNIT_UART' not in progs or 'UNIT_USB' not in progs:
        LOG.check('test/test.py has UNIT_UART and UNIT_USB', False, 'not found')
        return
    bursts = [[0x55, 0xA3, 0x00, 0xFF], [0x81], [0x0F, 0xF0]]
    b = Batch(runner, 'UART 8N1 from thread 0\'s unit at 40 cycles per bit (1.25 Mbaud): on uo0, and on io0')
    ctx = b.run('unit_uart_uo0', unit_uart, progs['UNIT_UART'], bursts)
    b.sigrok(ctx, uart('uo0', CLK / 40), uart_bytes, sum(bursts, []))
    if any(w & 0x80 for w in ctx.value):
        b.fail(ctx.name, 'an underrun was reported: %s' % hexs(ctx.value))
    ctx = b.run('unit_uart_io0', unit_uart, progs['UNIT_UART'].replace('.equ TX uo0', '.equ TX io0'), bursts)
    b.sigrok(ctx, uart('uio0', CLK / 40), uart_bytes, sum(bursts, []))
    b.close()
    b = Batch(runner, 'USB low-speed packets from thread 0\'s unit (NRZI, stuffing, CRC-16 appended) on io4 and '
              'io5, the last with a wrong CRC on purpose', 'packets')
    labels = ('P1', 'P2', 'P3', 'P4', 'P5')
    ctx = b.run('unit_usb', unit_usb, progs['UNIT_USB'], labels)
    img = ctx.value
    want = []
    for lab in labels:
        a = img.labels[lab]
        pid, n = img.words[a] & 255, img.words[a + 1] & 0x7FFF
        data = b''.join(bytes((w & 255, w >> 8)) for w in (img.words[a + 2 + i] for i in range((n + 1) // 2)))[:n]
        want.append('%s [%s ]' % (USB_PID[pid], ''.join(' %02X' % x for x in data)))
    b.sigrok(ctx, usb_stack('uio4', 'uio5'), usb_packets, lambda got, errs: (
        got == want and len(errs) == 1 and errs[0].startswith('crc16-err'),
        'sigrok %s %s, wanted %s with one CRC16 error, on the last' % (got, errs, want)))
    b.close()


# ---------------------------------------------------------------------------------------------------------------
# basic/'s shared images: bench/basic.py conc_setup and conc_run, every program's bus decoded at once

def conc(names, rotate, depth):
    import basic
    pieces, used = basic.conc_setup(names, rotate)
    r, res, targets = basic.conc_run(pieces, list(names), depth)
    r.board.run(20000)                      # the line idles past the last WS2812 frame and 1-Wire slot
    return res


def g_basic_images(runner, log):
    import basic
    full = dict(tx='uart_tx', rx='uart_rx', spi='spi', i2c='i2c_write', ws='ws2812', ow='onewire', mem='memhog')
    for names, rotate, depth, tag in ((('tx', 'rx', 'spi', 'i2c'), 0, 128, '128-word image, UART RX'),
                                      (('tx', 'spi', 'i2c', 'ws'), 1, 128, '128-word image, WS2812'),
                                      (('tx', 'spi', 'i2c', 'ow'), 2, 128, '128-word image, 1-Wire'),
                                      (('tx', 'i2c', 'ow', 'mem'), 3, 512, '512 words with a memory hog')):
        log.group(*['basic/%s.s' % full[n] for n in names], title='%s, one thread each, bench/basic.py conc_run'
                  % tag)
        b = Batch(runner, 'every bus of the image at once', 'items')
        ctx = b.run('basic_image_%d' % rotate, conc, names, rotate, depth)
        # each bus counts for its own program, and for the memory hog that runs beside it
        P = lambda n: ('basic/%s.s' % full[n],) + (('basic/memhog.s',) if 'mem' in names else ())
        if 'tx' in names:
            b.sigrok(ctx, uart('uo0', 115200), uart_bytes, [0x4A, 0x53, 0x00, 0xFF], tag='uart_tx', prog=P('tx'))
        if 'rx' in names:
            b.sigrok(ctx, uart('ui3', 115200), uart_bytes, basic.RX_BYTES, tag='uart_rx', prog=P('rx'))
            if [w for _, w in ctx.value['rx']] != basic.RX_BYTES:
                b.fail(ctx.name, 'the firmware read %s' % short(ctx.value['rx']))
        if 'spi' in names:
            b.sigrok(ctx, spi('uo1', 'uo2', 'ui4', 'uo5', 3), spi_transfers,
                     [([1], [0x96]), ([2, 3], [0x69, 0x3C]), ([4], [0xC3]), ([5, 6], [0x11, 0x22])], tag='spi',
                     prog=P('spi'))
        if 'i2c' in names:
            b.sigrok(ctx, i2c('uio2', 'uio1'), i2c_events, i2c_expect([[0xA0, 0x10, 0x5A], [0xA0, 0x11, 0x5A]],
                                                                         0x50), tag='i2c', prog=P('i2c'))
        if 'ws' in names:
            fr = [[0x10 + k, 0x20, 0x30, 0x40, 0x50, 0x60] for k in range(4)]
            b.sigrok(ctx, ws281x('uo6'), ws281x_frames, ws281x_expect(fr), tag='ws2812', prog=P('ws'))
        if 'ow' in names:
            b.sigrok(ctx, onewire('uio4'), onewire_events, onewire_expect([0xCC, 0x44]), tag='onewire',
                     prog=P('ow'))
        b.close()
    LOG.row('basic/memhog.s').note = 'no decoder for itself; its neighbours decoded'
    log.group('standard/hdlc_tx.s', 'standard/manch_rx.s', 'standard/reflex.s', 'advanced/manch_rx.s',
              title='no sigrok decoder')
    for p, why in (('standard/hdlc_tx.s', 'no decoder: libsigrokdecode has no HDLC'),
                   ('standard/manch_rx.s', 'no decoder: no plain Manchester decoder'),
                   ('standard/reflex.s', 'no decoder: a reaction time, not a protocol'),
                   ('advanced/manch_rx.s', 'no decoder: no plain Manchester decoder')):
        LOG.row(p).note = why
    LOG.info('these four have no sigrok decoder; their benches stay their only check')


# ---------------------------------------------------------------------------------------------------------------
# teeth: broken copies of programs, made in memory from the source text as bench/basic.py check_bugs does, never
# written over the originals. sigrok must catch each one: its payload differs from the stimulus, or it reports an
# error.

class patched_src:
    """Has a bench module's src(name) give text for one program."""

    def __init__(self, module, name, text):
        self.m, self.name, self.text = module, name, text

    def __enter__(self):
        self.old = self.m.src
        self.m.src = lambda n: self.text if n == self.name else self.old(n)

    def __exit__(self, *a):
        self.m.src = self.old


def mutate(text, old, new):
    if old not in text:
        raise ValueError('not in the source: %r' % old)
    return text.replace(old, new, 1)


def g_teeth(runner, log):
    import basic
    import can
    import dmx
    import i2c_target as T
    import protolib
    import swd_host
    import usb_dev
    import usb_wire as U
    log.group('teeth', title='broken copies of programs, each of which sigrok must catch')
    found = []

    def tooth(name, what, fn, stack, extract, want, lo=lambda c: 0, hi=lambda c: None):
        try:
            ctx = runner.run(fn)
        except Exception as e:          # a copy that crashes its bench is not a catch by sigrok
            LOG.check('%s: %s' % (name, what), False, 'the bench crashed on it: %r' % e)
            LOG.outcome('rtl' if runner.rtl else 'sim', False)
            found.append((name, False))
            return
        chip = ctx.chip
        d = decode(runner.vcd(ctx, 'tooth_' + name, chip, lo(chip), hi(chip)), stack)
        got, errs = extract(d)
        caught = got != want or bool(errs) or bool(d.problems)
        said = ('errors %s' % short(errs[:3], 220)) if errs else ('decoded %s, the stimulus wants %s' % (
            short(got, 160), short(want, 160)))
        same = True
        if runner.rtl:
            same = [check.record(c) for c in ctx.sim_chips] == [check.record(c) for c in ctx.chips]
        LOG.check('%s: %s' % (name, what), caught and same, ('caught: ' if caught else 'NOT caught: ') + said +
                  ('' if same else '; the RTL differs from the simulator'))
        LOG.outcome('rtl' if runner.rtl else 'sim', caught and same)
        if runner.rtl:
            LOG.outcome('sim', caught)
        found.append((name, caught))

    t = basic.src('uart_tx')
    data = (0x55, 0xAA, 0x00, 0xFF, 0x31, 0x80)
    bad = mutate(t, 'recv  R2, MCFG      ; R2 = cycles per bit, sent by the host once',
                 'recv  R2, MCFG\n        addi  R2, 3')
    tooth('uart_6pct', 'basic/uart_tx.s with its bit 3 cycles long, 53 for 50: 6% slow at 1 Mbaud',
          lambda: basic.uart_tx_case(bad, 1_000_000, data=data), uart('uo0', 1_000_000), uart_bytes, list(data))

    short16 = [[0, 1, 2, 3, 4, 5], [0x17, 9, 8], [0] + list(range(16))]
    bad = mutate(dmx.src('dmx_tx'), 'li    R5, 400       ; two stop bits', 'li    R5, 200')

    def dmx_one():
        with patched_src(dmx, 'dmx_tx', bad):
            return dmx_tx(short16)
    tooth('dmx_stop', 'advanced/dmx_tx.s with one stop bit, where DMX512 has two', dmx_one, dmx_stack('uo5'),
          dmx_packets, short16[:1], hi=lambda c: long_lows(c, 'uo', 5, 4400)[1] - 2)

    frame = (0x123, [1, 2, 3, 4, 5, 6, 7, 8])
    for name, what, old, new in (
            ('can_crc', 'advanced/can.s sending with the CRC polynomial 0x4598 for 0x4599',
             'tx:     li    R7, 0x8B32', 'tx:     li    R7, 0x8B30'),
            ('can_stuff', 'advanced/can.s stuffing after six equal bits, not five',
             'jf    same\n        ldi   R4, 4', 'jf    same\n        ldi   R4, 5')):
        badc = mutate(can.src('can'), old, new)
        ident, dat = frame if name == 'can_crc' else (0x000, [0] * 8)

        def can_one(badc=badc, ident=ident, dat=dat):
            with patched_src(can, 'can', badc):
                return can_tx_run(ident, dat)
        tooth(name, what, can_one, can_stack('ui6', 500000, 75.0), can_frames, [can_expect(ident, dat)],
              lo=lambda c: bus_integrated(c, 'ui', 6, 100))

    progs = unit_programs()
    if 'UNIT_USB' in progs:
        badu = mutate(progs['UNIT_USB'], 'li    R0, 0x8005\n        scfg  R0, POLYHI     ; CRC-16',
                      'li    R0, 0x8004\n        scfg  R0, POLYHI')
        tooth('usb_crc16', 'test.py UNIT_USB with the send half\'s CRC polynomial 0x8004 for 0x8005',
              lambda: unit_usb(badu, ('P1', 'P2')), usb_stack('uio4', 'uio5'), usb_packets,
              ['DATA0 [ 00 01 02 03 ]', 'DATA1 [ FF FF FF 3F 7E 01 80 00 ]'])
    rng = __import__('random').Random(9)
    payload = [rng.randrange(256) for _ in range(8)]

    def s_setup(h):
        yield from h.wait(1500)
        yield from h.send(U.token('SETUP', 0x15, 0))
        yield from h.wait(3 * h.bit)
        yield from h.send(U.data_packet('DATA0', payload))
        yield from h.expect()
    badd = mutate(usb_dev.src('usb_dev'), 'HACK:   .data 0xD280', 'HACK:   .data 0xD2C0')

    def usb_sync():
        with patched_src(usb_dev, 'usb_dev', badd):
            return usb_dev_run(s_setup)
    tooth('usb_sync', 'advanced/usb_dev.s answering with SYNC 0xC0 for 0x80', usb_sync, usb_stack('uio0', 'uio1'),
          usb_packets, [usb_expect(U.token('SETUP', 0x15, 0)), usb_expect(U.data_packet('DATA0', payload)), 'ACK'])

    write = [0xA0, 0x10, 0x5A, 0xC3]
    bad = mutate(basic.src('i2c_write'), '        edge  SDA, 1, R4    ; STOP: SDA rises while SCL is high',
                 '        tick  R4')
    tooth('i2c_stop', 'basic/i2c_write.s without the STOP\'s SDA rise, two transactions',
          lambda: basic.i2c_case(bad, 'Sm', [write, write[:2]]), i2c('uio2', 'uio1'), i2c_events,
          i2c_expect([write, write[:2]], 0x50))
    data5 = [0xA5, 0x3C, 0xFF, 0x00, 0x81]

    def s1(c):
        yield from T.write_read(c, 0x50, 4, data5, len(data5))
    bad = mutate(T.src('i2c_tgt'), 'ackdata: until SCL, 1\n        shl8  R0, SDA, -\n        put   SDA, 0',
                 'ackdata: until SCL, 1\n        shl8  R0, SDA, -\n        put   SDA, 1')

    def i2c_ack():
        with patched_src(T, 'i2c_tgt', bad):
            return i2c_tgt_run('Fm', s1, 10, cycles=3000000)
    tooth('i2c_ack', 'advanced/i2c_tgt.s leaving SDA high in the ACK slot of a data byte', i2c_ack,
          i2c('uio3', 'uio2'), i2c_events,
          ['S', 'AW:50', 'ACK', 'DW:04', 'ACK'] + sum((['DW:%02X' % x, 'ACK'] for x in data5), []) + ['P'] +
          ['S', 'AW:50', 'ACK', 'DW:04', 'ACK', 'Sr', 'AR:50', 'ACK'] +
          sum((['DR:%02X' % x, 'ACK' if i < 4 else 'NACK'] for i, x in enumerate(data5)), []) + ['P'])

    import random
    # In a zero-delay record a line that changes in the very cycle of the sampling edge reads as its new value, so
    # a copy that moves MOSI on the sampling edge (bench/basic.py's own swapped-edge copy) decodes as if right;
    # sigrok's spi decoder has no setup check (the bench's decoder has). A copy that ignores CPHA, run against a
    # mode 1 target, shifts on the wrong edge, and that sigrok sees.
    bad = mutate(basic.src('spi'), '.if CPOL ^ CPHA', '.if CPOL')
    rr = random.Random(7 + 1)
    rep = [rr.getrandbits(8) for _ in range(4)]
    tooth('spi_mode', 'basic/spi.s ignoring CPHA, so mode 1 runs as mode 0, against a mode 1 target',
          lambda: basic.spi_case(bad, 1, 25), spi('uo1', 'uo2', 'ui4', 'uo5', 1), spi_transfers,
          [([0xA5], rep[:1]), ([0x3C, 0xFF, 0x00], rep[1:])])

    bad = mutate(swd_host.src('swd'), '        oe    IO, 0         ; turnaround: let go on this falling edge',
                 '        put   IO, 0')

    def swd_trn():
        with patched_src(swd_host, 'swd', bad):
            return swd_host_run(25, [('r', 0, 0)])
    tooth('swd_turnaround', 'advanced/swd.s holding SWDIO low through the turnaround instead of letting go',
          swd_trn, swd('uo1', 'uio0'), swd_events, ['RESET', 'JTAG->SWD', 'RESET', 'R:IDCODE', 'ACK:OK',
                                                    'D:0x2ba01477'])

    bad = mutate(basic.src('onewire'), '.equ TRSTL 24500', '.equ TRSTL 20000')
    tooth('onewire_reset', 'basic/onewire.s with a reset low of 400 us, under the 480 us minimum',
          lambda: basic.ow_case(bad, [0xA5]), onewire('uio4'), onewire_events, onewire_expect([0xA5]))
    import bypass
    data = [0x00, 0xFF, 0x81, 0x55, 0x0F]
    bad = mutate(bypass.src('uart_bypass'), '        ldi   R4, 7\n', '        ldi   R4, 7\n        addi  R2, 4\n')
    tooth('bypass_bits', 'advanced/uart_bypass.s sending the new byte at 20 cycles per bit on a line of 16',
          lambda: bypass.case(16, [(2, 0x7E, data, 41, ())], 0, 1, text=bad, watch=False),
          uart('uo4', CLK / 16), uart_bytes, [0x00, 0xFF, 0x7E, 0x55, 0x0F], lo=lambda c: 300)
    LOG.info('teeth: %d of %d caught' % (sum(c for _, c in found), len(found)))


# ---------------------------------------------------------------------------------------------------------------
# advanced/uart_bypass.s: bench/bypass.py's case, ui4 decoded as sent and uo4 with the one byte replaced

def g_bypass(runner, log):
    import bypass
    import random
    log.group('advanced/uart_bypass.s', title='a UART line on the bypass lane of uo4 with one byte replaced in flight, '
              'bench/bypass.py case: sigrok reads ui4 as the sender sent it, and uo4 with the chosen frame\'s byte '
              'replaced')
    rng = random.Random(7)

    def stream(n, kind):
        data = [rng.randrange(256) for _ in range(n)]
        if kind == 'frame':
            k = rng.randrange(n)
            return data, k, k
        k = rng.randrange(1, n)
        data[k - 1] = rng.choice([v for v in range(256) if v not in data[:k - 1]])
        return data, k, bypass.BYTE | data[k - 1]

    def both(b, ctx, bit, data, shown, tag=''):
        res = ctx.value
        lo = min(st[0] for st, _, _, _ in res.streams) - 3 * bit
        tr = trace_of(ctx.chip)
        for pin, want in (('ui4', data), ('uo4', shown)):
            bench, _ = rig_uart_decode(tr.wave(pin[:2], 4), CLK / bit)
            b.sigrok(ctx, uart(pin, CLK / bit), uart_bytes, want, bench=bench, tag=pin + tag, lo=lo)

    for bit, threads in ((16, range(4)), (50, range(4)), (434, (1, 2))):
        b = Batch(runner, '%d cycles per bit (%d baud), a frame rule and a byte rule on %d threads, 6 abutting frames'
                  % (bit, round(CLK / bit), len(threads)))
        for th in threads:
            for kind in ('frame', 'byte'):
                data, k, rule = stream(6, kind)
                new = bypass.other(rng, data[k])
                ctx = b.run('bypass_%d_t%d_%s' % (bit, th, kind), bypass.case, bit, [(rule, new, data, 40 + th, ())],
                            th, th, watch=False)
                both(b, ctx, bit, data, [new if i == k else v for i, v in enumerate(data)])
                if [v for _, v in ctx.value.outs] != [data[k]]:
                    b.fail(ctx.name, 'MOUT %s, the replaced frame brought in %#x' % (ctx.value.outs, data[k]))
        b.close()

    b = Batch(runner, '50 cycles per bit: no rule, so uo4 is ui4; two rules in turn, frames with gaps')
    data = [rng.randrange(256) for _ in range(6)]
    ctx = b.run('bypass_norule', bypass.case, 50, [(None, 0, data, 40, ())], 3, 1, watch=False)
    both(b, ctx, 50, data, data)
    s1, k1, r1 = stream(6, 'frame')
    s2, k2, r2 = stream(6, 'byte')
    n1, n2 = bypass.other(rng, s1[k1]), bypass.other(rng, s2[k2])
    ctx = b.run('bypass_two', bypass.case, 50, [(r1, n1, s1, 40, ()), (r2, n2, s2, 43, (0, 13, 0, 50, 7))], 1, 3,
                watch=False)
    both(b, ctx, 50, s1 + s2, [n1 if i == k1 else v for i, v in enumerate(s1)] +
         [n2 if i == k2 else v for i, v in enumerate(s2)])
    b.close()


def g_spi_unit(runner, log):
    import random
    import spi_unit as SU
    log.group('advanced/spi_unit.s', title='SPI target on the shift unit: CS ui3, SCK ui4, MOSI ui5, MISO uo2, '
              'bench/spi_unit.py against its PL022-style controller')
    for mode, half, nbits, nframes, rcnt, gap, tedge, title in (
            (0, 8, 8, 6, 8, None, 1, 'mode 0 (SPH 0): 6 bytes, each a frame, CS high one SCK period between them, '
             'half period 8'),
            (3, 4, 64, 3, 64, 100, 1, 'mode 3 (SPH 1): 3 transfers of 8 bytes with CS held low, half period 4'),
            (0, 3, 8, 16, 0, None, 1, 'mode 0, one endless reception: 16 bytes, CS pulsed one period, half period 3'),
            (3, 2, 8, 16, 0, None, 0, 'mode 3, TEDGE 0, one endless reception: 16 bytes at half period 2')):
        b = Batch(runner, title + ', 4 threads')
        for tid in range(4):
            rng = random.Random(100 + 10 * mode + tid)
            table = SU.table_words(rng)
            frames = SU.rand_frames(rng, nframes, nbits)
            ctx = b.run('spi_unit_m%d_h%g_r%d_t%d' % (mode, half, rcnt, tid), SU.run, mode, half, frames, table,
                        rcnt, 0, tedge, tid=tid, align=tid, gap=gap, phase=0.25 * tid)
            tb = SU.bits_of(table)
            if rcnt:
                want = [(SU.to_bytes(f), SU.to_bytes(tb[:len(f)])) for f in frames]
            else:
                want = [(SU.to_bytes(f), SU.to_bytes(tb[8 * k:8 * k + len(f)])) for k, f in enumerate(frames)]
            b.sigrok(ctx, spi('ui4', 'ui5', 'uo2', 'ui3', mode), spi_transfers, want)
            e = SU.judge(ctx.value, frames, rcnt, 0, table)
            if e:
                b.fail(ctx.name, e[0])
        b.close()



def can_unit_run(nodes, sends=(), **kw):
    """nodes: a function that makes the other nodes afresh on each run (they keep state)."""
    import can_unit as CU
    r, img, got, bus = CU.run(nodes(), sends=sends, **kw)
    return CU.parse(got)


def can_rtr_expect(ident, dlc):
    """A remote frame: RTR 1, no data field, the DLC of the data frame asked for (Bosch CAN 2.0 part A, remote
    frame). The CRC field is computed here from the frame's bits."""
    bits = [0] + [(ident >> (10 - i)) & 1 for i in range(11)] + [1, 0, 0] + [(dlc >> (3 - i)) & 1 for i in range(4)]
    return (ident, [], crc15(bits), True)


def g_can_unit(runner, log):
    import can as K
    import can_unit as CU
    import can_wire as C
    log.group('advanced/can_unit.s', title='CAN 2.0A node on the shift unit: TXD io0 (open drain), RXD ui6 (the bus '
              'through the transceiver model), bench/can_unit.py; sigrok from bus integration on')
    F = CU.FRAMES
    b = Batch(runner, 'receive 6 frames from the reference sender, all-zero and all-one stuffing: the chip ACKs each, '
              'on 4 threads', 'frames')
    s0, t0 = CU.sender(F)
    for tid in range(4):
        ctx = b.run('can_unit_rx6_t%d' % tid, can_unit_run, lambda: [CU.sender(F)[0]], cycles=t0 + 3000, thread=tid,
                    align=tid)
        can_check(b, ctx, [can_expect(i, d) for i, d in F])
        if ctx.value != [CU.want_rx(i, d) for i, d in F]:
            b.fail(ctx.name, 'the firmware reported %s' % short(ctx.value))
    b.close()
    b = Batch(runner, 'receive: back to back at the shortest interframe space, at 500 kbit/s and 1 Mbit/s, data and '
              'DLC 0; frames whose CRC sequence a stuff bit follows', 'frames')
    dl0 = [(0x7EF, []), (0x000, []), (0x555, []), (0x2A5, []), (0x123, [])]
    for name, frames, bit in (('b2b', F, 100), ('b2b_1m', F[:4], 50), ('dlc0_1m', dl0, 50),
                              ('crctail', [(i, d) for i, d, _ in CU.crc_tail_stuffed()], 100)):
        s1, t1 = CU.sender(frames, gap=3 if name != 'crctail' else 20, b=bit)
        ctx = b.run('can_unit_rx_' + name, can_unit_run, lambda frames=frames, name=name, bit=bit:
                    [CU.sender(frames, gap=3 if name != 'crctail' else 20, b=bit)[0]], cycles=t1 + 3000, b=bit)
        can_check(b, ctx, [can_expect(i, d) for i, d in frames], bit=bit)
        if ctx.value != [CU.want_rx(i, d) for i, d in frames]:
            b.fail(ctx.name, 'the firmware reported %s' % short(ctx.value))
    b.close()
    # remote frames with DLC 0 only: sigrok's can decoder 0.5.3 reads DLC x 8 data bits whatever RTR is (its pd.py
    # sets last_databit from the DLC alone), so it misreads a remote frame with a DLC above 0. bench/can_unit.py
    # checks DLC 3 and 8 on its own.
    b = Batch(runner, 'receive remote frames (DLC 0) and a frame with a corrupted CRC: ACKs, and none for the bad CRC',
              'frames')
    rtr = [(0x2A5, 0), (0x111, 0), (0x7EF, 0)]
    sched, t = [], 4000
    for ident, dlc in rtr:
        bits = C.unstuffed(ident, [], 1)
        bits[15:19] = [(dlc >> (3 - i)) & 1 for i in range(4)]
        c = crc15(bits)
        st = C.stuff(bits + [(c >> (14 - i)) & 1 for i in range(15)]) + [1] * 10
        sched.append((t, st))
        t += len(st) * 100 + 2000
    ctx = b.run('can_unit_rtr', can_unit_run, lambda: [K.Sender(list(sched), 100.0)], cycles=t + 3000)
    lo = bus_integrated(ctx.chip, 'ui', 6, 100)
    b.sigrok(ctx, can_stack('ui6', CLK // 100, 75.0), can_frames, [can_rtr_expect(i, d) for i, d in rtr], lo=lo)
    s2, t2 = CU.sender(F[:3], flip=1)
    ctx = b.run('can_unit_badcrc', can_unit_run, lambda: [CU.sender(F[:3], flip=1)[0]], cycles=t2 + 3000)
    bits, crc = C.with_crc(*F[1])
    w2 = [can_expect(i, d) for i, d in F[:3]]
    w2[1] = (F[1][0], F[1][1], crc ^ 4, False)
    # the chip's error flag after the ACK delimiter breaks that frame's EOF: sigrok warns there, and only there
    can_check(b, ctx, lambda got, errs: (got[:3] == w2 and all('rame' in e or 'EOF' in e or 'eof' in e for e in errs),
                                         'sigrok %s %s' % (short(got), short(errs))))
    b.close()
    # two other nodes arbitrate, the loser lam cycles behind the winner, so every dominant bit of the arbitration
    # field is lam cycles longer on the bus; only falling edges resynchronize the chip's receive half (RACQ)
    b = Batch(runner, 'receive as a third node while two others arbitrate 25 to 70 cycles apart at 500 kbit/s and 13 '
              'to 35 at 1 Mbit/s: the winner\'s frame, ACKed by the chip', 'frames')
    win, lose = (0x244, [9]), (0x246, [1, 2])
    bw = C.frame_bits(*win)
    for bit, lam in ((100, 25), (100, 50), (100, 70), (50, 13), (50, 35)):
        ctx = b.run('can_unit_third_%d_%d' % (bit, lam), can_unit_run,
                    lambda bit=bit, lam=lam: [K.Sender([(4000, bw)], float(bit)),
                                              CU.LagRival(C.frame_bits(*lose), float(bit), start=4000 + lam)],
                    cycles=4000 + len(bw) * bit + 3000, b=bit)
        can_check(b, ctx, [can_expect(*win)], bit=bit)
        if ctx.value != [CU.want_rx(*win)]:
            b.fail(ctx.name, 'the firmware reported %s' % short(ctx.value))
    b.close()
    b = Batch(runner, 'transmit 6 frames, ACKed by another node; at 1 Mbit/s; every thread and alignment', 'frames')
    for ident, data in F:
        n = len(C.frame_bits(ident, data)) - 9
        ctx = b.run('can_unit_tx_%03x_%d' % (ident, len(data)), can_unit_run, lambda n=n: [K.Acker([n], 100.0)],
                    sends=[(ident, data)])
        can_check(b, ctx, [can_expect(ident, data)])
        if ctx.value != [('tx', 0)]:
            b.fail(ctx.name, 'the firmware reported %s' % short(ctx.value))
    for tid in range(4):
        ident, data = 0x2F1, [0x5A, 0xFF, 0x00]
        n = len(C.frame_bits(ident, data)) - 9
        ctx = b.run('can_unit_tx_t%d' % tid, can_unit_run, lambda n=n: [K.Acker([n], 50.0)], sends=[(ident, data)],
                    b=50, thread=tid, align=(tid + 1) % 4)
        can_check(b, ctx, [can_expect(ident, data)], bit=50)
    b.close()
    b = Batch(runner, 'transmit with nobody to ACK; arbitration lost (the chip receives the winner, ACKs it and sends '
              'again) and won', 'frames')
    ctx = b.run('can_unit_noack', can_unit_run, lambda: [], sends=[(0x123, [1, 2])])
    can_check(b, ctx, lambda got, errs: (got[:1] == [can_expect(0x123, [1, 2], ack=False)],
                                         'sigrok %s %s' % (short(got), short(errs))))
    mine, theirs = (0x246, [1, 2]), (0x244, [9])
    lm, lt = len(C.frame_bits(*mine)) - 9, len(C.frame_bits(*theirs)) - 9
    ctx = b.run('can_unit_arb_lost', can_unit_run, lambda: [K.Rival(C.frame_bits(*theirs), 100.0),
                                                            K.Acker([lt, lm], 100.0)], sends=[mine], cycles=40000)
    can_check(b, ctx, [can_expect(*theirs), can_expect(*mine)])
    if ctx.value != [('tx', 2), CU.want_rx(*theirs), ('tx', 0)]:
        b.fail(ctx.name, 'the firmware reported %s' % short(ctx.value))
    mine2, theirs2 = (0x244, [7, 8]), (0x246, [9])
    l2 = len(C.frame_bits(*mine2)) - 9
    ctx = b.run('can_unit_arb_won', can_unit_run, lambda: [K.Rival(C.frame_bits(*theirs2), 100.0),
                                                           K.Acker([l2], 100.0)], sends=[mine2], cycles=30000)
    can_check(b, ctx, [can_expect(*mine2)])
    b.close()

def sd_stack(cmd, clk):
    return [('sdcard_sd', {'cmd': cmd, 'clk': clk}, {})]


def sd_tokens(d):
    """The tokens sigrok's sdcard_sd reads on CMD, in order: ('host', index, argument, CRC7) for a command,
    ('card', index, argument, CRC7) for R1, R6 and R7, and ('card', 'R2') and ('card', 'R3'), whose fields it
    names without values. It shows each CRC field and checks none, so the CRC7 expected comes from the stimulus."""
    import re
    anns = sorted(d.of('sdcard_sd', 'field-transmission', 'field-cmd', 'field-arg', 'field-crc'),
                  key=lambda a: a.ss)
    toks = []
    for a in anns:
        if a.cls == 'field-transmission':
            toks.append({'who': 'host' if 'host' in a.text else 'card'})
        elif toks:
            toks[-1][a.cls] = a.text
    out = []
    for t in toks:
        cmd, arg, crc = t.get('field-cmd', ''), t.get('field-arg', ''), t.get('field-crc')
        m = re.search(r'\((\d+)\)', cmd)
        if t['who'] == 'card' and not m:
            out.append(('card', 'R3' if crc is not None else 'R2'))
            continue
        a = re.search(r'0x([0-9a-fA-F]+)', arg)
        c = re.search(r'0x([0-9a-fA-F]+)', crc or '')
        out.append((t['who'], int(m.group(1)) if m else cmd, int(a.group(1), 16) if a else arg,
                    int(c.group(1), 16) if c else crc))
    return out, []


def sd_expect(r):
    """From the stimulus: each command the host was told to send, with the CRC7 of its first 40 bits (SD 4.5), and
    each response the card model was given to send."""
    import sd_card as SD
    out = []
    for (index, arg, _, _), rec in zip(r.cmds, r.card.per_cmd):
        head = [0, 1] + SD.bits_of(index, 6) + SD.bits_of(arg, 32)
        out.append(('host', index, arg, SD.crc7(head)))
        resp = rec['resp']
        if resp is None:
            continue
        if len(resp) == 136:
            out.append(('card', 'R2'))
        elif SD.value(resp[2:8]) == 0x3F:
            out.append(('card', 'R3'))
        else:
            out.append(('card', SD.value(resp[2:8]), SD.value(resp[8:40]), SD.value(resp[40:47])))
    return out


def sd_unit_run(cmds, card_kw, **kw):
    """The card is made afresh on each run: under --rtl a scenario runs twice, and the card keeps state."""
    import sd_card as SD
    import sd_unit as SU
    return SU.run(cmds, card=SD.Card(**card_kw), **kw)


def g_sd_unit(runner, log):
    import sd_card as SD
    import sd_unit as SU
    log.group('advanced/sd_unit.s', title='SD host in SD mode on two shift units: CLK io0, CMD io1, DAT0 io2, '
              'bench/sd_card.py\'s card; sigrok sdcard_sd on CMD and CLK (it has no DAT decoding: the bench checks the '
              'blocks with their CRC16)')
    for title, cmds, hs, kw, pairs in (
            ('CMD0, CMD8, CMD55, ACMD41, CMD2 and CMD3 at 397 kHz, CMD7 and CMD17 at 6.25 MHz',
             SU.INIT + [SU.SELECT, SU.read_cmd(5)], [63] * len(SU.INIT) + [4, 4], dict(ncr=2, nac=20),
             ((0, 1), (1, 2), (2, 3), (3, 0))),
            ('CMD17 at 8.33 MHz, the response 64 clocks after the command',
             [SU.read_cmd(3), SU.read_cmd(4)], 3, dict(state='tran', ncr=64, nac=30), ((1, 0), (3, 2))),
            ('CMD17 at 8.33 MHz, the block starting 2 clocks after the command, during the response',
             [SU.read_cmd(3)], 3, dict(state='tran', ncr=2, nac=2), ((0, 3), (2, 1))),
            ('CMD17 at 6.25 MHz, the card\'s output delay H: its start bits change in the cycle of a rising edge',
             [SU.read_cmd(5)], 4, dict(state='tran', ncr=5, nac=20, d=4), ((0, 1), (2, 3))),
            ('CMD2 (R2) and CMD3 (R6) at 8.33 MHz, the card\'s output delay H',
             [(2, 0, SU.R136, 0), (3, 0, SU.R48, 0)], 3, dict(state='ready', ncr=9, d=3), ((1, 2),))):
        b = Batch(runner, title, 'tokens')
        for ta, tb in pairs:
            ctx = b.run('sd_unit_%s_t%d%d' % ('init' if len(cmds) > 2 else 'rd', ta, tb), sd_unit_run, cmds, kw,
                        h0=hs[0] if isinstance(hs, list) else hs, h=hs, ta=ta, tb=tb, align=ta)
            r = ctx.value
            got, _, _ = b.sigrok(ctx, sd_stack('uio1', 'uio0'), sd_tokens, sd_expect(r))
            b.cross(ctx.name, [('host', i, a, SD.crc7([0, 1] + SD.bits_of(i, 6) + SD.bits_of(a, 32)))
                               for i, a, ok in r.card.cmd_seen if ok], [t for t in got if t[0] == 'host'])
            e = SU.judge(r)
            if e:
                b.fail(ctx.name, e[0])
        b.close()


def ow_unit_expect(cmds, rom, present=True):
    """sigrok's network layer for each transaction: RP:1, the command, and for Read ROM the 64-bit ROM code as it
    prints it (the first byte on the wire lowest)."""
    out = []
    for w in cmds:
        out.append('RP:%d' % present)
        if present:
            out.append('ROM:%02x' % (w & 0xFF))
            if (w & 0xFF) == 0x33 and (w >> 8) >= 8:
                out.append('ROM: 0x%016x' % sum(b << (8 * i) for i, b in enumerate(rom)))
    return out


def g_ow_unit(runner, log):
    import random
    import unit_small as US
    log.group('advanced/ow_unit.s', title='1-Wire master on the shift unit, io4 in OD: reset, Read ROM and its 64 read '
              'slots, bench/unit_small.py\'s device; sigrok onewire_link > onewire_network')
    rng = random.Random(31)
    roms = [US.rom_code(0x28, rng.getrandbits(48)) for _ in range(4)]
    bad_rom = list(US.AN27_ROM)
    bad_rom[5] ^= 0x01
    for title, cmds, kws in (
            ('Read ROM of AN27\'s device (CRC 0xA2)', [US.READ_ROM],
             [dict(rom=US.AN27_ROM, tid=t, align=t) for t in range(4)]),
            ('two Read ROMs back to back, random ROM codes, a 6 us rise, device corners (read 0 held 15.5 us, write '
             'sample at 60 us, presence 55 us after the release, a 5 us response)', [US.READ_ROM, US.READ_ROM],
             [dict(rom=roms[k], tid=k, align=(k + 1) % 4, rise=300,
                   dev_kw=[dict(hold_us=15.5), dict(sample_us=60), dict(pd_wait_us=55), dict(resp=250)][k])
              for k in range(4)]),
            ('a ROM code with a bit flipped (the chip reports the CRC check failed), and no device',
             [US.READ_ROM], [dict(rom=bad_rom, tid=2, align=3), dict(rom=US.AN27_ROM, present=False, tid=1, align=0)])):
        b = Batch(runner, title + ', ' + str(len(kws)) + ' runs', 'events')
        for k, kw in enumerate(kws):
            ctx = b.run('ow_unit_%d_%s' % (len(cmds), k), US.ow_case, cmds, **kw)
            r, bad, _ = ctx.value
            want = ow_unit_expect(cmds, kw['rom'], kw.get('present', True))
            b.sigrok(ctx, onewire('uio4'), onewire_events, want)
            if bad:
                b.fail(ctx.name, bad[0])
        b.close()


def uart_par_expect(frames, odd):
    """sigrok uart tokens for frames (byte, parity bit, stop bit): the byte, then PE for a wrong parity bit and FE for
    a stop bit of 0."""
    out = []
    for b, p, stop in frames:
        out.append(b)
        if p != (bin(b).count('1') + odd) & 1:
            out.append('PE')
        if not stop:
            out.append('FE')
    return out


def g_uart_par_unit(runner, log):
    import random
    import unit_small as US
    log.group('advanced/uart_par_unit.s', title='UART 8E1 and 8O1 on two shift units, TX io0, RX io0 or ui4; '
              'bench/unit_small.py; sigrok uart with parity even or odd')
    rng = random.Random(41)
    for title, odd, bit, pairs in (
            ('8E1 loopback on io0 at 1 Mbaud (50 cycles per bit), bursts of 1, 7 and 12 bytes', 0, 50,
             ((0, 1), (1, 3), (2, 0), (3, 2))),
            ('8O1 loopback on io0 at 115200 baud and 8.33 Mbaud (434 and 6 cycles per bit)', 1, (434, 6),
             ((1, 0), (2, 3)))):
        b = Batch(runner, title + ', ' + str(len(pairs)) + ' thread pairs', 'bytes')
        for k, (ttx, trx) in enumerate(pairs):
            bt = bit if isinstance(bit, int) else bit[k]
            bursts = [[rng.getrandbits(8) for _ in range(m)] for m in (1, 7, 12)]
            ctx = b.run('uart_par_unit_%s_%d_t%d%d' % ('eo'[odd], bt, ttx, trx), US.up_case, bursts=bursts, bit=bt,
                        odd=odd, ttx=ttx, trx=trx, align=k)
            r, bad = ctx.value
            frames = [(x, US.par_bit(x, odd), 1) for bb in bursts for x in bb]
            b.sigrok(ctx, uart('uio0', US.CLK / bt, parity=('even', 'odd')[odd]), uart_tokens,
                     uart_par_expect(frames, odd))
            if bad:
                b.fail(ctx.name, bad[0])
        b.close()
    b = Batch(runner, 'receive from a sender model on ui4 at 1 Mbaud: 12 frames, wrong parity in 3, a stop bit of 0 '
              'in 2, 8E1 and 8O1', 'bytes')
    for odd in (0, 1):
        data = [rng.getrandbits(8) for _ in range(12)]
        snd = US.UartSender(data, 50, odd, flip=(2, 7, 9), nostop=(5, 9))
        ctx = b.run('uart_par_unit_rx_%s' % 'eo'[odd], US.up_case, bit=50, odd=odd, nrx=4, trx=2 + odd, align=odd,
                    sender=snd)
        r, bad = ctx.value
        b.sigrok(ctx, uart('ui4', US.CLK / 50, parity=('even', 'odd')[odd]), uart_tokens,
                 uart_par_expect(snd.frames, odd))
        if bad:
            b.fail(ctx.name, bad[0])
    b.close()


def g_ws2812_unit(runner, log):
    import random
    import unit_small as US
    log.group('advanced/ws2812_unit.s', title='WS2812B driver on the shift unit, DOUT uo6, three symbols a bit; '
              'bench/unit_small.py; sigrok rgb_led_ws281x')
    rng = random.Random(51)
    for title, kws in (
            ('TPER 20 + TFRAC 213 (1.25 us a bit), 3 frames of 1, 3 and 2 LEDs', [dict(tid=t, align=t) for t in range(4)]),
            ('TPER 18 and 23 with no fraction, the window edges, and TPER 17 + TFRAC 128',
             [dict(tper=18, tfrac=0, tid=1, align=2), dict(tper=23, tfrac=0, tid=3, align=1),
              dict(tper=17, tfrac=128, tid=0, align=3)])):
        b = Batch(runner, title + ', ' + str(len(kws)) + ' runs', 'LEDs')
        for k, kw in enumerate(kws):
            frames = [[rng.getrandbits(8) for _ in range(3 * n)] for n in (1, 3, 2)]
            ctx = b.run('ws2812_unit_%d_%d' % (kw.get('tper', 20), k), US.ws_case, frames, **kw)
            r, bad, _ = ctx.value
            b.sigrok(ctx, ws281x('uo6'), ws281x_frames, ws281x_expect(frames))
            if bad:
                b.fail(ctx.name, bad[0])
        b.close()


def i2s_stack(sck, ws, sd):
    return [('i2s', {'sck': sck, 'ws': ws, 'sd': sd}, {})]


def i2s_words(d):
    """sigrok i2s: [(channel 0 left or 1 right, value)] in order, and its warnings (a word of another length)."""
    got = []
    for a in d.of('i2s', 'left', 'right'):
        got.append((0 if a.cls == 'left' else 1, int(a.text.split(':')[1], 16)))
    return got, [a.text for a in d.of('i2s', 'warnings')]


def tdm_stack(clk, fs, sd, bps, channels):
    return [('tdm_audio', {'clock': clk, 'frame': fs, 'data': sd}, {'bps': bps, 'channels': channels,
                                                                     'edge': 'rising'})]


def tdm_slots(d):
    """sigrok tdm_audio: [(slot number from 1, value)] in order. The decoder has no error annotations."""
    got = []
    for a in d.anns:
        if a.pd == 'tdm_audio' and a.text.startswith('Channel '):
            k, v = a.text[8:].split(':')
            got.append((int(k), int(v, 16)))
    return got, []


def audio_want(fmt, frames):
    if fmt == 0:
        return [(k % 2, w) for fr in frames for k, w in enumerate(fr)]
    return [(k + 1, w) for fr in frames for k, w in enumerate(fr)]


def g_i2s(runner, log):
    import random
    import i2s as A
    log.group('advanced/i2s_ctl.s', title='I2S and TDM controller on two shift units: SCK io0, WS or FS uo5, SD out '
              'uo6, SD in ui4 from a slave transmitter model; bench/i2s.py')
    for title, fmt, ns, nb, nf, rate in A.CTL_RATES:
        h, tper, tfrac = A.half_of(rate, ns * nb)
        b = Batch(runner, title + ', SD out and SD in, 4 thread pairs', 'words')
        for k, th in enumerate(A.PAIRS[:4]):
            rng = random.Random(900 + 10 * ns + nb + k)
            frames = [[rng.getrandbits(nb) for _ in range(ns)] for _ in range(nf)]
            rxw = [[rng.getrandbits(nb) for _ in range(ns)] for _ in range(nf)]
            ctx = b.run('i2s_ctl_f%d_%dx%d_%d_t%d%d' % (fmt, ns, nb, rate // 1000, th[0], th[1]), A.ctl_run, fmt, ns,
                        nb, frames, tper, tfrac, threads=th, align=k, rx_words=rxw, delay=1 + k % 2)
            if fmt == 0:
                bench = [(c, int(''.join(map(str, bits)), 2)) for c, bits in A.read_i2s(ctx.value.lines)[0]]
                b.sigrok(ctx, i2s_stack('uio0', 'uo5', 'uo6'), i2s_words, audio_want(0, frames), bench=bench,
                         tag='sdout')
                b.sigrok(ctx, i2s_stack('uio0', 'uo5', 'ui4'), i2s_words, audio_want(0, rxw), tag='sdin')
            else:
                b.sigrok(ctx, tdm_stack('uio0', 'uo5', 'uo6', nb, ns), tdm_slots, audio_want(1, frames), tag='sdout')
                b.sigrok(ctx, tdm_stack('uio0', 'uo5', 'ui4', nb, ns), tdm_slots, audio_want(1, rxw), tag='sdin')
            e = A.ctl_judge(ctx.value)
            if e:
                b.fail(ctx.name, e[0])
        b.close()
    log.group('advanced/i2s_tgt.s', title='I2S and TDM target on one shift unit: SCK ui4, WS or FS ui5, SD in ui6 from '
              'a controller model, SD out uo2; bench/i2s.py')
    for title, fmt, ns, nb, nf, rate in A.TGT_RATES:
        h = A.half_of(rate, ns * nb)[0]
        b = Batch(runner, title + ', SD out and SD in, 4 threads', 'words')
        for tid in range(4):
            rng = random.Random(950 + 10 * ns + nb + tid)
            frames = [[rng.getrandbits(nb) for _ in range(ns)] for _ in range(nf)]
            txf = [[rng.getrandbits(nb) for _ in range(ns)] for _ in range(nf)]
            ctx = b.run('i2s_tgt_f%d_%dx%d_%d_t%d' % (fmt, ns, nb, rate // 1000, tid), A.tgt_run, fmt, ns, nb, frames,
                        h, tx_frames=txf, tid=tid, align=(tid + 1) % 4, phase=0.25 * tid, delay=tid % 3)
            zero = [[0] * ns]
            if fmt == 0:
                b.sigrok(ctx, i2s_stack('ui4', 'ui5', 'uo2'), i2s_words, audio_want(0, zero + txf), tag='sdout')
                b.sigrok(ctx, i2s_stack('ui4', 'ui5', 'ui6'), i2s_words, audio_want(0, zero + frames), tag='sdin')
            else:
                b.sigrok(ctx, tdm_stack('ui4', 'ui5', 'uo2', nb, ns), tdm_slots, audio_want(1, zero + txf),
                         tag='sdout')
                b.sigrok(ctx, tdm_stack('ui4', 'ui5', 'ui6', nb, ns), tdm_slots, audio_want(1, zero + frames),
                         tag='sdin')
            e = A.tgt_judge(ctx.value)
            if e:
                b.fail(ctx.name, e[0])
        b.close()


def rig_uart_decode(w, baud):
    import rig
    return rig.uart_decode(w, baud)



# ---------------------------------------------------------------------------------------------------------------
# SWIM, AVR PDI and the NES gamepad: bench/swim.py, bench/avr_pdi.py, bench/nes.py

def swim_stack(line):
    return [('swim', {'swim': line}, {})]


def swim_events(d):
    """Tokens in the order sigrok prints them: SYNC and ENTRY, the commands, N:nn, @aaaaaa, W:dd and R:dd for data
    the target took and sent, NACK; unknown commands are errors."""
    out, errs = [], []
    names = {'system reset': 'SRST', 'read on-the-fly': 'ROTF', 'write on-the-fly': 'WOTF'}
    for a in d.of('swim'):
        if a.cls == 'enterseq':
            out.append('ENTRY' if a.text.startswith('enter') else 'SYNC')
        elif a.cls == 'cmd':
            out.append(names.get(a.text, a.text))
        elif a.cls == 'cmd-unknown':
            errs.append('unknown command at %d' % a.cycle)
        elif a.cls == 'bytes':
            out.append('N:' + a.text.split()[-1][2:])
        elif a.cls == 'address':
            out.append('@' + a.text.split()[-1][2:])
        elif a.cls in ('data-write', 'data-read'):
            out.append(('W:' if a.cls == 'data-write' else 'R:') + a.text[2:])
        elif a.cls == 'nack':
            out.append('NACK')
    return out, errs


def swim_tokens(script, transfers):
    """What sigrok must print, from the host script and the transfers its stimulus asks for: an entry is the host's
    16 us low (which the decoder also takes for a synchronization frame), the sequence and the target's
    synchronization frame; a communication reset is the host's low and the target's synchronization frame."""
    import swim as S
    tr = list(transfers)
    out = []
    posts = [a[1] if a[0] == 'post' else None for a in script if a[0] in ('post', 'echo')]
    k = 0
    while k < len(posts):
        op, arg = (posts[k] or 0) >> 8, (posts[k] or 0) & 255
        k += 1 + (2 + arg if op == S.OP_WOTF else 2 if op == S.OP_ROTF else 0)
        if op == S.OP_ENTRY:
            out += ['SYNC', 'ENTRY', 'SYNC']
        elif op == S.OP_RESET:
            out += ['SYNC', 'SYNC']
        elif op == S.OP_SRST:
            out.append(tr.pop(0)[0])
        elif op in (S.OP_WOTF, S.OP_ROTF):
            kind, addr, data = tr.pop(0)
            out += ['WOTF' if kind == 'W' else 'ROTF', 'N:%02x' % len(data), '@%06x' % addr]
            out += ['%s:%02x' % (kind, b) for b in data]
    return out


def bench_swim(rep):
    out = []
    for t in rep.transfers:
        if t[0] == 'SRST':
            out.append('SRST')
            continue
        out += ['WOTF' if t[0] == 'W' else 'ROTF', 'N:%02x' % len(t[2]), '@%06x' % t[1]]
        out += ['%s:%02x' % (t[0], b) for b in t[2]]
    return out


def swim_run(**kw):
    import swim
    x = swim.case(**kw)
    return x['rep']


def g_swim(runner, log):
    import swim as S
    log.group('advanced/swim.s', title='SWIM host: SWIM io0 in OD, bench/swim.py case; sigrok session files, below')
    st = swim_stack('uio0')
    script, want = S.scenario()
    toks = swim_tokens(script, want)
    proto = lambda xs: [x for x in xs if x not in ('SYNC', 'ENTRY', 'NACK')]
    b = Batch(runner, 'entry, SWIM_CSR, 6 bytes at low speed and 4 at high, written, read and written back, '
              'communication reset, SRST: threads 0 to 3, rise 0 and 6 cycles, target clock -4% and +4%', 'tokens')
    for name, kw in (('t0', {}), ('t1', dict(thread=1, align=1)), ('t2', dict(thread=2, align=3)),
                     ('t3', dict(thread=3, align=2)), ('rise0', dict(rise=0)), ('rise6', dict(rise=6)),
                     ('clkm4', dict(clk=S.CLK8 * 0.96, phase=2.5)), ('clkp4', dict(clk=S.CLK8 * 1.04))):
        ctx = b.run('swim_' + name, swim_run, **kw)
        got, errs, d = b.sigrok(ctx, st, swim_events, toks, fmt='sr')
        b.cross(ctx.name, bench_swim(ctx.value), proto(got))
    b.close()
    b = Batch(runner, 'the target NACKs 6 host frames; 3 target bytes first sent with wrong parity, NACKed by the '
              'program', 'tokens')
    for name, kw, n in (('nack6', dict(nack=(1, 2, 5, 9, 14, 30)), 6), ('parity3', dict(corrupt=(1, 4, 9)), 3)):
        ctx = b.run('swim_' + name, swim_run, **kw)

        def want(got, errs, n=n):
            ok = [x for x in got if x != 'NACK'] == toks and got.count('NACK') == n and not errs
            return ok, '' if ok else 'decoded %s with %d NACKs, wanted %d' % (short(got), got.count('NACK'), n)
        b.sigrok(ctx, st, swim_events, want, fmt='sr')
    b.close()


def pdi_stack(clk, data):
    return [('avr_pdi', {'reset': clk, 'data': data}, {})]


def pdi_events(d):
    """The commands sigrok's avr_pdi prints, and its parity and stop bit errors with their cycles as errors."""
    out = [a.text for a in d.of('avr_pdi', 'cmd-data')]
    errs = ['%s at %d' % (a.cls, a.cycle) for a in d.of('avr_pdi', 'parity-err', 'stop-err')]
    return out, errs


def pdi_texts(data=None):
    """bench/avr_pdi.py's scenario as avr_pdi prints it: the instructions the host posted, with the PDI model's
    answers, which the stimulus fixes (CTRL as written, STATUS.NVMEN after the key, the bytes stored)."""
    import avr_pdi as P
    data = data or P.D
    dd = ' '.join('0x%02x' % v for v in data)
    return ['LDCS ctrl 0x00', 'STCS ctrl 0x06', 'LDCS ctrl 0x06', 'KEY 0x1289ab45cdd888ff', 'LDCS status 0x02',
            'STS 0x80a1c4 0x5d', 'LDS 0x80a1c4 0x5d', 'ST ptr 0x802310', 'REPEAT 0x%02x' % (len(data) - 1),
            'ST *(ptr++) ' + dd, 'ST ptr 0x802310', 'REPEAT 0x%02x' % (len(data) - 1), 'LD *(ptr++) ' + dd,
            'ST ptr 0x80f0e7', 'LD ptr 0xf0e7', 'REPEAT 0x%02x' % (len(data) - 1), 'ST *(ptr++) ' + dd,
            'STCS ctrl 0x05', 'LDCS ctrl 0x05']


def pdi_run(**kw):
    import avr_pdi
    x = avr_pdi.case(**kw)
    return x


def g_avr_pdi(runner, log):
    import avr_pdi as P
    log.group('advanced/avr_pdi.s', title='AVR PDI programmer: PDI_CLK uo1, PDI_DATA io0, bench/avr_pdi.py case')
    st = pdi_stack('uo1', 'uio0')
    want = pdi_texts()
    b = Batch(runner, 'enable, LDCS, STCS, KEY, STS, LDS, ST ptr, REPEAT, ST and LD *(ptr++), LD ptr: threads 0 to 3, '
              'the PDI\'s data 0, 3 and 5 cycles after the falling edge', 'commands')
    for name, kw in (('t0', {}), ('t1', dict(thread=1, align=3)), ('t2', dict(thread=2, align=0)),
                     ('t3', dict(thread=3, align=1)), ('tco0', dict(tco=0)), ('tco5', dict(tco=5))):
        ctx = b.run('pdi_' + name, pdi_run, **kw)
        b.sigrok(ctx, st, pdi_events, want)
    b.close()
    b = Batch(runner, 'LD frames 2 and 4 from the PDI with a wrong parity bit, or stop bit 1 low: the errors in '
              'their places; the commands before them as sent', 'commands')
    for kind, cls in (('parity', 'parity-err'), ('stop1', 'stop-err')):
        ctx = b.run('pdi_bad_' + kind, pdi_run, corrupt={9: kind, 11: kind})
        frames = [f for f in ctx.value['rep'].frames if f[0] == 'pdi']
        ck = ctx.value['r'].wave('uo', 1)
        rises = [t for t, v in ck.edges() if v == 1]
        falls = [t for t, v in ck.edges() if v == 0]
        slot = 9 if kind == 'parity' else 10        # the bit after the start bit that carries the fault
        bad_at = []
        for f in (frames[8], frames[10]):          # LD's frames 2 and 4, counting the PDI's frames from 1
            r = rises[rises.index(f[1]) + slot]
            bad_at.append((max(x for x in falls if x < r), r))

        def judge(got, errs, cls=cls, bad_at=bad_at):
            at = [int(e.split()[-1]) for e in errs if e.startswith(cls)]
            here = len(at) == 2 and all(a <= t <= b for t, (a, b) in zip(at, bad_at))
            ok = here and len(errs) == 2 and got[:12] == want[:12]
            return ok, '' if ok else 'errors %s, wanted in the bit slots %s; commands %s' % (errs, bad_at,
                                                                                            short(got))
        b.sigrok(ctx, st, pdi_events, judge)
    b.close()
    # avr_pdi stops at a BREAK (see the README), so this run is decoded in two windows: up to the first BREAK, and
    # from the end of the second
    b = Batch(runner, 'two BREAKs in place of the reads of an LDS, then an LDCS: decoded before and after them',
              'commands')
    s = [('post', P.OP_EN << 8)] + P.tx(0xC2, 0x07) + P.tx(0x08, *P.a3(0x80A1C4)) + \
        [('post', (P.OP_BRK << 8) | 12), ('post', (P.OP_BRK << 8) | 12)] + P.tx(0x82) + P.rx(1) + \
        [('post', (P.OP_IDLE << 8) | 20)]
    ctx = b.run('pdi_breaks', pdi_run, script=s, want=None)
    brk = [f[1] for f in ctx.value['rep'].frames if f[0] == 'prog' and f[2] is None]
    rises = [t for t, v in ctx.value['r'].wave('uo', 1).edges() if v == 1]
    after = rises[rises.index(brk[-1]) + 14]        # past the second BREAK's 12 low bits and the first high one
    b.sigrok(ctx, st, pdi_events, ['STCS ctrl 0x07'], tag='before', hi=brk[0] - 8)
    b.sigrok(ctx, st, pdi_events, ['LDCS ctrl 0x07'], tag='after', lo=after)
    b.close()


def nes_stack(clk, data, latch):
    """spi with the latch as an active-low chip select, so each frame starts a word; mode 2, most significant bit
    first, so the first bit read, A, is the word's bit 7, as nes_gamepad reads it."""
    return [('spi', {'clk': clk, 'miso': data, 'cs': latch}, {'cpol': 1, 'cpha': 0, 'cs_polarity': 'active-low'}),
            ('nes_gamepad', {}, {})]


NES_BITS = ('A', 'B', 'Select', 'Start', 'North', 'South', 'West', 'East')


def nes_frames(d):
    """Each frame nes_gamepad reports, as the wire byte with A in bit 0 and a pressed button 0: its button names
    (North for Up and so on), 0xFF for its no-press line, 0x00 for its "not connected" line (see the README)."""
    out = []
    for a in d.of('nes_gamepad'):
        if a.cls == 'no-press':
            out.append(0xFF)
        elif a.cls == 'not-connected':
            out.append(0x00)
        elif a.cls == 'button':
            v = 0xFF
            for name in a.text.split(' + '):
                v &= ~(1 << NES_BITS.index(name))
            out.append(v)
    return out, []


def nes_console_run(**kw):
    import nes
    return nes.console_case(**kw)


def nes_pad_run(prof, **kw):
    import nes
    return nes.pad_case(prof, **kw)


def g_nes(runner, log):
    import nes as N
    log.group('extra/nes_console.s', title='NES console: latch uo1, clock uo2, data ui3, bench/nes.py console_case')
    st = nes_stack('uo2', 'ui3', 'uo1')
    b = Batch(runner, '60 Hz frames: 3 on thread 0 with tPD 320 ns, 2 on threads 1 to 3, the pad\'s data 0 cycles after '
              'each rising edge', 'frames')
    for name, kw in (('t0', dict(frames=3)), ('t1', dict(thread=1, align=2, frames=2)),
                     ('t2', dict(thread=2, align=1, frames=2)), ('t3', dict(thread=3, align=0, frames=2)),
                     ('tpd0', dict(frames=2, tpd=0))):
        ctx = b.run('nes_console_' + name, nes_console_run, **kw)
        n = len(ctx.value['reads'])
        b.sigrok(ctx, st, nes_frames, [N.BUTTONS[k % len(N.BUTTONS)] for k in range(n)], bench=ctx.value['reads'])
    b.close()
    log.group('extra/nes_pad.s', title='NES pad: latch ui3, clock ui4, data uo1, bench/nes.py pad_case')
    st = nes_stack('ui4', 'uo1', 'ui3')
    b = Batch(runner, 'the quoted, measured and minimum-width consoles, the measured one on threads 1 to 3, half '
              'periods of 12 cycles, a second latch in each frame', 'frames')
    for name, prof, kw in (('quoted', N.QUOTED, {}), ('measured', N.MEASURED, {}), ('minimum', N.MINIMUM, {}),
                           ('t1', N.MEASURED, dict(thread=1, align=3, nframes=3)),
                           ('t2', N.MEASURED, dict(thread=2, align=2, nframes=3)),
                           ('t3', N.MEASURED, dict(thread=3, align=1, nframes=3)),
                           ('h12', dict(latch=24, wait=12, low=12, high=12, period=20833), dict(nframes=3)),
                           ('relatch', N.MEASURED, dict(relatch=3, nframes=3))):
        ctx = b.run('nes_pad_' + name, nes_pad_run, prof, **kw)
        b.sigrok(ctx, st, nes_frames, ctx.value['want'], bench=ctx.value['reads'])
    b.close()


# ---------------------------------------------------------------------------------------------------------------
# the flexibility trial's protocols: DSI, DALI and S/PDIF

def dsi_frames(d):
    """The dsi decoder's 'Data: XX' texts, as integers. The decoder has no error class."""
    return [int(a.text.split(': ', 1)[1], 16) for a in sorted(d.of('dsi', 'raw'), key=lambda a: a.ss)
            if a.text.startswith('Data: ')], []


def g_dsi(runner, log):
    import dsi as D
    log.group('extra/dsi_ctl.s', title='DSI control unit on uo1, bench/dsi.py case')
    st = [('dsi', {'dsi': 'uo1'}, {'polarity': 'active-high'})]
    b = Batch(runner, '12 values on thread 0 and 2 on thread 2, as fast as the mailbox takes them', 'frames')
    for name, kw in (('t0', dict(D.JUDGED)), ('t2', dict(values=(0x6B, 0xD4), thread=2, align=1))):
        ctx = b.run('dsi_' + name, D.case, **kw)
        b.sigrok(ctx, st, dsi_frames, [v & 0xFF for v in kw['values']], bench=[v for _, v in ctx.value['rep'].frames])
    b.close()


def dali_stack(line):
    """dali, active high on either pin of AN1465 Figure 5's transceiver (high while the bus is low)."""
    return [('dali', {'dali': line}, {'polarity': 'active-high'})]


def dali_items(d):
    """The texts of the decoder's raw-data row: 'Startbit: 1' then 'Raw data: XX' twice for a forward frame, or
    'Reply: XX' for a backward frame. The decoder reports no errors."""
    return [a.text for a in d.of('dali', 'raw')], []


def dali_bench(chip, sig, n):
    """The same items from bench/dali_check.py's own decoder, on the same pin."""
    import dali_check
    out = []
    for f in dali_check.frames(trace_of(chip).wave(sig, n), 1):
        if f.kind == 'forward' and not f.errors:
            out += ['Startbit: 1', 'Raw data: %02X' % f.addr, 'Raw data: %02X' % f.data]
        elif f.kind == 'backward' and not f.errors:
            out += ['Startbit: 1', 'Reply: %02X' % f.data]
    return out


def dali_run(script, which, **kw):
    import dali
    gears = dali.main_gears() if which == 'main' else [dali.gear_a()]
    return dali.run_case(script, gears, **kw)


def g_dali(runner, log):
    import json
    import dali as D
    log.group('extra/dali.s', title='DALI control device: TX uo1, RX ui3 (the bus through AN1465 Figure 5\'s '
              'transceiver), bench/dali.py')
    b = Batch(runner, 'the trial\'s script with two gear on thread 0, and two queries on threads 1 to 3: RX carries '
              'every frame on the bus, TX the forward frames', 'items')
    for name, script, which, kw in (('dali_main', D.MAIN, 'main', {}),
                                    ('dali_t1', D.SHORT, 'a', dict(thread=1, align=3)),
                                    ('dali_t2', D.SHORT, 'a', dict(thread=2, align=2)),
                                    ('dali_t3', D.SHORT, 'a', dict(thread=3, align=1))):
        st = D.statement(script)
        if name == 'dali_main':
            os.makedirs(runner.work, exist_ok=True)
            with open(os.path.join(runner.work, name + '.statement.json'), 'w') as fh:
                json.dump(st, fh, indent=1)
                fh.write('\n')
        ctx = b.run(name, dali_run, script, which, **kw)
        if ctx.value['results'] != D.expected_results(script):
            b.fail(name, 'results %s, the tables give %s' % (ctx.value['results'], D.expected_results(script)))
        b.sigrok(ctx, dali_stack('ui3'), dali_items, st['content'], bench=dali_bench(ctx.chip, 'ui', D.RXP))
        fwd = [t for i, t in enumerate(st['content']) if not (t.startswith('Reply') or (
            t == 'Startbit: 1' and i + 1 < len(st['content']) and st['content'][i + 1].startswith('Reply')))]
        b.sigrok(ctx, dali_stack('uo1'), dali_items, fwd, bench=dali_bench(ctx.chip, 'uo', D.TXP), tag='tx')
        if runner.rtl and name == 'dali_main':      # both records, for flex/judge.py
            runner.vcd(ctx, name, chip=ctx.sim_chips[-1], sim_side=True)
    b.close()


def spdif_stack(data):
    return [('spdif', {'data': data}, {})]


def spdif_subframes(d):
    """sigrok spdif (libsigrokdecode 0.5.3): preamble letter, the 24-bit audio word, V, U, C and P for each subframe
    whose parity bit it decoded (spdif_item), and its errors ('Unknown Preamble'). Its classes are 0.5.3's: 'samples'
    holds the audio word (slots 4-27, LSB first), 'validity' prints V for 0 and E for 1. It checks neither parity nor
    channel status, so P and C are compared with the stimulus."""
    out, errs = [], []
    for a in d.of('spdif'):
        if a.cls == 'preamble':
            if a.text.startswith('Preamble'):
                out.append([a.text.split()[-1]])
            else:
                errs.append(a.text)
                out.append(['U'])
        elif not out:
            continue
        elif a.cls == 'samples':
            out[-1].append(int(a.text.split('0x', 1)[1], 16))
        elif a.cls == 'validity':
            out[-1].append(0 if a.text == 'V' else 1)
        elif a.cls in ('subcode', 'chan_stat', 'parity'):
            out[-1].append(int(a.text.split(': ', 1)[1]))
    if out and len(out[-1]) < 6:
        out.pop()
    return [spdif_item(x) for x in out], errs


def spdif_item(x):
    """One subframe as one item: 'W 7474248 0 0 0 1' (preamble, audio, V, U, C, P)."""
    return ' '.join(str(v) for v in x)


def spdif_windows(r):
    """(lo, hi) of each stream on the line, lo the cycle before its first transition: 0.5.3's decoder measures its
    first pulse from the record's first sample (71f4514's skips two edges instead), so a record with an idle lead in
    front of a stream throws its pulse widths off."""
    import spdif_check
    tr, _ = spdif_check.transitions(r.line)
    runs = spdif_check.split(tr, 8 * CLK / (128.0 * 22050) / 2)
    out = []
    for k, run in enumerate(runs):
        hi = runs[k + 1][0] - 1 if k + 1 < len(runs) else None
        out.append((run[0] - 1, hi))
    return out


def g_spdif(runner, log):
    import spdif as S
    import spdif_check
    log.group('advanced/spdif_tx.s', title='S/PDIF transmitter on the shift unit, uo6, bench/spdif.py; sigrok spdif')
    st = spdif_stack('uo6')
    letter = {'Z': 'B', 'X': 'M', 'Y': 'W'}

    def want_of(streams):
        # sigrok decodes from the second subframe sent (its first pulses go to finding the widths) to the one before
        # the last (it decodes each bit at the edge after it)
        return [[spdif_item((letter[p], a, v, u, c, par)) for p, a, v, u, c, par in w[1:-1]]
                for w in S.expected_of(streams)[0]]

    def bench_of(r, k):
        rep = spdif_check.check(r.line, fs=22050)
        if k >= len(rep.streams):
            return None
        return [spdif_item((letter.get(x.pre, '?'), x.audio, x.v, x.u, x.c, x.p))
                for x in rep.streams[k].subframes[1:-1]]

    for title, runs in (
            ('22.05 kHz, 24 frames of random samples on threads 0 to 3', [
                ('t%d' % t, [(24, S.table_random(500 + t), None)], dict(tid=t, align=(t + 1) % 4)) for t in range(4)]),
            ('22.05 kHz, the judged run (194 frames of a sine, thread 2), 400 frames, and 70 frames of each special '
             'table', [('judged', S.judged_streams(), dict(tid=2, align=1)),
                       ('400', [(400, S.table_random(7), None)], dict(tid=1, align=3)),
                       ('ones', [(70, S.table_const(0xFFFFFF, 0xFFFFFF), None)], dict(tid=3, align=2)),
                       ('alt', [(70, S.table_const(0xAAAAAA, 0x555555), None)], dict(tid=0, align=0)),
                       ('walk', [(70, S.table_walk(), None)], dict(tid=1, align=1))]),
            ('three streams back to back, a new table each and a new channel status block before the second', [
                ('three', [(5, S.table_random(31), None), (200, S.table_sine(), S.consumer_status(copy=0)),
                           (3, S.table_random(32), None)], dict(tid=0, align=1))])):
        b = Batch(runner, title, 'subframes')
        for name, streams, kw in runs:
            ctx = b.run('spdif_' + name, S.spdif_run, streams, **kw)
            r = ctx.value
            wants = want_of(streams)
            wins = spdif_windows(r)
            if len(wins) != len(wants):
                b.fail(ctx.name, '%d streams on the line, %d sent' % (len(wins), len(wants)))
                continue
            for k, ((lo, hi), want) in enumerate(zip(wins, wants)):
                b.sigrok(ctx, st, spdif_subframes, want, bench=bench_of(r, k), tag='s%d' % k, lo=lo, hi=hi)
            if r.mout != [0] * len(streams) or r.late or r.ill:
                b.fail(ctx.name, 'MOUT %s, LATE %s, ILL %s' % (r.mout, r.late, r.ill))
        b.close()
    b = Batch(runner, '32, 44.1 and 48 kHz on threads 1 to 3: TPER and TFRAC only, the channel status declaring the '
              'rate', 'subframes')
    for k, fs in enumerate((32000, 44100, 48000)):
        tper, tfrac = S.RATES[fs]
        streams = [(24, S.table_random(fs), S.consumer_status(fs=fs))]
        ctx = b.run('spdif_%d' % fs, S.spdif_run, streams, defs={'TPER': tper, 'TFRAC': tfrac}, tid=k + 1,
                    align=(k + 2) % 4)
        r = ctx.value
        lo, hi = spdif_windows(r)[0]
        b.sigrok(ctx, st, spdif_subframes, want_of(streams)[0], tag='s0', lo=lo, hi=hi)
        if r.mout != [0] or r.late or r.ill:
            b.fail(ctx.name, 'MOUT %s, LATE %s, ILL %s' % (r.mout, r.late, r.ill))
    b.close()


GROUPS = [
    ('basic_uart', g_basic_uart),
    ('basic_spi', g_basic_spi),
    ('basic_i2c', g_basic_i2c),
    ('basic_ws2812', g_basic_ws),
    ('basic_onewire', g_basic_ow),
    ('standard', g_standard),
    ('standard_pairs', g_standard_pairs),
    ('trimmed', g_trimmed),
    ('extra', g_extra),
    ('dmx', g_dmx),
    ('ps2', g_ps2),
    ('mdio', g_mdio),
    ('jtag_chain', g_jtag_chain),
    ('swd_host', g_swd_host),
    ('i2c_target', g_i2c_target),
    ('usb', g_usb),
    ('usb_enum', g_usb_enum),
    ('can', g_can),
    ('units', g_units),
    ('bypass', g_bypass),
    ('spi_unit', g_spi_unit),
    ('can_unit', g_can_unit),
    ('sd_unit', g_sd_unit),
    ('ow_unit', g_ow_unit),
    ('uart_par_unit', g_uart_par_unit),
    ('ws2812_unit', g_ws2812_unit),
    ('i2s', g_i2s),
    ('swim', g_swim),
    ('avr_pdi', g_avr_pdi),
    ('nes', g_nes),
    ('dsi', g_dsi),
    ('dali', g_dali),
    ('spdif', g_spdif),
    ('basic_images', g_basic_images),
    ('teeth', g_teeth),
]
