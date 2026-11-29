"""SWIM checker, written from ST's UM0470 (STM8 SWIM communication protocol and debug module, DocID14024 Rev 4,
August 2016) before advanced/swim.s was ported to today's instruction set, though after the program's first version
of 2026-10-31. Section, figure and table numbers are UM0470's. Python 3 standard library.

The input is the SWIM wire at the pad, one level per 20 ns cycle, as two rig.Wave records (or anything with the
same .t, .v and .end):
  line    the wire: the wired-AND of the host, the target and the pull-up (3.9)
  host    1 while the host itself pulls the wire low
Each low pulse of the wire is one bit (3.3: return to zero). The side that pulls the wire low first sends the bit.

    import swim_check
    rep = swim_check.check(line, host)
    rep.ok, rep.failed(), rep.transfers, rep.frames, rep.events

Parameters: clk, the SWIM clock that the timing rules are stated against, in cycles of the record (HSI/2 = 8 MHz
after the entry, 3.2 step 8: 6.25 cycles at 50 MHz); sample, the sampling period of the target on the wire, for the
rules that are about what it reads (bit_decode, and which lows are synchronization frames and communication resets),
by default clk; cycle_ns, the record's cycle (20).

Checks, each a list of findings with their cycles:
  entry        the host's entry sequence (3.2 steps 1 and 2, Figure 5): the wire held low for at least 16 us, then
               four pulses at 1 kHz and four at 2 kHz, each high first, ending at 1. UM0470 gives no tolerance; this
               checker takes 1% on each period and on each half of it
  sync_gap     the host starts nothing until the target's synchronization frame (128 SWIM clocks low, 3.2 step 4)
               has ended and the wire has been released for at least 300 ns (3.2 step 5); also after a
               communication reset (3.6)
  bit_low      every bit the host sends: its own pull, tb in Figure 10 (from its fall to its release, the wire's
               rise not counted), in Table 3's window for the bit and for the speed SWIM_CSR sets (below). Table 3
               is stated for a 100 ns
               sampling period (3.9) with HSI 10 MHz; this checker scales it to the SWIM clock it is given (125 ns
               at 8 MHz): HS tb1 2 clocks +/-4%, tb0 8 clocks +/-4%; LS tb1 2 clocks +/-25%, tb0 20 clocks +/-20%
               (Table 3's 192 to 208 ns, 768 to 832 ns, 150 to 250 ns and 1.6 to 2.4 us, times 1.25)
  bit_decode   the wire's low time, the rise included, decodes the same at every sampling phase of the target's
               clock: HS 1 for 4 samples or fewer, 0 for 5 or more; LS 1 for 8 or fewer, 0 for 9 or more (3.3.1,
               3.3.2)
  inter_bit    between two bits of the host the wire is high for at least one SWIM clock: tib > 0 in Table 3, and
               a high shorter than one sampling period could be missed by the target (3.3)
  frame        frames as 3.4 and Figures 8 and 9 have them: a host frame starts with header 0, a target frame with
               header 1; a command has 3 bits b2..b0, a data byte 8 bits b7..b0 (most significant first); then the
               parity bit, the XOR of all b(i); then the acknowledge bit, which the receiver sends (1 ACK, 0 NACK).
               Every bit of a frame up to its parity comes from its sender. Reserved commands 011 and 1xx are never
               sent (Table 1). A frame cut short fails
  ack          the host NACKs a target frame whose parity is wrong (3.4), and may NACK a good one only as "not yet
               ready"
  retry        a host frame that the target NACKed is sent again, the same, as the host's next frame (3.4, and
               3.5.3 for WOTF data); a target data byte that the host NACKed comes again (3.5.2)
  sequence     commands as 3.5 has them: ROTF and WOTF take N (1 to 255), @E, @H, @L, then N data bytes from the
               target (ROTF) or the host (WOTF); the host starts a frame only when no transfer is under way (3.4),
               except a new command during a ROTF, which cancels it (3.5)
  reset        a host low longer than 64 SWIM clocks of the target's sampling is a communication reset; the host
               holds it for 128 SWIM clocks of the stated clock (3.6). The target then answers with a
               synchronization frame and is in low speed again
The speed that bit_low and bit_decode judge by: a WOTF to SWIM_CSR (7F80h, 3.10.1) with HS (bit 4) set moves the
next transfer to the high-speed format (3.3, 3.10.1: "The speed change occurs when the communication is IDLE"), and a
communication reset moves it back to low speed.

Changed after the port: clk was split into clk and sample. One parameter had tied Table 3's windows and the reset's
128 clocks to the target's sampling clock, so in the bench's cases of a target clock 4% off they moved with it, and the
program, exact at 8 MHz, failed bit_low in one case and reset in the other; now both stay at the stated clock and only
what the target reads follows its own. A host frame with wrong parity now fails frame, which this docstring had always
said and the code only recorded. The speed was first listed as a check of its own, which nothing could fail; it now
only picks the windows of bit_low and bit_decode.

transfers lists what was done, each only once every frame of it was acknowledged: ('W', address, bytes), ('R',
address, bytes), ('SRST',). frames lists every frame as (cycle, sender, kind, value, parity_ok, ack). events lists
('entry', cycle), ('sync', cycle, clocks), ('reset', cycle) and ('cancel', cycle).
"""

CSR = 0x7F80


class Report:
    NAMES = ('entry', 'sync_gap', 'bit_low', 'bit_decode', 'inter_bit', 'frame', 'ack', 'retry', 'sequence', 'reset')

    def __init__(self):
        self.found = {n: [] for n in self.NAMES}
        self.transfers = []
        self.frames = []
        self.events = []

    def fail(self, name, t, text):
        self.found[name].append((t, text))

    @property
    def ok(self):
        return not any(self.found.values())

    def failed(self):
        return {n: f for n, f in self.found.items() if f}

    def checks(self):
        return {n: not f for n, f in self.found.items()}

    def first(self, n=3):
        out = []
        for name, f in self.found.items():
            out += ['%s at %d: %s' % (name, t, x) for t, x in f[:n]]
        return out[:n * 2]


def pulses(wave, level=0):
    """[(a, b)]: the wave is at level for cycles a to b - 1."""
    out, start = [], None
    t, v = list(wave.t), list(wave.v)
    if not t or t[0] > 0:
        t, v = [0] + t, [1 - level if level in (0, 1) else 0] + v
    for k, (tk, vk) in enumerate(zip(t, v)):
        if vk == level and start is None:
            start = tk
        elif vk != level and start is not None:
            out.append((start, tk))
            start = None
    if start is not None:
        out.append((start, wave.end))
    return out


class _Bit:
    __slots__ = ('a', 'b', 'who', 'pull', 'both')

    def __init__(self, a, b, who, pull, both):
        self.a, self.b, self.who, self.pull, self.both = a, b, who, pull, both


def bits_of(line, host):
    """Every low pulse of the wire, with who pulled first and how long the host itself pulled (None if not)."""
    hp = pulses(host, 1)
    out, j = [], 0
    for a, b in pulses(line, 0):
        while j < len(hp) and hp[j][1] <= a:
            j += 1
        mine = [(x, y) for x, y in hp[j:] if x < b and y > a]
        first = mine[0] if mine else None
        if first and first[0] <= a:
            out.append(_Bit(a, b, 'host', first[1] - first[0], len(mine) > 1))
        else:
            out.append(_Bit(a, b, 'target', None, bool(mine)))
    return out


def check(line, host, clk=6.25, cycle_ns=20.0, sample=None):
    rep = Report()
    ns = lambda x: x / cycle_ns
    T = clk
    Ts = sample or clk
    # Table 3 scaled to this SWIM clock: (low, high) of tb in cycles, inclusive
    win = {'HS': {1: (2 * T * 0.96, 2 * T * 1.04), 0: (8 * T * 0.96, 8 * T * 1.04)},
           'LS': {1: (2 * T * 0.75, 2 * T * 1.25), 0: (20 * T * 0.80, 20 * T * 1.20)}}
    thr = {'HS': (4, 5), 'LS': (8, 9)}          # 3.3.1, 3.3.2: 1 at or below the first, 0 at or above the second
    bits = bits_of(line, host)
    st = {'mode': 'off', 'speed': 'LS', 'proto': 'CMD', 'free_at': None, 'n': 0, 'addr': 0, 'data': [],
          'kind': None, 'last_nacked': None, 'pending_hs': None}
    i = 0
    frame = None

    def value(bit):
        """The bit as the target's sampler reads it, or None if the reading depends on the phase."""
        d = bit.b - bit.a
        lo1, hi0 = thr[st['speed']]
        if d <= lo1 * Ts:
            return 1
        if d >= hi0 * Ts:
            return 0
        rep.fail('bit_decode', bit.a, 'low of %d cycles reads as 1 or 0 by phase at %s' % (d, st['speed']))
        return 1 if d < (lo1 + hi0) / 2 * Ts else 0

    def judge_host(bit, v):
        lo, hi = win[st['speed']][v]
        if bit.pull is not None and not lo - 1e-9 <= bit.pull <= hi + 1e-9:
            rep.fail('bit_low', bit.a, 'host low of %d cycles for a %d at %s, Table 3 wants %.1f to %.1f' % (
                bit.pull, v, st['speed'], lo, hi))

    def expect_sender():
        p = st['proto']
        if p == 'DATA' and st['kind'] == 'R':
            return 'target'
        return 'host'

    def end_frame(f, ack_bit):
        ack = None
        if ack_bit is not None:
            ack = value(ack_bit)
            if ack_bit.who == f['who']:
                rep.fail('frame', ack_bit.a, 'the %s sent the acknowledge bit of its own frame' % f['who'])
            if ack_bit.who == 'host':
                judge_host(ack_bit, ack)
        par_ok = f['par'] == (bin(f['val']).count('1') & 1)
        rep.frames.append((f['t'], f['who'], f['what'], f['val'], par_ok, ack))
        if f['who'] == 'host' and not par_ok:
            rep.fail('frame', f['t'], 'host frame %s %#x with wrong parity' % (f['what'], f['val']))
        if f['who'] == 'target' and ack == 1 and not par_ok:
            rep.fail('ack', ack_bit.a, 'host ACKed a target byte with wrong parity')
        nacked = ack == 0
        # retry rules
        prev = st['last_nacked']
        if prev is not None and prev[0] == f['who']:
            if (prev[1], prev[2]) != (f['what'], f['val']):
                rep.fail('retry', f['t'], 'NACKed %s frame %s %#x was followed by %s %#x, not sent again' % (
                    prev[0], prev[1], prev[2], f['what'], f['val']))
        st['last_nacked'] = (f['who'], f['what'], f['val']) if nacked else None
        if nacked or not par_ok or ack is None:
            return
        protocol(f)

    def protocol(f):
        p, v = st['proto'], f['val']
        if p == 'CMD':
            if v == 0:
                rep.transfers.append(('SRST',))
            elif v in (1, 2):
                st['kind'] = 'R' if v == 1 else 'W'
                st['proto'] = 'N'
            else:
                rep.fail('frame', f['t'], 'reserved command %s' % format(v, '03b'))
        elif p == 'N':
            if v == 0:
                rep.fail('sequence', f['t'], 'N = 0: 3.5.2 and 3.5.3 take 1 to 255 bytes')
            st['n'], st['proto'], st['addr'] = v, 'E', 0
        elif p in ('E', 'H', 'L'):
            st['addr'] = (st['addr'] << 8) | v
            st['proto'] = {'E': 'H', 'H': 'L', 'L': 'DATA'}[p]
            st['data'] = []
        elif p == 'DATA':
            st['data'].append(v)
            if len(st['data']) == st['n']:
                rep.transfers.append((st['kind'], st['addr'], tuple(st['data'])))
                if st['kind'] == 'W' and st['addr'] <= CSR < st['addr'] + st['n']:
                    st['pending_hs'] = 'HS' if (st['data'][CSR - st['addr']] >> 4) & 1 else 'LS'
                st['proto'] = 'CMD'

    while i < len(bits):
        bit = bits[i]
        mode = st['mode']
        if mode == 'off':
            ok, k = entry(bits, i, rep, ns)
            if ok:
                rep.events.append(('entry', bit.a))
                st['mode'] = 'wait_sync'
                i = k
            else:
                if bit.who == 'host':
                    rep.fail('entry', bit.a, 'host traffic before a whole entry sequence')
                i += 1
            continue
        if mode == 'wait_sync':
            if bit.who == 'host':
                if bit.pull is not None and bit.pull > 64 * Ts:
                    rep.events.append(('reset', bit.a))
                    if bit.pull < 128 * T:
                        rep.fail('reset', bit.a, 'communication reset of %d cycles, 3.6 wants 128 SWIM clocks (%.0f)'
                                 % (bit.pull, 128 * T))
                else:
                    rep.fail('sync_gap', bit.a, 'host bit before the target\'s synchronization frame')
                i += 1
                continue
            d = bit.b - bit.a
            if d > 64 * Ts:
                rep.events.append(('sync', bit.a, round(d / Ts, 1)))
                st.update(mode='active', speed='LS', proto='CMD', free_at=bit.b, last_nacked=None, pending_hs=None)
                frame = None
            else:
                rep.fail('frame', bit.a, 'target low of %d cycles where a synchronization frame was due' % d)
            i += 1
            continue
        # active
        if bit.who == 'host' and bit.pull is not None and bit.pull > 64 * Ts:
            rep.events.append(('reset', bit.a))
            if bit.pull < 128 * T:
                rep.fail('reset', bit.a, 'communication reset of %d cycles, 3.6 wants 128 SWIM clocks (%.0f)' % (
                    bit.pull, 128 * T))
            if frame is not None:
                rep.fail('frame', frame['t'], 'frame cut short by a communication reset')
            frame = None
            st['mode'] = 'wait_sync'
            i += 1
            continue
        if frame is None:
            # a header bit
            if st['free_at'] is not None and bit.who == 'host':
                gap = bit.a - st['free_at']
                if gap < ns(300):
                    rep.fail('sync_gap', bit.a, 'host frame %d cycles after the synchronization frame, 3.2 wants '
                             '300 ns released' % gap)
                st['free_at'] = None
            elif st['free_at'] is not None:
                st['free_at'] = None
            if st['pending_hs'] is not None:
                st['speed'], st['pending_hs'] = st['pending_hs'], None
            v = value(bit)
            want = expect_sender()
            if bit.who != want:
                if want == 'target' and bit.who == 'host' and v == 0:
                    rep.events.append(('cancel', bit.a))
                    st['proto'], st['kind'] = 'CMD', None
                else:
                    rep.fail('sequence', bit.a, '%s started a frame where the %s sends' % (bit.who, want))
            if bit.who == 'host':
                judge_host(bit, v)
                if v != 0:
                    rep.fail('frame', bit.a, 'host header %d, 3.4 wants 0' % v)
            elif v != 1:
                rep.fail('frame', bit.a, 'target header %d, 3.4 wants 1' % v)
            nb = 3 if (bit.who == 'host' and st['proto'] == 'CMD') else 8
            frame = {'t': bit.a, 'who': bit.who, 'what': 'cmd' if nb == 3 else 'byte', 'nb': nb, 'got': [],
                     'last': bit}
            i += 1
            continue
        # a bit inside a frame: data, parity, acknowledge
        tib = bit.a - frame['last'].b
        if frame['last'].who == 'host' and bit.who == 'host' and tib < T:
            rep.fail('inter_bit', bit.a, 'wire high %d cycles between host bits, under one SWIM clock' % tib)
        if len(frame['got']) < frame['nb'] + 1:            # data bits, then parity
            v = value(bit)
            if bit.who != frame['who']:
                rep.fail('frame', bit.a, '%s sent bit %d of a %s frame' % (bit.who, len(frame['got']) + 1,
                                                                         frame['who']))
            elif bit.who == 'host':
                judge_host(bit, v)
            frame['got'].append(v)
            frame['last'] = bit
            i += 1
            continue
        got = frame['got']
        frame['val'] = int(''.join(map(str, got[:frame['nb']])), 2)
        frame['par'] = got[frame['nb']]
        end_frame(frame, bit)
        frame = None
        i += 1
    if frame is not None:
        rep.fail('frame', frame['t'], 'frame cut short at the end of the record')
    if st['mode'] == 'off':
        rep.fail('entry', 0, 'no entry sequence')
    return rep


def entry(bits, i, rep, ns):
    """Is bits[i] the start of a whole entry sequence (3.2 steps 1 and 2, Figure 5)? Returns (ok, next index)."""
    if i + 9 > len(bits):
        return False, i
    b0 = bits[i]
    if b0.who != 'host' or b0.pull is None or b0.pull < ns(16000):
        return False, i
    seq = bits[i + 1:i + 9]
    if any(b.who != 'host' for b in seq):
        return False, i
    rises = [b0.b] + [b.b for b in seq]
    for k, b in enumerate(seq):
        period = ns(1e6 if k < 4 else 5e5)
        p = rises[k + 1] - rises[k]
        high = b.a - rises[k]
        low = b.b - b.a
        if abs(p - period) > 0.01 * period or abs(high - period / 2) > 0.01 * period or \
                abs(low - period / 2) > 0.01 * period:
            rep.fail('entry', b.a, 'entry pulse %d: period %d, high %d, low %d cycles; Figure 5 wants %d, half each'
                     % (k + 1, p, high, low, period))
            return False, i + 1
    return True, i + 9
