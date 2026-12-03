"""DSI checker, written from Tridonic's interface specification "DSI Digital Serial Interface", version 2.0 of
2001-07-20, before any DSI program existed. Python 3 standard library.

What the document says, by section:
  3.1    the forward channel: logic 1 is the high voltage, logic 0 the low one, the idle level is low, and a
         transmission bit lasts 833.3 us +-10%.
  4.1    Manchester code: each information bit is two transmission bits, the second inverted. Its figure draws a
         logical 1 as high then low, a falling edge in the middle, and a logical 0 as low then high.
  4.2    a frame is one start bit (logic 1, not coded), the data byte (Manchester, most significant bit first) and four
         stop bits (logic 0, not coded): 21 transmission bits, 17.5 ms, at 1200 transmission bits and 600 information
         bits a second. The minimum time between two frames, the settling time, is 5 ms.
  4.3.1  a receiver detects a faulty start or stop bit (a frame violation) and a violation of the Manchester code, and
         ignores such a frame; a timing violation shows as one of them.

The chip's pin carries the logic level to the bus through a non-inverting line driver (Appendix A draws the
principle), so high on the pin is logic 1, and the line idles low.

    import dsi_check
    rep = dsi_check.check(line)         line: a rig.Wave of the pin, one level per 20 ns cycle, from cycle 0

check() reads the line from cycle 0 to line.end. A frame starts at a rise from low. It returns a Report:
  rep.frames    [(cycle of the start bit's rise, value)] for every frame read whole with no finding of its own
  rep.info      one dict per frame found: start, value (None if unreadable), tbit_us (its mean transmission bit,
                over its transitions), end (its start plus 21 of its own transmission bits) and gap_us (from that
                end to the next frame's rise, None for the last)
  rep.first_rise  the cycle of the line's first rise, or None
  rep.found     {rule: [(cycle, text)]}, for the rules:
    idle    3.1  the line is low at cycle 0, and a frame starts only with a rise from low
    bit     3.1  inside a frame every run of one level lasts n transmission bits, n = round(run / 833.3 us), with n 1
                 or 2 (no frame has three equal transmission bits in a row before its stop bits, 4.1 and 4.2) and the
                 run n x 750 us to n x 916.7 us long: each transmission bit 833.3 us +-10%, measured run by run
    coding  4.1  each of the 8 data bits is a transmission bit then its inverse
    stop    4.2  the line stays low for the 4 stop bits after the data: the run that holds them lasts at least that
                 many transmission bits at their shortest, 750 us each
    settle  4.2  at least 5 ms from the end of a frame (its 4th stop bit) to the next frame's start bit; measured
                 from frames read whole, since a cut or broken frame has no end
    record       the last frame ends, stop bits included, before the record does
The 1200 transmission bits a second of 4.2 give the nominal 833.33 us; 3.1 writes it as 833.3 us.
"""

CLK = 50_000_000                # cycles a second: one level per 20 ns cycle
TBIT_US = 1e6 / 1200            # 4.2: 1200 transmission bits a second (3.1: 833.3 us)
TOL = 0.10                      # 3.1: +-10%
SETTLE_US = 5000.0              # 4.2: the minimum time between two frames
STOP_BITS = 4                   # 4.2
DATA_BITS = 8                   # 4.2: one data byte
FRAME_TBITS = 1 + 2 * DATA_BITS + STOP_BITS     # 21 (4.2)
RULES = ('idle', 'bit', 'coding', 'stop', 'settle', 'record')


class Report:
    def __init__(self):
        self.found = {r: [] for r in RULES}
        self.frames = []
        self.info = []

    def fail(self, rule, t, text):
        self.found[rule].append((t, text))

    @property
    def ok(self):
        return not any(self.found.values())

    def failed(self):
        """The rules that failed, in RULES order."""
        return [r for r in RULES if self.found[r]]

    def first(self, n=3):
        out = []
        for rule in RULES:
            out += ['%s at %d: %s' % (rule, t, x) for t, x in self.found[rule][:n]]
        return out[:2 * n]


def _changes(line):
    """[(cycle, level)] for every change after cycle 0, and the level at cycle 0."""
    t, v = list(line.t), list(line.v)
    if not t or t[0] > 0:
        t, v = [0] + t, [0] + v
    out = []
    lvl = v[0]
    for c, x in zip(t[1:], v[1:]):
        if x != lvl:
            out.append((c, x))
            lvl = x
    return out, v[0]


def check(line, clk=CLK):
    tb = TBIT_US * clk / 1e6            # cycles per transmission bit
    lo, hi = tb * (1 - TOL), tb * (1 + TOL)
    us = 1e6 / clk
    rep = Report()
    ch, first = _changes(line)
    end = line.end
    rep.first_rise = next((c for c, v in ch if v == 1), None)
    if first != 0:
        rep.fail('idle', 0, 'the line is high at cycle 0; 3.1 makes the idle level low')
    data_tbits = 1 + 2 * DATA_BITS      # the start bit and the 16 data transmission bits
    i, last = 0, None                   # last: the previous frame's info, for the settling time
    while i < len(ch):
        t0, v = ch[i]
        if v == 0:                      # a fall where no frame runs: the line was high while idle
            if not (i == 0 and first != 0):
                rep.fail('idle', t0, 'the line falls at %d with no frame running: it was high while idle' % t0)
            i += 1
            continue
        # a rise from low: a start bit. Walk the runs until the start bit and the data have been read.
        info = dict(start=t0, value=None, tbit_us=None, end=None, gap_us=None)
        if last is not None and last['end'] is not None:
            last['gap_us'] = gap = (t0 - last['end']) * us
            if gap < SETTLE_US:
                rep.fail('settle', t0, 'the frame at %d starts %.1f us after the end of the frame before; 4.2 asks '
                         'for at least %d us' % (t0, gap, SETTLE_US))
        rep.info.append(info)
        bits, count, lvl, t, j = [], 0, 1, t0, i + 1
        broken = whole_stop = False
        while True:
            more = j < len(ch)
            tn = ch[j][0] if more else end
            d = tn - t
            n = int(round(d / tb))
            remaining = data_tbits - count
            if lvl == 0 and (n > remaining or not more):
                # the last run: any low data transmission bits left, then the stop bits
                need = remaining + STOP_BITS
                if d < need * lo:
                    if more:
                        rep.fail('stop', tn, 'the line rises %.1f us after the frame\'s last transition; its last '
                                 'low data bits and %d stop bits need at least %.1f us (4.2)'
                                 % (d * us, STOP_BITS, need * lo * us))
                    else:
                        rep.fail('record', t, 'the record ends %.1f us into the frame\'s last run, before its %d '
                                 'stop bits end' % (d * us, STOP_BITS))
                    broken = True
                else:
                    whole_stop = True
                if remaining > 2 and more:
                    rep.fail('coding', t, 'the frame at %d stops after %d of its %d data transmission bits'
                             % (t0, count - 1, 2 * DATA_BITS))
                    broken = True
                bits += [0] * max(0, remaining)
                if count > 0:           # count transmission bits from the start bit's rise to this run
                    info['tbit_us'] = (t - t0) / count * us
                    info['end'] = t0 + FRAME_TBITS * (t - t0) / count
                break
            if not more:
                rep.fail('record', t, 'the record ends inside the frame at %d, the line high' % t0)
                broken = True
                break
            if lvl == 1 and count + n > data_tbits:
                rep.fail('stop', t, 'the line is high for %.1f us from the end of the data, where the stop bits are '
                         'low (4.2)' % (d * us))
                broken = True
                break
            if n < 1 or n > 2:
                rep.fail('bit', t, 'a run of %.1f us at level %d inside the frame at %d: %s' % (
                    d * us, lvl, t0, 'shorter than half a transmission bit' if n < 1 else
                    '%d transmission bits of one level' % n))
                broken = True
                break
            if not n * lo <= d <= n * hi:
                rep.fail('bit', t, 'a run of %.1f us is %d transmission bits of %.1f us each, outside 833.3 us '
                         '+-10%% (3.1)' % (d * us, n, d / n * us))
                broken = True
            bits += [lvl] * n
            count += n
            lvl ^= 1
            t = tn
            j += 1
        if not broken:
            pairs = [(bits[1 + 2 * k], bits[2 + 2 * k]) for k in range(DATA_BITS)]
            bad = [k for k, (a, b) in enumerate(pairs) if a == b]
            if bad:
                rep.fail('coding', t0, 'data bit D%d of the frame at %d is two equal transmission bits (4.1)'
                         % (DATA_BITS - 1 - bad[0], t0))
                broken = True
            else:
                info['value'] = sum(a << (DATA_BITS - 1 - k) for k, (a, _) in enumerate(pairs))
        if whole_stop and info['end'] is not None and info['end'] > end:
            rep.fail('record', end, 'the record ends before the frame at %d does, with its stop bits' % t0)
            broken = True
            whole_stop = False
        if not broken:
            rep.frames.append((t0, info['value']))
        if broken or not whole_stop:
            info['end'] = None          # settling is measured from frames read whole
        last = info
        if not broken:
            i = j                       # the rise that ends the last run starts the next frame
            continue
        # resynchronise at the next rise after a low run longer than two transmission bits, which no frame's
        # data holds
        j = max(j, i + 1)
        while j < len(ch) and not (ch[j][1] == 1 and ch[j - 1][1] == 0 and ch[j][0] - ch[j - 1][0] > 2 * hi):
            j += 1
        i = j
    return rep
