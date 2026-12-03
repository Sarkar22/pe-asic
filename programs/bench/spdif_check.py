"""S/PDIF (IEC 60958, consumer) line checker, written from public documents before any firmware for the protocol
existed. Python 3 standard library.

Documents, and what each rule takes from them:
  [AN22]    Cirrus Logic AN22 rev 2 (1998), "Overview of Digital Audio Interface Data Structures": Figure 1 (the
            subframe: time slots 0-3 preamble, 4-7 auxiliary, 8-27 audio LSB first, 28 V, 29 U, 30 C, 31 P),
            Figure 2 (two subframes a frame, 192 frames a block, Z at frame 0), Figure 3 (biphase mark), Table 1
            and Figure 4 (preambles X, Y, Z), Tables 4 and 5 (the consumer channel status block).
  [DIX]     TI DIX4192 data sheet, SBFS031F: 9.3.4 and Figures 9 and 10 (subframe, biphase mark, the preamble
            coding by the preceding state, even parity over bits 4 to 31, bit 4 the LSB of up to 24 audio bits),
            9.3.6 (the receiver locks from 20 to 216 kHz), Figure 16 (the receiver's jitter tolerance with the AES3
            template).
  [AN5073]  ST AN5073 rev 2, "Receiving S/PDIF audio stream with the STM32F4/F7/H7 Series": 1.2.2 (audio bits a
            sample doesn't use are 0), 1.2.3 (the channel status is identical for both subframes except the channel
            number).
  [WM8804]  Cirrus (Wolfson) WM8804 data sheet rev 4.5, Tables 33 to 38: the consumer channel status as a
            transmitter's registers, bits 0 to 39 (clock accuracy codes, word length, original sampling frequency).
  [ALSA]    Linux include/sound/asoundef.h (v6.6): the IEC 60958-3 sampling frequency codes of bits 24 to 27,
            including 22.05 kHz (bit 26 alone), which AN22's table of 1998 still lists as reserved; its 44.1, 48 and
            32 kHz codes are AN22's bit for bit.

The input is one line at the pad, one level per cycle of the record, as anything with .t, .v and .end (a rig.Wave):
the levels v[k] from cycle t[k] on, up to cycle end. Biphase mark is polarity-free ([AN22] "the actual polarity of
the signal is irrelevant"), so the line may idle at either level.

    import spdif_check
    rep = spdif_check.check(line, fs=22050, clk=50e6)
    rep.ok, rep.failed(), rep.streams

A stream is a run of transitions with no gap of 8 UI or more (biphase mark never holds a level for more than 3 UI,
[AN22] Figure 4); a line can carry several streams with idle between them. Within each stream the unit interval
(UI, half a time slot, 1/128 of a frame) is fitted to the transitions by least squares, and every cell (one UI) of
the stream gets a level. Then, by name:

  start      the stream begins, after an idle line, with a Z preamble, so that its first channel status block is
             whole. This is the checker's own rule for a stream that starts from idle, not the standards': AN22 and
             the DIX4192 say only that a block begins with Z
  rate       the frame rate, 1/(128 UI), is within the clock accuracy the channel status declares (bits 28-29:
             Level II +-1000 ppm, Level I +-50 ppm, [AN22] Table 5, [WM8804] Table 37; Level II if no block was
             decoded) of the rate it declares (bits 24-27, [AN22] Table 5 and [ALSA]), or of the nominal rate given
             to the checker when it declares none; and inside the DIX4192 receiver's lock range, 20 to 216 kHz
  jitter     every transition lies within 0.1 UI of the fitted grid. [DIX] Figure 16 draws the AES3 template its
             receiver meets: at jitter frequencies above about 8 kHz it is flat at about 0.125 UI peak, read from
             the plot; 0.1 UI leaves room for that reading
  preamble   every subframe starts with X 11100010, Y 11100100 or Z 11101000 when the level before it is 0, or the
             same inverted when it is 1 ([DIX] Figure 10, [AN22] Table 1)
  coding     time slots 4 to 31 are biphase mark: the level changes at the start of every slot, and in its middle
             for a 1 ([AN22] Figure 3, [DIX] Figure 10)
  parity     slots 4 to 31 carry an even number of ones ([DIX] 9.3.4, [AN22])
  order      channel A (X or Z) and channel B (Y) alternate; Z marks frame 0 of every block of 192 frames, counted
             from the stream's first Z, and X every other channel A subframe ([AN22] Figure 2 and Table 1, [DIX]
             Figure 9)
  end        the stream ends at the end of a subframe, and the line then holds its level for at least 8 UI until
             the record ends or the next stream starts: a send cut short is a truncated subframe
  status     each channel's channel status, the C bits of the frames of each block from its Z (a partial block is
             judged on the bits it has), follows the consumer format: bit 0 is 0 ([AN22] Table 4; a professional
             block is reported here, not judged); mode bits 6-7 are 00 ([AN22] Table 4, "only one mode is presently
             defined"; [WM8804] Table 33); for audio (bit 1 = 0) the emphasis bits 3-5 are 000 or 100 ([AN22]
             Table 4); bits 24-27 hold a defined sampling frequency code ([AN22] Table 5, [ALSA]); bits 30-31 and
             40-191 are 0 ([AN22] Table 5 marks them reserved, "transmitted as a 0"; [WM8804] defines up to bit
             39); bits 32-35 a defined word length or none ([WM8804] Table 38); and channels A and B carry the same
             status except the channel number, bits 20-23 ([AN5073] 1.2.3)
  wordlen    where the channel status gives a word length, every audio word leaves the bits below it 0 ([AN5073]
             1.2.2, [WM8804] Table 38): with a maximum of 24 bits the audio field is slots 4-27, with 20 it is
             slots 8-27 and slots 4-7 are auxiliary ([AN22] Figure 1)

rep.streams lists a Stream per stream: .first (cycle of its first transition), .ui (cycles), .fs (Hz), .ppm against
the rate judged, .jitter (the largest distance of a transition from the grid, in UI), .idle (the level before it),
.subframes [Subframe: .pre ('X', 'Y' or 'Z'), .ch ('A' or 'B'), .cycle, .audio (the 24 bits of slots 4-27, slot 4
the LSB), .v, .u, .c, .p, .bits (slots 4-31)], .blocks {'A': [[C bits]], 'B': [...]} with the first block from the
first Z, .status (the channel status decoded from the first block of channel A: fs, accuracy, word length).
"""
import bisect

CLK = 50e6
GAP_UI = 8                      # a gap this long ends a stream
JITTER_UI = 0.1
LOCK_HZ = (20000.0, 216000.0)   # [DIX] 9.3.6

# [DIX] Figure 10: the preamble's eight cells when the preceding state is 0; inverted after a 1
PREAMBLES = {'X': (1, 1, 1, 0, 0, 0, 1, 0), 'Y': (1, 1, 1, 0, 0, 1, 0, 0), 'Z': (1, 1, 1, 0, 1, 0, 0, 0)}

# bits 24-27 of the channel status, bit 24 first: [AN22] Table 5 for 44.1, 48 and 32 kHz; [ALSA] for the rest
# (IEC958_AES3_CON_FS_*, whose bit 0 is channel status bit 24)
FS_CODES = {(0, 0, 0, 0): 44100, (0, 1, 0, 0): 48000, (1, 1, 0, 0): 32000, (1, 0, 0, 0): None,
            (0, 0, 1, 0): 22050, (0, 1, 1, 0): 24000, (0, 0, 0, 1): 88200, (1, 0, 0, 1): 768000,
            (0, 1, 0, 1): 96000, (0, 0, 1, 1): 176400, (0, 1, 1, 1): 192000}
# bits 28-29, bit 28 first ([AN22] Table 5; [WM8804] Table 37 gives the same codes as register values, bit 28 its
# bit 0, and 11 as "interface frame rate not matched to sampling frequency")
ACCURACY = {(0, 0): ('Level II', 1000e-6), (1, 0): ('Level I', 50e-6), (0, 1): ('Level III', None),
            (1, 1): ('not matched', None)}
# bits 33-35 as [WM8804]'s TXWL value (bit 33 its bit 0): the word length with a maximum of 24 bits, and of 20
WORDLEN = {1: (20, 16), 2: (22, 18), 4: (23, 19), 5: (24, 20), 6: (21, 17)}


class Subframe:
    __slots__ = ('pre', 'ch', 'cycle', 'audio', 'v', 'u', 'c', 'p', 'bits')

    def __repr__(self):
        return '%s@%d %06X V%d U%d C%d P%d' % (self.pre, self.cycle, self.audio, self.v, self.u, self.c, self.p)


class Stream:
    def __init__(self):
        self.first = None
        self.ui = None
        self.fs = None
        self.ppm = None
        self.jitter = None
        self.idle = None
        self.subframes = []
        self.blocks = {'A': [], 'B': []}
        self.status = {}


class Report:
    NAMES = ('start', 'rate', 'jitter', 'preamble', 'coding', 'parity', 'order', 'end', 'status', 'wordlen')

    def __init__(self):
        self.found = {n: [] for n in self.NAMES}
        self.streams = []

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
            out += ['%s at %s: %s' % (name, t, x) for t, x in f[:n]]
        return out[:n * 2]

    @property
    def subframes(self):
        return [s for st in self.streams for s in st.subframes]


def transitions(line):
    """The cycles where the line changes, and its level before the first one."""
    t, v = list(line.t), list(line.v)
    out = [t[k] for k in range(1, len(v)) if v[k] != v[k - 1]]
    return out, (v[0] if v else 0)


def split(times, gap):
    """Runs of transitions with no gap of gap cycles or more between two of them."""
    runs, cur = [], []
    for x in times:
        if cur and x - cur[-1] >= gap:
            runs.append(cur)
            cur = []
        cur.append(x)
    if cur:
        runs.append(cur)
    return runs


def fit(times):
    """(ui, t0, cells, residuals): each transition's cell index, counted from the first, and the least-squares grid
    t0 + ui x cell. The first guess of the UI is the mean of the intervals within 1.5 times the shortest (every
    preamble has a 1 UI pulse); three rounds of rounding and refitting follow."""
    d = [b - a for a, b in zip(times, times[1:])]
    if not d:
        return None, times[0], [0], [0.0]
    dmin = min(d)
    short = [x for x in d if x < 1.5 * dmin]
    ui = sum(short) / len(short)
    t0 = times[0]
    cells = [0]
    for _ in range(3):
        cells = [0]
        for x in d:
            cells.append(cells[-1] + max(1, int(round(x / ui))))
        n = len(cells)
        mx = sum(cells) / n
        my = sum(times) / n
        sxx = sum((c - mx) ** 2 for c in cells)
        if sxx == 0:
            break
        ui = sum((c - mx) * (y - my) for c, y in zip(cells, times)) / sxx
        t0 = my - ui * mx
    res = [y - (t0 + ui * c) for c, y in zip(cells, times)]
    return ui, t0, cells, res


def bits_of(levels, idle, s):
    """The 28 bits of the subframe whose preamble starts at cell s, slots 4 to 31, and the slots whose start has no
    transition. levels(n) is the level of cell n; cell s - 1 is the level before the subframe."""
    bits, bad = [], []
    for slot in range(4, 32):
        c0 = s + 2 * slot
        if levels(c0) == levels(c0 - 1):
            bad.append(slot)
        bits.append(1 if levels(c0 + 1) != levels(c0) else 0)
    return bits, bad


def check(line, fs=22050, clk=CLK, cycle_ns=None):
    """Checks every stream on the line. fs is the nominal frame rate, used to find the streams (a gap of 8 nominal
    UI ends one) and to judge a stream whose channel status gives no rate."""
    rep = Report()
    times, idle0 = transitions(line)
    end = line.end
    if not times:
        return rep
    ui_nom = clk / (128.0 * fs)
    runs = split(times, GAP_UI * ui_nom)
    level_before = idle0
    for r, run in enumerate(runs):
        st = Stream()
        st.first = run[0]
        st.idle = level_before
        ui, t0, cells, res = fit(run)
        if ui is None:
            rep.fail('end', run[0], 'a single transition')
            level_before ^= 1
            continue
        st.ui = ui
        st.jitter = max(abs(x) for x in res) / ui
        for c, x, y in zip(cells, run, res):
            if abs(y) > JITTER_UI * ui:
                rep.fail('jitter', x, 'transition %.3f UI from the grid (cell %d)' % (y / ui, c))
                break
        toggles = set(cells)
        last = cells[-1]
        nsub = last // 64 + 1
        # the level of cell n: the idle level, changed at every transition at or before it
        flips = sorted(toggles)

        def levels(n, _flips=flips, _idle=st.idle):
            return _idle ^ (bisect.bisect_right(_flips, n) & 1)

        if last % 64 not in (62, 63):
            rep.fail('end', run[-1], 'the stream ends in slot %d of subframe %d (cell %d of 64), not in slot 31'
                     % ((last % 64) // 2, last // 64, last % 64))
        nxt = runs[r + 1][0] if r + 1 < len(runs) else end
        stream_end = t0 + ui * 64 * nsub
        if nxt - stream_end < GAP_UI * ui - 0.5:
            rep.fail('end', run[-1], 'the line holds its level %.1f UI after the stream, not %d'
                     % ((nxt - stream_end) / ui, GAP_UI))
        frame_z = None
        for j in range(nsub):
            s = 64 * j
            sf = Subframe()
            sf.cycle = int(round(t0 + ui * s))
            before = levels(s - 1)
            got = tuple(levels(s + k) for k in range(8))
            pre = None
            for name, pat in PREAMBLES.items():
                if got == tuple(x ^ before for x in pat):
                    pre = name
            if pre is None:
                rep.fail('preamble', sf.cycle, 'subframe %d: cells %s after a %d' % (j, ''.join(map(str, got)),
                                                                                  before))
                pre = '?'
            sf.pre = pre
            sf.ch = 'B' if pre == 'Y' else 'A'
            bits, bad = bits_of(levels, st.idle, s)
            if bad:
                rep.fail('coding', sf.cycle, 'subframe %d: no transition at the start of slot(s) %s' % (j, bad[:6]))
            sf.bits = bits
            sf.audio = sum(b << k for k, b in enumerate(bits[:24]))
            sf.v, sf.u, sf.c, sf.p = bits[24], bits[25], bits[26], bits[27]
            if sum(bits) & 1:
                rep.fail('parity', sf.cycle, 'subframe %d: %d ones in slots 4-31' % (j, sum(bits)))
            st.subframes.append(sf)
        # order: A and B alternate; Z exactly every 192 frames from the first Z
        subs = st.subframes
        if subs and subs[0].pre != 'Z':
            rep.fail('start', subs[0].cycle, 'the stream starts with %s, not Z' % subs[0].pre)
        for j in range(1, len(subs)):
            if subs[j].ch == subs[j - 1].ch:
                rep.fail('order', subs[j].cycle, 'subframes %d and %d are both channel %s' % (j - 1, j, subs[j].ch))
                break
        firstz = next((j for j, s in enumerate(subs) if s.pre == 'Z'), None)
        if firstz is not None:
            for j, s in enumerate(subs):
                if s.ch != 'A' or j < firstz:
                    continue
                f = (j - firstz) // 2
                want = 'Z' if f % 192 == 0 else 'X'
                if s.pre != want and s.pre != '?':
                    rep.fail('order', s.cycle, 'frame %d of the stream\'s blocks has %s, not %s' % (f, s.pre, want))
                    break
            # channel status blocks, per channel, from the first Z
            for ch in 'AB':
                cs = [s.c for j, s in enumerate(subs) if j >= firstz and s.ch == ch]
                st.blocks[ch] = [cs[k:k + 192] for k in range(0, len(cs), 192)]
        judge_status(rep, st)
        judge_rate(rep, st, fs, clk)
        rep.streams.append(st)
        level_before = levels(64 * nsub + GAP_UI)
    return rep


def fields(b):
    """The consumer fields of a block's first 40 bits (b may be shorter)."""
    g = lambda k: b[k] if k < len(b) else None
    out = {'pro': g(0), 'nonaudio': g(1), 'copy': g(2), 'emph': tuple(b[3:6]), 'mode': tuple(b[6:8])}
    if len(b) >= 28:
        out['fs_code'] = tuple(b[24:28])
    if len(b) >= 30:
        out['acc_code'] = tuple(b[28:30])
    if len(b) >= 36:
        out['maxwl'] = b[32]
        out['wl_code'] = b[33] | b[34] << 1 | b[35] << 2
    return out


def judge_status(rep, st):
    blocks = st.blocks
    for ch in 'AB':
        for k, b in enumerate(blocks[ch]):
            where = 'channel %s block %d' % (ch, k)
            if not b:
                continue
            f = fields(b)
            if f['pro'] == 1:
                rep.fail('status', st.first, '%s: bit 0 is 1, the professional format, which this checker does not '
                         'judge' % where)
                continue
            if len(b) > 7 and f['mode'] != (0, 0):
                rep.fail('status', st.first, '%s: mode bits 6-7 %s, not 00' % (where, f['mode']))
            if len(b) > 5 and f['nonaudio'] == 0 and f['emph'] not in ((0, 0, 0), (1, 0, 0)):
                rep.fail('status', st.first, '%s: emphasis bits 3-5 %s, neither 000 nor 100' % (where, f['emph']))
            if 'fs_code' in f and f['fs_code'] not in FS_CODES:
                rep.fail('status', st.first, '%s: bits 24-27 %s, a reserved sampling frequency code'
                         % (where, f['fs_code']))
            if 'wl_code' in f and f['wl_code'] not in WORDLEN and f['wl_code'] != 0:
                rep.fail('status', st.first, '%s: bits 33-35 %d, a reserved word length' % (where, f['wl_code']))
            res = [i for i in list(range(30, 32)) + list(range(40, 192)) if i < len(b) and b[i]]
            if res:
                rep.fail('status', st.first, '%s: reserved bit(s) %s set' % (where, res[:8]))
    for k, (a, b) in enumerate(zip(blocks['A'], blocks['B'])):
        n = min(len(a), len(b))
        diff = [i for i in range(n) if a[i] != b[i] and not 20 <= i <= 23]
        if diff:
            rep.fail('status', st.first, 'block %d: channels A and B differ at bit(s) %s, not only in the channel '
                     'number' % (k, diff[:8]))
    # the status used for rate and word length: channel A's first block
    if blocks['A'] and blocks['A'][0]:
        f = fields(blocks['A'][0])
        st.status = f
        if f.get('pro') == 0 and 'wl_code' in f and f['wl_code'] in WORDLEN:
            n = WORDLEN[f['wl_code']][0 if f['maxwl'] else 1]
            st.status['wordlen'] = n
            lo = 4 if f['maxwl'] else 8                      # the audio field's first slot
            unused = (24 if f['maxwl'] else 20) - n
            mask = ((1 << unused) - 1) << (lo - 4)
            for s in st.subframes:
                if s.audio & mask:
                    rep.fail('wordlen', s.cycle, '%s: a %d-bit word with slots %d to %d not all 0 (audio %06X)'
                             % (s.pre, n, lo, lo + unused - 1, s.audio))
                    break


def judge_rate(rep, st, fs, clk):
    st.fs = clk / (128.0 * st.ui)
    f = st.status
    want, tol, label = fs, 1000e-6, 'nominal, Level II'
    if f.get('pro') == 0 and 'fs_code' in f:
        code = FS_CODES.get(f['fs_code'], 'reserved')
        acc = ACCURACY.get(f.get('acc_code'), ('?', 1000e-6))
        if code == 'reserved':
            want = fs
        elif code is not None:
            want = code
        tol = acc[1]
        label = '%s, %s' % ('declared' if code not in (None, 'reserved') else 'nominal', acc[0])
    st.ppm = (st.fs / want - 1) * 1e6
    if tol is not None and abs(st.fs / want - 1) > tol:
        rep.fail('rate', st.first, 'frame rate %.2f Hz, %+.0f ppm from %d Hz (%s, +-%.0f ppm)'
                 % (st.fs, st.ppm, want, label, tol * 1e6))
    if not LOCK_HZ[0] <= st.fs <= LOCK_HZ[1]:
        rep.fail('rate', st.first, 'frame rate %.2f Hz outside the DIX4192 lock range 20 to 216 kHz' % st.fs)


def expected(samples, cs_a, cs_b=None, v=0, u=0):
    """The subframes a transmitter sends from a block start, from the documents: samples is [(left, right)] of 24-bit
    values, cs_a and cs_b the 192 channel status bits of each channel (B the same as A if not given). Returns
    [(preamble, audio, V, U, C, P)] with P the even parity of slots 4-31 ([DIX] 9.3.4)."""
    cs_b = cs_a if cs_b is None else cs_b
    out = []
    for f, (l, r) in enumerate(samples):
        for ch, x, cs in (('A', l, cs_a), ('B', r, cs_b)):
            pre = ('Z' if f % 192 == 0 else 'X') if ch == 'A' else 'Y'
            c = cs[f % 192]
            ones = bin(x & 0xFFFFFF).count('1') + v + u + c
            out.append((pre, x & 0xFFFFFF, v, u, c, ones & 1))
    return out


def status_bits(data):
    """192 channel status bits from 24 bytes, bit 0 of byte 0 first ([AN22] Figures 5 and 6 number them so)."""
    data = list(data) + [0] * (24 - len(data))
    return [(data[k // 8] >> (k % 8)) & 1 for k in range(192)]
