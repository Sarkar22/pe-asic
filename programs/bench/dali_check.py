"""DALI checker, written from the protocol documents before the program it judges.

Sources, all public:
- Microchip AN1465 (DS01465A, 2012), "Digitally Addressable Lighting Interface (DALI) Communication": the rate,
  1200 bit/s with an acceptable range of +-10%, so a half bit Te is 416.67 us; the forward frame (a start bit that is
  a logical 1, 8 address bits, 8 data bits and two stop bits of idle line, MSb first, 38 Te) and the backward frame
  (a start bit, 8 data bits and two stop bits, 22 Te); Figure 10, the frame timing; the Manchester bit, on the bus a
  1 low then high and a 0 high then low; Figure 5's isolated circuit, which inverts both directions, so its TX and RX
  pins are high while the bus is low.
- NEC U17333EE1V0AN00 (2004), "Digital Addressable Lighting Interface (DALI)", section 2.2: bit time 833 us +-10%,
  the 19-bit and 11-bit frames, stop bits at the physical high level.
- TI SLAA422A, section 4.4: more than 22 Te between two forward frames, and 7 Te to 22 Te from a forward frame to its
  backward frame.

A line is a recorded Wave and the level at which it means "bus low": 1 for the TX and RX pins of AN1465's circuit,
0 for the bus itself.

frames() splits a line into bursts of edges and decodes each one:
  - a frame starts where the bus falls from idle;
  - every interval between two edges is Te or 2 Te, within 10% (the documents' +-10%);
  - every bit has its edge in the middle (a 2 Te interval may only run from one bit's middle to the next one's), and
    that edge gives the bit: the bus rising is a 1;
  - the bus is high (idle) after the last bit, and stays idle for the two stop bits, 4 Te less 10%;
  - 17 bits make a forward frame and 9 a backward frame, the start bit included; any other count is not a frame.
check() judges a control device:
  - on its TX pin: every burst of edges a correct forward frame (so TX never holds the bus low outside one), and the
    frames, in order, the ones it was asked to send;
  - on the bus line (the RX pin of AN1465's circuit, which shows the bus, the control device's own frames included),
    the timing of Figure 10, each gap measured from the end of the frame before it, its two stop bits included: a
    forward frame starts at least 22 Te after the frame before it, forward or backward; a backward frame starts 7 Te
    to 22 Te after its forward frame (that one is the control gear's rule, reported apart); after bus activity that
    is not a frame, the next forward frame starts at least 26 Te after its last edge, the gap a backward frame ending
    there would need (this checker's own reading: the documents give no rule for a damaged frame).
TB3200, Microchip's later note for the DALI 2.0 edition, gives other figures (a backward frame 5.5 ms to 10.5 ms
after its forward frame, a forward frame at least 2.4 ms after a backward one). This checker takes AN1465's Figure 10
throughout; a control device that keeps it keeps TB3200's forward frame rules as well.

Times are in cycles of the chip's 50 MHz clock. Python 3 standard library only.
"""

CLK = 50_000_000
TE = CLK / 2400.0                       # half a bit at 1200 bit/s: 20,833.3 cycles
TOL = 0.10                              # the documents' +-10%


def _kind(d, te):
    if abs(d - te) <= TOL * te:
        return 1
    if abs(d - 2 * te) <= TOL * 2 * te:
        return 2
    return 0


class Frame:
    def __init__(self, t0):
        self.t0 = t0                    # the bus falls: the start bit begins
        self.bits = []
        self.end = None                 # the end of the last bit
        self.last = t0                  # the last edge
        self.kind = None                # 'forward', 'backward' or None
        self.errors = []
        self.addr = self.data = None

    def value(self):
        if self.kind == 'forward':
            return (self.addr, self.data)
        if self.kind == 'backward':
            return self.data
        return None

    def __repr__(self):
        return 'Frame(%s at %d: %s%s)' % (self.kind, self.t0, _hx(self.value()),
                                          ' errors %s' % self.errors if self.errors else '')


def frames(w, active=1, lo=0, hi=None, te=TE):
    """Every burst of edges on the line between lo and hi, decoded. A burst is a run of edges less than 2 Te + 10%
    apart."""
    hi = w.end if hi is None else hi
    edges = [(t, 0 if v == active else 1) for t, v in w.edges(lo, hi)]      # the bus level after each edge
    out = []
    if w.at(lo) == active:
        f = Frame(lo)
        f.errors.append('the bus is low at cycle %d, where the record starts' % lo)
        out.append(f)
    i = 0
    while i < len(edges):
        j = i + 1
        while j < len(edges) and edges[j][0] - edges[j - 1][0] <= 2 * te * (1 + TOL):
            j += 1
        out.append(_decode(edges[i:j], te))
        i = j
    for a, b in zip(out, out[1:]):      # two stop bits of idle line after each frame
        if a.end is not None and not a.errors and b.t0 - a.end < 4 * te * (1 - TOL):
            a.errors.append('the next edge %.2f Te after the last bit, inside the two stop bits'
                            % ((b.t0 - a.end) / te))
    return out


def _decode(burst, te):
    t0, lvl = burst[0]
    f = Frame(t0)
    f.last = burst[-1][0]
    if lvl != 0:
        f.errors.append('the burst starts with the bus rising, not falling from idle')
        return f
    p, prev = 0, t0
    for t, lvl in burst[1:]:
        k = _kind(t - prev, te)
        if not k:
            f.errors.append('an interval of %.3f Te from cycle %d, not Te or 2 Te within 10%%' % ((t - prev) / te,
                                                                                                  prev))
            return f
        if k == 2 and p % 2 == 0:
            f.errors.append('no edge in the middle of the bit that starts at cycle %d' % prev)
            return f
        p += k
        if p % 2 == 1:
            f.bits.append(lvl)          # a mid-bit edge: the bus rising is a 1
        prev = t
    if p % 2 == 1:
        n = (p + 1) // 2
        f.end = prev + te
        left_low = f.bits[-1] != 1
    else:
        n = p // 2
        f.end = prev
        left_low = burst[-1][1] != 1
    if left_low:
        f.errors.append('the bus is left low after the last bit')
        f.end = None
        return f
    if n == 17:
        f.kind = 'forward'
        f.addr = sum(b << (7 - i) for i, b in enumerate(f.bits[1:9]))
        f.data = sum(b << (7 - i) for i, b in enumerate(f.bits[9:17]))
    elif n == 9:
        f.kind = 'backward'
        f.data = sum(b << (7 - i) for i, b in enumerate(f.bits[1:9]))
    else:
        f.errors.append('%d bits with the start bit: neither a forward frame (17) nor a backward frame (9)' % n)
    return f


class Report:
    def __init__(self):
        self.tx = []                    # frames on the TX pin
        self.bus = []                   # frames on the bus line
        self.findings = []              # (rule, cycle, text): the control device's rules
        self.gear = []                  # (rule, cycle, text): the control gear's reply window

    def add(self, rule, t, text, gear=False):
        (self.gear if gear else self.findings).append((rule, t, text))

    def rules(self):
        return sorted(set(r for r, _, _ in self.findings))

    def first(self):
        return ['%s at cycle %s: %s' % x for x in self.findings[:4]]

    @property
    def ok(self):
        return not self.findings


def check(tx, bus, expect, tx_active=1, bus_active=1, lo=0, hi=None, te=TE):
    """tx and bus are Waves; expect is the list of (address byte, data byte) the control device was asked to send, in
    order. Returns a Report."""
    r = Report()
    r.tx = frames(tx, tx_active, lo, hi, te)
    for f in r.tx:
        if f.errors:
            r.add('tx frame', f.t0, '; '.join(f.errors))
        elif f.kind != 'forward':
            r.add('tx frame', f.t0, 'a %s frame on TX, not a forward frame' % f.kind)
    sent = [f for f in r.tx if f.kind == 'forward' and not f.errors]
    got = [f.value() for f in sent]
    expect = list(expect)
    if got != expect:
        k = next((i for i, (g, e) in enumerate(zip(got, expect)) if g != e), min(len(got), len(expect)))
        r.add('tx content', sent[k].t0 if k < len(sent) else None, 'frame %d: sent %s, asked for %s (%d sent, %d '
              'asked)' % (k, _hx(got[k]) if k < len(got) else '-', _hx(expect[k]) if k < len(expect) else '-',
                          len(got), len(expect)))
    r.bus = frames(bus, bus_active, lo, hi, te)
    prev = None
    for f in r.bus:
        if prev is not None:
            if prev.errors or prev.end is None:
                gap, need, what = (f.t0 - prev.last) / te, 26, 'a damaged frame\'s last edge'
            else:
                gap, need, what = (f.t0 - prev.end - 4 * te) / te, 22, 'the end of the frame before (with its stop ' \
                                                                       'bits)'
            if f.kind == 'forward' and not f.errors and gap < need:
                r.add('gap', f.t0, 'a forward frame %.2f Te after %s, under %d Te' % (gap, what, need))
            if f.kind == 'backward' and not f.errors:
                if prev.kind == 'forward' and not prev.errors:
                    if not 7 <= gap <= 22:
                        r.add('reply window', f.t0, 'a backward frame %.2f Te after its forward frame\'s end (with '
                              'the stop bits), not 7 to 22 Te' % gap, gear=True)
                else:
                    r.add('reply window', f.t0, 'a backward frame after %s, not after a forward frame' % (
                        'a damaged frame' if prev.errors else 'a backward frame'), gear=True)
        prev = f
    return r


def _hx(v):
    if isinstance(v, tuple):
        return '%02X %02X' % v
    return '%02X' % v if isinstance(v, int) else str(v)


# ---------------------------------------------------------------------------------------------------------------
# self-test: lines built straight from AN1465 (Manchester bits, the two frames, Figure 10's gaps), one good record
# that passes, and one damaged record per rule that fails exactly that rule

class Line:
    """A minimal Wave over [(cycle, level)], level `idle` before the first change."""

    def __init__(self, changes, end, idle=0):
        self.t, self.v = [0], [idle]
        for t, v in sorted(changes):
            if t == self.t[-1]:
                self.v[-1] = v
            elif v != self.v[-1]:
                self.t.append(t)
                self.v.append(v)
        self.end = end

    def at(self, c):
        lvl = self.v[0]
        for t, v in zip(self.t, self.v):
            if t <= c:
                lvl = v
        return lvl

    def edges(self, lo=0, hi=None):
        hi = self.end if hi is None else hi
        return [(t, v) for t, v in zip(self.t[1:], self.v[1:]) if lo <= t < hi]


def manchester(bits, t0, te=TE, active=1, stretch=None, drop=None):
    """Line levels for one frame from t0: per AN1465 a 1 is bus low then high, a 0 high then low, and the line idles
    after the last bit. stretch=(i, f) makes half bit i last f Te; drop=i leaves out the mid-bit edge of bit i.
    Returns the changes and the end of the last bit."""
    halves = []
    for b in bits:
        halves += [0, 1] if b else [1, 0]
    out, t = [], float(t0)
    for i, h in enumerate(halves):
        if not (drop is not None and i == 2 * drop + 1):
            out.append((int(round(t)), active if h == 0 else 1 - active))
        t += te * (stretch[1] if stretch and stretch[0] == i else 1)
    out.append((int(round(t)), 1 - active))
    return out, t


def bits_of(v, n):
    return [(v >> (n - 1 - i)) & 1 for i in range(n)]


def build(items, lead=30, te=TE, damage=None):
    """items: ('f', address, data, gap) or ('b', data, gap), gap in Te from the end of the frame before, its stop bits
    included; the first frame starts lead Te into the record. damage(k) gives manchester() keywords for item k, or
    'bits' for other bits. Returns (TX changes, bus changes, end): TX carries the forward frames, the bus all of
    them, both active high as AN1465's RX and TX pins are."""
    tx, bus, prev = [], [], None
    for k, it in enumerate(items):
        t0 = lead * te if prev is None else prev + 4 * te + it[-1] * te
        bits = [1] + (bits_of(it[1] << 8 | it[2], 16) if it[0] == 'f' else bits_of(it[1], 8))
        kw = dict(damage(k)) if damage else {}
        bits = kw.pop('bits', bits)
        ch, prev = manchester(bits, t0, te, **kw)
        bus += ch
        if it[0] == 'f':
            tx += ch
    return tx, bus, int(prev + 30 * te)


def selftest():
    """[(name, ok, detail)]: the good record passes; each damaged one fails exactly the rule named."""
    good = [('f', 0xFE, 0xFE, 0), ('f', 0x07, 0x91, 22.5), ('b', 0xFF, 7.5), ('f', 0x07, 0xA0, 22.5),
            ('b', 0x5A, 21.5), ('f', 0xA3, 0x2A, 22.5)]
    want = [(0xFE, 0xFE), (0x07, 0x91), (0x07, 0xA0), (0xA3, 0x2A)]

    def run(items, damage=None, expect=None, tx_extra=()):
        tx, bus, end = build(items, damage=damage)
        if expect is None:
            expect = [(i[1], i[2]) for i in items if i[0] == 'f']
        return check(Line(tx + list(tx_extra), end), Line(bus, end), expect)

    out = []
    r = run(good)
    vals = [f.value() for f in r.bus]
    out.append(('a record built from AN1465 passes: 4 forward and 2 backward frames, gaps at Figure 10\'s limits',
                r.ok and not r.gear and vals == [(0xFE, 0xFE), (0x07, 0x91), 0xFF, (0x07, 0xA0), 0x5A, (0xA3, 0x2A)],
                '%s %s %s' % (r.first(), r.gear, r.bus)))

    def bad(name, rules, items=good, gear=(), **kw):
        """rules: the control device's rules the record must fail, exactly; gear: the control gear's, exactly. A
        damaged forward frame is also missing from what TX sent (tx content), and a reply after it follows a damaged
        frame (reply window)."""
        r = run(items, **kw)
        got = sorted(set(x[0] for x in r.findings))
        got_gear = sorted(set(x[0] for x in r.gear))
        out.append((name, got == sorted(rules) and got_gear == sorted(gear), 'rules %s, gear %s; %s; %s' % (
            got, got_gear, r.first(), r.gear[:2])))

    damaged = ['tx frame', 'tx content']
    # 0xFE: every bit a 1, so half bit 3 (bit 1's second half) has an edge at each end
    bad('a half bit 12% long fails', damaged, damage=lambda k: dict(stretch=(3, 1.12)) if k == 0 else {})
    bad('a half bit 12% short fails', damaged, damage=lambda k: dict(stretch=(3, 0.88)) if k == 0 else {})
    bad('a bit with no mid-bit edge fails', damaged, gear=['reply window'],
        damage=lambda k: dict(drop=5) if k == 3 else {}, expect=want)
    bad('15 data bits fail', damaged, gear=['reply window'],
        damage=lambda k: dict(bits=[1] + bits_of(0x0791 >> 1, 15)) if k == 1 else {}, expect=want)
    bad('a frame sent LSb first fails', ['tx content'],
        damage=lambda k: dict(bits=[1] + bits_of(0x0791, 16)[::-1]) if k == 1 else {}, expect=want)
    bad('a forward frame 21 Te after a forward frame fails', ['gap'],
        items=[('f', 0xFE, 0xFE, 0), ('f', 0x07, 0x91, 21)])
    bad('a forward frame 21 Te after a backward frame fails', ['gap'], items=good[:3] + [('f', 0x07, 0xA0, 21)])
    t = 70 * TE
    bad('TX holding the bus low for 3 Te fails', ['tx frame'], items=good[:1],
        tx_extra=[(int(t), 1), (int(t + 3 * TE), 0)])
    bad('a backward frame 6 Te after its forward frame fails the reply window', [], gear=['reply window'],
        items=good[:2] + [('b', 0xFF, 6)])
    bad('a backward frame 23 Te after its forward frame fails the reply window', [], gear=['reply window'],
        items=good[:2] + [('b', 0xFF, 23)])
    bad('a frame missing from TX fails', ['tx content'], expect=want + [(0xFF, 0x00)])
    bad('a forward frame 22 Te after a damaged frame\'s last edge fails', ['gap'],
        items=[('f', 0xFE, 0xFE, 0), ('b', 0xFF, 10), ('f', 0x07, 0xA0, 21 - 4)],
        damage=lambda k: dict(drop=3) if k == 1 else {})
    bad('a damaged frame then a forward frame 27 Te after its last edge passes', [],
        items=[('f', 0xFE, 0xFE, 0), ('b', 0xFF, 10), ('f', 0x07, 0xA0, 22)],
        damage=lambda k: dict(drop=3) if k == 1 else {})
    return out
