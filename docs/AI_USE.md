# AI use

The competition asks each entry to describe how it used AI tools. Section 7 of the [write-up](WRITEUP.md) gives the
short answer; this page gives the detail.

## How I ran the project

I led the project and used AI coding assistants throughout it, for code, tests, proofs and documentation. I worked
through one coordinating session: it split each job into stages, gave each stage to a separate session with a
written brief, re-checked each job's results with fresh seeds and bugs of its own before anything built on them, and
brought me the main choices that shaped the chip, each with a recommendation. The other design and build choices
were the assistants' own; [DECISIONS.md](DECISIONS.md) lists them with mine, each with its date and reason.

These decisions are mine: four threads in fixed rotation, one memory for code and data in the PDK's SRAM macro, a
general shift unit per thread for both directions, the 50 MHz clock, CRC and bit stuffing in hardware, and the move
to 8 x 4 tiles. [DECISIONS.md](DECISIONS.md) gives each one with its date and reason.

Several times I asked for more, or for something sooner, than the assistants had planned:

1. **Every protocol the competition names.** The first plan left USB, 10BASE-T and CAN as extras, if time allowed.
   I made them all required, and asked for 10 Mbit Ethernet, which firmware alone can't reach at one instruction
   every 4 cycles. That is why each thread has a shift unit.
2. **A more stable receiver.** The first Manchester decoder had no margin for 802.3's jitter at 40 MHz. I asked for
   a more stable one, and it became the phase-following decoder of section 5.9.
3. **CRC and stuffing in hardware, nothing cut in advance.** The assistants had proposed leaving both out, and a
   list of features to drop if time ran short. I kept every piece, and the area study then showed that it all fits.
4. **The RTL before the chip build.** The assistants were tuning build settings on a stand-in for the shift units
   before their RTL existed. I stopped that until the RTL was finished and matched the simulators. A day later the
   finished RTL passed every check of the chip build.
5. **End-to-end tests now, not after the freeze.** The assistants had planned the 10BASE-T and USB firmware for
   after the hardware freeze. I had both run end to end at once, on the RTL and on the chip's netlist. That found
   three shortfalls in the hardware against the standards, 10BASE-T's receive jitter and transmit edges and USB's
   dribble bits, while the RTL could still change.
6. **Fix the hardware, don't document it.** The assistants proposed documenting the 10BASE-T limits. I asked for the
   hardware to be fixed instead, and for the RTL to change wherever a test needed it. The shift units got half-cycle
   timing from the cell library's latches: at a 50% clock it puts 10BASE-T's transmit edges on the 50 ns grid, and
   it times every received edge to 10 ns. They also got a byte end that takes USB's dribble bits.
7. **Rigour without hardware.** With no hardware to try the chip on before the freeze, I asked for everything else
   to be checked as rigorously as it could be. That brought outside libraries that read the 10BASE-T and USB
   traffic, and a rebuild of the chip from a clean clone of the repository, which gave the same chip.

## What the assistants did

- **Specification and simulators.** They drafted [ISA.md](ISA.md), including the shift unit's section 5.9, and wrote
  the three simulators, the assembler and the check of the document's claims about itself, in
  [`sim/`](../sim/README.md).
- **RTL and the chip build.** They wrote the RTL in `src/` from the specification, including the buffers at the
  SRAM's pins, and found the build settings in `src/config.json`: the macro's placement and power stripes, and the
  repair and routing settings that pass every enforced check.
- **Programs.** They wrote the programs in [`programs/`](../programs/README.md) and their benches. Some checkers they
  wrote from the standards first: the first 10BASE-T and USB checkers and the checker of 802.3's link integrity test
  and jabber function, each before its firmware, and those of SWIM, AVR PDI and the NES gamepad before those
  programs were ported, with some rules changed after the port, each change named in its checker.
- **Programs written from the specification alone.** The programs for SWIM, AVR PDI and the NES gamepad were first
  written on 2026-10-31 by a fresh assistant session that had only sections 1 to 11 of the specification, a short
  README, an assembler and a simulator, the protocols' published manuals and project notes that say no more about the
  design than section 1 does. A second session then tried to refute that work: it confirmed that all three ran at
  their real rates in simulation and corrected some of the first session's statements. On 2026-11-29 the programs were
  ported to today's instruction set, and new benches judge them against each protocol's own document.
- **Verification.** They wrote the tests in `test/`, the lockstep and the coverage scripts in `verif/`
  ([COVERAGE.md](COVERAGE.md)), the sigrok checks, the outside-parser check in
  [`programs/parsers/`](../programs/parsers/README.md), and the proofs and the netlist equivalence check in
  [`formal/`](../formal/README.md).
- **The demo board's host.** They wrote the MicroPython host in [`host/`](../host/README.md), from the RP2350's
  datasheet and Tiny Tapeout's SDK, and the tests that run it against the simulator, the RTL and the netlist.
- **Setup and documents.** They wrote [`scripts/setup.sh`](../scripts/setup.sh) and the project's CI workflows,
  sorted the [flexibility pool](../flex/README.md), wrote its draw script and drafted its judging rules and
  predictions, and drafted these documents.

## How the work was checked

No result was taken on trust. Each was checked by machine:

- **Against outside references**, written by other people: sigrok's protocol decoders, the packet libraries dpkt,
  usb-protocol and crccheck, standard libraries such as `zlib`, and the check values the standards publish.
- **Against independent models.** Three simulators compute what the chip should do, one of them compiled straight
  from the specification, and they are compared with each other on every cycle. The RTL is compared with one of
  them, `sim/sim.py`, on every clock cycle, and was compared with all three when the shift units were added. The
  final netlist is proved equal to the RTL, and a rebuild from a clean clone of the repository gave the same chip.
- **With planted bugs.** Bugs were put into the design and the programs on purpose, to measure what each check
  catches.
- **By a second session.** A separate AI session re-ran each result and planted bugs of its own, so no result rests
  on the word of the session that produced it. Where one of its bugs passed at first and changed something
  observable, it showed a case no test sent and led to a new test, which now catches it.

These checks have one limit: each compares two things. If the specification, the simulators and the RTL all shared
one misreading of a standard, they would agree with each other; the outside references are there to catch that.
Section 3 of the write-up describes each check, and [STATUS.md](STATUS.md) has the current numbers.
