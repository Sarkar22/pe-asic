# Coverage

Updated 2026-11-29: every run of section 2.4 and every program bench run again, on this RTL with the programs and
benches of `c339fe9`, and then the SWIM, AVR PDI and NES benches that `8c037d3` added (sections 1, 2.2, 2.4, 3, 4
and 5). The benches of the flexibility trial's three programs, added on 2026-12-03 with the RTL unchanged, are not
in these runs; they ran on the RTL on their own ([flex/RESULTS.md](../flex/RESULTS.md)). Before that, 2026-11-27: a note on the SD and CAN benches (section 2.4), and the earlier list of planted
bugs run again in full on this RTL (section 2.5); 2026-11-23: RKIND 3's decoder with its structural rule and keep
test, and a reception of RKIND 3 that keeps the *p*, RGAIN and RACQ it started with (5.9.6); timed samples' RESYNC
with RACQ (5.9.6); SMODE 2's end at the violating bit (5.9.7); and 2026-11-21: the half cycles (THALF, RKIND 3,
REOP's byte end) and the Manchester byte end.

Three measures of how much of the chip the tests reach, all from one set of runs:

1. **Lockstep** (`verif/lockstep.py`): the RTL runs beside the cycle simulator `sim/sim.py`, and every state both can
   show is compared after every cycle.
2. **Code coverage** (`verif/vlcov.py`): Verilator's line, branch and toggle coverage of `src/`, under that stimulus
   and every program bench of `programs/check.py` but the flexibility trial's three.
3. **Functional coverage** (`verif/fcov.py`): points taken from [ISA.md](ISA.md), counted on the `sim/sim.py` side
   of the lockstep runs.

## 1. Running it

| What | Command | Time |
|---|---|---|
| The Verilator models (Verilator 5 and a C++ compiler) | `make -C verif JOBS=8` | |
| One lockstep run, on those models | `python3 verif/lockstep.py --gen chips --images 200` | 10 s with its default of 8 jobs |
| Everything in this page: coverage models, every run of section 2.4, the program benches on the RTL, the reports | `verif/coverage.sh [OUT]` | On 2026-11-29, with 4 threads: 36 min for the lockstep runs; of the benches, the 10BASE-T bench took 64 min and the half-duplex node's 99, each alone, and the others under 20 min each. `coverage.sh` runs those two one after the other, in its word `eth`, so its bench step takes at least 163 min. `vlcov.py` frees a bench's chips only when none of them is left alive, so a bench's memory grows with the chips it makes: the 10BASE-T bench alone needs about 17 GiB, and 4 benches at once ran out of memory under a limit of 24 GiB (section 2.4). Before: on 2026-11-11, 20 min with 8 threads; on 2026-11-21, 66 min with 3 threads and 24 benches, then 91 with the `rk3` images; on 2026-11-23, 115 min with 3 threads |
| The proof of section 3.3, with SymbiYosys and bitwuzla as in `formal/` | `sby -f tx_rl.sby prove` and `cover`, in `verif/unreachable/` | seconds |

`verif/coverage.sh` writes `OUT/code.md` and `OUT/code_uncovered.txt` (code coverage per module, and every point
never hit), `OUT/func.md` and `OUT/func_points.txt` (functional coverage per group, and every point with its
count), and `OUT/merged.dat` for `verilator_coverage --annotate`. `VERILATOR` may name a wrapper that runs
Verilator elsewhere, such as a container, with `VERILATOR_ROOT` naming a copy of its runtime for this machine's
compiler. Every run must pass: the script stops at the first difference or failed check.

A failing image prints its first difference in full, and a command that runs that image alone:

```
FAIL image 5: cycle 1167: SEL[10]: sim.py 2, RTL 0
    rerun: verif/lockstep.py --gen chips --first 5 --images 1 --cycles 6000 --depths 512 --host full
```

(That one is a planted bug of section 2.5: a commit that doesn't copy SHSEL to SEL.)

The bench is Python 3's standard library and the models of `verif/Makefile`.

## 2. The lockstep bench

### 2.1 What it compares

Both chips get the same memory, the same pad inputs every cycle and the same host commands. After every cycle:

1. The pads: `uo_out`, `uio_out` and `uio_oe` in both halves of the cycle (3.1, 5.2), with the bypass lanes on this
   cycle's `ui_in` (5.8; `sim/sim.py` doesn't lag them, section 10).
2. Every thread: PC, R0..R7, T, D, S, LATE, STALE, ILL, RUN, P, WAITING, STOPREQ, STEPPING, MEM, MEM_DONE, MEM_KIND
   and MEM_REG, and while P the event: KIND, DUE, MASK, PAT, BANK, NE, TIMED and INBOX (sections 2, 3.4).
3. The pipeline, by where each thread's memory cycle puts its word (3.1, 4.2): IV and IR in stages 2 to 4, a load's
   data, and a `ld` or `st`'s address and data in its memory cycle. TB, SYNC1, SYNC2, SYNC3, SYNC1F and SYNC2F.
4. Every shift unit: each name of 5.9.2 (CMT aside: it lasts one cycle, so between cycles it reads 0) and the 16
   slots of 5.9.3, RXP3, RXRG and RXRA among the names; the RTL's window points PWQ and PWH against p - p/4 and
   p - p/2 of the slots as they stand, and RKIND 3's window points WQ3 and WH3 against p - p/4 and p - p/2 of RXP3
   (5.9.6, implementation note); and its pad flops P and N, with P = LA xor N (5.2, implementation note). While a unit
   receives with RKIND 3, its state must also lie in J', the set of 5.9.6's Period bullet, with the reception's own
   p and RGAIN (RXP3, RXRG): RXG 1 to 16, RXCAND only with RXOPEN, RXPH at least 128 - p with the window closed and
   at least 256 - p with it open, below p + 128 with RGAIN 1 to 3 and below 7p/4 - 128 with RGAIN 0, and RXCE from
   256 - p to -1 with RXCAND. A reception keeps its p, RGAIN and RACQ whatever RXPER and RXOPT do (5.9.6, Start), so
   leaving that set is a failure; the bench counts the unit cycles of receptions after a write of either in
   mid-reception (section 10, defined 8). `formal/rk3_unit.sby` proves the same set on the unit.
5. The pin layer (5.2 to 5.4, 5.9.2): OUT, SHD, OE, SHOE, OD, BYP, SHBYP, OWN, SEL and SHSEL.
6. M0..M7, FULL and BUSY.
7. All of memory, every 64 cycles and at the end.
8. Every host command's result, as section 9 defines it (below).

### 2.2 Images

| Generator | Images |
|---|---|
| `chips` | 128 words biased to the eight rows of 5.9.4 and to unit settings that do something (`scfg` of a slot value from a small table, `sgo`, `txw`, `rxw`, `sstat`, `srd`, `smap`, `pcfg`), the rest random legal words; threads start at random addresses. The uio pads are looped back, so a pin the chip drives reads its own drive (5.2) and units receive their own and each other's sends |
| `prog` | A program per thread, at 128 × *i* in 512 words: it writes 6 to 16 slots (RPIN on io0 to io3), claims one or two of io0 to io3, and sometimes a uo pin, maps them to output A or B, starts its unit, then loops: bursts of `txw`, `sstat` with `rxw` when RXFULL is set, `srd`, ticks, and now and then `scfg`, `sstop`, `sgo`, `smap`, `pcfg` or a random legal word |
| `rows` | Every word of memory a random legal word of any of the 89 rows of 6.3, and 7% random 16-bit words, so some are illegal (section 10). The inputs hold for 1, 3, 20 or 200 cycles. Every 1500 cycles one thread's D is put half the ring from TB on both chips, so STALE sets (3.5) without waiting 32,768 cycles |
| `wide` | As `prog`, but every slot is written, each field drawn over its whole range (5.9.3): every CRC width, CINIT, CXOR, CMODE, SMODE and SN, TPER and RPER up to 65535, TFRAC, TAIL, every decoder and option. Pins are any of io0 to io7 in IN, PP or OD, uo pins and bypass lanes. One image in four is reset in mid-run (section 8): `rst_n` goes low for 4 edges on the RTL and is released through its synchroniser, and `sim/sim.py` starts again as a new chip with the RTL's memory, which has no reset |
| `directed` | Programs in the assembly language of 6.6 for corners chance doesn't reach, one per seed, with no random host traffic: RXIC saturating at 65535 and starting again at an edge (5.9.6); TPER 65535 with a TFRAC carry (5.9.5), stopped by an ABORT in the very cycle that writes the 65,536-cycle symbol, then started again; and CTX moved in the middle of a CRC append (section 10, defined 17) |
| `half` | Half cycles (3.1): even seeds a directed image, a THALF Manchester sender on io0 and io1 looped back into an RKIND 3 receiver at its bit time or near it, and an NRZ sender whose tail is an SE0 into timed samples with REOP (the byte end of 5.9.7), with host traffic in one gap of 33; odd seeds random unit images with slot values biased to THALF, fractions, RKIND 3, short RPER and REOP. Every input has its own level at the falling edge, and a looped-back `uio` pad gives the falling-edge sample its first-half level and the rising-edge sample its second-half level (3.1). The other generators give one level per cycle, but `rk3`, `fcs` and `can` |
| `rk3` | All four receive halves on RKIND 3 (5.9.6), at both edges of every cycle: each thread hunts on its own pin, `ui4` to `ui7`, for IEEE 802.3 Manchester frames at its decoder's bit time or 0.2% or 2% off it, with its own RPER (0 to 23, so both of RKIND 3's clamps), RFRAC (255 among its values, so *p* reaches 767, the longest period whose keep test's bound is 128, and 4095, the longest RKIND 3 takes), RGAIN, RACQ, RINV, RDIFF, RMSB, sync pattern, RCNT, REND, CRC, stuffing and REOP (in 7 receptions of 10), and takes words in a loop. Each frame has its own jitter, none, random, section 7.3's fixed pattern or its mirror, a phase step, or pulses of half a cycle, and 0 to 7 bits after its last whole octet, so the Manchester byte end (5.9.7) ends many receptions. Host traffic in one gap of 33 |
| `fcs` | As `rk3`, with IEEE 802.3 frames that carry a real FCS: threads 0 and 1 mostly 802.3 receivers (the SFD as the sync pattern, CRC-32 and its residue, REOP) on frames with 0 to 7 excess bits, one in 8 with an FCS bit wrong, and thread 0 writing RXOPT after every word it takes, so in mid-reception: a reception keeps its p, RGAIN and RACQ (5.9.6, Start) |
| `can` | As `rk3`, with CAN-like lines: timed samples that hunt a falling edge, RESYNC mostly with RACQ (only an edge to HLVL pulls, 5.9.6), SMODE 2 mostly with N 5 (a stuff violation ends the reception at its bit, 5.9.7) and CRC-15 to RCNT, with RINV in about half of the receivers (RACQ still judges an edge by the pin's level, 5.9.6), on stuffed lines with dominant bits stretched, the sender's clock up to 3% off, edges up to 2 cycles early or late, and stuff violations |

And `--corners`, instead of images: 2,708 scripted cases, each on every thread, with host commands landing in the
cycle the script picks, compared every cycle as above:

| # | Block | Cases | What, and the section it checks |
|---|---|---|---|
| 1 | `stepld` | 4 | A stop during a stepped `ld`, with an event the STEP left pending: `retire()` cancels it (3.6) |
| 2 | `stopslot` | 240 | A stop landing 1 to 5 cycles before a wait's timeout, match or inbox exit, and in its own cycle (3.2) |
| 3 | `stale` | 12 | STALE setting after 34,000 cycles, a stale D replaced with LATE, and each way of writing D clearing it (3.5) |
| 4 | `pcfgod` | 432 | `pcfg` moving pins in and out of OD with OE set, an ABORT landing beside it at 36 offsets (5.3, 9.3) |
| 5 | `ring` | 384 | `wrd` and `tick 0` on and just before TB 0x7FFF, 0xFFFF, 0 and 0x8000, with `now`, `tlate`, `rdtb` and a second tick on the corner (3.4, 7.2) |
| 6 | `stale4` | 32 | STALE is read in stage 4: a stale wait's match at each alignment around the slot of the tick behind it (7.1) |
| 7 | `steplate` | 48 | A RUN in the cycle where a stepped tick on a stale D sets LATE, at 12 offsets (9.3) |
| 8 | `boundary` | 128 | An `edge` and a timed wait with deadlines on both sides of the 32767-cycle limit (3.5; section 10, defined 2) |
| 9 | `nowstale` | 16 | `now` on a stale D leaves LATE alone (3.5) |
| 10 | `world` | 1,204 | Every row of 6.3 behind a tick that is still pending: three words of random legal fields, and for the shifts each combination of a pin in and out; a world row must wait for the tick, any other runs at once (3.6; 6.3, the W column and its pin rule for the shifts); and a word with a value its field's type forbids in each such field, which must stop the thread with ILL (section 10) |
| 11 | `abortpin` | 208 | An ABORT swept over 52 cycles around an `oe8` and a `put8`: a host command acts after step 5 of its cycle, so the ABORT still releases every `uio` pad, and an OD pin's OUT and SHD are 1 after it (9.3, 3.2) |

### 2.3 Host commands

One command at a time, each through the RTL's real command block (`pe_host.sv`), in one of three ways:

| Mode | How a command reaches the RTL | Results compared |
|---|---|---|
| `quick` | Only the byte that acts, in cycle *h* (9.1), with the bytes before it taken as received. A command can follow in the next gap | POST's result, TAKE's flag and word, RDREG's value, RDMEM's word in the reply register |
| `full` | Every byte, one per gap between cycles, through the block's own byte counter, so the command decodes and its arguments latch as on silicon. The first byte of a transaction resets the counter, as CS high does | Every reply byte against section 9.2: each STATUS byte against `sim/sim.py`'s flops at the start of the cycle in which the byte before it arrives, TAKE, POST, RDREG, RDMEM and CAPS, and 0 everywhere else |
| `pins` | The pins model, with the real SPI block (`pe_spi.sv`) at the pads. Every bit on `ui0` to `ui2`, SCK high and low for 2 to 5 cycles with at most clk/6, CS high for 3 to 8 cycles between transactions. A command acts in *h* = *p* + 2 of its last rising SCK *p* | As `full`, read from MISO at each rising SCK as a host would; MISO must be 0 from 3 cycles after CS rises (9.1). `uo3` is MISO, so the pad compare leaves it out |

The default, `mixed`, takes `quick` on even seeds and `full` on odd. The commands: POST, TAKE, RUN stop and start
(and both masks at once, 9.3), STEP, SETPC, STATUS, ABORT, RDREG of any `reg8` on running and stopped threads,
WRMEM and RDMEM of 1 to 3 words, CAPS, unknown command codes, commands cut before their last argument (in `pins`
also part-way through a byte), and bytes after a command's last argument; `thread8`, `stop8`, `start8` and `pc16`
carry random bits the chip must ignore. Aimed at corners: ABORT while a uio pin is on a shift output or a unit runs,
RDREG of a stopped thread whose unit runs, STEP of a stopped thread whose next word is a unit row, a stop while a
unit sends, and in `quick` POST or TAKE in the cycle a thread's mailbox row runs (9.4), ABORT beside a `pcfg` or
another pin write, a stop in the slot of a timed wait's deadline, a stop during a stepped `ld` or `st`, and a start
in the slot where a stepped row sets LATE.

Where `sim/sim.py` serves in cycle *h* what the RTL serves later (section 10, undefined 6), the bench compares at the
RTL's cycle, and checks that cycle against section 9:

1. RDREG: the RTL must serve it at the start of a cycle from *h* + 2 to *h* + 5, with `sim/sim.py`'s `rdreg()` at
   the start of that cycle (9.2).
2. WRMEM and RDMEM: the RTL's access must come in the first free memory cycle, a stopped thread's with no `ld` or
   `st` under way, *h* + 1 to *h* + 4; `sim/sim.py`'s `host_wrmem` or `host_rdmem` runs after that cycle, and RDMEM's
   word must be in the reply register 2 cycles later (9.4).
3. A memory command that finds every thread running sets BUSY in *h* + 1 on both, and nothing more (9.4).

No command lands in a cycle where the last one's delayed effect does. On silicon commands are at least 48 cycles
apart, so that never happens there; a zero-time bench must keep them apart itself.

### 2.4 Results

The runs of `verif/coverage.sh`, on the coverage models:

| Run | Generator | Host | Images × cycles | Cycles compared | Differ |
|---|---|---|---|---|---|
| 1 | `chips` | `mixed` | 2,000 × 6,000 | 12,000,000 | 0 |
| 2 | `prog` | `mixed` | 1,000 × 6,000 | 6,000,000 | 0 |
| 3 | `rows` | `mixed` | 2,000 × 6,000 | 12,000,000 | 0 |
| 4 | `wide` | `mixed` | 2,000 × 6,000 | 12,000,000 | 0 |
| 5 | `chips` | `pins` | 300 × 6,000 | 1,800,000 | 0 |
| 6 | `prog` | `pins` | 200 × 6,000 | 1,200,000 | 0 |
| 7 | `rows` | `pins` | 300 × 6,000 | 1,800,000 | 0 |
| 8 | `wide` | `pins` | 300 × 6,000 | 1,800,000 | 0 |
| 9 | `chips` | `mixed` | 16 × 70,000 | 1,120,000 | 0 |
| 10 | `rows` | `mixed` | 16 × 70,000 | 1,120,000 | 0 |
| 11 | `wide` | `mixed` | 16 × 70,000 | 1,120,000 | 0 |
| 12 | `directed` | `none` | 3 × 70,000 | 210,000 | 0 |
| 13 | `half` | `mixed` | 600 × 6,000 | 3,600,000 | 0 |
| 14 | `--corners` | scripted | 2,708 cases | | 0 |
| | all | | 8,751 images and the corners | 55,770,000 | 0 |

Run 13 reaches the half cycles: 35,011 cycles in which a pad's two halves differ, 161,559 unit cycles of an
RKIND 3 reception, and 822 receptions that REOP's byte end ended at a byte boundary.

On the RTL of 2026-11-21, with RKIND 3's decoder as 5.9.6 gave it then and the Manchester byte end, the same runs with
the same seeds, and the `rk3` images as run 15:

| Run | Generator | Host | Images × cycles | Cycles compared | Differ |
|---|---|---|---|---|---|
| 1 | `chips` | `mixed` | 2,000 × 6,000 | 12,000,000 | 0 |
| 2 | `prog` | `mixed` | 1,000 × 6,000 | 6,000,000 | 1 |
| 3 | `rows` | `mixed` | 2,000 × 6,000 | 12,000,000 | 0 |
| 4 | `wide` | `mixed` | 2,000 × 6,000 | 12,000,000 | 2 |
| 5 to 8 | `chips`, `prog`, `rows`, `wide` | `pins` | 1,100 × 6,000 | 6,600,000 | 0 |
| 9 to 11 | `chips`, `rows`, `wide` | `mixed` | 48 × 70,000 | 3,360,000 | 0 |
| 12 | `directed` | `none` | 3 × 70,000 | 210,000 | 0 |
| 13 | `half` | `mixed` | 600 × 6,000 | 3,600,000 | 1 |
| 14 | `--corners` | scripted | 2,708 cases | | 0 |
| 15 | `rk3` | `mixed` | 400 × 6,000 | 2,400,000 | 0 |
| | all | | 9,151 images and the corners | 58,170,000 | 4 |

The four images that differ do so for one reason, which the RTL doesn't follow: a program writes RXPER while its
unit receives with RKIND 3, as section 10 (defined 8) lets it, and lowers *p*. RXPH can then stand where the code of
5.9.6 opens two windows in one cycle, the second closing empty, so the reception ends; the RTL opens at most one
window a cycle and runs on, with RXPH one new period above the code's. Each image stops at that first difference, so
the cycles after it are not compared. Re-run alone, each has such a write in its differing unit during the
reception, in the cycle before the difference: RXPER 39 to 1 (prog seed 100394, *p* 3840 to 512), 295 to 4 (wide
500034, *p* 3938 to 1122), 143 to 0 (wide 501472) and 32768 to 0 (half 600593). Nothing else differs. (A write of
RXOPT that moves RGAIN 0 to a gain with RACQ can do the same.) So `verif/coverage.sh` as written stopped at run 2
on that RTL; the numbers for it came from the same runs, carried on past each such image. Below, a reception keeps
the *p*, RGAIN and RACQ it started with, and the four images agree.

Run 15 reaches RKIND 3's half steps: 3,785,403 unit cycles of an RKIND 3 reception, 12,458 with an edge in both
halves, 184,286 bits given at a candidate's deadline, and 3,394 receptions that the Manchester byte end ended at a
byte boundary. Run 13 then gave 35,015 cycles in which a pad's two halves differ and 821 receptions that REOP's byte
end ended at a byte boundary.

The program benches on the RTL (`vlcov.py benches`, `programs/check.py` with the RTL in place of `sim/sim.py`): 487
checks of 16 benches, 487 pass, the same 487 as on `sim/sim.py`. On 2026-11-21, with the benches added since (the
bypass override, 10BASE-T, USB enumeration, and the unit benches of SPI, CAN, SD, the small protocols and I2S): 808
checks of 24 benches, every bench but the self-tests of the two protocol checkers, all pass (the word `eth` also ran
the 10BASE-T checker's self-test, whose 30 checks make no chip). With RKIND 3's decoder of 2026-11-21 and the
Manchester byte end: 839 checks of the same 24 benches, all pass, among them the 10BASE-T bench's 79, with frames at
802.3's jitter, the fixed patterns of 7.3, phase steps, a partner 0.01% off on full-size frames and frames that end
in excess bits.

On the RTL of 2026-11-23, with a reception of RKIND 3 that keeps the *p*, RGAIN and RACQ it started with (5.9.6,
Start), RKIND 3's structural rule and keep test, timed samples' RESYNC with RACQ and SMODE 2's end at the violating
bit, the same runs with the same seeds, and the `fcs` and `can` images as runs 16 and 17:

| Run | Generator | Host | Images × cycles | Cycles compared | Differ |
|---|---|---|---|---|---|
| 1 | `chips` | `mixed` | 2,000 × 6,000 | 12,000,000 | 0 |
| 2 | `prog` | `mixed` | 1,000 × 6,000 | 6,000,000 | 0 |
| 3 | `rows` | `mixed` | 2,000 × 6,000 | 12,000,000 | 0 |
| 4 | `wide` | `mixed` | 2,000 × 6,000 | 12,000,000 | 0 |
| 5 to 8 | `chips`, `prog`, `rows`, `wide` | `pins` | 1,100 × 6,000 | 6,600,000 | 0 |
| 9 to 11 | `chips`, `rows`, `wide` | `mixed` | 48 × 70,000 | 3,360,000 | 0 |
| 12 | `directed` | `none` | 3 × 70,000 | 210,000 | 0 |
| 13 | `half` | `mixed` | 600 × 6,000 | 3,600,000 | 0 |
| 14 | `--corners` | scripted | 2,708 cases | | 0 |
| 15 | `rk3` | `mixed` | 400 × 6,000 | 2,400,000 | 0 |
| 16 | `fcs` | `mixed` | 400 × 6,000 | 2,400,000 | 0 |
| 17 | `can` | `mixed` | 400 × 6,000 | 2,400,000 | 0 |
| | all | | 9,951 images and the corners | 62,970,000 | 0 |

**No image differs, and `verif/coverage.sh` runs to its end** (115 minutes with 3 threads). The four images that
differed on the RTL of 2026-11-21 are among these runs' seeds and give 0 differences: each still writes RXPER in
mid-reception, and the reception goes on with the *p* it started with, on both sides. The bench counts the unit
cycles of RKIND 3 receptions after such a write: 673 in run 1, 104 in run 2, 2,510 in run 4, 84 in run 8, 53 in run
13, 130 in run 15 and 90,989 in run 16, where thread 0 writes RXOPT after every word it takes; every one of them
stays in the set of 2.1, item 4.

Run 15 gives 3,783,866 unit cycles of an RKIND 3 reception, 12,418 with an edge in both halves, 148,523 bits given
at a candidate's deadline and 3,405 receptions that the Manchester byte end ended at a byte boundary. In run 16
threads 0 and 1 are mostly 802.3 receivers that check CRC-32 against its residue on frames with a real FCS, many of
them ending in excess bits: 9,296 RKIND 3 receptions passed their CRC check in that run. (In the `rk3` images
threads 2 and 3 leave the CRC polynomial and check value at 0, so their CRC register reads 0, and passes, once 32
bits have gone through it; run 15's 10,922 passes include those.) Run 17 gives 2,063,796 unit cycles of timed
reception with RESYNC and RACQ and 3,900 receptions ended at a stuff violation with SMODE 2. Run 13 gives 35,015
cycles in which a pad's two halves differ and 821 receptions that REOP's byte end ended at a byte boundary.

The program benches on this RTL: 866 checks of 24 benches, all pass (the 31 of the 10BASE-T checker's self-test,
which makes no chip, ran with them), among them the 10BASE-T bench's 96, with the rows for 802.3 B.4.1's jitter
budget (a cable's data-dependent jitter in both signs, with random jitter), the mirror pattern on frames from a
universally administered source, the partner's rate 0.01% off, and the CAN unit bench's checks of the two receive
rules (a third node behind two arbitrating ones, dominant bits stretched at RXD, the sender's clock, the stuff-error
flag in the next bit).

The SD and CAN benches gained 13 and 18 checks after these runs, with the firmware fixes of 2026-11-27 (SD's start
bit, CAN's error flag); the USB enumeration and 10BASE-T benches changed, and the half-duplex node `eth_hd.s` and
its bench are new.

On 2026-11-29 every run was made again on this RTL (the RTL files of `src/` are byte for byte those of 2026-11-23),
with the same seeds, the programs and benches of `c339fe9`, and the images as the generators draw them now: the
`rk3` and `fcs` images with RFRAC 255 among their values, and the `can` images with RINV in about half of their
receivers (section 2.2). The other 14 runs are as before. **No image differs**: the 17 runs of the table above,
9,951 images and the 2,708 corner cases, 62,970,000 cycles compared. The unit cycles of RKIND 3 receptions after a
write of RXPER or RXOPT in mid-reception: 673 in run 1, 104 in run 2, 2,510 in run 4, 84 in run 8, 53 in run 13 and
89,258 in run 16, every one of them in the set of 2.1, item 4. Run 15 gives 3,764,581 unit cycles of an RKIND 3
reception, 11,536 with an edge in both halves, 134,811 bits given at a candidate's deadline and 3,157 receptions
that the Manchester byte end ended at a byte boundary, and run 16 gives 3,826,457, 15,403, 146,478 and 3,953 of the
same, with 8,619 RKIND 3 receptions that passed their CRC check (run 15's 9,320 include the trivial passes of
threads 2 and 3, as above). Run 17 gives 1,917,056 unit cycles of timed reception with RESYNC and RACQ and 3,996
receptions ended at a stuff violation with SMODE 2. Runs 1 to 14 give the numbers of 2026-11-23, run 13's among
them.

The bench step, with 4 benches at once, ran out of memory under the 24 GiB limit it was given, after 18 of its 24
words had ended, and `coverage.sh` stopped there. The other six ran afterwards, on the same models: five words by
`coverage.sh`'s own command line, one at a time, and the word `eth`'s two benches, the 10BASE-T bench and the
half-duplex node's, each alone in a process of its own (its three self-tests, which make no chip, were left out).
Then `coverage.sh` gained the words `nes`, `swim` and `avr_pdi`, for the NES, SWIM and AVR PDI benches that
`8c037d3` added, and those three benches ran in the same way, each alone in a process of its own, as did `words`
again, which now also assembles their four programs; together they hit no point that the other runs miss. Each
counted its chips through `vlcov.py` as `coverage.sh` does, with a garbage collection before each new chip, so that
the chips a bench no longer holds are freed at once; that changes no count (three benches run both ways give the
same count at every point). A bench's counts depend only on its own stimulus, which it draws from its own seeded
generators, not on the benches or the process beside it. The reports were made from all the count files as
`coverage.sh` makes them.

The program benches on the RTL: 1,071 checks, all pass, the same 1,071 as on `sim/sim.py`, program by program, from
the 28 benches of `programs/check.py` at `8c037d3` other than the 4 self-tests of its protocol checkers: `words`,
`basic`, `standard`, `trimmed`, `extra`, `manchester`, `dmx`, `ps2`, `mdio`, `jtag_chain`, `swd_host`, `i2c_target`,
`usb_tx`, `usb_rx`, `usb_dev`, `can`, `bypass`, `eth`, `eth_hd`, `usb_enum`, `spi_unit`, `can_unit`, `sd_unit`,
`unit_small`, `i2s`, `swim`, `avr_pdi` and `nes` (`words` only assembles the programs, so it makes no chip).
`coverage.sh` names 27 words, and `check.py` runs every bench whose name holds one, so its word `eth` also runs
`eth_hd` and three of the self-tests, and `can_unit` runs under `can` too. Among the checks: the 10BASE-T bench's
96, the half-duplex node's 77 (collisions, deference and backoff, and clause 14's link integrity test and jabber),
the USB enumeration's 88, the SD host's 39, the CAN unit's 74, the SWIM host's 23, the AVR PDI programmer's 24, and
the NES bench's 31 for the console and the pad. `eth_hd.py` runs 42 of its checks, its long runs of the link
integrity test and jabber, among them 14 broken copies of the program that those runs must catch, in 4 worker
processes, whose counts `coverage.sh` doesn't collect; counted apart, they hit no point that the other runs miss.

### 2.5 Planted bugs

Each bug is a small edit to a copy of `src/`, built into new models and run until the first image that differs,
with the generators in turn, at most 40 images each.

| Set | Bugs | Caught | First caught by |
|---|---|---|---|
| Integration: the shift units wired into the core (`pe_core`, `pe_exec`, `pe_pins`, `pe_host`, `pe_decode`) | 31 | 31 | chips 31 |
| Host replies and the memory path | 10 | 10 | chips 9, prog 1 |
| The link: `pe_spi.sv`, and CS in `pe_host.sv` (host mode `pins`) | 8 | 6 | chips 6 |
| An earlier list of bugs planted in the core, before the shift units: the 80 that still apply (one no longer does), and its control, which must survive | 80 | 79 | images 65 (stub modes and `pins`), corners 12, `pins` checks of MISO and early CS 2 |

On the RTL with the half-cycle latches (2026-11-21) the four sets were planted again, each bug re-pointed where
its line had moved: integration 31 of 31 (chips 31), host replies 10 of 10 (chips 9, prog 1), the link 6 of
8, the same two missed, and the earlier list 79 of 80: 67 by the images (chips 43, rows 17, `pins` 5,
prog 1, wide 1) and 12 of the other 13 by the corners, the same one missed as before. The
half-cycle paths have their own planted bugs, caught by the `half` generator, the program benches and the proofs
of `formal/`.

On the RTL of 2026-11-23, where `pe_shift.sv` is the only source file that changed, the integration, host and link
sets were planted again with the same seeds: integration 31 of 31 (chips 31), host replies 10 of 10 (chips 9, prog
1), the link 6 of 8, the same two missed. Of the earlier list, the control and the 13 bugs that only the
corners caught before were planted again, the corners first: 12 of the 13 caught by the corners (`stale4`,
`boundary` 3, `nowstale`, `steplate`, `world`, `stepld`, `ring` 2, `abortpin` 2), the same one missed (S07,
equivalent within 9.1). Its other 67 bugs, which the images caught before, ran again on 2026-11-27 on the same RTL:
all 67 caught, by the same generators as on 2026-11-21 (chips 43, rows 17, `pins` 5, prog 1, wide 1), so the earlier
list gives 79 of 80 on this RTL too. The control survives
every generator and seed range the runner uses. RKIND 3's structural rule and keep test, a reception's held *p*,
RGAIN and RACQ, and the two receive rules for CAN have their own planted bugs, caught by the `rk3`, `fcs`, `can` and
`half` generators, by `formal/`'s RKIND 3 proofs and by `test/test.py`'s tests at the pins.

The control survives every run. The three missed are equivalent within the specification. With CS high,
`pe_host.sv` resets its byte counter and its command; the command reset is redundant, because every use of the
command waits for a byte after the first, and the first byte replaces it. `pe_spi.sv` gates a rising SCK with CS:
without the gate, a byte could complete only if the link saw CS and SCK rise in the same cycle after exactly seven
bits, with CS moving while SCK is high. And a memory command's BUSY could be held back by CS high only if CS reached
the link in *h* + 1, which needs a last SCK high phase of one cycle. Section 9.1 asks for SCK phases of at least 2
cycles and no CS move while SCK is high, and section 10 (undefined 4) leaves the rest undefined.

## 3. Code coverage

### 3.1 Method

The models of `verif/Makefile`, built with Verilator's `--coverage-line --coverage-toggle` and `cov_shim.cpp`. A
**line** point is a block of statements, a **branch** point each arm of an `if`, `case` or `?:`, and a **toggle**
point each bit of each signal, 0 to 1 and 1 to 0 counted apart. Points are summed over instances (the four
threads, the four units) and over every chip of every run: a point is hit if any instance hit it in any run. Only
`src/` is counted: the stand-ins in `verif/` (the SRAM model, the buffer cell, the SPI stub) and Verilator's own
library are left out. `project.sv`, the Tiny Tapeout wrapper, is outside the Verilator model, which starts at
`pe_core`; it is wiring, which `test/` checks at the pins. Verilator's own `verilator_coverage --annotate` on
`OUT/merged.dat` marks only two places of `src/` as never run: the `pcfg` case default and the `CUT_STUFF`
block, both in section 3.3.

### 3.2 Per module

"Before": the stimulus the bench started with, generators `chips` and `prog` in modes `quick` and `full`, and the
program benches. "After": every run of section 2.4.

| Module | Line points, before | after | Branch points, before | after | Toggle points, before | after |
|---|---|---|---|---|---|---|
| `pe_core` | 7 of 7 (100.0%) | 7 of 7 (100.0%) | 10 of 10 (100.0%) | 10 of 10 (100.0%) | 2190 of 2210 (99.1%) | 2209 of 2210 (100.0%) |
| `pe_thread` | 4 of 4 (100.0%) | 4 of 4 (100.0%) | 67 of 68 (98.5%) | 68 of 68 (100.0%) | 615 of 618 (99.5%) | 618 of 618 (100.0%) |
| `pe_exec` | 83 of 85 (97.6%) | 85 of 85 (100.0%) | 38 of 38 (100.0%) | 38 of 38 (100.0%) | 1190 of 1210 (98.3%) | 1194 of 1210 (98.7%) |
| `pe_pins` | 12 of 13 (92.3%) | 12 of 13 (92.3%) | 30 of 30 (100.0%) | 30 of 30 (100.0%) | 821 of 982 (83.6%) | 924 of 982 (94.1%) |
| `pe_shift` | 62 of 62 (100.0%) | 62 of 62 (100.0%) | 317 of 346 (91.6%) | 318 of 346 (91.9%) | 4681 of 4824 (97.0%) | 4720 of 4824 (97.8%) |
| `pe_host` | 38 of 39 (97.4%) | 39 of 39 (100.0%) | 62 of 62 (100.0%) | 62 of 62 (100.0%) | 679 of 684 (99.3%) | 684 of 684 (100.0%) |
| `pe_spi` | - | 2 of 2 (100.0%) | - | 6 of 6 (100.0%) | - | 88 of 88 (100.0%) |
| `pe_mailbox` | 4 of 4 (100.0%) | 4 of 4 (100.0%) | 16 of 16 (100.0%) | 16 of 16 (100.0%) | 475 of 476 (99.8%) | 476 of 476 (100.0%) |
| `pe_regfile` | 3 of 3 (100.0%) | 3 of 3 (100.0%) | 2 of 2 (100.0%) | 2 of 2 (100.0%) | 131 of 132 (99.2%) | 132 of 132 (100.0%) |
| `pe_mem` | - | - | - | - | 178 of 178 (100.0%) | 178 of 178 (100.0%) |
| `pe_decode` | 89 of 91 (97.8%) | 91 of 91 (100.0%) | - | - | 62 of 62 (100.0%) | 62 of 62 (100.0%) |
| all | 302 of 308 (98.1%) | 309 of 310 (99.7%) | 542 of 572 (94.8%) | 550 of 578 (95.2%) | 11022 of 11376 (96.9%) | 11285 of 11464 (98.4%) |

On the RTL of 2026-11-21, with the half cycles and RKIND 3's decoder of that day: every run of section 2.4
(the `half` and `rk3` images included) and the 24 program benches of `programs/check.py` on the RTL. `pe_shift` has
more points than on 2026-11-11: the RKIND 3 datapath, the byte ends, THALF and its pad stage (with RKIND 3 as first
written, 472 branch and 6,602 toggle points; its decoder is smaller now). The points missed are those of sections
3.3 and 3.4.

| Module | Line points hit | Branch points hit | Toggle points hit |
|---|---|---|---|
| `pe_core` | 7 of 7 (100.0%) | 10 of 10 (100.0%) | 2385 of 2386 (100.0%) |
| `pe_thread` | 4 of 4 (100.0%) | 68 of 68 (100.0%) | 618 of 618 (100.0%) |
| `pe_exec` | 85 of 85 (100.0%) | 38 of 38 (100.0%) | 1194 of 1210 (98.7%) |
| `pe_pins` | 12 of 13 (92.3%) | 30 of 30 (100.0%) | 924 of 982 (94.1%) |
| `pe_shift` | 65 of 65 (100.0%) | 408 of 436 (93.6%) | 6241 of 6386 (97.7%) |
| `pe_host` | 39 of 39 (100.0%) | 62 of 62 (100.0%) | 684 of 684 (100.0%) |
| `pe_spi` | 2 of 2 (100.0%) | 6 of 6 (100.0%) | 88 of 88 (100.0%) |
| `pe_mailbox` | 4 of 4 (100.0%) | 16 of 16 (100.0%) | 476 of 476 (100.0%) |
| `pe_regfile` | 3 of 3 (100.0%) | 2 of 2 (100.0%) | 132 of 132 (100.0%) |
| `pe_mem` | 0 of 0 (-) | 0 of 0 (-) | 178 of 178 (100.0%) |
| `pe_decode` | 91 of 91 (100.0%) | 0 of 0 (-) | 62 of 62 (100.0%) |
| all | 312 of 313 (99.7%) | 640 of 668 (95.8%) | 12982 of 13202 (98.3%) |

On the RTL of 2026-11-23: every run of section 2.4 (runs 1 to 17, the `fcs` and `can` images included) and the 24
program benches on the RTL. `pe_shift` has 20 more branch points and 190 more toggle points than on 2026-11-21: RKIND
3's structural rule, keep test and one bit a cycle, the reception's held *p*, RGAIN and RACQ (RXP3, RXRG, RXRA), the
timed samples' pull that RACQ keeps to edges to HLVL, and SMODE 2's end at the violating bit. Every new branch point
is reached; of the new toggle points, 18 never toggle, the zero-extended top bits of two of the block's values
(section 3.4, row 10). The points missed are those of sections 3.3 and 3.4.

| Module | Line points hit | Branch points hit | Toggle points hit |
|---|---|---|---|
| `pe_core` | 7 of 7 (100.0%) | 10 of 10 (100.0%) | 2385 of 2386 (100.0%) |
| `pe_thread` | 4 of 4 (100.0%) | 68 of 68 (100.0%) | 618 of 618 (100.0%) |
| `pe_exec` | 85 of 85 (100.0%) | 38 of 38 (100.0%) | 1194 of 1210 (98.7%) |
| `pe_pins` | 12 of 13 (92.3%) | 30 of 30 (100.0%) | 924 of 982 (94.1%) |
| `pe_shift` | 65 of 65 (100.0%) | 428 of 456 (93.9%) | 6413 of 6576 (97.5%) |
| `pe_host` | 39 of 39 (100.0%) | 62 of 62 (100.0%) | 684 of 684 (100.0%) |
| `pe_spi` | 2 of 2 (100.0%) | 6 of 6 (100.0%) | 88 of 88 (100.0%) |
| `pe_mailbox` | 4 of 4 (100.0%) | 16 of 16 (100.0%) | 476 of 476 (100.0%) |
| `pe_regfile` | 3 of 3 (100.0%) | 2 of 2 (100.0%) | 132 of 132 (100.0%) |
| `pe_mem` | 0 of 0 (-) | 0 of 0 (-) | 178 of 178 (100.0%) |
| `pe_decode` | 91 of 91 (100.0%) | 0 of 0 (-) | 62 of 62 (100.0%) |
| all | 312 of 313 (99.7%) | 660 of 688 (95.9%) | 13154 of 13392 (98.2%) |

On 2026-11-29, every run of section 2.4 of that day and the 28 program benches on the RTL give the table above but
for one toggle point, bit 15 of `pwh_q` falling (section 3.4), which the `fcs` images reach now: `pe_shift` 6414 of
6576 toggle points (97.5%), and 13155 of 13392 (98.2%) in all.

### 3.3 Every line and branch point never hit

After every run, 3 kinds of point remain, all unreachable in this chip:

| # | Where | Point | Why it can't be hit |
|---|---|---|---|
| 1 | `pe_pins.sv:132` | the `default` of the `pcfg` mode case | CFG_IN, PP, OD and BYP are all four values of the 2-bit mode field (6.3, `pcfg`) |
| 2 | `pe_shift.sv:275` | the arm of `tx_rl_new` that holds the send half's run length at 7 | A run that reaches 7 always has its stuff bit next, since 7 is at least every SN, and a stuff bit is the complement of its run (5.9.7, `tx_symbol()` with TXSTF), so TXRL 7 never meets an equal bit. Proved for every reachable state by `verif/unreachable/tx_rl.sby` (k-induction, depth 12, with a cover that reaches TXRL 7) |
| 3 to 29 | `pe_shift.sv`, 27 points | the arm taken when a `CUT_` parameter is 1 | Each `CUT_` parameter is a build option that leaves one piece out (the header of `pe_shift.sv`); all eight are 0 in this chip. The lines, by parameter: |

| Parameter | What it would leave out | Lines of `pe_shift.sv` |
|---|---|---|
| `CUT_OCK` | outside clocks: TEXT, TFALL, TCLK, RFALL and RCLK | 162, 163, 164, 190, and 192 with `CUT_EOP` |
| `CUT_TFRAC` | TFRAC | 170 |
| `CUT_RESYNC` | RESYNC | 200 |
| `CUT_RFRAC` | RFRAC | 199, 585 |
| `CUT_CRC` | the CRC register | 203, 214 to 219, 221, 540, 867, 943 |
| `CUT_LFSR` | CMODE 2 | 220 |
| `CUT_STUFF` | the stuffer and the destuffer | 222, 223, 231, 541, 864 |
| `CUT_EOP` | REOP | 224 |

Before the holes were closed (section 4.4), 7 more were missed, all reachable and only not stimulated: the decode
and execute of `nott` and `tlate` and `tlate` clearing LATE (`pe_decode.sv:148` and `:153`, `pe_exec.sv:276` and
`:280`, `pe_thread.sv:163`), rows that no program and few random words use; CS high in `pe_host.sv:254`, which only
the pins model has; and RXIC saturating in `pe_shift.sv`, which takes 65,535 cycles without a reference edge. (Lines
as of 2026-11-11.)

The half cycles add no line or branch point that stays unhit: every arm of the RKIND 3 datapath, the byte end, THALF
and the pad stage is reached, by the `half` images above all (section 2.4, run 13), and the points missed are the
same 29 as on 2026-11-11, at the lines above. So did RKIND 3's decoder of 2026-11-21: every arm of its block
`rk3n_f` and of the Manchester byte end's restore and check is reached, by the `rk3` images above all (run 15).
On the RTL of 2026-11-23 the same 29 points are missed, three of them at lines that moved (`CUT_STUFF`'s 852 to 864,
`CUT_CRC`'s 855 to 867 and 937 to 943; the table gives the new lines), and every arm of RKIND 3's block with its
structural rule and keep test, of the timed samples' RESYNC with RACQ and of SMODE 2's end is reached.
On 2026-11-29 the same 29 points are missed, at the same lines.

### 3.4 Bits that never toggle

Every bit left is constant by design. One more was left on 2026-11-23, reachable but not reached: bit 15 of `pwh_q`,
the window point *p* - *p*/2, falling from 1 to 0. It is 1 only for *p* = 65535 (RPER 255 or more with RFRAC 255)
and falls back only when a later `scfg` gives a shorter period or a reset follows; on 2026-11-29 the `fcs` images
(section 2.4, run 16) raise it to 1 and lower it again, once each.

| # | Signal (module) | Bits | Why it can't toggle |
|---|---|---|---|
| 1 | `ena` (`pe_core`) | 0 | Tiny Tapeout's enable: always 1 while powered, and unused |
| 2 | `imm` (`pe_exec`) | 15 to 8 | `{8'h00, ir[7:0]}`: the immediates of 6.3 are 8 bits wide |
| 3 | `out_d`, `out_q`, `shd_d`, `shd_q`, `v` (`pe_pins`) | 3 | Pin 3 is `uo3`, MISO (9.1). `put`, `pcfg` and `smap` on `uo3` are illegal words (section 10), so OUT[3] and SHD[3] are held at 0, and V(3) is OUT[3] |
| 4 | `own_d`, `own_q`, `sel_d`, `sel_q`, `shsel_d`, `shsel_q` (`pe_pins`) | 7 and 6 | The 2-bit OWN, SEL and SHSEL fields of the same pin: no legal word claims `uo3` or puts it on a shift output |
| 5 | `byp_d`, `byp_q`, `shbyp_d`, `shbyp_q` (`pe_pins`) | 3 to 1 | Only lanes 0 and 4 to 7 have a bypass (5.8), and `pcfg BYP` on another pin is illegal, so these flops are held at 0 |
| 6 | `crc_shl`, `cs_c` (`pe_shift`) | 0 | Shifted left by one |
| 7 | `pe_word` (`pe_shift`) | 15 to 3 | `{13'd0, RXPE}`: RXPE is 3 bits (5.9.2) |
| 8 | `pp`, `pw` / `p2`, `mfull` (`pe_shift`) | 17, 16 / 17 to 15 | Periods of 16 and 15 bits, zero-extended into the Manchester decoder's 18-bit signed arithmetic |
| 9 | `rt`, `nrt`, `sp`, `ph_beg` (`pe_shift`) | `rt`, `nrt`: 7 to 0 and 25, 24; `sp`: 25, 24; `ph_beg`: 6 to 0 and 24 | The timed decoder's 26-bit phase words, in 256ths of a cycle: `rt` and `nrt` are FIRST - 1 and FIRST shifted left by 8, so their low byte is constant (0, and 1 in `nrt`, which is inverted), a phase at a start is a multiple of 128 (256, or 128 for RKIND 3's start in the second half, 5.9.6), and the top bits of all four extend values of 24 bits or fewer |
| 10 | `p`, `wq`, `wh`, `wsel` / `p2` / `dec`, `kbd` (`pe_shift`, in RKIND 3's block `rk3n_f`) | 14 to 12 / 14 to 11 / 14 to 9 | RKIND 3's *p* (512 to 4095), its two window points and the one of them the structural rule's bound takes (`wsel`, by the window's width), 12 bits; *p*/2, 11 bits; and *p*/8 and the keep test's bound (`kbd`: 128 when *p* is below 768, else *p*/8), 9 bits; all zero-extended into the block's 15-bit signed arithmetic (5.9.6, implementation note). This `p2` is not row 8's: the report lists the two under one name |
| 11 | `rx_n8_q` (`pe_shift`) | 2 to 0 | RXN8 is RXN copied at each byte boundary (5.9.7, the byte end), so 0, 8 or 16: its low 3 bits are 0 |

## 4. Functional coverage

### 4.1 Points

`verif/fcov.py` wraps `sim/sim.py`'s methods and row handlers from outside, so `sim/sim.py` itself is unchanged,
and counts each point every time it happens. The lockstep shows the RTL did the same thing in the same cycle.

| Group | Points | What |
|---|---|---|
| row | 376 | Each of the 89 rows of 6.3 run on each thread; `recv`, `send`, `txw` and `rxw` stalling on each thread; an illegal word on each thread (section 10) |
| pin | 51 | `pcfg` from each mode to each on each kind of pin (uio IN, PP and OD; lane PP and BYP; other uo PP), a claim from another thread and a `pcfg` on a pin that is on a shift output (5.3, section 10, defined 9); `smap` of each output by the owner and by another thread; each change of SEL at a commit, on each kind of pin; an open-drain pin on a shift output (5.2, 5.4) |
| unit | 365 | The settings each send and reception starts with (5.9.3): every CRC width with the CRC on, CINIT and CXOR in each CRC mode, every CMODE, SMODE with every SN, TPER, RPER, TFRAC, TAIL, FIRST, REND, RCNT, CSKIP and SYNCLEN ranges, SYMS, TGLA and TGLB, outside clocks rising and falling, TMSB, every output code, every RKIND with RDIFF, RINV, RMSB, RESYNC, RACQ, REOP, RGAIN, and the hunt. Every change of each half's state, and each send and receive state together (5.9.5, 5.9.6). What the halves do: underruns at a start and after a word, an end at the last word, stuff bits sent and removed, a stuff violation, an appended CRC, words loaded while sending and into an idle shift register, words and last words delivered, overruns, sync found, ends by RCNT, REND, REOP, a violation and the Manchester window, the CRC check passing and failing, the receive gear reaching 16, a phase pulled by an edge (5.9.5 to 5.9.7). `sstop` and ABORT in each state of each half (5.9.4, 9.3); `sstat` clearing TXUR and RXOVR. The half cycles (3.1, 5.2): THALF 0 and 1 at a start; a move put at the falling edge by a symbol, by the end of a send and by the end of a tail, and one cancelled by `sstop` or ABORT (5.9.5); with RKIND 3, in each half step, an edge, a window opening, a window closing empty, a candidate, a bit from an edge, a bit at a candidate's deadline and an edge outside the window, then a pulse inside one cycle (an edge in each half), a candidate replaced by a later one, a bit from an edge after a candidate, a hunt started in the second half, RPER 0 or 1 taken as 2 and RPER above 15 as 15, and the RPER ranges (5.9.6); REOP's byte end dropping 1 to 6 bits, and keeping every bit for each of its reasons: no bit past the last byte, a 0 there, seven bits, a stuff violation; the Manchester byte end dropping 1 to 7 bits, and keeping every bit with REOP 0, with no bit past the last byte, or after a stuff violation (5.9.7); with RKIND 3, the structural rule in the window and before it, an edge too early for it and one it holds back because a bit came earlier in the cycle, the keep test keeping a candidate against an edge (by the bound of 128 at RPER 2 too) and an edge overriding a candidate, no pull in a cycle with an edge in each half, and a reception on its own *p*, and on its own RGAIN and RACQ, after RXPER or RXOPT was written (5.9.6); timed samples' RESYNC alone and with RACQ, where an edge to HLVL pulls and one away from it doesn't (5.9.6); an end at a stuff violation's own bit with SMODE 2 (5.9.7) |
| host | 36 | Each of RUN stop, RUN start, both masks, STEP, SETPC, RDREG and ABORT on a running and on a stopped thread; RDREG of each `reg8` group of a stopped thread; POST to a full and an empty word, TAKE of a full and an empty word, STATUS with BUSY 0 and 1, WRMEM and RDMEM with a free memory cycle and with every thread running, ABORT with a uio pin on a shift output (section 9) |
| event | 47 | Each way of arming (`tick`, `edge` with a constant and with a register, `now`, `until` and `untilm`, each with and without a timeout) and each way of ending (on time, late, a match, the inbox, a timeout on time and past due, cancelled), with LATE 0 and 1 after it; a deadline armed on a stale D, so late; STALE setting; `tlate` reading LATE 0 and 1 (3.3 to 3.5) |
| mail | 42 | `recv`, `send`, `tryrecv` and `trysend` on a full and an empty word; for each of the 8 words, a thread putting, a thread taking, the host putting and the host taking; a host POST and TAKE in the cycle a thread's mailbox row used the same word (9.4) |

### 4.2 Results

"Before" and "after" are the runs of 2026-11-11, as in section 3.2; the last three columns are every run of section
2.4 on the RTL of 2026-11-21, with RKIND 3's decoder of that day: the unit group has the 32 points the half
cycles added, less the 8 of RKIND 3's half steps as first written, and 27 more for its half steps of 2026-11-21 and
the Manchester byte end, every one of them hit.

| Group | Points | Hit, before | Hit, after | Points, 2026-11-21 | Hit, 2026-11-21 | Holes, 2026-11-21 |
|---|---|---|---|---|---|---|
| row | 376 | 359 | 376 | 376 | 376 | 0 |
| pin | 51 | 50 | 51 | 51 | 51 | 0 |
| unit | 300 | 274 | 292 | 351 | 343 | 8 |
| host | 36 | 36 | 36 | 36 | 36 | 0 |
| event | 47 | 43 | 47 | 47 | 47 | 0 |
| mail | 42 | 42 | 42 | 42 | 42 | 0 |
| all | 852 | 804 | 844 | 903 | 895 | 8 |

The half-cycle points with the fewest hits: REOP's byte end dropping 5 bits (30), a stuff violation keeping every bit
(11), and the Manchester byte end keeping every bit for a stuff violation (44); RKIND 3 took RPER above 15 as 15 3,242
times, replaced a candidate by a later one 5,945 times, saw a pulse inside one cycle as an edge in each half 13,027
times, and its hunt started in the second half 21,123 times; the Manchester byte end dropped 1 to 7 bits 968, 571,
497, 415, 393, 456 and 547 times; a move at the falling edge cancelled by `sstop` or ABORT happened 909 times, and a
symbol moved at the falling edge 47,994.

On the RTL of 2026-11-23, every run of section 2.4 (runs 1 to 17): the unit group has 14 more points, for RKIND 3's
structural rule and keep test, a reception's held *p*, RGAIN and RACQ, the timed samples' RESYNC with RACQ and SMODE
2's end at the violating bit, and every one of them is hit. The 8 holes are those of 2026-11-21.

| Group | Points | Hit | Holes |
|---|---|---|---|
| row | 376 | 376 | 0 |
| pin | 51 | 51 | 0 |
| unit | 365 | 357 | 8 |
| host | 36 | 36 | 0 |
| event | 47 | 47 | 0 |
| mail | 42 | 42 | 0 |
| all | 917 | 909 | 8 |

The new points with the fewest hits: the structural rule held back because a bit came earlier in the cycle, 21 times
(it needs the wide window, *p* below 1024 and an edge in each half after a kept candidate's bit); an edge overriding
a candidate in its deadline half step, 2,150; an end at a stuff violation's own bit with SMODE 2, 5,687; the keep
test keeping a candidate at RPER 2 by the bound of 128, 6,661; and the structural rule before the window, 7,635.
RKIND 3 receptions went on with their own *p* in 91,132 unit cycles after RXPER or RFRAC was written, and with their
own RGAIN and RACQ in 82,206 after RXOPT was; with RACQ, 47,693 edges away from HLVL pulled nothing while 43,711
edges to HLVL pulled.

On 2026-11-29, every run of section 2.4 of that day: the same 917 points, 909 hit, and the same 8 holes. Runs 15 to
17 drew new images, so the counts of the points they reach moved: the structural rule held back because a bit came
earlier in the cycle, 15 times; an edge overriding a candidate in its deadline half step, 2,099; an end at a stuff
violation's own bit with SMODE 2, 5,515; the keep test keeping a candidate at RPER 2 by the bound of 128, 5,967; and
the structural rule before the window, 7,435. RKIND 3 receptions went on with their own *p* in 89,244 unit cycles
after RXPER or RFRAC was written, and with their own RGAIN and RACQ in 78,971 after RXOPT was; with RACQ, 44,975
edges away from HLVL pulled nothing while 41,215 edges to HLVL pulled, and the Manchester byte end kept every bit
for a stuff violation 34 times (56 on 2026-11-23). The three fewest hits of all are as on 2026-11-23: a commit
moving a `uio` pin's SEL from shift output B to OUT, 5 times, and a `uo` pin's from B to A, 8, both in the pin
group, and REOP's byte end keeping every bit for a stuff violation, 8.

### 4.3 Holes

The 8 points never hit are changes of a half's state in one cycle that the code of 5.9.5 and 5.9.6 can't make:

| # | Point | Why it can't happen |
|---|---|---|
| 1 | send half: idle to sending | A send starts only from TXARM at a commit (`tx_step()`, idle branch), and `sgo` sets TXARM in step 3, after step 2b has run (3.2). So a half is armed for at least the rest of that cycle |
| 2 | send half: idle to its tail | A tail begins only at `tx_end()`, from a running send or from a start with no word, never from idle |
| 3 | send half: tail to sending | In a cycle with TXTL, `tx_step()` runs only `tx_tail()`; a start needs the idle branch of a later cycle |
| 4 to 6 | receive half: idle to hunting, to receiving, or holding its last word | Like 1: the half leaves idle only through RXARM, which `sgo` sets in step 3 |
| 7 | receive half: hunting to armed | RXHUNT clears only in `rx_begin()`, which starts a reception, or in `rx_stop()`, which clears RXARM too |
| 8 | receive half: holding its last word to receiving | In a cycle with RXEP, `rx_step()` only delivers the word, then hunts if HUNT; a reception starts in a later cycle |

### 4.4 What closed the holes

Each point the "before" stimulus missed is credited to the first run, in this order, that hits it:

| # | Added | Code points it closed | Functional points it closed |
|---|---|---|---|
| 1 | Generator `rows` | 120: the decode and execute of `nott` and `tlate`, `tlate` clearing LATE, and 115 toggles, 98 of them in `pe_pins.sv` (io4 to io7 and the lanes on shift outputs, bypass switched in and out) | 23: 17 rows on threads that hadn't run them, 4 event points, 1 pin and 1 unit point |
| 2 | Host mode `pins` | All of `pe_spi.sv`, which the stub model leaves out (2 line, 6 branch and 88 toggle points), and 25 more: `if (rx_idle)` in `pe_host.sv:254` (CS high), and toggles | 4 unit points |
| 3 | Generator `wide`, with resets in mid-run | 11: `rst_n` falling in each module, and the units' widest settings | 13 unit points: CRC widths, SN values, TPER and RPER of 256 and up |
| 4 | Images of 70,000 cycles, past TB's wrap | 1 toggle | 0 |
| 5 | Generator `directed` | 25: RXIC saturating (`pe_shift.sv`) and starting again, the top bit of TXCD and of the countdown before its decrement | 0 |
| 6 | `--corners` | 0: they aim at timing corners of code the images already reach, and earn their keep in section 2.5 | 0 |

## 5. Limits

1. Code coverage is of the RTL as Verilator simulates it. The netlist is checked by the gate-level tests of `test/`
   and by `formal/chip.eqy`, which proves it equal to the RTL piece by piece, with the SRAM, its pin buffers and the
   latches as black boxes.
2. A point hit is not a point checked: the lockstep compares the state after every cycle and the program benches
   check the pins, but a value can be wrong in a way neither sees. The planted bugs of section 2.5 measure that, and
   `formal/` proves the properties in its table for every reachable state.
3. Functional points are a list written from the specification. A behaviour with no point can go unmeasured; the
   point list is in `fcov.py`.
4. The lockstep compares the RTL with `sim/sim.py`, so an error both share would not show. `sim/sim.py` was
   written by hand from sections 2 to 9, and the program benches and `programs/sigrok/` check behaviour against
   the protocol standards instead.
5. Builds with a `CUT_` option of `pe_shift.sv` set are not measured.
6. A wrong end check of the Manchester byte end, one that judged the CRC register's live low half as REOP's end test
   does, once passed every lockstep run, since the `rk3` images' frames seldom ended with a right CRC. On the RTL of
   2026-11-23 the lockstep catches it, with that day's images, in the `fcs` images (802.3 frames with a real FCS and
   excess bits; the first difference in image 800001) and in the `rk3` images (image 700003), and `test/test.py`'s
   `test_eth_dribble`, `test_eth_excess_fixed` and `test_eth_excess_mirror`, whose good frames end in excess bits,
   each fail on such a copy.
7. `programs/bench/eth_hd.py` runs 42 of its checks, its long runs of the link integrity test and jabber, in 4
   worker processes, and `vlcov.py` takes no counts from a worker process, so section 3's code coverage leaves those
   runs out. Counted apart on 2026-11-29, they hit no point that the other runs miss.
