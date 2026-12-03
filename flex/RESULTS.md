# Flexibility trial: results

drand quicknet round 34486475 drew three protocols from the pool of 21 ([DRAW.md](DRAW.md)): DSI, DALI and S/PDIF.
Their firmware was written after the draw, on the hardware frozen at the tag `hw-freeze`, and each result was judged
by [`judge.py`](judge.py) as committed before the draw, by the rules in
[How a result is judged](README.md#how-a-result-is-judged). **All three pass, and none needed a change to the RTL.**

| Protocol | `judge.py` | Role and rate reached | Our estimate before the draw | Riskiest point we named | What happened to it |
|---|---|---|---|---|---|
| [DSI](#dsi) | `PASS dsi: sim, rtl (equal on every cycle), 24 content items as expected` | Controller: a DSI control unit sending dimming values, 1,200 transmission bits a second (600 bit/s) | 0.90 | framing: public descriptions disagree | Tridonic's own DSI specification settled it, and agrees with the decoder and with a real controller |
| [DALI](#dali) | `PASS dali: sim, rtl (equal on every cycle), 73 content items as expected` | Control device: sends forward frames, reads the control gear's backward frames, 1200 bit/s | 0.95 | the decoder's start rule | Real: a first frame within 0.6 ms of the record's start is lost; the program waits 26 Te (10.8 ms) of idle bus before its first frame, so the judged record's lead is 11.25 ms |
| [S/PDIF](#spdif) | `PASS spdif: sim, rtl (equal on every cycle), 386 content items as expected` | Transmitter: 24-bit stereo at 22.05 kHz (1.4112 Mbit/s), and at 32, 44.1 and 48 kHz | 0.88 | keeping the send half fed for the whole stream | The thread needs about 74 of its 283 instruction slots a subframe, and the program keeps up to 56 kHz |

Our estimates put the chance that all three pass at about 0.75 (0.90 x 0.95 x 0.88).

## The draw

The round, as two drand relays gave it, fetched on 2026-12-03 at 01:53:40 UTC for 01:53:09 UTC:

```
api.drand.sh:         {"round":34486475,"randomness":"ad5ec5fd38804f7a9361076780857eeddfc3c58549586928ce830b99de860744","signature":"a5b813f2ac6a518c064c0ac872e5271307e2d4ff8a89a4761f899c36602e1d840cecce8e1a2c76496dc3a08e1dc4e814"}
drand.cloudflare.com: {"round":34486475,"signature":"a5b813f2ac6a518c064c0ac872e5271307e2d4ff8a89a4761f899c36602e1d840cecce8e1a2c76496dc3a08e1dc4e814","randomness":"ad5ec5fd38804f7a9361076780857eeddfc3c58549586928ce830b99de860744"}
```

`python3 flex/draw.py ad5ec5fd38804f7a9361076780857eeddfc3c58549586928ce830b99de860744`, on `decoders.csv` as it was
at the tag, printed:

```
dsi
dali
spdif
```

## How the results were made

- **The hardware stayed frozen.** `src/` and `verif/` are as they were at `hw-freeze` (commit `34547b5`):
  `git diff hw-freeze -- src verif` is empty. `judge.py` and `test_judge.py` are as committed at `a3bedff`, and
  `PREDICTIONS.md`, `decoders.csv` and `draw.py` as at `ab4cc2b`, both before the round existed.
- **Firmware came last.** The work on all three began at 01:55 UTC, after the round came out. For each protocol, a
  checker was written from the protocol's documents first and saved before any of its firmware existed, then the
  partner model, then the firmware and its bench (`programs/bench/`), with broken copies of the program and the model
  that the bench must catch. Each checker in the repository is byte-identical to that first save. The hours below
  are as the authors logged them.
- **The judged run.** For each protocol, the statement the judge reads (the pins, a decoder option where the
  conditions leave one to the board, and the expected content) was computed by a script written before the judged
  run, from the protocol's documents and from what the firmware was given to send or what the partner model sent,
  never from the chip's output. The run was recorded by `programs/sigrok/`'s recorder on `sim/sim.py` and on the
  RTL (the Verilator models of `src/`), and the two records are equal on every cycle.
- **An independent check of each result** re-derived every judged limit from the documents, recomputed the expected
  content, judged records of its own made with fresh seeds, planted bugs of its own in the firmware and the partner
  models, and confirmed the hours and that no RTL changed. Each bug a bench missed led to a new row in that bench,
  listed below. Bugs planted only by the independent check aren't among the benches' broken copies unless a
  section says so. Each result stands.
- **The records are published** in [`results/`](results), so anyone can judge them again (last section).

## DSI

**Verdict:** `PASS dsi: sim, rtl (equal on every cycle), 24 content items as expected`.

**Role and rate.** A DSI control unit, the controller: `programs/extra/dsi_ctl.s`, 23 words, plain timed edges on
`uo1`, to the bus through a non-inverting line driver. Each value the host posts goes out as one forward frame by
Tridonic's DSI specification V2.0: a start bit, 8 Manchester bits most significant first with a 1 as high then low,
and 4 stop bits (4.1, 4.2). Every transmission bit is 41,667 cycles, 833.34 µs, against 833.3 µs ±10% (3.1); frames
posted back to back are 5.417 ms apart from the stop bits to the next start bit, against at least 5 ms (4.2); and the
first start bit comes 8.75 ms after the program starts. The judged run sends 12 values (00 01 80 FF 55 AA 0F F0 7F FE
33 C9) on thread 0, as fast as the mailbox takes them: 14,295,937 cycles. Its statement, written at 02:28 UTC before
the judged run at 02:32, holds each value's `Data` text and the decoder's own `Level` text for it.

**Against the prediction.** Estimate 0.90, role "controller", riskiest point "framing: public descriptions disagree".
The role is as predicted. The riskiest point didn't bite: Tridonic's own specification, V2.0 of 2001, is public (a
copy hosted by mikrocontroller.net, and Tridonic's DSI-V/T data sheet names it as its standard), though
PREDICTIONS.md lists DSI among the sources we couldn't get first-hand. Its frame is the decoder's on the wire, and a
real controller's line (sigrok-dumps' Rako WDA-600 capture) matches both.

**Hours, 2026-12-03, UTC.** Firmware, checker, model and bench: 01:55 to 03:04. Independent check: 03:05 to 04:06.

**Documents.**
- Tridonic, "Schnittstellen-Spezifikation DSI Digital Serial Interface", Version 2.0, 2001-07-20: sections 3.1, 4.1
  and its figure, 4.2 and its figures, 4.3.1, 5.1 and Appendix B
  (https://www.mikrocontroller.net/attachment/19515/DSI_Spezifikation_V20_d_.pdf).
- Tridonic, DSI-V/T data sheet: its list of standards
  (https://resources.tridonic.com/PDB/Ressource/Web_TR/Archive_PDF/Controls_and_connectivity/DS_DSI-VT_en.pdf).
- sigrok-dumps at commit `55b0c822`, `dsi/rako_wda-600`: a real controller's line, read as an outside check of the
  checker.

**Findings about the judge.**
1. The decoder judges neither DSI's timing nor its stop bits. `judge.py` passes records with transmission bits from
   20% short to 25% long, with 2 or 3 stop bits and no settling time, and with 1 stop bit followed by 1.5 ms; it fails
   them at 25% short, at 30% long, and at 1 stop bit with no gap. README says timing is judged only as far as each
   decoder judges it, so the verdict stands; the bench's checker carries the specification's limits (3.1, 4.2), and
   the program meets them.
2. With its default active-high polarity the decoder takes the record's first sample as an edge. The first frame
   survives only if its first edge comes at least 2.5 of the decoder's half bits, 2.084 ms, after the first sample:
   2,083 µs loses it and 2,084 µs keeps it. That is PREDICTIONS.md's "at least 2.1 ms". The program's first edge
   comes 8.75 ms in.
3. The decoder's `Level` text isn't DSI's level. It prints the value over 2.55, truncated, where 5.1 defines arc power
   as 10^((n - 1)/127) % with n = 0 standby: 0x80 prints 50% where 5.1 gives 10%, and 0x00 and 0x01 both print 0%. The
   statement uses the decoder's own expression, so the `Level` items add no check beyond the byte.
4. The decoder prints `Data` and `Level` only for frames of a start bit and 8 bits, which its code calls a backward
   frame, a DALI term. That is DSI's only frame (4.2), and DSI's back channel is analog (3.2), so nothing is lost.
5. The decoder prints the start bit as `Startbit: 0`, because active-high inverts the line, where 4.2 calls it a
   logic 1. It isn't content.

**Other findings and limits.**
- The program takes the forward channel only. DSI's back channel (3.2, 5.3) is analog current sensing at about 5 V,
  needs parts outside the chip, and the decoder doesn't read it.
- The bench's checker finds no fault in the real controller's 39 whole frames: a mean transmission bit of 834 to 840 µs in each frame,
  with 7.5 ms between frames.

**Beyond the judge.**
- The bench on the simulator: 46 checks, all pass: 19 for the program (its word count among them), 17 for the
  checker's self-test (`dsi_check_test.py`), 10 for the ballast model against lines built from the specification.
  It runs 12 values as fast as the mailbox takes them, one frame on each of 16 threads and alignments, values 40 ms
  apart, and a posted word whose high byte the program must drop; 9 broken copies of the program and 3 broken
  ballasts are caught.
- Every case of the bench, the broken copies among them, also ran on the RTL, with a script that isn't in the
  repository: 27 checks, 0 failed; 31 runs, each with the RTL's record equal to the simulator's on every cycle;
  76,965,941 cycles. sigrok's `dsi` decodes 2 scenarios on the simulator and on the RTL, equal on every cycle
  (`programs/sigrok/check.py dsi --rtl`).
- The independent check planted 13 bugs of its own, 8 in the firmware and 5 in the ballast model. The bench caught 12.
  The 13th, a ballast that never checks the start bit (4.3.1), was missed, because no case had a faulty start bit that
  the ballast's other tests don't also catch; a case with a start bit high for only 0.2 of a transmission bit now
  catches it when it is planted again. `judge.py` alone failed 7 of the 8 firmware bugs; it passed transmission bits
  10.4% short, under 3.1's 750 µs, which only the bench's checker catches (finding 1).
- Three scenarios of the independent check, from a fresh seed (threads 1, 0 and 3; 31 values; a late first post,
  idles in the wait for a value, posts inside frames), each pass `judge.py` on the simulator and the RTL, equal on
  every cycle: 62 content items in all. The judged records come out byte for byte the same from the final files,
  also on RTL models built separately from the tagged sources.

**RTL fixes:** none.

## DALI

**Verdict:** `PASS dali: sim, rtl (equal on every cycle), 73 content items as expected`.

**Role and rate.** A DALI control device: `programs/extra/dali.s`, 64 words, through the isolated transceiver of
Microchip AN1465's Figure 5, TX on `uo1` (high pulls the bus low) and RX on `ui3` (high while the bus is low), so the
decoder runs with `polarity` active-high, stated with the firmware. The host posts each 16-bit forward frame and the
program sends it at 1200 bit/s, Te 20,833 cycles (416.66 µs, against AN1465's 416.67 µs). It then listens from the
end of its first stop bit to 26 Te past its stop bits for a backward frame, re-times on every mid-bit edge, checks the
start bit, every mid-bit edge and the stop bits, and returns the byte, "no reply", or an error for any other bus
activity. It keeps AN1465's Figure 10 gaps between frames, and waits for 26 Te of idle bus before its first frame and
after any activity. The judged run is a 17-step script with two control gear on thread 0: 19 forward frames and 8
backward frames, 32,305,455 cycles. Its statement, saved at 02:40 UTC before the judged run at 02:50, holds the
host's frames and the replies that NEC's tables give for each step.

**Against the prediction.** Estimate 0.95, role "control device", riskiest point "the decoder's start rule". The role
and rate are as predicted. The start rule is real: on records written from AN1465, leads of 0.5 and 0.6 ms lose the
first frame and 0.7 ms or more keep it (PREDICTIONS.md: 1.5 Te, 0.625 ms). The program's wait for idle bus makes the
judged record's lead 27.0 Te, 11.25 ms, so the condition (an idle lead of at least 1 ms) holds on every thread.

**Hours, 2026-12-03, UTC.** Firmware, checker, models and bench: 01:55:10 to 03:27:52. Independent check: 03:28:47
to 05:08:41.

**Documents.**
- Microchip AN1465 (DS01465A, 2012), "Digitally Addressable Lighting Interface (DALI) Communication": the bit rate
  and Te, the frames (Figures 8 and 9), the timing between frames (Figure 10) and the isolated transceiver (Figure 5).
- NEC (Renesas) U17333EE1V0AN00 (2004), "Digital Addressable Lighting Interface (DALI)": section 2.2, Tables 2-1 to
  2-3 (commands, special commands, variables) and the listing of chapter 5.
- TI SLAA422A, section 4.4; Microchip TB3200 (DS90003200A, 2018), section 1.4, Figure 1-5 and section 4.
- sigrok-dumps' `dali/rako_rsrdali` capture: a real controller and ballast.

**Findings about the judge.**
1. The decoder reports no errors and decodes only 16-bit forward and 8-bit backward frames, so the content check
   carries the judgement, as PREDICTIONS.md said.
2. The judged line is `ui3`, a chip input that the bench's transceiver model drives from `uo1` and from the control
   gear. Its 73 items are the chip's 19 forward frames as they reach the bus and the gear models' 8 backward frames.
   The chip's own TX pin passes on the same two records too: `PASS dali: sim, rtl (equal on every cycle), 57 content
   items as expected` ([`results/dali/statement_tx.json`](results/dali/statement_tx.json)). That the chip reads the
   backward frames shows in its result words, which the bench and the sigrok checks compare with NEC's tables, not
   in the judge, which doesn't judge whether the firmware takes a real role (its own description says so).

**Other findings and limits.**
- The documents disagree on timing. AN1465 puts a backward frame 7 to 22 Te after the forward frame and more than
  22 Te between frames, counted from a frame's end with its stop bits (Figure 10). TB3200, written for DALI-2 (IEC
  62386-101:2014), gives 5.5 to 10.5 ms and at least 2.4 ms after a backward frame (Figure 1-5). The checker takes
  Figure 10, and the program's spacing keeps both.
- A real ballast (the Rako capture) replies about 6.5 Te after the stop bits, under AN1465's 7 Te, so the listen
  window opens at the end of the first stop bit.
- The window closes 26 Te after AN1465's two stop bits. It takes TB3200's 10.5 ms counted from those stop bits; if
  that 10.5 ms is counted from a longer stop condition, as TB3200's frame lengths suggest, a reply that starts in its
  last 0.1 to 1 Te is reported as no reply. IEC 62386-101 isn't public to settle it.
- The bench's model of the control gear changed once, after the first full bench run: it dated a forward frame's end
  from the last mid-bit edge plus Te, and now from the bus rising after the last 0, which the transceiver's slower
  release showed in two corners. The program and the checker didn't change.
- The program is the only control device on its bus: it doesn't check the bus right before a frame that follows a
  long wait for the host, and doesn't detect a collision with a second control device. A command that must come
  twice within 100 ms is posted twice by the host. The 26 Te of idle bus after a damaged frame is our reading; no
  document gives a rule. The control gear follow vendor documents, not IEC 62386, which isn't public.

**Beyond the judge.**
- The bench on the simulator: 60 checks, all pass: 46 for the program (its word count among them) and 14 for the
  checker's self-test. Besides the judged script it runs commissioning (INITIALISE, the search addresses, COMPARE
  answered by both gear at once), two queries on each of 16 threads and alignments, replies from 6.5 to 24 Te after
  the stop bits from gear 9.5% and 15% fast and slow, faults on the bus (no gear, a collision, glitches, damaged and
  long backward frames, a bus held low), and 5 rows at limits those leave open; 12 broken copies of the program and 6
  broken models are caught.
- 34 of the bench's runs (the judged script, commissioning, the 16 threads and alignments, the 9 timing corners and
  7 of its 8 bus faults) also ran on the RTL, with a script that isn't in the repository, each with the RTL's record
  equal to the simulator's on every cycle and the bench's checks passing on the RTL's run: 223,758,903 cycles; so
  did the 5 limit rows, 43,551,876 cycles. sigrok's `dali` decodes 4 scenarios on both pins, on the simulator and
  on the RTL, equal on every cycle (`programs/sigrok/check.py dali --rtl`).
- The independent check planted 12 bugs of its own, 7 in the firmware and 5 in the models. Five passed every check the
  bench then had: a stop-bit check that watches 1 Te instead of 4, a listen window that closes 1 Te early, no fresh
  deadline after the wait for the host, a control gear that acts on the first copy of a command that must come twice,
  and one that holds a level above MAX LEVEL at 254. Each led to one of the 5 limit rows, which catch them when they
  are planted again; the bench's own 18 broken copies, which don't include these 12, are all caught too.
- Three seeds of the independent check, with its own predictions of every reply from the documents (random short
  addresses, gear timing within the documents' limits, levels outside MIN and MAX LEVEL, threads 0 and 3): 274 million
  cycles, the RTL equal to the simulator on every cycle, every result word and every reply as predicted, and 6 of 6
  `judge.py` runs passing, 3 on the bus pin and 3 on the TX pin. The judged records come out byte for byte the same
  from the final files, also on RTL models built separately from the tagged sources.

**RTL fixes:** none.

## S/PDIF

**Verdict:** `PASS spdif: sim, rtl (equal on every cycle), 386 content items as expected`.

**Role and rate.** A transmitter of the consumer format (IEC 60958): `programs/advanced/spdif_tx.s`, 138 words, one
thread on its shift unit, 512-word memory, on `uo6`. It sends 24-bit stereo from a 64-frame table the host writes,
with a consumer channel status block (PCM, copying permitted, no pre-emphasis, category general, 22.05 kHz, clock
Level II, 24-bit words). Toggle coding (SYMS 0, TGLA 1) makes each bit of a word one unit interval that changes the
line for a 1, so the data bits and the Z, X and Y preambles alike are words; TPER 17 with TFRAC 183 gives 17.7148
cycles a unit interval, 22,050.7 Hz (+32.5 ppm), 1.4112 Mbit/s; and the CRC register at width 1 appends each parity
bit's second half (ISA 5.9.3 to 5.9.7). The same program runs at 32 kHz (exact), 44.1 kHz (-188 ppm) and 48 kHz
(+160 ppm, 3.072 Mbit/s) with TPER and TFRAC changed and a channel status block that declares the rate, all inside
Level II's ±1000 ppm. The judged run sends 194 frames of a sine and a cosine from a block start, on thread 2:
444,735 cycles. Its statement holds every subframe from the second sent to the one before the last, as the
conditions in PREDICTIONS.md say, built from AN22's layout, the table the host wrote and a channel status block
rebuilt from the documents' fields.

**Against the prediction.** Estimate 0.88, role "transmitter at 22.05 kHz", riskiest point "keeping the send half fed
for the whole stream", with 60 to 155 of the 283 instruction slots a subframe estimated as needed. The program needs
about 74 a subframe, 147 a frame of 567, and every word sits in the buffer at least 279 of its 283 cycles before the
unit takes it. The tightest point is the first word after the start: the program keeps up at 56 kHz and runs out at
64 kHz, about 2.5 times the needed time at 22.05 kHz and 1.2 times at 48 kHz. Above 48 kHz is outside its stated
range. The method PREDICTIONS.md named (toggle coding, TPER 17 with TFRAC 183, the parity from the CRC register, no
THALF, the stream from idle at a block start) worked as written.

**Hours, 2026-12-03, UTC.** Firmware, checker, model and bench: 01:55 to 03:00. Independent check: 03:01 to 03:42.

**Documents.**
- Cirrus Logic AN22, revision 2 (1998), "Overview of Digital Audio Interface Data Structures": Figures 1 to 4,
  Tables 1, 4 and 5.
- TI DIX4192 data sheet (SBFS031F): 9.3.4 with Figures 9 and 10, 9.3.6, and Figure 16.
- ST AN5073, revision 2: 1.2.1 to 1.2.3, Table 1, 1.3.1 and Figure 8.
- Cirrus Logic (Wolfson) WM8804 data sheet, revision 4.5: Tables 33 to 38.
- Linux v6.6, `include/sound/asoundef.h`: the channel status code for 22.05 kHz.
- EBU Tech 3250-E, third edition (2004), "Specification of the digital audio interface (The AES/EBU interface)":
  6.2.5.1 and Figure 7, for the transmitter jitter below.

**Findings about the judge.**
1. None against it: its start rule (content from the second subframe sent) and its end rule (the last subframe, which
   no edge ends, isn't content) held on every record judged, the judged one, 12 more of the bench's and 8 of the
   independent check's.
2. The judge doesn't judge rate. A copy with TFRAC 150, 7,363 ppm fast, passes `judge.py`; only the bench's checker
   catches it. README says timing is judged only as far as each decoder judges it.
3. The decoder checks neither parity nor channel status, so the content compares P and C with what the documents and
   the table give.

**Other findings and limits.**
- Every edge sits on the 20 ns cycle grid, so it is up to 0.028 unit intervals from the ideal at 22.05 kHz, 0.041 at
  32 kHz, 0.056 at 44.1 kHz and 0.062 at 48 kHz (0.029, 0.042, 0.058 and 0.064 peak through EBU Tech 3250-E's 700 Hz
  measurement filter). That is over the 0.025 that EBU Tech 3250-E 6.2.5.1 asks of a professional transmitter, and
  well inside the 0.125 or so that a receiver built to AES3's jitter tolerance takes (the DIX4192's Figure 16). The
  consumer standard's own figure (IEC 60958-3) isn't public. The checker allows 0.1. Half-cycle edges (THALF, ISA
  5.9.5) would roughly halve the error; that wasn't run, and the recorder writes one level a cycle.
- The channel status code for 22.05 kHz (bit 26 alone) comes from Linux's `asoundef.h`; AN22 (1998) lists that code
  as reserved, and the WM8804 data sheet refers to IEC 60958-3, which isn't public. The codes of the other rates agree
  across the documents.
- While looking up where the documents were, the program's author consulted our own unpublished notes on S/PDIF from
  before the draw, written while PREDICTIONS.md was prepared. Every choice the program takes from them is also in
  text that was public before the draw: PREDICTIONS.md's S/PDIF section (TPER 17 with TFRAC 183, toggle coding,
  the preambles as toggle patterns, the parity bit from the CRC register, no THALF, the start at a block start) and
  ISA 5.9.3 to 5.9.7. The independent check confirmed each choice against the public text alone. Rule 4 asks for
  public documents only, so this is a deviation from it, published with the result; the verdict is `judge.py`'s
  either way.
- The program sends one channel status block for both channels, so the channel number is unspecified; V and U are
  always 0; the samples come from a looped 64-frame table, not from a stream the host feeds; and its top rate is 48 kHz.

**Beyond the judge.**
- The bench on the simulator: 41 checks, all pass: 26 for the program (its word count among them), 5 for the checker
  and 10 for the receiver model, each tested on lines built from the DIX4192 data sheet's Figure 10 with a fault for
  each rule. It runs 4 threads x 4 alignments, the judged 194 frames, 400 frames (a whole block at the receiver),
  streams of 1 to 193 frames, tables of zeros, ones, alternating and walking bits, three streams back to back with a
  new table and channel status block, and the other rates on 4 threads x 4 alignments; 13 broken copies of the
  program, 9 broken receivers and 4 broken checkers are caught.
- The whole bench also runs on the RTL in lockstep with the simulator, every chip of every check made twice and their
  pads compared on every cycle: `python3 programs/bench/spdif.py --rtl BUILD`, 40 checks pass, 110 chips,
  11,079,824 cycles, 0 differences. sigrok's `spdif` decodes 13 scenarios, 2,330 subframes, on the simulator and on
  the RTL, equal on every cycle (`programs/sigrok/check.py spdif --rtl`). Twelve more single-stream records (random,
  constant, alternating and walking tables; streams of 2 and 3 frames; 32, 44.1 and 48 kHz) pass `judge.py` too.
- The independent check wrote its own expected content from the documents, sharing no code with the bench, and it
  equals all 386 items of the statement. It planted 11 bugs in the firmware, all caught by the bench (10 also fail
  `judge.py` on content; the rate error passes it, finding 2), 7 in the receiver model, and 2 in the judge's inputs
  (one RTL edge a cycle late, failed as "records differ"; one wrong C bit in the statement, failed on content). Four
  of the receiver bugs passed the bench, which had fed the receiver only good lines and a few faults; four self-test
  rows and those four receivers, added to the bench's broken copies, now catch them.
- Eight record pairs of the independent check, from fresh seeds (up to 577 frames, across block starts at 192, 384
  and 576; all four rates; a channel status block the host wrote; a block of random words, so that every C bit is
  compared), each pass `judge.py` on the simulator and the RTL, equal on every cycle.

**RTL fixes:** none.

## Findings about the judge, for all three

`judge.py` checks that the unpacked decoder tree holds exactly the files of the tarball, and refuses to judge, exit 2,
when it doesn't. A decoder run straight from sigrok-cli with that folder as `SIGROKDECODE_DIR`, without
`PYTHONDONTWRITEBYTECODE`, leaves `__pycache__` files there. It happened twice during the trial, between 02:07 and
02:12 UTC and between 02:32 and about 02:43 UTC; any judge run in those windows said "CANNOT JUDGE", never PASS or
FAIL, and the stray files were then removed. The DSI verdict was taken with a separate copy unpacked from the same
checked tarball (`--cache DIR --tarball FILE`). To avoid it, set `PYTHONDONTWRITEBYTECODE=1` for any other
sigrok-cli run on that folder, or judge with a cache folder of your own. The judge itself is unchanged.

## Judge the results again

[`results/`](results) holds, for each protocol, the statement of the judged run, the two pin records of that run
(`sim.vcd` from `sim/sim.py`, `rtl.vcd` from the RTL; byte-identical), and the verdict that `judge.py` gives on them
(`verdict.json`, `verdict.txt`), which equals the one taken on the day apart from the records' paths. For DALI,
`statement_tx.json` and `verdict_tx.json` judge the chip's TX pin on the same records. With sigrok-cli 0.7.2 on the
path, from the repository root:

```sh
python3 flex/judge.py --tree        # fetches libsigrokdecode at 71f4514 once and checks it
python3 flex/judge.py dsi flex/results/dsi/statement.json --vcd sim=flex/results/dsi/sim.vcd --vcd rtl=flex/results/dsi/rtl.vcd
python3 flex/judge.py dali flex/results/dali/statement.json --vcd sim=flex/results/dali/sim.vcd --vcd rtl=flex/results/dali/rtl.vcd
python3 flex/judge.py spdif flex/results/spdif/statement.json --vcd sim=flex/results/spdif/sim.vcd --vcd rtl=flex/results/spdif/rtl.vcd
```

To make the records again from the programs, with the Verilator models of `verif/Makefile` for the RTL
(`make -C verif`):

- DSI: `python3 programs/sigrok/check.py dsi` writes `programs/sigrok/work/sim/dsi_t0.vcd`, and
  `python3 programs/sigrok/check.py dsi --rtl` writes `work/rtl/dsi_t0.vcd`. The statement's content is
  `statement(JUDGED['values'])` of `programs/bench/dsi.py`; the published file adds the time it was written and the
  scenario's name.
- DALI: `python3 programs/sigrok/check.py dali --rtl` writes `work/sim/dali_main.vcd`, `work/rtl/dali_main.vcd` and
  the statement, `work/dali_main.statement.json`.
- S/PDIF: `python3 programs/bench/spdif.py --records DIR --build verif/build` writes `sim.vcd`, `rtl.vcd` and
  `statement.json` in DIR.

The records, and the DALI and S/PDIF statements, come out byte-identical to the published files; the DSI
statement's content does too.

To repeat the draw ([DRAW.md](DRAW.md)):

```sh
curl -s https://api.drand.sh/52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971/public/34486475
python3 flex/draw.py ad5ec5fd38804f7a9361076780857eeddfc3c58549586928ce830b99de860744
```

drand's own tools can check the round's signature against the quicknet public key.
