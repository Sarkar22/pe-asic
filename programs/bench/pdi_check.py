"""AVR PDI checker, written from Atmel's XMEGA AU manual (8331F-AVR-04/2013), chapter 32 "Program and Debug Interface",
before advanced/avr_pdi.s was ported to today's instruction set, though after the program's first version of
2026-10-31. Section, figure and table numbers are the manual's. The one number the manual leaves to the
device datasheet, the external reset pulse width of 32.3.1, is tEXT of the ATxmega A4U datasheet (8387H), Table
36-18: 95 ns typical, 1000 ns maximum. Python 3 standard library.

The input is the programmer's two pins at the pad, one level per 20 ns cycle, as rig.Wave records (or anything with
the same .t, .v and .end):
  clk     PDI_CLK, which the programmer drives (32.3: the Reset pin)
  line    PDI_DATA: the wire, the programmer's drive, the PDI's drive and the PDI's pull resistor (32.3)
  oe      1 while the programmer drives PDI_DATA
  out     the level the programmer drives (meaningful while oe is 1)

    import pdi_check
    rep = pdi_check.check(clk, line, oe, out)
    rep.ok, rep.failed(), rep.frames, rep.insns

Checks, each a list of findings with their cycles:
  enable       32.3.1 and Figure 32-3: PDI_DATA held high by the programmer for longer than tEXT (1 us) before the
               first PDI_CLK cycle, that cycle starting within 100 us after it, and PDI_DATA kept high for the
               first 16 PDI_CLK cycles. The PDI starts disabled, and a disabled PDI ignores everything else
  activity     32.3.2: a PDI_CLK period longer than 100 us (a clock below about 10 kHz) disables the PDI; a programmer
               start bit after that without a new enable sequence fails
  edges        32.3.4 and Figure 32-6: while the PDI is enabled, the programmer moves the level of PDI_DATA, by
               driving another level or by starting to drive, only while PDI_CLK is low (data is set up on the falling
               edge and sampled on the rising one), never in the cycle of a rising edge. Letting go of PDI_DATA needs no
               edge: the bus keeper holds the level (32.3.8)
  frame        32.3.3 and Figure 32-4: every programmer frame is a start bit (0), 8 data bits least significant first,
               an even parity bit and two stop bits (1); a BREAK is 12 or more bits low, an IDLE 12 or more high
  contention   32.3.8: the programmer never drives PDI_DATA while the wire shows another level, and has let go of
               PDI_DATA when the PDI's start bit is sampled
  guard        32.3.7: after the PDI's last frame the programmer sends at least one IDLE bit, driving PDI_DATA high,
               before its own next start bit
  sequence     32.5.6 and Figure 32-14: instructions and their operands, multi-byte operands little endian (32.6.2),
               REPEAT running the next instruction count + 1 times (32.5.6.8), KEY with 8 bytes; after LDS, LD and
               LDCS the programmer sends nothing until the PDI's data has come, except a BREAK (32.5.4)

Changed after the port: activity now fails a start bit sent to a disabled PDI, as this docstring had said; the code
only recorded the disable.

The PDI's side is decoded as it arrives, with its errors, and judged by the bench, not here: its frames are in
frames as ('pdi', cycle, data, parity_ok, stop1, stop2) beside the programmer's ('prog', ...). insns lists the
instructions the PDI accepted, as (name, operand bytes, data bytes the programmer sent, data bytes the PDI sent),
plus ('BREAK',), ('ENABLE',) and ('DISABLED',). After a programmer frame with a parity or frame error, or a BREAK
while the PDI is sending (a collision), the PDI ignores everything up to the next BREAK it receives (32.3.6, 32.5.4).
"""

OPS = {0: 'LDS', 1: 'LD', 2: 'STS', 3: 'ST', 4: 'LDCS', 5: 'REPEAT', 6: 'STCS', 7: 'KEY'}


class Report:
    NAMES = ('enable', 'activity', 'edges', 'frame', 'contention', 'guard', 'sequence')

    def __init__(self):
        self.found = {n: [] for n in self.NAMES}
        self.frames = []
        self.insns = []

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


def _at(w):
    import bisect

    def f(c):
        i = bisect.bisect_right(w.t, c) - 1
        return w.v[i] if i >= 0 else 0
    return f


def check(clk, line, oe, out, cycle_ns=20.0, t_ext_ns=1000.0):
    rep = Report()
    us = lambda x: x * 1000.0 / cycle_ns
    L, OE, OUT, CK = _at(line), _at(oe), _at(out), _at(clk)
    edges = [(t, v) for t, v in zip(clk.t, clk.v)]
    rises = [t for t, v in edges if v == 1]
    falls = [t for t, v in edges if v == 0]
    end = max(clk.end, line.end, oe.end, out.end)
    enabled = False
    state = {'err': False, 'tx': False, 'pend_rx': 0, 'insn': None, 'need': [], 'got': [], 'rep': 0, 'name': None,
             'ops': [], 'wr': [], 'rd': [], 'last_pdi_end': None, 'idle_since_pdi': 0, 'rep_next': 0}

    def start_insn(t, b):
        op = b >> 5
        name = OPS[op]
        a = (b >> 2) & 3
        s = b & 3
        st = state
        st.update(name=name, ops=[], wr=[], rd=[], byte=b)
        times = 1
        if name in ('LD', 'ST') and st['rep_next']:
            times = st['rep_next'] + 1
        if name not in ('REPEAT', 'KEY'):
            st['rep_next'] = 0 if name in ('LD', 'ST') else st['rep_next']
        if name == 'LDS':
            st['need'] = [('op', a + 1), ('rd', s + 1)]
        elif name == 'STS':
            st['need'] = [('op', a + 1), ('wr', s + 1)]
        elif name == 'LD':
            st['need'] = [('rd', (s + 1) * times)]
            if a == 3:
                rep.fail('sequence', t, 'LD with pointer mode 11, reserved in Figure 32-14')
        elif name == 'ST':
            st['need'] = [('wr', (s + 1) * times)]
            if a == 3:
                rep.fail('sequence', t, 'ST with pointer mode 11, reserved in Figure 32-14')
        elif name == 'LDCS':
            st['need'] = [('rd', 1)]
            if b & 15 > 2:
                rep.fail('sequence', t, 'LDCS of reserved register %d' % (b & 15))
        elif name == 'STCS':
            st['need'] = [('wr', 1)]
            if b & 15 > 2:
                rep.fail('sequence', t, 'STCS of reserved register %d' % (b & 15))
        elif name == 'REPEAT':
            st['need'] = [('op', s + 1)]
            if b & 0x1C:
                rep.fail('sequence', t, 'REPEAT with bits 4..2 set (%#04x)' % b)
        elif name == 'KEY':
            st['need'] = [('op', 8)]
            if b & 0x1F:
                rep.fail('sequence', t, 'KEY with bits 4..0 set (%#04x)' % b)
        finish_if_done(t)

    def finish_if_done(t):
        st = state
        while st['need'] and st['need'][0][1] == 0:
            st['need'].pop(0)
        if st['name'] and not st['need']:
            ops = st['ops']
            rep.insns.append((st['name'], tuple(ops), tuple(st['wr']), tuple(st['rd'])))
            if st['name'] == 'REPEAT':
                st['rep_next'] = sum(x << (8 * k) for k, x in enumerate(ops))
            st['name'] = None
        st['tx'] = bool(st['need']) and st['need'][0][0] == 'rd'

    def take(t, who, b):
        st = state
        if st['name'] is None:
            if who != 'prog':
                rep.fail('sequence', t, 'the PDI sent %#04x with no instruction asking for it' % b)
                return
            start_insn(t, b)
            return
        kind, n = st['need'][0]
        if kind == 'rd':
            if who != 'pdi':
                rep.fail('sequence', t, 'programmer sent %#04x while the PDI owed %d byte(s) of %s' % (
                    b, n, st['name']))
                return
            st['rd'].append(b)
        else:
            if who != 'prog':
                rep.fail('sequence', t, 'the PDI sent %#04x while %s wanted the programmer\'s byte' % (b, st['name']))
                return
            (st['ops'] if kind == 'op' else st['wr']).append(b)
        st['need'][0] = (kind, n - 1)
        finish_if_done(t)

    # enable sequence and activity, then bits at each rising edge
    changes = sorted(set(line.t) | set(oe.t) | set(out.t))
    spans = []          # [start, stop) of each enabled stretch
    i = 0
    bits = []           # (rise cycle, level, programmer drives)
    last_rise = None
    while i < len(rises):
        r = rises[i]
        if not enabled and spans and L(r) == 0 and OE(r):
            bits.append((-r, 0, 1))         # a start bit the disabled PDI won't see
        if not enabled:
            # the first PDI_CLK cycle starts at the fall before this rise
            f = max([x for x in falls if x < r], default=None)
            if f is None:
                i += 1
                continue
            # how long has the programmer held PDI_DATA high before f
            cond = lambda c: L(c) == 1 and OE(c) == 1 and OUT(c) == 1
            t0 = f
            for c in reversed([x for x in changes if x <= f]):
                if not cond(c):
                    break
                t0 = c
                if c == 0 or not cond(c - 1):
                    break
            held = f - t0
            if L(f) != 1 or OE(f) != 1:
                i += 1
                continue
            if held <= t_ext_ns / cycle_ns:
                rep.fail('enable', f, 'PDI_DATA high for %d cycles before PDI_CLK started; 32.3.1 wants longer than '
                         'the reset pulse width, %.0f' % (held, t_ext_ns / cycle_ns))
                i += 1
                continue
            if held > t_ext_ns / cycle_ns + us(100):
                rep.fail('enable', f, 'first PDI_CLK cycle %d cycles after PDI_DATA rose, past 100 us after the reset '
                         'function was disabled' % held)
                i += 1
                continue
            first16 = rises[i:i + 16]
            if len(first16) < 16 or any(L(x) != 1 for x in first16):
                rep.fail('enable', f, 'PDI_DATA not high for the first 16 PDI_CLK cycles')
                i += 1
                continue
            gaps = [b - a for a, b in zip([f] + first16, first16)]
            if max(gaps) > us(100):
                rep.fail('enable', f, 'PDI_CLK period of %d cycles inside the enable sequence' % max(gaps))
            enabled = True
            spans.append([first16[-1], end])
            rep.insns.append(('ENABLE',))
            state.update(err=False, tx=False, name=None, need=[], rep_next=0)
            last_rise = first16[-1]
            i += 16
            continue
        if last_rise is not None and r - last_rise > us(100):
            enabled = False
            spans[-1][1] = last_rise + int(us(100))
            rep.insns.append(('DISABLED',))
            bits.append(None)
            last_rise = None
            continue                    # this rise may start a new enable sequence
        last_rise = r
        drv = OE(r)
        v = L(r)
        if drv and OUT(r) != v:
            rep.fail('contention', r, 'programmer drives %d, the wire shows %d' % (OUT(r), v))
        bits.append((r, v, drv))
        i += 1

    # 32.3.4: while the PDI is enabled, the level the programmer puts on PDI_DATA changes only while PDI_CLK is low.
    # Letting go needs no edge: the bus keeper holds the level (32.3.8).
    for a, b in spans:
        for t in changes:
            if not a < t < b or CK(t) == 0:
                continue
            if OE(t) and (OE(t - 1) and OUT(t) != OUT(t - 1) or not OE(t - 1) and OUT(t) != L(t - 1)):
                rep.fail('edges', t, 'programmer moved PDI_DATA to %d while PDI_CLK is high' % OUT(t))

    # contention at every cycle, not only at the edges
    for t in sorted(set(list(oe.t) + list(out.t) + list(line.t))):
        if t < end and OE(t) and OUT(t) == 1 and L(t) == 0:
            rep.fail('contention', t, 'programmer drives 1 while the wire is low')
            break

    # frames
    k = 0
    prog_idle = 0
    pdi_done = False
    zeros = 0
    while k < len(bits):
        b = bits[k]
        if b is None:
            state.update(err=False, tx=False, name=None, need=[])
            pdi_done = False
            k += 1
            continue
        if b[0] < 0:
            if b[2]:
                rep.fail('activity', -b[0], 'programmer start bit to a disabled PDI, with no new enable sequence')
            k += 1
            continue
        r, v, drv = b
        if v == 1:
            if drv and pdi_done:
                prog_idle += 1
            k += 1
            continue
        # a start bit: 12 bits from here
        frame = bits[k:k + 12]
        if len(frame) < 12 or any(x is None for x in frame):
            rep.fail('frame', r, 'frame cut short')
            break
        who = 'prog' if drv else 'pdi'
        vals = [x[1] for x in frame]
        if not any(vals):
            # BREAK: 12 or more low bits
            n = 12
            while k + n < len(bits) and bits[k + n] is not None and bits[k + n][1] == 0:
                n += 1
            if who != 'prog':
                rep.fail('frame', r, 'a BREAK from the PDI side')
            rep.frames.append((who, r, None, None, None, None))
            if state['tx']:
                state['err'] = True     # a collision: the PDI waits for the next BREAK
                state['tx'] = False
                state['name'], state['need'] = None, []
            else:
                state['err'] = False
                state['name'], state['need'] = None, []
                rep.insns.append(('BREAK',))
            state['rep_next'] = 0
            pdi_done = False
            k += n
            continue
        if who == 'prog' and any(x[2] == 0 for x in frame):
            rep.fail('contention', r, 'programmer frame with PDI_DATA let go inside it')
        if who == 'pdi' and any(x[2] for x in frame):
            rep.fail('contention', r, 'programmer drove PDI_DATA inside a PDI frame')
        data = sum(vals[1 + j] << j for j in range(8))
        par_ok = (sum(vals[1:9]) + vals[9]) % 2 == 0
        s1, s2 = vals[10], vals[11]
        rep.frames.append((who, r, data, par_ok, s1, s2))
        if who == 'prog':
            if pdi_done and prog_idle < 1:
                rep.fail('guard', r, 'programmer start bit with no IDLE bit after the PDI\'s last frame')
            pdi_done = False
            if not (par_ok and s1 and s2):
                rep.fail('frame', r, 'programmer frame %#04x: parity %s, stop bits %d %d' % (
                    data, 'ok' if par_ok else 'wrong', s1, s2))
                state['err'] = True
                state['name'], state['need'], state['tx'] = None, [], False
            elif not state['err']:
                take(r, 'prog', data)
        else:
            pdi_done, prog_idle = True, 0
            if not state['err']:
                if par_ok and s1 and s2:
                    take(r, 'pdi', data)
                else:
                    take(r, 'pdi', data)        # the programmer is told by its flags; the count goes on
        k += 12
    if state['name'] and state['need'] and state['need'][0][0] == 'rd':
        rep.fail('sequence', end, '%s ended with %d byte(s) of the PDI\'s data still due' % (
            state['name'], state['need'][0][1]))
    return rep
