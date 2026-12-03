"""DSI control unit, extra/dsi_ctl.s, judged at its pin by bench/dsi_check.py, which was written from Tridonic's DSI
specification V2.0 (2001-07-20) before the program existed, and received by a ballast, bench/dsi_ballast.py, written
from the same document after the checker and before the program.

The program sends each value the host posts as one forward frame on uo1. The host posts through the mailbox, as on the
chip, and the device model sees only the pin. A run passes when the checker finds nothing on the line (idle low, a
start bit, 8 Manchester bits most significant first, 4 stop bits, every transmission bit 833.3 us +-10%, at least 5 ms
between frames), the line carries exactly the values posted, in order, the ballast takes every one of them and
ignores none, no thread is LATE or ILL, and the first start bit comes at least 8.75 ms after RUN, as the program's
header states (the trial's conditions ask for at least 3 ms from the record's first sample).

The ballast model is checked on its own against lines built from the document (bench/dsi_check_test.py's builder):
it must take good frames at the nominal rate and 9% off, ignore each kind of fault 4.3.1 names, and give 5.1's arc
power. The bench ends with broken copies of the program and broken ballast models, each of which must fail.
"""
from protolib import *  # noqa: F401,F403
import dsi_ballast
import dsi_check
import dsi_check_test as gen

PROGRAMS = ('extra/dsi_ctl.s', 'bench/dsi_ballast.py')

PIN = 1                         # uo1
MS = CLK / 1000
# The judged traffic of the flexibility trial: all zeros and all ones, 1 and 128 and 255 (5.1's examples: 1%, 10%,
# 100%), every bit position at 0 and at 1, alternating bits, and standby (0).
VALUES = (0x00, 0x01, 0x80, 0xFF, 0x55, 0xAA, 0x0F, 0xF0, 0x7F, 0xFE, 0x33, 0xC9)
LEAD_MS = 8.75                  # the program's header: the first start bit at least 8.75 ms after it starts

# The judged run of the flexibility trial (flex/README.md, "How a result is judged"): the values above on thread 0 at
# alignment 0, posted as fast as the mailbox takes them, recorded from the chip's first cycle. statement() gives what
# flex/judge.py compares, from the posted values alone.
JUDGED = dict(values=VALUES, thread=0, align=0)
ROLE = ('controller, a DSI control unit: sends each dimming value the host posts as one forward frame on uo1, to the '
        'DSI bus through a non-inverting line driver')
PARTNER = ('bench/dsi_ballast.py, a ballast\'s receiver written from Tridonic\'s DSI specification V2.0 (2001), '
           'sections 4.1 to 4.3.1 and 5.1; it must take every frame and ignore none')


def statement(values=VALUES):
    """The statement flex/judge.py reads: the pin, and for each value posted the decoder's 'Data: XX' text and its
    'Level: N%' text. The decoder prints the level as the value over 2.55, truncated, which is not 5.1's arc power."""
    content = []
    for v in values:
        content += ['Data: %02X' % (v & 0xFF), 'Level: %d%%' % ((v & 0xFF) / 2.55)]
    return {'pins': {'dsi': 'uo1'}, 'role': ROLE, 'partner': PARTNER, 'content': content}


def src_dsi():
    return report.src('extra/dsi_ctl.s')


def hexs(vals):
    return ' '.join('%02X' % v for v in vals)


def case(values=VALUES, thread=0, align=0, spacing=0, text=None, broken=None, tail_ms=8.0):
    """Runs the program on `thread`, started at alignment `align`, with a ballast on uo1. A host agent posts each
    value to MIN as soon as the mailbox takes it, then waits `spacing` cycles. The run ends tail_ms after the ballast
    has read as many frames as values were posted, or 60 ms after the last post."""
    ball = dsi_ballast.Ballast(PIN, broken=broken)
    r = Rig(depth=128, devices=[ball])
    img = assemble(text or src_dsi(), depth=128)
    r.load(img, {thread: 'start'})
    r.start(align)
    run_at = r.chip.c - 1
    host = Host(r.chip)
    posted = []

    def agent():
        for v in values:
            yield from host.post(0, v)
            posted.append((r.chip.c, v))
            if spacing:
                yield spacing
    r.board.agent(agent())
    r.run(int(2000 * MS), stop=r.agents_done)
    t_last = r.chip.c
    n = len(values)
    r.run(int(60 * MS), stop=lambda: len(ball.taken) + len(ball.ignored) >= n and r.chip.c > t_last)
    r.run(int(tail_ms * MS))
    line = r.wave('uo', PIN)
    return dict(r=r, img=img, ball=ball, rep=dsi_check.check(line), line=line, posted=posted, run_at=run_at,
                values=list(values))


def judge(x):
    rep, ball, r = x['rep'], x['ball'], x['r']
    want = [v & 0xFF for v in x['values']]
    bad = rep.first()
    got = [v for _, v in rep.frames]
    if got != want:
        bad.append('the line carries %s, the host posted %s' % (hexs(got), hexs(want)))
    took = [n for _, n in ball.taken]
    if took != want:
        bad.append('the ballast took %s' % hexs(took))
    if ball.ignored:
        bad.append('the ballast ignored %s' % ball.ignored[:2])
    if rep.first_rise is None or rep.first_rise - x['run_at'] < LEAD_MS * MS:
        bad.append('the first start bit rises %s cycles after RUN, under %.2f ms' % (
            None if rep.first_rise is None else rep.first_rise - x['run_at'], LEAD_MS))
    bad += r.health()
    return not bad, '; '.join(map(str, bad))[:300]


def timing(x):
    tb = [f['tbit_us'] for f in x['rep'].info if f['tbit_us']]
    gaps = [f['gap_us'] for f in x['rep'].info if f['gap_us'] is not None]
    starts = [f['start'] for f in x['rep'].info]
    per = [b - a for a, b in zip(starts, starts[1:])]
    return tb, gaps, per


# ---------------------------------------------------------------------------------------------------------------
# the ballast model against lines built from the document

def feed(ball, wave):
    """The ballast sees the line once a cycle, from cycle 0 to the wave's end."""
    ts, vs = list(wave.t), list(wave.v)
    if not ts or ts[0] > 0:
        ts, vs = [0] + ts, [0] + vs
    k = 0
    for c in range(wave.end):
        while k + 1 < len(ts) and ts[k + 1] <= c:
            k += 1
        ball.level_at(c, vs[k])
    return ball


def one_frame(value=0x96, gap_us=6000.0, tbit_us=gen.TB, levels=None, durs=None):
    ln = gen.Line()
    ln.hold(3000, 0)
    lv = levels if levels is not None else gen.frame_tbits(value)
    ln.tbits(lv, tbit_us, durs)
    ln.hold(gap_us, 0)
    return ln.wave()


def model_cases():
    """(what, wave, the values the ballast must take, whether it must ignore one frame)"""
    out = []
    for name, tb in (('833.33 us', gen.TB), ('9% short', gen.TB * 0.91), ('9% long', gen.TB * 1.09)):
        out.append(('a good frame, transmission bits of %s' % name, one_frame(0x96, tbit_us=tb), [0x96], False))
    lv = gen.frame_tbits(0x20)
    lv[3], lv[4] = 0, 0
    out.append(('data bit D6 as two equal transmission bits (a Manchester violation)', one_frame(levels=lv), [], True))
    lv = gen.frame_tbits(0x5A)
    lv[18] = 1
    out.append(('the second stop bit high (a frame violation)', one_frame(levels=lv), [], True))
    lv = gen.frame_tbits(0x5A)
    lv[20] = 1
    out.append(('the fourth stop bit high (a frame violation)', one_frame(levels=lv), [], True))
    lv = gen.frame_tbits(0x80, start=False)
    out.append(('0x80 without its start bit', one_frame(levels=lv), [], True))
    lv = gen.frame_tbits(0x35)
    out.append(('a start bit 30% long (a timing violation)', one_frame(levels=lv, durs=[gen.TB * 1.3] +
                                                                       [gen.TB] * (len(lv) - 1)), [], True))
    # a faulty start bit (4.3.1) that only the start-bit sample shows: high for 0.2 of a transmission bit, then low
    # for the rest of it, with every edge after it on time and the data and stop bits right
    lv = [1, 0] + gen.frame_tbits(0x35)[1:]
    out.append(('a start bit high for only 0.2 of a transmission bit (a frame violation)',
                one_frame(levels=lv, durs=[gen.TB * 0.2, gen.TB * 0.8] + [gen.TB] * (len(lv) - 2)), [], True))
    return out


def model_checks(broken=None):
    """[(name, ok, detail)] of the ballast, built with `broken`, against the document."""
    out = []
    for what, w, want, ign in model_cases():
        b = feed(dsi_ballast.Ballast(PIN, broken=broken), w)
        took = [n for _, n in b.taken]
        ok = took == want and bool(b.ignored) == ign
        out.append(('%s: %s' % (what, ('taken as 0x%02X' % want[0]) if want else 'ignored (4.3.1)'), ok,
                    'took %s, ignored %s' % (hexs(took), b.ignored[:1])))
    # 5.1: n = 1 is 1%, 128 is 10%, 255 is 100%; Appendix B's table at 52, 104, 200; 0 is standby
    b = dsi_ballast.Ballast(PIN, broken=broken)
    arcs = {n: dsi_ballast.arc_power(n) for n in (0, 1, 52, 104, 128, 200, 255)}
    table = {0: 0.0, 1: 1.00, 52: 2.52, 104: 6.47, 128: 10.00, 200: 36.89, 255: 100.00}
    ok = all(abs(arcs[n] - table[n]) < 0.005 for n in table)
    out.append(('arc power by 5.1: 0 standby, 1 is 1%, 128 is 10%, 255 is 100%, and Appendix B at 52, 104, 200', ok,
                ', '.join('%d: %.2f' % kv for kv in sorted(arcs.items()))))
    del b
    return out


def main(log):
    log.group('bench/dsi_ballast.py', title='the ballast model against lines built from Tridonic DSI V2.0')
    for name, ok, detail in model_checks():
        log.check(name, ok, '' if ok else detail)

    log.group('extra/dsi_ctl.s', title='DSI control unit on uo1, judged by bench/dsi_check.py, received by '
              'bench/dsi_ballast.py')
    x = case()
    ok, why = judge(x)
    tb, gaps, per = timing(x)
    log.check('12 values posted as fast as the mailbox takes them: each frame as Tridonic DSI V2.0 4.1 and 4.2 give '
              'it, the values in order on the line and in the ballast, no LATE', ok,
              why or '%d words; transmission bits %.3f to %.3f us; gaps after the stop bits %.1f to %.1f us; start to '
                     'start %d to %d cycles; the ballast\'s last level %d (%.2f%% arc power)'
              % (x['img'].size, min(tb), max(tb), min(gaps), max(gaps), min(per), max(per), x['ball'].n,
                 x['ball'].arc))
    log.check('the first start bit at least 8.75 ms after RUN, as the program states (the trial asks 3 ms)',
              x['rep'].first_rise is not None and x['rep'].first_rise - x['run_at'] >= LEAD_MS * MS,
              '%.3f ms' % ((x['rep'].first_rise - x['run_at']) / MS))
    exact = all(abs(t - 41667 / 50.0) < 1e-6 for t in tb) and len(tb) == len(VALUES)
    log.check('every transmission bit 41,667 cycles (833.34 us), as the program states', exact,
              '%s' % sorted(set(round(t, 4) for t in tb)))
    n = good = 0
    for th in range(4):
        for al in range(4):
            n += 1
            good += judge(case(values=(0xA5,), thread=th, align=al))[0]
    log.check('one frame on each of 4 threads x 4 alignments', good == n, '%d of %d' % (good, n))
    x = case(values=(0x6B, 0x00, 0xD4), spacing=int(40 * MS))
    ok, why = judge(x)
    lag = [f['start'] - p for f, (p, _) in zip(x['rep'].info, x['posted'])][1:]
    ta = 20834
    log.check('values posted 40 ms apart, so the line is idle at every post after the first (the first waits for the '
              'program\'s start): each of those start bits rises TA (20,834 cycles) after its post, within 12 cycles',
              ok and len(lag) == 2 and all(ta < d <= ta + 12 for d in lag), why or 'post to start bit %s' % lag)
    x = case(values=(0x1234,))
    log.check('a posted word 0x1234 sends its low byte, 0x34', judge(dict(x, values=[0x34]))[0],
              judge(dict(x, values=[0x34]))[1])
    teeth(log)


# ---------------------------------------------------------------------------------------------------------------
# teeth: broken copies of the program, made in memory, and broken ballast models; each must fail this bench

TEETH = [
    ('a logical 1 sent low then high', dict(values=(0x13,)),
     [('edge  DSI, T, R5        ; the bit', 'edge  DSI, !T, R5       ; the bit'),
      ('edge  DSI, !T, R5       ; its inverse', 'edge  DSI, T, R5        ; its inverse')]),
    ('least significant bit first', dict(values=(0x13,)), [('shl8  R0, -, -', 'shr8  R0, -, -')]),
    ('no start bit', dict(values=(0x80,)),
     [('edge  DSI, 1, R5        ; the start bit', 'edge  DSI, 0, R5        ; the start bit')]),
    ('2.1 ms of settling time', dict(values=(0x13, 0x13)), [('.equ NGAP 20', '.equ NGAP 12')]),
    ('the next start bit inside the stop bits', dict(values=(0x13, 0x13)), [('.equ NGAP 20', '.equ NGAP 6')]),
    ('transmission bits 12% long', dict(values=(0x13,)), [('.equ TA 20834', '.equ TA 25834')]),
    ('7 data bits', dict(values=(0x13,)), [('ldi   R1, 8', 'ldi   R1, 7')]),
    ('the line idling high', dict(values=(0x13,)), [('put   DSI, 0', 'put   DSI, 1')]),
    ('no now after taking a value (caught with posts 40 ms apart)', dict(values=(0x13, 0x13), spacing=int(40 * MS)),
     [('recv  R0, MIN\n        now\n', 'recv  R0, MIN\n')]),
]
MODEL_TEETH = [('a ballast reading least significant bit first', 'lsb'),
               ('a ballast reading a logical 1 as low then high', 'swapped'),
               ('a ballast that takes a frame whatever its stop bits', 'nostop')]


def teeth(log):
    log.group('extra/dsi_ctl.s', title='broken copies of the program and broken ballast models')
    base = src_dsi()
    for what, kw, edits in TEETH:
        text = base
        for old, new in edits:
            assert text.count(old) == 1, old
            text = text.replace(old, new)
        ok, why = judge(case(text=text, **kw))
        log.check('a broken copy is caught: %s' % what, not ok, why[:200])
    for what, broken in MODEL_TEETH:
        bad = [name for name, ok, _ in model_checks(broken) if not ok]
        ok, why = judge(case(values=(0x13, 0x5A), broken=broken))
        log.check('a broken model is caught: %s' % what, bad or not ok,
                  ('model checks failed: %s' % bad[:2]) if bad else why[:200])
