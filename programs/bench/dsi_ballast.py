"""A DSI ballast's receiver, the other side of the bus for a DSI control unit, written from Tridonic's DSI
specification V2.0 (2001-07-20). It reads the forward channel the way a ballast's microcontroller would, one sample
a cycle, and keeps the frames that 4.3.1 lets it take. Python 3 standard library.

  3.1    the line idles low; a transmission bit lasts 833.3 us +-10%
  4.1    each data bit is a transmission bit then its inverse; a logical 1 is high then low
  4.2    a start bit (logic 1), the byte most significant bit first, four stop bits (logic 0)
  4.3.1  a faulty start or stop bit, or a Manchester violation: the frame is ignored; a timing violation shows as one
  5.1    n = 0 is standby, n = 1 to 255 is X(n) = 10^((n - 1) / 127) percent of arc power

How it reads, unlike bench/dsi_check.py, which measures the runs between edges: it waits for a rise from low, the
start bit's edge, then samples each of the frame's 21 transmission bits in its middle. Its grid restarts at every edge
within a quarter of a transmission bit of a boundary it expects, so a sender's 10% doesn't add up over a frame; an
edge farther than that from every boundary is a timing violation. After the fourth stop bit's sample it waits for the
next rise from low.

    b = Ballast(pin)        pin: the uo pin it listens to; a rig Device, or call b.level_at(cycle, level)
    b.taken                 [(cycle of the start edge, n)] for every frame taken
    b.ignored               [(cycle of the start edge, reason)] for every frame ignored
    b.n, b.arc              the last n taken (None before one) and its X(n) in percent (0.0 for standby)

broken= plants a fault in the model, for the bench's teeth: 'lsb' reads the byte least significant bit first,
'swapped' reads a logical 1 as low then high, 'nostop' takes a frame whatever its stop bits are.
"""
from rig import Device

CLK = 50_000_000
TBITS = 21                      # 4.2: start, 16 data transmission bits, 4 stop bits


def arc_power(n):
    """5.1: percent of arc power for value n; 0 is standby."""
    return 0.0 if n == 0 else 10 ** ((n - 1) / 127)


class Ballast(Device):
    def __init__(self, pin, broken=None, clk=CLK):
        self.pin = pin
        self.broken = broken
        self.tb = clk / 1200.0          # 4.2: 1200 transmission bits a second
        self.prev = 0
        self.busy = False
        self.taken, self.ignored = [], []
        self.n, self.arc = None, None

    def step(self, c, uo, io):
        self.level_at(c, (uo >> self.pin) & 1)

    def level_at(self, c, lv):
        if not self.busy:
            if lv == 1 and self.prev == 0:          # a rise from low: the start bit's edge, boundary 0
                self.busy = True
                self.t0 = c
                self.anchor = (c, 0)                # an edge seen at boundary k: (cycle, k)
                self.k = 0                          # the transmission bit to sample next
                self.samples = []
                self.fault = None
        else:
            if lv != self.prev:
                ac, ak = self.anchor
                pos = ak + (c - ac) / self.tb
                kb = int(round(pos))
                if abs(pos - kb) <= 0.25:
                    self.anchor = (c, kb)
                elif self.fault is None:
                    self.fault = 'an edge %.2f transmission bits from the nearest boundary' % (pos - kb)
            ac, ak = self.anchor
            if c >= ac + (self.k - ak + 0.5) * self.tb:
                self.samples.append(lv)
                self.k += 1
                if self.k == TBITS:
                    self.finish()
        self.prev = lv

    def finish(self):
        self.busy = False
        s = self.samples
        pairs = [(s[1 + 2 * k], s[2 + 2 * k]) for k in range(8)]
        if self.broken == 'swapped':
            bits = [b for _, b in pairs]
        else:
            bits = [a for a, _ in pairs]
        if self.broken == 'lsb':
            bits.reverse()
        why = self.fault
        if why is None and s[0] != 1:
            why = 'start bit sampled low'
        if why is None and any(a == b for a, b in pairs):
            why = 'a Manchester violation'
        if why is None and self.broken != 'nostop' and any(s[17:21]):
            why = 'a stop bit sampled high'
        if why:
            self.ignored.append((self.t0, why))
            return
        n = sum(b << (7 - k) for k, b in enumerate(bits))
        self.taken.append((self.t0, n))
        self.n, self.arc = n, arc_power(n)
