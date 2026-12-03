"""DALI: extra/dali.s, the chip as a DALI control device, sending forward frames that the host posts and reading the
control gear's backward frames.

Judged at the pins by bench/dali_check.py, which was written from the documents before the program: Microchip AN1465
(frames, the Manchester bit, Figure 10's frame timing, Figure 5's transceiver), NEC U17333EE1V0AN00 section 2.2 and
TI SLAA422A section 4.4.

The board: AN1465 Figure 5's isolated transceiver between the chip and the bus. TX (uo1) high pulls the bus low and RX
(ui3) is high while the bus is low; both opto-couplers invert. The bus model is a wired-AND: low while the transceiver
or any control gear pulls it. The transceiver pulls the bus d_on cycles after TX rises (4 us) and lets it go d_off
cycles after TX falls (22 us: the slower rise of a current-limited bus), and RX follows the bus 12 us later.

The control gear, from:
- NEC U17333EE1V0AN00, Table 2-1 (commands 0 to 196), Table 2-2 (special commands), Table 2-3 (variables, their reset
  values and ranges) and the chapter 5 listing: commands 32 to 128 (data 0x20 to 0x80) and the special commands
  INITIALISE and RANDOMISE act only when the same frame comes again within 100 ms, and any other frame to the gear in
  between cancels the first and is itself ignored; special commands RANDOMISE to PHYSICAL SELECTION are valid only
  after INITIALISE; COMPARE answers yes when the random address is at most the search address and the gear isn't
  withdrawn; WITHDRAW, PROGRAM, VERIFY and QUERY SHORT ADDRESS compare the random address with the search address;
  QUERY STATUS's bits, of which the model sets lamp arc power on (0x04), limit error (0x08), missing short address
  (0x40) and power failure (0x80); a direct arc power level 0 switches off, 255 is no change, and others are held
  between the minimum and maximum levels;
- Microchip TB3200, section 4: QUERY FADE TIME/FADE RATE gives the fade time in the upper nibble; QUERY MISSING SHORT
  ADDRESS answers when the short address is 255; QUERY CONTROL GEAR PRESENT;
- AN1465: a reply 0xFF is yes, no reply is no; a backward frame 7 Te to 22 Te after its forward frame (Figure 10).
Its receiver resynchronizes on each mid-bit edge, within 0.4 Te of where it expects it, takes a frame only after two
stop bits of idle bus, and dates the frame's end from the bus rising after a last 0, or Te after the mid-bit edge of a
last 1. Its transmitter sends the backward frame at a half bit `te`, which the scenarios move within the documents'
+-10% (and to 15% outside them), `delay` Te after the forward frame's end with its stop bits, and lets the bus rise
`asym` cycles late, as the unequal half bits of a real capture show (sigrok-dumps dali/rako_rsrdali).

The host posts each forward frame (address byte << 8 | data byte) to the mailbox word MIN and takes a result word for
each from MOUT: 0x0000 no backward frame, 0x01nn backward frame nn, 0x020n bus activity that isn't a backward frame
(n: 1 start bit, 2 a data bit, 3 the stop bits). A command that must come twice within 100 ms is posted twice.

The bench runs the flexibility trial's script (MAIN, two gear) on thread 0, two queries on every thread and
alignment, the gear's timing at and past the documents' limits, faults on the bus (no gear, two gear answering at
once, glitches, damaged and long backward frames, a bus held low), rows at limits those leave open (activity inside a
backward frame's stop bits, a reply at TB3200's 10.5 ms counted from the two stop bits, a command that must come
twice sent once, levels outside MIN and MAX LEVEL, a host that posts late), and ends with broken copies of the program
and broken models, each of which must fail.
"""
import heapq

from protolib import *  # noqa: F401,F403
import dali_check

PROGRAMS = ('extra/dali.s',)

TXP, RXP = 1, 3                 # TX uo1, RX ui3
TE = dali_check.TE              # half a bit, 20,833.3 cycles
MS = CLK / 1000.0


def src_dali():
    return report.src('extra/dali.s')


# ---------------------------------------------------------------------------------------------------------------
# the bus and AN1465's transceiver

class Bus(Device):
    def __init__(self, gears=(), d_on=200, d_off=1100, d_rx_on=600, d_rx_off=600, events=(), rx_invert=True):
        """events: extra (cycle, cycles low) pulls of the bus, for glitches and stuck lines. rx_invert=False is a
        transceiver whose RX follows the bus instead (a broken board, for the bench's teeth)."""
        self.ui_mask = 1 << RXP
        self.inv = 1 if rx_invert else 0
        self.ui_val = 0 if rx_invert else self.ui_mask     # the bus idles high, so RX idles low
        self.gears = list(gears)
        for g in self.gears:
            g.bus = self
        self.d_on, self.d_off, self.d_rx_on, self.d_rx_off = d_on, d_off, d_rx_on, d_rx_off
        self.q = []                     # (cycle, seq, kind, value)
        self.seq = 0
        self.tx = 0
        self.ctrl = 0                   # the transceiver pulls the bus low
        self.pulls = 0                  # control gear pulling the bus low
        self.level = 1
        self.edges = []                 # (cycle, bus level after)
        self.rxq = []
        for t, n in events:
            self.at(t, 'pull', 1)
            self.at(t + n, 'pull', -1)

    def at(self, t, kind, v):
        self.seq += 1
        heapq.heappush(self.q, (t, self.seq, kind, v))

    def step(self, c, uo, io):
        tx = (uo >> TXP) & 1
        if tx != self.tx:
            self.tx = tx
            self.at(c + (self.d_on if tx else self.d_off), 'ctrl', tx)
        q = self.q
        while q and q[0][0] <= c:
            t, _, kind, v = heapq.heappop(q)
            if kind == 'ctrl':
                self.ctrl = v
            elif kind == 'pull':
                self.pulls += v
            else:
                v(t)                    # a control gear's timer
        level = 0 if (self.ctrl or self.pulls) else 1
        if level != self.level:
            self.level = level
            self.edges.append((c, level))
            for g in self.gears:
                g.edge(c, level)
            heapq.heappush(self.rxq, (c + (self.d_rx_on if level == 0 else self.d_rx_off), level ^ self.inv))
        while self.rxq and self.rxq[0][0] <= c + 1:
            self.ui_val = heapq.heappop(self.rxq)[1] << RXP


# ---------------------------------------------------------------------------------------------------------------
# a control gear

MASK = 255
RESET_VALUES = dict(level=254, power_on=254, sys_fail=254, max=254, fade_rate=7, fade_time=0, groups=0)


class Gear:
    def __init__(self, short=None, random=0xFFFFFF, te=TE, delay=10.0, asym=0, phys_min=85, version=1, dev_type=6,
                 level=254, name='gear', seed=1, broken=None, groups=0):
        self.name = name
        self.short = MASK if short is None else short
        self.random = random
        self.te, self.delay, self.asym = te, delay, asym
        self.phys_min, self.version, self.dev_type = phys_min, version, dev_type
        self.broken = broken
        self.level = level
        self.power_on = self.sys_fail = 254
        self.max = 254
        self.min = phys_min
        self.fade_rate, self.fade_time = 7, 0
        self.groups = groups
        self.scenes = [MASK] * 16
        self.dtr = 0
        self.search = 0xFFFFFF
        self.init = False
        self.withdrawn = False
        self.limit_error = False
        self.power_failure = False
        self.rpt = None                 # (frame, cycle) of a command waiting for its repeat
        self.rng = seed * 2654435761 % 4294967296 or 1
        self.bus = None
        self.log = []                   # (cycle, 'rx', address, data) and (cycle, 'tx', byte)
        self.rx_edges = []
        self.rx_last = None
        self.busy_until = -1            # while it transmits, it doesn't receive

    # the receiver: resynchronized on each mid-bit edge, a frame taken after two stop bits of idle bus
    def edge(self, c, level):
        if c < self.busy_until:
            return
        if not self.rx_edges:
            if level != 0:
                return
        self.rx_edges.append((c, level))
        self.rx_last = c
        self.bus.at(c + int(5 * TE), 'timer', self.timer)

    def timer(self, t):
        if self.rx_last is None or t < self.rx_last + int(5 * TE):
            return
        edges, self.rx_edges, self.rx_last = self.rx_edges, [], None
        got = self.decode(edges)
        if got is None:
            return
        frame, end = got
        self.log.append((t, 'rx') + frame)
        reply = self.execute(t, *frame)
        if reply is not None:
            self.send(int(end + 4 * TE + self.delay * TE), reply)

    def decode(self, edges):
        """The frame and the end of its last bit: the bus rising at the end of a last 0, or Te after the mid-bit edge
        of a last 1."""
        t0 = edges[0][0]
        exp, bits, end = t0 + TE, [], None
        for t, lv in edges[1:]:
            if abs(t - exp) <= 0.4 * TE:
                bits.append(lv)
                end = t + TE
                exp = t + 2 * TE
            elif abs(t - (exp - TE)) <= 0.4 * TE:
                end = t                 # a bit-boundary edge: the end of the last bit if no bit follows
            else:
                return None
        if len(bits) != 17 or bits[0] != 1 or edges[-1][1] != 1:
            return None                 # a backward frame from another gear, or not a frame
        word = sum(b << (15 - i) for i, b in enumerate(bits[1:]))
        return (word >> 8, word & 255), end

    # the transmitter
    def send(self, t0, byte):
        if self.broken == 'lsb':
            byte = int('{:08b}'.format(byte)[::-1], 2)
        bits = [1] + [(byte >> (7 - i)) & 1 for i in range(8)]
        if self.broken == 'inverted':
            bits = [1] + [1 - b for b in bits[1:]]
        if self.broken == 'extra':      # a tenth bit after the byte
            bits.append(1)
        halves = []
        for b in bits:
            halves += [0, 1] if b else [1, 0]   # bus levels: a 1 is low then high
        if self.broken == 'dropmid':    # data bit 4 with no mid-bit edge
            halves[11] = halves[10]
        halves.append(1)
        te = self.te
        lvl, t = 1, float(t0)
        for h in halves:
            if h != lvl:
                if h == 0:
                    self.bus.at(int(round(t)), 'pull', 1)
                else:
                    self.bus.at(int(round(t)) + self.asym, 'pull', -1)
                lvl = h
            t += te
        self.busy_until = int(t) + self.asym + 10
        self.log.append((t0, 'tx', byte))

    # the commands
    def addressed(self, a):
        if a in (0xFE, 0xFF):
            return True
        if a < 0x80:
            return self.short != MASK and (a >> 1) == self.short
        if a < 0xA0:
            return (self.groups >> ((a >> 1) & 15)) & 1 == 1
        return False

    def _clamp(self, v):
        self.limit_error = False
        if v == 0:
            return 0
        if v < self.min:
            self.limit_error = True
            return self.min
        if v > self.max:
            self.limit_error = True
            return self.max
        return v

    def execute(self, t, a, d):
        special = (a & 0xE1) in (0xA1, 0xC1)
        if not special and not self.addressed(a):
            return None
        repeat = (special and a in (0xA5, 0xA7)) or (not special and a & 1 and 0x20 <= d <= 0x80)
        if self.rpt is not None and t - self.rpt[1] > 100 * MS:
            self.rpt = None             # its 100 ms ran out: this frame is a new one
        if self.rpt is not None:
            frame, t1 = self.rpt
            self.rpt = None
            if frame != (a, d):
                return None             # a different frame cancels the waiting one, and is ignored
        elif repeat:
            self.rpt = ((a, d), t)
            return None
        if special:
            return self.special(a, d)
        if not a & 1:                   # direct arc power
            if d != MASK:
                self.level = self._clamp(d)
                self.power_failure = False
            return None
        return self.command(d)

    def command(self, d):
        yes = 0xFF
        if d == 0:
            self.level = 0
        elif d == 3:
            if 0 < self.level < self.max:
                self.level += 1
        elif d == 4:
            if self.level > self.min:
                self.level -= 1
        elif d == 5:
            self.level = self.max
        elif d == 6:
            self.level = self.min
        elif 16 <= d <= 31:
            if self.scenes[d - 16] != MASK:
                self.level = self._clamp(self.scenes[d - 16])
        elif d == 32:
            for k, v in RESET_VALUES.items():
                setattr(self, k, v)
            self.min = self.phys_min
            self.scenes = [MASK] * 16
            self.search = 0xFFFFFF
        elif d == 33:
            self.dtr = self.level
        elif d == 42:
            if self.min <= self.dtr <= 254:
                self.max = self.dtr
        elif d == 43:
            if self.phys_min <= self.dtr <= self.max:
                self.min = self.dtr
        elif d == 44:
            self.sys_fail = self.dtr
        elif d == 45:
            self.power_on = self.dtr
        elif d == 46:
            self.fade_time = self.dtr & 15
        elif d == 47:
            self.fade_rate = self.dtr & 15
        elif 64 <= d <= 79:
            self.scenes[d - 64] = self.dtr
        elif 80 <= d <= 95:
            self.scenes[d - 80] = MASK
        elif 96 <= d <= 111:
            self.groups |= 1 << (d - 96)
        elif 112 <= d <= 127:
            self.groups &= ~(1 << (d - 112))
        elif d == 128:
            if self.dtr == MASK:
                self.short = MASK
            elif self.dtr & 0x81 == 0x01:
                self.short = self.dtr >> 1
        elif d == 144:
            s = 0
            s |= 0x04 if self.level else 0
            s |= 0x08 if self.limit_error else 0
            s |= 0x40 if self.short == MASK else 0
            s |= 0x80 if self.power_failure else 0
            return s
        elif d == 145:
            return yes
        elif d == 147:
            return yes if self.level else None
        elif d == 148:
            return yes if self.limit_error else None
        elif d == 150:
            return yes if self.short == MASK else None
        elif d == 151:
            return self.version
        elif d == 152:
            return self.dtr
        elif d == 153:
            return self.dev_type
        elif d == 154:
            return self.phys_min
        elif d == 155:
            return yes if self.power_failure else None
        elif d == 160:
            return self.level
        elif d == 161:
            return self.max
        elif d == 162:
            return self.min
        elif d == 163:
            return self.power_on
        elif d == 164:
            return self.sys_fail
        elif d == 165:
            return (self.fade_time << 4) | self.fade_rate
        elif 176 <= d <= 191:
            return self.scenes[d - 176]
        elif d == 192:
            return self.groups & 255
        elif d == 193:
            return self.groups >> 8
        elif d == 194:
            return self.random >> 16
        elif d == 195:
            return (self.random >> 8) & 255
        elif d == 196:
            return self.random & 255
        return None

    def special(self, a, d):
        if 0xA7 <= a <= 0xBD and not self.init:
            return None                 # valid only after INITIALISE
        if a == 0xA1:
            self.init = self.withdrawn = False
        elif a == 0xA3:
            self.dtr = d
        elif a == 0xA5:
            if d == 0 or (d == MASK and self.short == MASK) or (d & 0x81 == 0x01 and d >> 1 == self.short):
                self.init, self.withdrawn = True, False
        elif a == 0xA7:
            self.rng = (self.rng * 1103515245 + 12345) % 2147483648
            self.random = (self.rng >> 7) & 0xFFFFFF
        elif a == 0xA9:
            if self.random <= self.search and not self.withdrawn:
                return 0xFF
        elif a == 0xAB:
            if self.random == self.search:
                self.withdrawn = True
        elif a == 0xB1:
            self.search = (self.search & 0x00FFFF) | d << 16
        elif a == 0xB3:
            self.search = (self.search & 0xFF00FF) | d << 8
        elif a == 0xB5:
            self.search = (self.search & 0xFFFF00) | d
        elif a == 0xB7:
            if self.random == self.search and not self.withdrawn:
                self.short = MASK if d == MASK else (d >> 1) & 63
        elif a == 0xB9:
            if self.short == (d >> 1) & 63:
                return 0xFF
        elif a == 0xBB:
            if self.random == self.search:
                return (self.short << 1) | 1 if self.short != MASK else MASK
        return None


# ---------------------------------------------------------------------------------------------------------------
# a run: the program on one thread, the host posting a script of forward frames

def host_agent(rig, script, results, mi, mo, done):
    """script: ('f', address, data) posts one frame and takes its result; ('p', address, data) posts the frame twice
    in a row, as a command that must come twice, and takes both results."""
    host = rig.host
    for step in script:
        n = 2 if step[0] == 'p' else 1
        word = step[1] << 8 | step[2]
        for _ in range(n):
            yield from host.post(mi, word)
        for _ in range(n):
            got = []
            yield from host.take(mo, got)
            results.append(got[0])
    done.append(rig.chip.c)


def frames_of(script):
    out = []
    for s in script:
        out += [(s[1], s[2])] * (2 if s[0] == 'p' else 1)
    return out


def run_case(script, gears, thread=0, align=0, text=None, bus_kw=None, tail=40, max_cycles=None, depth=128):
    bus = Bus(gears, **(bus_kw or {}))
    r = Rig(depth=depth, devices=[bus])
    img = assemble(text or src_dali(), depth=depth, defines=dict(MIN=thread, MOUT=4 + thread))
    r.load(img, {thread: 'start'})
    r.start(align)
    start = r.chip.c
    results, done = [], []
    r.board.agent(host_agent(r, script, results, thread, 4 + thread, done))
    n = len(frames_of(script))
    limit = max_cycles or int((40 + 110 * n) * TE)
    r.run(limit, stop=lambda: bool(done))
    r.run(int(tail * TE))
    return dict(r=r, img=img, bus=bus, gears=gears, results=[w for _, w in results], times=[c for c, _ in results],
                done=bool(done), script=script, thread=thread, start=start)


class Pulser(Gear):
    """Not a control gear: after each forward frame `frame`, it pulls the bus low for `cycles`, `delay` Te after the
    frame's end with its stop bits (a glitch, or a bus held low)."""

    def __init__(self, frame, delay, cycles, **kw):
        Gear.__init__(self, name='pulser', **kw)
        self.frame, self.pdelay, self.cycles = frame, delay, cycles

    def timer(self, t):
        if self.rx_last is None or t < self.rx_last + int(5 * TE):
            return
        edges, self.rx_edges, self.rx_last = self.rx_edges, [], None
        got = self.decode(edges)
        if got and got[0] == self.frame:
            t0 = int(got[1] + 4 * TE + self.pdelay * TE)
            self.bus.at(t0, 'pull', 1)
            self.bus.at(t0 + self.cycles, 'pull', -1)
            self.busy_until = t0 + self.cycles + 10


# ---------------------------------------------------------------------------------------------------------------
# the scenarios

def main_gears():
    """Two control gear at short addresses 3 and 9, their backward frames 5% slow and 5% fast, 9 Te and 16 Te after
    each forward frame's end, the bus rising 15 us and 10 us late."""
    return [Gear(short=3, te=TE * 1.05, delay=9.0, asym=750, phys_min=85, dev_type=6, name='A', seed=3),
            Gear(short=9, te=TE * 0.95, delay=16.0, asym=500, phys_min=70, dev_type=0, name='B', seed=9)]


# The script of the flexibility trial's run (flex/README.md): (kind, address byte, data byte, the reply the tables
# give, or None for no backward frame), with A (short address 3, minimum level 85, device type 6) and B (short address
# 9). The replies follow NEC Table 2-1 and Table 2-3 from the gear's state after the steps before.
MAIN = [
    ('f', 0xFF, 0x05, None),    # broadcast RECALL MAX LEVEL (5): both at 254
    ('f', 0x07, 0x91, 0xFF),    # A: QUERY BALLAST (145), "yes"
    ('f', 0x06, 0x55, None),    # A: direct arc power 0x55 = 85, A's minimum level
    ('f', 0x07, 0xA0, 0x55),    # A: QUERY ACTUAL LEVEL (160)
    ('f', 0x13, 0xA0, 0xFE),    # B: QUERY ACTUAL LEVEL: 254
    ('f', 0xA3, 0xC8, None),    # special DATA TRANSFER REGISTER (257): DTR = 0xC8 in both
    ('p', 0x13, 0x2A, None),    # B: STORE THE DTR AS MAX LEVEL (42), twice within 100 ms
    ('f', 0x13, 0xA1, 0xC8),    # B: QUERY MAX LEVEL (161)
    ('f', 0x15, 0x91, None),    # short address 10: QUERY BALLAST, no gear there, "no"
    ('p', 0x07, 0x62, None),    # A: ADD TO GROUP 2 (98), twice
    ('f', 0x07, 0xC0, 0x04),    # A: QUERY GROUPS 0-7 (192): group 2
    ('f', 0x84, 0xA9, None),    # group 2: direct arc power 0xA9
    ('f', 0x07, 0xA0, 0xA9),    # A: QUERY ACTUAL LEVEL
    ('f', 0xFF, 0x00, None),    # broadcast OFF (0)
    ('f', 0xFF, 0x93, None),    # broadcast QUERY LAMP POWER ON (147): both off, neither answers
    ('f', 0x13, 0x98, 0xC8),    # B: QUERY CONTENT DTR (152)
    ('f', 0x07, 0x99, 0x06),    # A: QUERY DEVICE TYPE (153)
]


def expected_results(script):
    out = []
    for s in script:
        out += [0 if s[3] is None else 0x100 | s[3]] * (2 if s[0] == 'p' else 1)
    return out


def statement(script=MAIN):
    """The judge's statement for a run of `script`: the pin, the decoder option, and the content the RX line must
    decode to, built from the script alone (each forward frame as sent, then the reply the tables give)."""
    content = []
    for s in script:
        for _ in range(2 if s[0] == 'p' else 1):
            content += ['Startbit: 1', 'Raw data: %02X' % s[1], 'Raw data: %02X' % s[2]]
            if s[3] is not None:
                content += ['Startbit: 1', 'Reply: %02X' % s[3]]
    return {'pins': {'dali': 'ui3'}, 'options': {'polarity': 'active-high'},
            'role': 'control device (DALI master): sends the 16-bit forward frames the host posts, reads 8-bit '
                    'backward frames, on TX uo1 and RX ui3 through Microchip AN1465 Figure 5\'s isolated transceiver',
            'partner': 'two control gear (programs/bench/dali.py) from NEC U17333EE1V0AN00 Tables 2-1 to 2-3 and its '
                       'chapter 5 listing, Microchip TB3200 section 4 and AN1465 Figure 10; the judged line is RX, the '
                       'bus as the transceiver shows it',
            'content': content}


def verdict(x, script, gear_rules=(), damaged_ok=False):
    """The bench's judgement of one run: [] when it is right, else what is wrong."""
    r = x['r']
    bad = []
    if not x['done']:
        bad.append('the host\'s script did not finish: %d of %d results' % (len(x['results']), len(frames_of(script))))
    want = expected_results(script)
    if x['results'] != want:
        bad.append('results %s, the tables give %s' % (' '.join('%04X' % w for w in x['results']),
                                                       ' '.join('%04X' % w for w in want)))
    rep = dali_check.check(r.wave('uo', TXP), r.wave('ui', RXP), frames_of(script))
    x['rep'] = rep
    bad += rep.first()
    got_gear = sorted(set(g[0] for g in rep.gear))
    if got_gear != sorted(gear_rules):
        bad.append('control gear rules %s, expected %s: %s' % (got_gear, sorted(gear_rules), rep.gear[:2]))
    if not damaged_ok:
        dmg = [f for f in rep.bus if f.errors]
        if dmg:
            bad.append('a damaged frame on the bus: %s' % dmg[0])
    times = sorted(set((e[0], e[2]) for g in x['gears'] for e in g.log if e[1] == 'tx'))   # two gear sending the
    # same byte at the same cycle put one frame on the bus
    if [b for _, b in times] != [s[3] for s in script if s[3] is not None] and not damaged_ok:
        bad.append('the gear models sent %s, the tables give %s' % ([b for _, b in times],
                                                                   [s[3] for s in script if s[3] is not None]))
    bad += r.health()
    return bad


def pair_spacing(x, script):
    """Start-to-start cycles of the two copies of each command posted twice."""
    tx = [f for f in x['rep'].tx if f.kind == 'forward' and not f.errors]
    out, k = [], 0
    for s in script:
        if s[0] == 'p':
            out.append(tx[k + 1].t0 - tx[k].t0 if k + 1 < len(tx) else None)
        k += 2 if s[0] == 'p' else 1
    return out


def lead(x):
    """Cycles from the RUN that starts the program to the first forward frame on TX."""
    tx = [f for f in x['rep'].tx if f.kind == 'forward']
    return tx[0].t0 - x['start'] if tx else None


def gear_a(**kw):
    k = dict(short=3, te=TE, delay=10.0, name='A', seed=3)
    k.update(kw)
    return Gear(**k)


SHORT = [('f', 0x07, 0x91, 0xFF), ('f', 0x07, 0xA0, 0xFE)]      # QUERY BALLAST, QUERY ACTUAL LEVEL (254)
NOGEAR = [('f', 0x07, 0x91, None), ('f', 0xFF, 0x00, None)]

# Commissioning, with special commands from NEC Table 2-2 and the listing's rules: two gear with no short address and
# random addresses 0x3A51C2 (A) and 0x9E0413 (B), as RANDOMISE would leave them; the search address set by
# SEARCHADDRH, M and L; COMPARE answered by every gear whose random address is at most the search address.
COMM = [
    ('p', 0xA5, 0x00, None),    # INITIALISE, all gear, twice
    ('f', 0xB1, 0xFF, None), ('f', 0xB3, 0xFF, None), ('f', 0xB5, 0xFF, None),     # search address 0xFFFFFF
    ('f', 0xA9, 0x00, 0xFF),    # COMPARE: both answer "yes" at the same time, one backward frame on the bus
    ('f', 0xB1, 0x00, None), ('f', 0xB3, 0x00, None), ('f', 0xB5, 0x00, None),     # search address 0
    ('f', 0xA9, 0x00, None),    # COMPARE: neither
    ('f', 0xB1, 0x3A, None), ('f', 0xB3, 0x51, None), ('f', 0xB5, 0xC2, None),     # search address = A's
    ('f', 0xA9, 0x00, 0xFF),    # COMPARE: A alone
    ('f', 0xB7, 0x0B, None),    # PROGRAM SHORT ADDRESS 5: A, whose random address is the search address
    ('f', 0xB9, 0x0B, 0xFF),    # VERIFY SHORT ADDRESS 5: A
    ('f', 0xBB, 0x00, 0x0B),    # QUERY SHORT ADDRESS: A, 5 as 0AAAAAA1
    ('f', 0xAB, 0x00, None),    # WITHDRAW: A
    ('f', 0xA9, 0x00, None),    # COMPARE: A withdrawn, B's random address above the search address
    ('f', 0xA1, 0x00, None),    # TERMINATE
    ('f', 0x0B, 0x91, 0xFF),    # short address 5: QUERY BALLAST
    ('f', 0x0B, 0x96, None),    # short address 5: QUERY MISSING SHORT ADDRESS (150): it has one
    ('f', 0xFF, 0x96, 0xFF),    # broadcast QUERY MISSING SHORT ADDRESS: B alone
]


def comm_gears():
    return [Gear(random=0x3A51C2, name='A', seed=3), Gear(random=0x9E0413, name='B', seed=9)]


def one(script, gears, gear_rules=(), damaged_ok=False, **kw):
    x = run_case(script, gears, **kw)
    return x, verdict(x, script, gear_rules, damaged_ok)


# (name, gear keywords, control gear rules the checker must report, damaged backward frames allowed)
CORNERS = [
    ('backward frames 9.5% fast, 7 Te after the forward frame (AN1465 Figure 10\'s first limit)',
     dict(te=TE * 0.905, delay=7.01), (), False),
    ('backward frames 9.5% slow, 22 Te after (its last limit)', dict(te=TE * 1.095, delay=21.99), (), False),
    ('9.5% fast at 22 Te', dict(te=TE * 0.905, delay=21.99), (), False),
    ('9.5% slow at 7 Te', dict(te=TE * 1.095, delay=7.01), (), False),
    ('the bus rising 40 us late after each low half', dict(asym=2000), (), False),
    ('a reply 6.5 Te after the stop bits, as the Rako ballast of sigrok-dumps dali/rako_rsrdali: under AN1465\'s '
     '7 Te, so the checker reports the gear', dict(delay=6.5), ('reply window',), False),
    ('a reply 24 Te after the stop bits, inside TB3200\'s 10.5 ms and past AN1465\'s 22 Te', dict(delay=24.0),
     ('reply window',), False),
    ('backward frames 15% fast, past the documents\' 10%', dict(te=TE * 0.85), (), True),
    ('backward frames 15% slow', dict(te=TE * 1.15), (), True),
]


def faults(log):
    """Runs where the bus misbehaves; each must give the result the program's header promises."""
    out = []
    x, bad = one(NOGEAR, [])
    out.append(('no control gear on the bus: every result 0x0000, "no"', not bad, '; '.join(bad)))
    # two gear in group 1 answer one query at different times: the frames collide
    coll = [('f', 0x83, 0xA0, None), ('f', 0x07, 0x91, 0xFF)]
    gs = [gear_a(groups=2, delay=8.0), Gear(short=9, groups=2, delay=13.0, level=120, name='B', seed=9)]
    x = run_case(coll, gs)
    rep = dali_check.check(x['r'].wave('uo', TXP), x['r'].wave('ui', RXP), frames_of(coll))
    res = x['results']
    ok = (x['done'] and len(res) == 2 and res[0] & 0xFF00 == 0x0200 and res[1] == 0x01FF and rep.ok
          and not x['r'].health())
    out.append(('two gear answer one group query 5 Te apart: 0x020n, not a byte; then 26 Te of idle bus and the next '
                'frame reads its reply', ok, 'results %s; %s %s' % (['%04X' % w for w in res], rep.first(),
                                                                    x['r'].health())))
    # the same reply at the same time from both: the frames add up to one
    same = [('f', 0x83, 0x91, 0xFF)]
    gs = [gear_a(groups=2), Gear(short=9, groups=2, delay=10.0, name='B', seed=9)]
    x = run_case(same, gs)
    rep = dali_check.check(x['r'].wave('uo', TXP), x['r'].wave('ui', RXP), frames_of(same))
    ok = x['done'] and x['results'] == [0x01FF] and rep.ok and not x['r'].health()
    out.append(('two gear answer "yes" at the same time: one backward frame, 0x01FF', ok,
                'results %s; %s' % (['%04X' % w for w in x['results']], rep.first())))
    # a 50 us glitch 3 Te into the window, then the reply 10 Te after the stop bits; the checker sees the glitch as a
    # damaged frame, so it reports the reply as following one
    x, bad = glitch_run()
    out.append(('a 50 us glitch on the bus before the reply: ignored, the reply read', not bad, '; '.join(bad)))
    # a glitch and no reply: the window runs on 28 Te after the glitch
    x, bad = one([('f', 0x15, 0x91, None), ('f', 0x07, 0x91, 0xFF)], [gear_a(), Pulser((0x15, 0x91), 20.0, 2500)],
                 damaged_ok=True)
    out.append(('a glitch 20 Te after the stop bits and no reply: 0x0000, and the next frame 26 Te or more after '
                'the glitch', not bad, '; '.join(bad)))
    # a backward frame with no mid-bit edge in data bit 4, and one with a tenth bit
    for name, broken, code in (('a backward frame with no edge in the middle of a data bit: 0x0202', 'dropmid',
                                0x0202),
                               ('a backward frame with a tenth bit: 0x0203, the stop bits broken', 'extra', 0x0203)):
        sc = [('f', 0x07, 0xA0, None), ('f', 0x15, 0x91, None)]
        x = run_case(sc, [gear_a(broken=broken)])
        rep = dali_check.check(x['r'].wave('uo', TXP), x['r'].wave('ui', RXP), frames_of(sc))
        ok = x['done'] and x['results'] == [code, 0] and rep.ok and not x['r'].health()
        out.append((name, ok, 'results %s; %s' % (['%04X' % w for w in x['results']], rep.first())))
    # the bus held low for 30 ms in the window: an error, then the next frame 26 Te after it is released
    sc = [('f', 0x15, 0x91, None), ('f', 0x07, 0x91, 0xFF)]
    x = run_case(sc, [gear_a(), Pulser((0x15, 0x91), 8.0, int(30 * MS))])
    rep = dali_check.check(x['r'].wave('uo', TXP), x['r'].wave('ui', RXP), frames_of(sc))
    ok = x['done'] and x['results'] == [0x0201, 0x01FF] and rep.ok and not x['r'].health()
    out.append(('the bus held low for 30 ms in the window: 0x0201, then the next frame 26 Te after the release', ok,
                'results %s; %s' % (['%04X' % w for w in x['results']], rep.first())))
    return out


# firmware teeth: (name, old text, new text, scenario) where the scenario is the gear keywords of one SHORT run
TEETH = [
    ('a half bit 12% long', '.equ TE 20833', '.equ TE 23333', {}),
    ('frames sent LSb first', 'shl16 R0, -, -', 'shr16 R0, -, -', {}),
    ('every bit inverted', '        edge  TX, T, R1         ; first half: the bus low for a 1, high for a 0\n'
                           '        edge  TX, !T, R1        ; second half: the other level',
     '        edge  TX, !T, R1\n        edge  TX, T, R1', {}),
    ('the listen window opening 10 Te late', 'wait0:  ldi   R2, 28', '        tick  R1\n' * 10 + 'wait0:  ldi   R2, 28',
     dict(delay=7.01)),
    ('the listen window closing at 18 Te', 'wait0:  ldi   R2, 28', 'wait0:  ldi   R2, 18', dict(delay=21.99)),
    ('no resynchronizing: data bits on a fixed grid from the start bit',
     '        untilm R6, ui, chg, R1  ; this bit\'s mid-bit edge, either way\n        jf    bad',
     '        tick  R3\n        idle', dict(te=TE * 1.095, delay=12.0)),
    ('1 Te of idle bus instead of 26 after a reply', 'quiet:  ldi   R2, 26', 'quiet:  ldi   R2, 1', {}),
    ('no glitch filter on the start bit', '        get   RX\n        jf    wait0', '        idle\n        idle',
     'glitch'),
    ('no stop-bit check', '        ldi   R5, 3\n'
                          '        tick  R4                ; 1.5 Te after the last mid-bit edge the bus is idle,\n'
                          '        get   RX\n        jt    bad\n        ldi   R2, 4\n'
                          'stop:   until RX, 1, R1         ; and it stays idle for the stop bits\n'
                          '        jt    bad\n        djnz  R2, stop\n', '', 'extra'),
    ('no idle lead before the first frame',
     '        goto  quiet             ; 26 Te of idle bus before the first frame', '        goto  main', 'lead'),
    ('7 data bits taken', '        ldi   R2, 8', '        ldi   R2, 7', {}),
    ('the result word without 0x0100', '        lui   R5, 1             ; 0x01nn', '        idle', {}),
]

# model teeth: a broken gear, transceiver or bus, which the bench must not pass
MODEL_TEETH = [
    ('a gear sending its reply LSb first', dict(broken='lsb'), {}),
    ('a gear sending its data bits inverted', dict(broken='inverted'), {}),
    ('a gear answering 3 Te after the stop bits', dict(delay=3.0), {}),
    ('a gear 12% slow', dict(te=TE * 1.12), {}),
    ('an RX pin that follows the bus instead of inverting it', {}, dict(rx_invert=False)),
    ('a transceiver that lets the bus rise 100 us late', {}, dict(d_off=5000)),
]


def glitch_run(text=None):
    return one(SHORT[1:], [gear_a(), Pulser((0x07, 0xA0), 3.0, 2500)], gear_rules=('reply window',), damaged_ok=True,
               text=text)


def tooth_run(text, how):
    if how == 'glitch':
        return glitch_run(text)
    if how == 'extra':
        sc = [('f', 0x07, 0xA0, None)]
        x = run_case(sc, [gear_a(broken='extra')], text=text)
        return x, ([] if x['results'] == [0x0203] else ['results %s' % ['%04X' % w for w in x['results']]])
    if how == 'lead':
        x, bad = one(SHORT, [gear_a()], text=text)
        if lead(x) is None or lead(x) < 26 * TE:
            bad.append('the first frame %s cycles after RUN' % lead(x))
        return x, bad
    return one(SHORT, [gear_a(**how)], text=text)


def main(log):
    log.group('bench/dali_check.py', title='the DALI checker\'s self-test: lines built from AN1465')
    for name, ok, detail in dali_check.selftest():
        log.check(name, ok, detail)

    log.group('extra/dali.s', title='DALI control device, TX uo1 and RX ui3 through AN1465 Figure 5\'s transceiver')
    x, bad = one(MAIN, main_gears())
    log.check('the trial\'s script on thread 0: 17 steps, 19 forward frames, 8 backward frames from two gear; every '
              'result as the tables give, the frames on TX as posted, Figure 10\'s gaps on RX, the gear models\' '
              'replies', not bad, '; '.join(bad) or '%d cycles' % x['r'].chip.c)
    sp = pair_spacing(x, MAIN)
    log.check('the two copies of each command posted twice start within 100 ms (NEC U17333EE1V0AN00 chapter 5)',
          all(s is not None and s < 100 * MS for s in sp), 'start to start %s ms' % [round(s / MS, 2) for s in sp
                                                                                  if s is not None])
    log.check('the first forward frame starts 26 Te or more after RUN: the decoder\'s idle lead of 1 ms is structural',
          lead(x) is not None and lead(x) >= 26 * TE, '%.1f Te' % ((lead(x) or 0) / TE))

    x, bad = one(COMM, comm_gears(), thread=2, align=1)
    log.check('commissioning on thread 2: INITIALISE twice, search addresses, COMPARE answered by both gear at once, '
              'by one and by none, PROGRAM, VERIFY and QUERY SHORT ADDRESS, WITHDRAW, TERMINATE, then the new address',
              not bad, '; '.join(bad) or '%d cycles' % x['r'].chip.c)

    bads = []
    for t in range(4):
        for a in range(4):
            x, bad = one(SHORT, [gear_a()], thread=t, align=a)
            if bad:
                bads.append('thread %d alignment %d: %s' % (t, a, '; '.join(bad)))
    log.check('two queries on every thread and alignment (16 runs)', not bads, ' | '.join(bads[:2]))

    for name, kw, rules, dmg in CORNERS:
        x, bad = one(SHORT, [gear_a(**kw)], gear_rules=rules, damaged_ok=dmg)
        log.check(name, not bad, '; '.join(bad))

    for name, ok, detail in faults(log):
        log.check(name, ok, detail)
    for name, ok, detail in limit_rows():
        log.check(name, ok, detail)

    base = src_dali()
    for name, old, new, how in TEETH:
        if base.count(old) != 1:
            log.check('a broken copy is caught: %s' % name, False, 'the text to change is not in the program once')
            continue
        try:
            x, bad = tooth_run(base.replace(old, new), how)
        except Exception as e:          # a copy that doesn't assemble isn't a tooth
            log.check('a broken copy is caught: %s' % name, False, 'it did not run: %s' % e)
            continue
        log.check('a broken copy is caught: %s' % name, bool(bad), '; '.join(bad)[:200])
    for name, gkw, bkw in MODEL_TEETH:
        x, bad = one(SHORT, [gear_a(**gkw)], bus_kw=bkw)
        log.check('a broken model is caught: %s' % name, bool(bad), '; '.join(bad)[:200])


# ---------------------------------------------------------------------------------------------------------------
# rows at limits the scenarios above leave open: each fails a broken copy of the program or the model that passes
# everything above

def limit_rows():
    """[(name, ok, detail)]."""
    out = []
    # AN1465, Manchester decoding: a frame ends with at least two idle bits. Activity 3.5 Te after a backward frame's
    # last bit is inside its stop bits, so it isn't a backward frame: 0x0203. Then the next frame 26 Te after.
    sc = [('f', 0x07, 0xA0, None), ('f', 0x07, 0x91, 0xFF)]
    x = run_case(sc, [gear_a(delay=10.0), Pulser((0x07, 0xA0), 10.0 + 18.0 + 3.5, int(TE))])
    rep = dali_check.check(x['r'].wave('uo', TXP), x['r'].wave('ui', RXP), frames_of(sc))
    ok = x['done'] and x['results'] == [0x0203, 0x01FF] and rep.ok and not x['r'].health()
    out.append(('activity 3.5 Te after a backward frame\'s last bit, inside its two stop bits: 0x0203, then the next '
                'frame reads its reply', ok, 'results %s; %s %s' % (['%04X' % w for w in x['results']], rep.first(),
                                                                    x['r'].health())))
    # TB3200 Figure 1-5: a backward frame may start up to 10.5 ms (25.2 Te) after its forward frame, counted here from
    # the two stop bits; past AN1465's 22 Te, so the checker reports the gear
    x, bad = one(SHORT, [gear_a(delay=25.2)], gear_rules=('reply window',))
    out.append(('a reply 25.2 Te after the stop bits (TB3200\'s 10.5 ms, counted from the two stop bits) is read',
                not bad, '; '.join(bad)))
    # NEC U17333EE1V0AN00 chapter 5 listing (Process_data): a command with data 0x20 to 0x80 acts only when the same
    # frame comes again within 100 ms. Sent once, STORE THE DTR AS MAX LEVEL leaves MAX LEVEL at 254; three frames to
    # an empty address take its 100 ms (4 x 65 Te), so the query is answered.
    sc = [('f', 0xA3, 0xC8, None), ('f', 0x07, 0x2A, None)] + [('f', 0x15, 0x91, None)] * 3 + \
         [('f', 0x07, 0xA1, 0xFE)]
    x, bad = one(sc, [gear_a()])
    out.append(('STORE THE DTR AS MAX LEVEL sent once, then 108 ms later QUERY MAX LEVEL: still 254', not bad,
                '; '.join(bad)))
    # the listing's l_setlevel and NEC Table 2-3: a direct arc power level above MAX LEVEL is held at MAX LEVEL, one
    # below MIN LEVEL at MIN LEVEL; 255 (MASK) leaves the level as it is
    sc = [('f', 0xA3, 0xB4, None), ('p', 0x07, 0x2A, None), ('f', 0x06, 0xFE, None), ('f', 0x07, 0xA0, 0xB4),
          ('f', 0x06, 0x0A, None), ('f', 0x07, 0xA0, 0x55), ('f', 0x06, 0xFF, None), ('f', 0x07, 0xA0, 0x55)]
    x, bad = one(sc, [gear_a()])
    out.append(('direct arc power above MAX LEVEL (180) and below MIN LEVEL (85) held at those levels, 255 no change',
                not bad, '; '.join(bad)))
    # ISA 3.5: after an unbounded wait such as recv, D is stale or past, so a program must take a fresh D (`now`)
    # before timing a frame from it. A host that posts its next frame 1.2 Te after the program reached its recv, or
    # 30 Te after taking a result (past the 26 Te of idle bus), must still get exact frames and no LATE.
    sc = [('f', 0x07, 0x91, 0xFF), ('f', 0x07, 0xA0, 0xFE), ('f', 0x15, 0x91, None), ('f', 0x07, 0x91, 0xFF)]
    x = slow_host_case(sc, [0, int(27.2 * TE), int(30 * TE), int(1.2 * TE)])
    bad = verdict(x, sc)
    out.append(('a host that posts its frames 1.2 Te to 30 Te late: exact frames, every result, no LATE', not bad,
                '; '.join(bad)))
    return out


def slow_host_case(script, waits):
    """run_case on thread 0, with a host that waits waits[k] cycles before posting frame k."""
    def agent(rig, results, done):
        for k, step in enumerate(script):
            if waits[k]:
                yield from rig.host.delay(waits[k])
            yield from rig.host.post(0, step[1] << 8 | step[2])
            got = []
            yield from rig.host.take(4, got)
            results.append(got[0])
        done.append(rig.chip.c)
    gears = [gear_a()]
    bus = Bus(gears)
    r = Rig(depth=128, devices=[bus])
    img = assemble(src_dali(), depth=128, defines=dict(MIN=0, MOUT=4))
    r.load(img, {0: 'start'})
    r.start(0)
    start = r.chip.c
    results, done = [], []
    r.board.agent(agent(r, results, done))
    r.run(int((40 + 110 * len(script)) * TE) + sum(waits), stop=lambda: bool(done))
    r.run(int(40 * TE))
    return dict(r=r, img=img, bus=bus, gears=gears, results=[w for _, w in results], times=[c for c, _ in results],
                done=bool(done), script=script, thread=0, start=start)
