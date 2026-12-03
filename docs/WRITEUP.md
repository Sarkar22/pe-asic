# How the protocol emulator was designed and verified

This is my entry to Jane Street's protocol emulator ASIC competition, built for Tiny Tapeout's IHP SG13CMOS5L
shuttle. This document explains how I designed it and how it was verified.

This version describes the chip frozen at the tag `hw-freeze` (commit `34547b5`, 2026-12-02, with the RTL of
`d4b5b05`) and the flexibility trial's results of 2026-12-03. Every number comes from a document or a command in this
repository, or from the outside document named beside it, and its source is given where the number first appears.
[STATUS.md](STATUS.md) and [COVERAGE.md](COVERAGE.md) hold the newest figures.

**In one paragraph.** The chip runs digital protocols as firmware, with pin changes that land on exact cycles. I put
the specification, [ISA.md](ISA.md), first, and its code blocks are executable: one of three simulators is compiled
from its text, and the three are compared on every cycle. The RTL was written from the specification and runs beside
the published simulator with every flop both models name compared after every cycle. Around that sit cocotb tests at
the pins, also run on the gate-level netlist and through the demo board's own host library; programs with benches,
among them programs for three protocols first written from the specification alone; sigrok's protocol decoders and
outside packet parsers, written by other people, run on simulator and RTL waveforms; SymbiYosys proofs of the safety
and timing properties and of the netlist's equivalence with the RTL; coverage with every unhit point explained; and a
chip build that stops on any timing, slew or capacitance violation in any corner. A fresh clone of the repository
rebuilt the same chip. A demo program replaces one byte of a UART line in flight, pad to pad, on the incoming bits' own
cycles (section 1.4). I planted bugs in the design to measure each checker. Section 4 says which properties are
proved, which are tested and which are assumed.

## 1. What the chip does, and why it is built this way

### 1.1 The idea

The chip has to learn digital protocols after fabrication, including protocols nobody has chosen yet (section 6.7).
So I made each protocol a program loaded over an SPI link, not a block of hardware ([DECISIONS.md](DECISIONS.md),
2026-10-31).

A processor is usually poor at protocols because an output edge lands whenever the instruction that drives it
happens to run. This design separates the two. A thread changes the outside world only at an **event**. It writes
pin values into a **shadow** copy, then either names the cycle at which they should land, with `tick`, `edge` or
`now`, and carries on, or blocks in `until` or `untilm` until an input pattern appears. In the event's cycle the
hardware **commits** all of the thread's prepared pins, snapshots every input into the register S, and records the
cycle in D. Comparators check for the event on every clock, whatever the pipeline is doing. In the words of
[ISA.md](ISA.md) section 1, "a protocol then reads like a small synchronous circuit: an event is its clock edge, and
the code between events is its next-state logic."

### 1.2 The blocks

- **Four threads in fixed rotation.** I chose four hardware threads that take turns: thread *i* owns every cycle
  where the 16-bit timebase TB, mod 4, equals *i*. Each runs one instruction every 4 cycles, 12.5 million a second at
  50 MHz, and a slot is never lent, so no thread can change another's timing (ISA section 2). The pipeline has four
  stages and each holds a different thread, so it has no hazards, no forwarding and no interlocks
  ([ARCHITECTURE.md](ARCHITECTURE.md)).
- **One memory.** A 512 x 16 SRAM macro from the PDK holds code and data. I chose it after a full build with it passed
  every check ([DECISIONS.md](DECISIONS.md), 2026-11-03).
- **The pin layer.** 8 `uo` outputs, 8 `ui` inputs and 8 bidirectional `uio` pins. Every output pin has an owning
  thread. A `uio` pin can be an input, push-pull or **open drain**, which pulls low or lets go but can never drive
  high. Five `uo` pins have a **bypass lane**, a pad-to-pad path with no flop in it, switched on and off at an event
  (section 1.4 uses one).
- **The host link.** Programs reach the chip through a host, the RP2350 microcontroller on Tiny Tapeout's demo
  board, which talks to it over SPI on 4 pins. Through this link the host writes programs into the chip's memory,
  starts and stops each thread, runs a stopped thread one instruction at a time, and reads its registers. While the
  threads run, the host and the programs pass data through 8 mailbox words, each with a full flag: the host leaves a
  byte in one, and a UART program takes it and sends it (ISA section 9). [`host/`](../host/README.md) is that host
  in MicroPython for the demo board: it makes the chip's 50 MHz clock, loads a program and runs a bring-up of the
  chip.
- **A shift unit per thread** (ISA section 5.9). A send half and a receive half run on every clock beside the
  thread. They time their own bits, compute a CRC of any polynomial up to 32 bits, insert and remove stuff bits,
  code and decode NRZI, Manchester and similar line codes, including USB's end of packet, and recover the sender's
  clock from the edges they receive. I added them because 10 Mbit Ethernet needs a pin change every 2.5 cycles at
  50 MHz, faster than one instruction every 4 cycles can manage, and chose a general unit for both directions, one
  per thread, with the CRC and the stuffing in hardware ([DECISIONS.md](DECISIONS.md), 2026-11-06 and 2026-11-07).
  The competition's own FAQ points the same way: "For USB and Ethernet, the more of the protocol work (line coding,
  CRC, clock recovery) your chip does itself, the better." So the units do all three for both: NRZI, stuffing,
  CRC5, CRC16 and clock recovery for low-speed USB; Manchester both ways, the CRC-32 frame check and clock recovery
  for 10BASE-T ([README.md](../README.md#protocols)). A send starts at its thread's commit, so it lines up with the
  thread's events to the cycle.
- **Half-cycle timing for 10BASE-T.** A 10BASE-T half bit is 2.5 cycles at 50 MHz, so the units can also move a
  shift output, and sample each input, at the clock's falling edge. Both use the cell library's latches, not
  falling-edge flops: each input pad has a latch pair behind it for the falling-edge sample, and an output moved half
  a cycle late comes from two flops, P and N, and a latch behind N, with the pad driven from P XOR that latch. No
  state changes at the falling edge ([ARCHITECTURE.md](ARCHITECTURE.md); ISA sections 3.1 and 5.2).

```mermaid
flowchart LR
  host["Host<br/>RP2350, SPI mode 0"] -->|"ui0 to ui2"| spi["pe_spi<br/>bit level"]
  spi --> hostblk["pe_host<br/>commands and replies"]
  hostblk -->|"uo3, MISO"| host
  hostblk --- mem["SRAM 512 x 16<br/>code and data"]
  hostblk --- mbox["Mailbox<br/>8 words"]
  subgraph core["Core: 4 threads, one instruction each every 4 cycles"]
    pipe["4-stage pipeline<br/>fetch, capture, decode, execute"]
    thr["4 x pe_thread<br/>PC, T, D, S, event logic"]
    rf["Register file<br/>R0 to R7 per thread"]
    units["4 x pe_shift<br/>bit timing, CRC, stuffing, line codes"]
  end
  mem --- pipe
  pipe --- rf
  pipe --- thr
  pipe --- units
  pipe --- mbox
  inpads["Input pads<br/>ui0 to ui7, io0 to io7"] --> sync["Synchroniser<br/>SYNC1 to SYNC3"]
  inpads -->|"falling edge"| fall["Falling-edge sample<br/>a latch pair per pad,<br/>then SYNC1F, SYNC2F"]
  sync --> thr
  sync --> units
  fall --> units
  thr -->|"commit"| pins["pe_pins<br/>shadow, owner, open drain,<br/>bypass, output switch"]
  units -->|"shift outputs A, B"| half["Half-cycle outputs<br/>flops P and N,<br/>a latch behind N"]
  half --> pins
  inpads -.->|"bypass lanes, no flop"| pins
  pins --> outpads["Output pads<br/>uo0 to uo7, io0 to io7"]
```

The chip is 8 x 4 Tiny Tapeout tiles on IHP SG13CMOS5L. I moved it from 6 x 4 tiles when 8 x 4 was confirmed for the
March shuttle and the shift units roughly doubled the logic, and I chose one 50 MHz clock for every demonstration
([DECISIONS.md](DECISIONS.md), 2026-11-06 and 2026-11-07). After placement and routing it has 48,061 standard cells
covering 669,954 µm², 59.2% of the core with the SRAM, and draws 15.4 mW in the typical corner
([STATUS.md](STATUS.md)).

![The chip's layout, as the Tiny Tapeout gds workflow renders it](images/chip.png)

*The online build of commit `c339fe9` (2026-11-28), as the `gds` workflow renders it (run 46168065066), scaled down.
Its RTL and flow settings are the ones the numbers above come from.
The online build of `d4b5b05` (run 46302192600) gives the same layout: its submitted GDS differs from `c339fe9`'s only
in its time stamps.
The SRAM macro is the block at the bottom left; the standard cells fill most of the rest.*

### 1.3 How a protocol becomes a program

This is the UART transmitter of ISA section 11.3, 15 words, exactly as it ran:

```
; UART TX 8N1. Runs on any thread; bit time is settable at run time.
; mailbox MCFG: cycles per bit (12..32767). mailbox MIN: bytes to send.
.equ TX uo0
.equ MCFG 7
.equ MIN 0
start:  pcfg  TX, PP        ; this thread owns the pin
        put   TX, 1         ; line idles high
        now                 ; commit it
        recv  R2, MCFG      ; R2 = cycles per bit, sent by the host once
byte:   recv  R0, MIN       ; block here with the line idle
        put   TX, 0         ; start bit
        now                 ; falls one cycle later; D = that cycle
        ldi   R1, 8
bit:    shr8  R0, -, TX     ; T = next data bit, LSB first; prepared on TX
        tick  R2            ; lands exactly one bit time after the previous edge
        djnz  R1, bit
        put   TX, 1         ; stop bit
        tick  R2            ; stop bit starts
        tick  R2            ; and lasts one full bit time
        goto   byte
```

`shr8` shifts the next data bit into the shadow of pin TX. `tick R2` sets the next event to D + R2, one bit time
after the last edge, and the thread moves on at once. The next `shr8` names a pin, so it waits until that event
has fired; it then has a whole bit time to prepare the following bit. The edge lands on the cycle that D names,
whenever the instructions around it ran:

```mermaid
sequenceDiagram
  participant T as Thread 0
  participant E as Event logic
  participant P as Pad uo0
  T->>T: shr8 R0, -, TX puts bit k in the shadow
  T->>E: tick R2 arms the event at D + R2
  T->>T: djnz R1, bit
  Note over T: the next shr8 names a pin, so it waits for the event
  E->>P: at cycle D the shadow commits, and the pad shows bit k from D + 1
  T->>T: shr8 R0, -, TX puts bit k + 1 in the shadow
```

The same pattern gives the other protocols: an SPI controller is a shift and two `edge` instructions per bit, and an
I2C controller drives open-drain pins and waits for the clock line to rise, which is how it allows clock stretching.
One instruction every 4 cycles sets the limits: a UART can send at 12 cycles per bit (4.17 Mbaud at 50 MHz), an SPI
controller at a half period of 9 cycles (2.78 MHz), and low-speed USB in firmware needs exactly 33 cycles per bit,
which is why the clock is 50 MHz (ISA section 7.4). Faster line codes go through the shift units. 69 programs for 30
protocols are in [`programs/`](../programs/README.md), and the [protocol table](../README.md#protocols) gives each
protocol's role, speed at 50 MHz and checks. They run from 7 words (8-bit parallel capture) to 493 (a low-speed USB
device that a host enumerates and configures, on three threads and their shift units). Trimmed versions of four of them,
UART send, UART receive, SPI and a full I2C controller, fit together in 128 words (ISA section 11.1). Programs for three
protocols, SWIM, AVR PDI and the NES gamepad, were first written on 2026-10-31 from the specification's text alone
(section 6.7). Three more, DSI, DALI and S/PDIF, were written after the hardware froze, for the protocols a public
random draw picked, and pass the trial's published judge (section 6.7).

### 1.4 Taking over a line in flight

[`programs/advanced/uart_bypass.s`](../programs/advanced/uart_bypass.s) (65 words, ISA section 11.2) forwards a UART
line from `ui4` to `uo4` through a bypass lane, with no flop between the pads (sections 5.2 and 5.8). The host picks
a frame, by its number or by the byte before it, and a byte to put in its place. In that frame the thread takes `uo4`
off the lane 3 cycles into the start bit, sends the new byte on the incoming frame's own bit boundaries, to the
cycle, and hands the line back 9 cycles into the stop bit. On all other cycles the output equals the input.

Each decision comes before the first bit it changes leaves the chip: the shift unit's receive half delivers each byte
inside its last data bit. A pad's behaviour between clock edges as a lane switches is undefined (section 10, item 3),
so each switch lands where `ui4` and the pin's committed value OUT have been equal for 3 cycles and stay equal for 3
more. The program runs at 16 to 6553 cycles per bit (3.125 Mbaud to 7,630 baud) on any thread, with no change to the
RTL. It was checked three ways:

- **Its bench**, [`programs/bench/bypass.py`](../programs/bench/bypass.py), 31 checks: both rules on every thread,
  start alignment and sender phase at 16 and 17 cycles per bit, and rates up to 6553. Outside the new bits the
  output must equal the input on every cycle, each switch must land on its cycle, and with no rule the lane never
  switches. Five broken copies are caught, such as the new bits or the hand-back a cycle late.
- **sigrok's `uart` decoder** reads the original stream on `ui4` and the changed one on `uo4`: 22 scenarios, 276
  bytes, 44 of 44 decodes on the simulator and on the RTL.
- **`test_bypass_override`** runs it at RTL, and on the gate-level netlist with the RTL core beside it, compared
  pin by pin on every cycle.

### 1.5 What I would do differently from PIO and PRU

The competition invites a comparison: "look at the PIO state machines on the RP2040 or the PRU cores on TI's Sitara
parts, and consider what you'd do differently".

Sources: the RP2040 datasheet, chapter 3 (PIO); the RP2350 datasheet, chapter 11 (PIO); and TI's AM335x and AMIC110
Technical Reference Manual (SPRUH73Q), chapter 4 (PRU-ICSS). On the demo board the RP2350 is this chip's host, through
its SPI block and a PWM output, not its PIO (`host/README.md`).

**What each offers a protocol**

- **Program size per machine.**
  - PIO: 32 instructions per block, shared by its four state machines, which the system writes into a write-only
    instruction memory (RP2040 3.2.2; RP2350 Figure 47). Nine instructions, 16 bits each (RP2040 3.2.1, 3.4.1).
  - PRU: 8 KB of program memory and 8 KB of data memory per core, two cores, 12 KB shared (AM335x 4.1.1);
    instructions are 32 bits wide (4.4.1), so 2,048 per core.
  - This chip: one 512-word memory of 16-bit words for code and data, shared by four threads (ISA section 4.1);
    89 instruction rows (ISA section 6.3).
- **Timing.**
  - PIO: "Each instruction takes precisely one cycle, unless it explicitly stalls", with up to 31 delay cycles after
    it, and a fractional clock divider of 16 integer and 8 fractional bits (RP2040 3.2.2, 3.4.1). State machines
    started together can stay in step (3.2.2). A program's timing is the count of its cycles.
  - PRU: "a small, deterministic instruction set" with no pipelining (AM335x 4.1, 4.4.1), in a subsystem whose
    clock runs at up to 200 MHz (Table 4-2); a 32-bit timer with eight compare registers, whose capture inputs serve
    its Industrial Ethernet functions (4.4.3.2, 4.4.3.3).
  - This chip: one instruction every 4 cycles per thread in a fixed rotation (ISA section 3.1); a thread names the
    cycle on which its prepared pins change (`tick`, `edge`, `now`), and a missed deadline sets the flag LATE
    rather than passing unseen (ISA sections 3.3 to 3.5). Code between events is not counted to the cycle.
- **Shift, FIFO and protocol hardware.**
  - PIO: per state machine, two 32-bit shift registers with automatic push and pull, two scratch registers, FIFOs
    of 4 words each way (8 joined), side-set pins and DMA (RP2040 3.1, 3.2.3, 3.5). The datasheet's Manchester and
    differential Manchester examples code the line in the PIO program itself (3.6.5, 3.6.6). Outside the PIO, the
    RP2040's DMA can compute CRC-32 or CRC-16-CCITT on data it moves (2.5.5.2).
  - PRU: its general-purpose pins can capture 16 bits in parallel on an outside strobe, shift in 28 bits with
    start-bit detection, or shift out from two 16-bit ping-pong registers on a free-running clock (AM335x
    4.4.1.2.3, 4.4.1.2.4); a multiply-accumulate unit (4.4.1.3); a 16550 UART (4.4.4); and, on the devices that
    have it (1.1.1), an Ethernet MII_RT module with two MII ports and CRC32 generation and checking (4.1.1,
    4.4.6.1).
  - This chip: per thread, a shift unit with its own bit timing, a CRC of any polynomial up to 32 bits, bit
    stuffing and destuffing, NRZI and Manchester coding, USB's end of packet, byte ends, clock recovery and
    half-cycle timing (ISA section 5.9). None of the three documents gives PIO, or the PRU's pins, hardware for CRC,
    stuffing, line codes or clock recovery.
- **Machines and pins.**
  - PIO: two blocks of four state machines on the RP2040, three on the RP2350 (RP2040 3.1; RP2350 11.1). Any state
    machine can drive any of the block's GPIOs, the pin ranges may overlap, and the highest-numbered state
    machine's write wins (RP2040 3.2.5). State machines can't pass data to each other, only synchronise through IRQ
    flags (3.2.7).
  - PRU: two cores (AM335x 4.1). Each has its own pins through R30 and R31, up to 32 outputs and 30 inputs, as many
    as the device pins out, and one input mode and one output mode at a time (4.4.1.2.3, 4.4.1.2.4).
  - This chip: four threads, each with its shift unit; 24 pins, every output pin with one owning thread; no thread
    can move another's pins, which is proved (section 3.6); open drain can't drive high, also proved; five outputs
    have a bypass lane (ISA sections 5.2 and 5.8).
- **How a host loads programs.**
  - PIO: system software writes the instruction memory and starts and stops state machines through a control
    register; an instruction can also be forced from a register (RP2040 3.2.2).
  - PRU: a host processor fills each core's instruction memory, which it can reach only while that core is not
    running, and has debug access to its registers (AM335x 4.3.1.1, 4.4.1).
  - This chip: an outside host on a 4-pin SPI link writes memory, starts, stops and single-steps each thread and
    reads its registers (ISA section 9); `host/` does it from the demo board.
- **What each can't do, or needs, by its own document.**
  - PIO: none of its nine instructions adds: MOV can invert or bit-reverse a value, and JMP can decrement X or Y
    or compare the two; the datasheet's addition example adds two numbers with a loop of decrements, "although not
    designed for computation" (RP2040 3.4.1, 3.4.2, 3.4.8, 3.6.9). 32 instructions per block, and its feature list
    has no CRC, stuffing or line-code hardware (3.1).
  - PRU: it is a subsystem of a processor chip, whose host processor must fill its instruction memory (AM335x 4.1,
    4.3.1.1); R30 is not initialized after reset, so it should be set before the pins are switched to the PRU, to
    avoid stray outputs (4.4.1.2.4.1).
  - This chip: no thread runs faster than one instruction every 4 cycles, so 10BASE-T's half bits of 2.5 cycles
    need the shift units (ISA section 7.3); 512 words hold all code and data; there is no DMA, only 8 mailbox words
    (ISA section 9); and the host link takes 4 of the 24 pins (ISA section 9.1).

**What this chip does differently, and what it gives up**

- Differently: timing is a property of an event and a named cycle, not of counted instructions; each thread owns
  its slots, so no thread changes another's timing; line codes, CRC, stuffing and clock recovery are hardware beside
  every thread; and one document defines every cycle, run by three simulators (section 2).
- Gives up: speed (12.5 million instructions a second per thread at 50 MHz, against one instruction a cycle for a
  state machine on a system clock of up to 133 MHz on the RP2040 at its default core voltage, or 150 MHz on the
  RP2350: RP2040 2.15.3, RP2350 1.1); memory (512 words for everything); FIFOs and DMA (8 mailbox words instead);
  and it is a whole chip for 24 pins, not a block beside a processor.

## 2. How it was designed: the specification first

### 2.1 One document as the single source

[ISA.md](ISA.md), sections 1 to 11, about 43,000 words (`wc -w docs/ISA.md`), defines every cycle of the chip. I
wanted a specification that a machine can run, not only read, and three choices make it one:

1. **The instruction table is data.** Its 89 rows sit between two markers, each with the same six columns: syntax,
   encoding, operand types, slots, whether it touches the outside world, and semantics. Of the 65,536 16-bit words,
   38,248 are legal and the rest are illegal, with no don't-care bits (section 6.3). The assembler `sim/asm.py`
   reads the table from the document, and `tools/gen_decode.py` writes the RTL's decoder, `src/pe_decode.sv`, from
   it. An encoding has exactly one source.
2. **The behaviour is code.** "The code blocks in this document are the normative definition" (section 3.4). They
   hold 70 functions (`grep -cE '^[a-z_0-9]+\(.*\):$' docs/ISA.md`), from `events()` and `commit()` to the shift
   units' `tx_step()` and `rx_step()`. They and the semantics column use a small notation: Python expressions on
   unbounded integers, `:=` for assignment, and an `if` that governs one statement (section 6.1). All state is named
   in section 2, including state that neither firmware nor the host can see but that is "needed to define behaviour".
3. **The order inside a cycle is fixed.** Section 3.2 lists the steps of one cycle (pads, events, shift units,
   execute, memory, update) and which values each step reads. Section 10 then lists every exception: what is
   undefined, what is reserved and which words are illegal. In its own words, "two conforming simulators agree on
   every pin and register."

### 2.2 Three simulators, one compiled from the text

First, three cycle-level simulators were built from the document. All three are in [`sim/`](../sim/README.md),
with a table of which parts each one writes by hand and which it compiles:

- One, [`sim/docsim.py`](../sim/docsim.py), is **compiled from the document's text**. Each code block of the form `name(args):` becomes a Python function
  by mechanical renaming: a name in capitals becomes a field of the running thread or of the chip, according to the
  tables of section 2. Each row's semantics column becomes a function the same way, so nothing in this simulator
  knows an instruction by name. What it writes by hand is what the text gives as prose and tables, not as
  code: the step order of section 3.2, the pad equations of section 5.2, the reset values of section 8, the
  mailbox and RDREG of section 9.2 and the byte framing of the host link (`sim/README.md` lists every part).
- [`sim/sim2.py`](../sim/sim2.py) is written directly from the text as ordinary code for the core's behaviour,
  but takes each row's semantics and the shift units' code blocks from the document, by rules of its own.
  `sim/docsim.py` builds on its step order and host framing.
- [`sim/sim.py`](../sim/sim.py), 1,656 lines of standard-library Python, is written directly from the text and
  shares no code with the other two: it imports only the assembler, while they read the document through
  `sim/isatable.py`.

So every code block outside section 5.9 has one compiled reading and two written by hand, and every block of 5.9 two
compiled readings, by different rules, and one by hand.

They ran every program and were compared on every cycle; [`sim/compare.py`](../sim/compare.py) repeats that
comparison today. I treated every difference as a bug in one simulator or a
gap in the text, and gaps were fixed in the text, so the document, not any one simulator, is the reference. Changes
planted in a copy of the document show that the comparison catches them ([sim/README.md](../sim/README.md), the
`--doc` table). Section 5 lists gaps
this exposed. The ISA was published on 2026-11-01 with "They agree on every cycle compared" at its top.

### 2.3 Programs, then RTL

The programs of section 11.2 were written against the simulators and device models, and the limits of section 7.4
come from those runs. The RTL was written from the specification and published on 2026-11-05: 13 SystemVerilog
files, 4,303 lines today (`wc -l src/*.sv`), read by the flow through slang. The host link's rules below the byte level
(section 9) were written down while the RTL was built, because it needed them; the simulators serve each command in
one call. The shift units took the same path a week later: section 5.9 was written first, its code blocks were
compiled into a model, and `src/pe_shift.sv` was compared with that model flop by flop before it was wired into the
core.

| # | Date | Step | Commits |
|---|---|---|---|
| 1 | 2026-10-30 | Template builds; SystemVerilog through slang, after testing which language features survive each tool | `d6a131d`, `bbfc79f` |
| 2 | 2026-10-31 | Flexibility trial pool fixed and published | `b979cb0` |
| 3 | 2026-11-01 | Specification, `sim/sim.py` and the assembler published | `d2cfd66` |
| 4 | 2026-11-05 | Core RTL with the SRAM; the 47 programs with benches | `d00ddaa`, `abfa089` |
| 5 | 2026-11-06 | 8 x 4 tiles and the March shuttle's flow | `cb02188`, `f542dac` |
| 6 | 2026-11-07 | Slew and capacitance enforced in every corner | `67b563e` |
| 7 | 2026-11-10 | Shift units: specification, RTL, simulator model; formal proofs | `2a38d8f`, `b265abd`, `dc643b5`, `144e3ef` |
| 8 | 2026-11-11 | First chip build with the units; sigrok checks; lockstep bench and coverage published | `0d6769e`, `0b32588`, `7d13c18`, `a88b7d4` |
| 9 | 2026-11-11 | Other two simulators and claim check published; bypass demo; tests inside section 9.1; equivalence proof on the real netlists | `d366e85`, `400cadc`, `5e50d40` |
| 10 | 2026-11-17 | 10BASE-T and USB end to end on the shift units | `fa90cc6` |
| 11 | 2026-11-20 | Every unit feature run by a real protocol | `ec8d3b1` |
| 12 | 2026-11-21 | Half-cycle timing; the 10BASE-T decoder and the byte ends | `bdd460a`, `5a01610` |
| 13 | 2026-11-26 | The decoder finished; a reception keeps its settings; CAN's receive rules; the chip build | `04f143e` |
| 14 | 2026-11-27 | SD and CAN firmware fixes | `ca6a4b9` |
| 15 | 2026-11-27 | Half-duplex 10BASE-T with collision handling (CSMA/CD); USB's standard requests, configuration included | `b873718` |
| 16 | 2026-11-28 | 802.3's link integrity test and jabber function; the demo board's host, tested at the pins | `a2a1156`, `c339fe9` |
| 17 | 2026-11-29 | Outside parsers for 10BASE-T and USB; Tiny Tapeout's action pinned by commit; the trial's judging rules and predictions; the SWIM, AVR PDI and NES gamepad programs | `06956c3` to `d4b5b05` |
| 18 | 2026-12-02 | This write-up; the trial's judge; the hardware freeze, tagged `hw-freeze`; the draw moved to an earlier round | `34547b5`, `a3bedff`, `ab4cc2b` |
| 19 | 2026-12-03 | The draw; firmware for the three drawn protocols, judged ([flex/RESULTS.md](../flex/RESULTS.md)) | `497f06a` (the draw) |

The git history up to 2026-11-05 was squashed into seven commits, so [DECISIONS.md](DECISIONS.md) is the record of
the steps between them, each with its date and reason.

## 3. How it was verified

I arranged the verification in layers, each checked against an independent reference: the simulators against each
other, the RTL against a simulator, the netlist against the RTL, the layout against the netlist, and the programs
against the protocol standards.

```mermaid
flowchart TB
  subgraph S["Specification: ISA.md"]
    s1["3 simulators, compared every cycle"]
    s2["Programs with benches<br/>judged against the standards"]
  end
  subgraph R["RTL: src/"]
    r1["Lockstep against sim/sim.py<br/>every cycle, hidden state"]
    r2["cocotb at the pins<br/>over the real SPI link,<br/>also through the board's host library"]
    r3["SymbiYosys proofs<br/>pads, isolation, unit timing, reset, RKIND 3"]
    r4["Coverage<br/>line, branch, toggle, functional"]
  end
  subgraph B["Both levels"]
    b1["sigrok decoders<br/>simulator and RTL waveforms"]
    b2["Outside parsers<br/>10BASE-T and USB traffic"]
  end
  subgraph N["Netlist"]
    n1["Gate-level cocotb<br/>RTL beside the netlist, pin by pin"]
    n2["EQY, 125 of 125 pieces<br/>on the submitted netlist"]
  end
  subgraph L["Layout"]
    l1["STA in 3 corners<br/>setup, hold, slew, capacitance enforced"]
    l2["DRC, LVS, antenna, power grid,<br/>SRAM power columns, TT precheck,<br/>a clean clone rebuilt the same"]
  end
  S --> R --> N --> L
  S --> B
  R --> B
```

| # | Layer | What it checks | Size | Planted bugs caught |
|---|---|---|---|---|
| 1 | Simulator against simulator, `sim/compare.py` | The specification's own consistency | Every program three ways, 300 random images and 400 aimed at the half cycles, RKIND 3 and CAN: 907 runs, 5,856,000 cycles; the RTL against each simulator when the shift units were added (section 3.1) | 4 of 4 changes planted in a copy of the document: each makes the simulator that follows it stand apart; and an independent re-check's own, caught (section 7) |
| 2 | Lockstep, `verif/lockstep.py` | The RTL against `sim/sim.py`, every named state, every cycle | 9,951 images (62,970,000 cycles) and 2,708 scripted corner cases; and 17,608 images (112.7 million cycles) on fresh seeds | 126 of 129; the 3 missed are equivalent within the specification |
| 3 | cocotb, `test/` | Behaviour at the pins from reset, over the real SPI link, driven also by the demo board's host library | 55 tests; at RTL 54 pass and 1 is skipped, on Icarus 12.0 and 13.0 | 50 of 81 in the core; 31 of 31 in the units' wiring; 5 of 5 in the link's timing, one only after a fix to the test that drives the host library; and an independent re-check's own, all caught (section 7) |
| 4 | Gate level, `test/` | The synthesized netlist against the RTL, pin by pin | 54 of 55 pass and one is skipped, in gds run 46302192600 of `d4b5b05`, on the submitted netlist; `LOCK_GATES=yes` runs the skipped one there too | Not measured separately |
| 5 | Program benches, `programs/check.py` | Each program against device models and the protocol's timing rules | 69 programs, 1,337 checks | 26 of 27 in the first programs; for each later piece of work, the count and every miss in [STATUS.md](STATUS.md) |
| 6 | sigrok, `programs/sigrok/` | Each program's bus, decoded by independent decoders | 55 programs; 266 checks on the simulator, 441 on the RTL | 12, all caught; and an independent re-check's own, all caught (section 7) |
| 7 | Formal, `formal/` | Safety and timing properties for every reachable state | 12 properties, among them 114 isolation rules, 4,053 reset bits and RKIND 3's decoder against its code | 32 of 32; and an independent re-check's own, all caught (section 7) |
| 8 | Equivalence, `formal/chip.eqy` | The synthesis output and the final netlist against the RTL, by proof | 125 of 125 pieces proved on each | 12 of 12 netlist bugs, at least one for each rule; and an independent re-check's own, caught |
| 9 | Coverage, `verif/coverage.sh` | How much of the RTL and the specification the tests reach | Line 312 of 313, branch 660 of 688, toggle 98.2%, functional 909 of 917 | Does not apply: it measures reach |
| 10 | Physical sign-off | Timing, electrical rules and layout on the real cells | 3 corners; every check stops the build; a clean clone of the repository rebuilt the same layout | Does not apply: the flow's own checks |
| 11 | Outside parsers, `programs/parsers/` | The 10BASE-T and USB programs' frames, packets, requests and descriptors, read by libraries other people wrote | The traffic of the benches' scenarios for those programs, on the simulator and on the RTL | 4 of 4 misreadings that a program and its checker share, which the benches pass |

Sources: [COVERAGE.md](COVERAGE.md), [STATUS.md](STATUS.md), [formal/README.md](../formal/README.md),
[programs/sigrok/README.md](../programs/sigrok/README.md) and
[programs/parsers/README.md](../programs/parsers/README.md).

### 3.1 Simulator against simulator

The three simulators of section 2.2 ran every program of section 11.2 and were compared on every cycle. When the
shift units were added, the RTL of the whole chip was also compared with each of the three, with no difference.
Today [`sim/compare.py`](../sim/compare.py) runs every program three ways, 300 random images and 400 aimed at the half
cycles, RKIND 3 (100 with real FCSs) and CAN, and the three simulators agree on every cycle: 907 runs, 5,856,000
cycles. Its `--doc` option runs two of them on a changed copy of the document, so a reader can change a code block
and watch the simulator that follows it stand apart. Two more checks keep the document honest:
[`sim/claims.py`](../sim/claims.py) checks 240 statements the document makes about its own tables and examples, and
the six example CRC settings of section 5.9.7 reproduce each standard's published check value.

### 3.2 The RTL in lockstep with the simulator

[`verif/lockstep.py`](../verif/lockstep.py) runs the RTL, compiled by Verilator, beside `sim/sim.py`. Both get the
same memory, the same pad inputs every cycle and the same host commands. After every cycle it compares the pads and
every state both can show: each thread's registers, flags and pending event, each pipeline stage, the synchroniser,
every state and setting of each shift unit, every pin flop, the mailbox, and all of memory every 64 cycles
([COVERAGE.md](COVERAGE.md) section 2.1). Section 6.2 explains why hidden state matters and how it is compared.

Nine generators make the images: random words biased to the shift units, structured programs per thread, random words
from all 89 rows with some illegal ones, every unit setting over its whole range with resets in mid-run, directed
programs for corners chance does not reach, and four that drive both clock edges: half cycles, 802.3 frames into RKIND
3 receivers, the same with real FCSs, and CAN lines. 2,708 scripted cases aim host commands at single cycles, such as
a stop in the cycle a wait ends. Host commands go through the RTL's real command block, and in one mode through the
real SPI block at the pads. The result: 0 differences in 9,951 images (62,970,000 cycles) and the 2,708 scripted
cases (COVERAGE.md section 2.4), and 0 in 17,608 images (112.7 million cycles) on new seeds, every generator and
host mode among them ([STATUS.md](STATUS.md)).

Planted bugs: 31 of 31 in the units' wiring, 10 of 10 in host replies and memory, 6 of 8 in the link, and 79 of the
80 that still apply from an earlier list for the core. The 3 missed are equivalent within the specification: one
removes a redundant reset, and the other two change behaviour only when the host breaks a rule of section 9.1, such
as an SCK phase shorter than 2 cycles (section 2.5).

### 3.3 Tests at the pins, at RTL and at gate level

[`test/test.py`](../test/README.md) drives the chip from reset through its pads under Icarus Verilog with cocotb,
keeping the SPI link inside section 9.1. Its 55 tests cover every host command,
cut commands, BUSY, a reset in mid-run, deadline limits and the bypass lanes, and `test_bypass_override` runs the demo
of section 1.4. The `test_unit_*` tests drive the shift units, among them a 60-byte Manchester frame with a CRC-32
appended by one unit and checked by another against `zlib`, and low-speed USB packets with NRZI, bit stuffing and
CRC-16. Others run the 10BASE-T nodes (ARP and ping at 802.3's jitter, and collisions on the half-duplex node), the
CAN node and the USB device end to end on the units, with the partner, the bus or the host modelled at the pins.

The `test_host_*` tests run the demo board's host library, `host/pehost.py` and `host/bringup.py`, unchanged, with
cocotb moving the pins for it: at the RP2350's own SPI timing as `host/board.py` sets it up, at section 9.1's limits,
and at MicroPython's default SPI clock, which is unrelated to the chip's. They run the bring-up, load a program from
an image file and read MISO at points around each rising SCK ([test/README.md](../test/README.md)). Beside them,
`host/test_host.py` checks the bytes of every command against section 9.2, the image file's damage checks and
`host/board.py` against stand-ins for MicroPython's `machine` module. MicroPython's own unix port sends the same
transactions as CPython for the whole bring-up. Of 50 bugs planted in the library, the board script and the
bring-up, all are caught, 5 of them only after the test each led to ([STATUS.md](STATUS.md)).

`test_matches_simulator` runs random programs on all four threads with random host traffic and steps `sim/sim.py`
beside the RTL, comparing every output pin in both halves of every cycle. Its link traffic runs at each limit of
section 9.1 and no further: SCK phases of 2 cycles, CS 1 cycle before the first SCK rise and after the last fall, and
CS high for 3 cycles. After each transaction the host restarts a thread that stopped itself or retired nothing, so the
stimulus stays strong for any seed: `LOCK_SEED` picks one, and seeds 1 to 16 pass, with at least 0.48 instructions
retired and 0.29 output changes per cycle ([test/README.md](../test/README.md)). It also fails if its own stimulus is
weak: fewer than one instruction retired per 8 cycles, or fewer than one output change per 100. At RTL 54
tests pass and the gate-level-only test is skipped, on Icarus 12.0 and 13.0.

At gate level the same tests run on the hardened netlist, and `test_netlist_matches_rtl` runs the RTL core beside it,
with firmware on all four threads, bypass lanes and open drain, comparing every output pin in both halves of every
cycle. In gds run 46302192600 of `d4b5b05`, 54 of the 55 pass:
`test_matches_simulator` is the one skipped, and `LOCK_GATES=yes` runs it on the netlist too
([test/README.md](../test/README.md)). Verilator is 2-state, so these Icarus runs are also what would catch X values
from reset.

Planted bugs: the pin-level tests catch 50 of 81 bugs planted in the core before the shift units existed, all 31
planted in the units' wiring, all 5 planted in the link's timing for the host tests, and all those an independent
re-check planted later (section 7). The new stimulus also catches a bypass lane wired to the wrong input, which the
old one missed.

### 3.4 The program benches

[`programs/check.py`](../programs/README.md) runs all 69 programs on `sim/sim.py`: 1,337 checks in about 55 minutes
with 4 cores, standard library only. Device models react to pad levels only, on a board model with wired-AND buses
and pull-ups, and some add rise time, skew, jitter or clock error. Timing limits come from the protocol documents, such
as UM10204 for I2C and IEEE 1149.1 for JTAG. Many checks run a program on every thread and at all four alignments of its
start cycle, and count LATE (a missed deadline), ILL or a bus conflict as a failure. Several plant faults: glitches,
NACKs, clock stretching, stuck lines, wrong CRCs. The first benches caught 26 of 27 planted bugs, and the bypass demo's
bench all 5 of its own; the miss is a wrong CAN sample point, which the firmware node's transceiver model cannot see.
The later counts, piece by piece, are in [STATUS.md](STATUS.md).

The half-duplex 10BASE-T node, `eth_hd.s`, does 802.3's collision handling, link integrity test and jabber function
in firmware on the units. Its sending unit's own receive half sees a collision 4.3 to 5.3 bit times after the
partner's first level, where 802.3 14.2.1.4 allows 9, and the node jams it, over 4,986 collisions at three
transceiver corners; its backoff, retries and deference keep clause 4's rules. Its link integrity test and jabber
function are judged against 802.3's state diagrams (Figures 14-6 and 14-5) for every timer value the standard's
ranges allow. Its own link_loss timer runs 86.5 to 87.8 ms and its link_test_min timer 3.9 to 5.2 ms, and a send
that never ends is cut 104.9 ms after it starts ([STATUS.md](STATUS.md)).

Some checkers were written from their standards first: the first 10BASE-T and USB checkers, before their firmware;
the checker of 802.3's link integrity test and jabber function, before either 10BASE-T program had them; and the
checkers of SWIM, AVR PDI and the NES gamepad, from ST's UM0470, the PDI chapter of the XMEGA AU manual and TI's
CD4021B data sheet, before those programs were ported, with some rules changed after the port, each change named in
its checker (the console's own timing has no first-hand public document, so a secondary source is named for it);
and the checkers of DSI, DALI and S/PDIF, the flexibility trial's three, before any of their firmware.
Most device models and decoders were written alongside the firmware, so a misreading shared by both would not show.
That is what the next layer is for.

### 3.5 sigrok and outside parsers: independent readers on simulator and RTL waveforms

[`programs/sigrok/`](../programs/sigrok/README.md) records each bench scenario as a logic analyzer on the board would
see it, writes a VCD file and decodes it with the protocol decoders of [sigrok](https://sigrok.org/), which other
people wrote from the protocol documents. 55 of the 69 programs have a decoder there. The expected payload comes
from the stimulus, not from the bench's decoder, and sigrok's error annotations fail a run. Under `--rtl` each
scenario runs on the simulator and on the RTL, and the RTL's record must equal the simulator's on every pad and
board level of every cycle. In every run it did: 901 runs, with 168.0 million cycles and 462,224 line changes in
the 853 that sigrok decodes. 266 checks pass on the simulator and 441 on the RTL. Twelve broken copies of programs,
such as a UART 6% slow or a CAN CRC with the wrong polynomial, are all caught. It found two firmware bugs and a
bench bug (section 5).

sigrok has no 10BASE-T decoder, and the 10BASE-T and USB benches are judged by checkers written in this project. So
[`programs/parsers/`](../programs/parsers/README.md) reads the traffic of `eth_arp.s`, `eth_hd.s` and `usb_enum.s` in
their benches' scenarios again, on the simulator and on the RTL. A line decoder of its own, which shares no code with
the benches, turns the line into octets, and libraries that other people maintain read them, each pinned by version
and by its published hash: dpkt for every Ethernet, ARP, IPv4 and ICMP frame and its checksums, usb-protocol and
crccheck for every USB packet, CRC, request and descriptor, and Python's `zlib.crc32` for the 802.3 frame check.
Every field the project's checker reads must equal the library's reading, every reply must answer one request, and
every descriptor must keep USB 2.0's own rules whatever the bench expects. Its planted bugs are the case an outside
reader exists for: four misreadings, each planted both in a program and in its checker, which the benches pass and
this check catches. It reads structure and fields only; timing stays with the benches' checkers.

### 3.6 Formal proofs and the netlist equivalence

[`formal/`](../formal/README.md) proves properties with SymbiYosys, reading the RTL with slang as the flow does.
"Proved" means for every state reachable from reset, with no bound: k-induction closed at the depth shown, and its
base case starts from reset. (k-induction shows a property holds for k steps from reset, and that any k steps in a row
where it holds are followed by a step where it still holds.) The real host link is in every whole-chip proof, fed from
free input pins, so the proofs hold for every host command sequence; the memory's read data is free in every cycle, so
they hold for every program.

| # | Property | Depth | Time |
|---|---|---|---|
| 1 | An open-drain pin can't drive high, on the whole chip | 1 | 4 s |
| 2 | All 24 pads follow the five equations of section 5.2 in both halves of the cycle; a bypass lane has no flop | 1 | (same job) |
| 3 | Thread pin isolation: each of the ten kinds of pin flop changes only for one of its causes, 114 rules; each unit's strobes and commit come from its own thread; ABORT releases every `uio` pad | 3 | 5 s |
| 4 | Shift unit timing: a send starts only at a commit; each symbol lasts exactly its period plus any fraction carry; the tail lasts exactly TAIL cycles; a stop takes effect the next cycle. For every TPER, TFRAC and TAIL (16, 8 and 8 bits), THALF on or off, with the unit's pads in both halves of the cycle, and with 7 helper invariants that are proved too | 4 | 1 s |
| 5 | Every flop's and latch's reset value, taken from section 8, not from the RTL: 543 flop cells, 4,053 bits, and 24 latch cells | 2 | 12 s |
| 6 | No pad drives until a program asks | 3 | 5 s |
| 7 | RKIND 3's decoder equals the code of section 5.9.6 in every state a reception reaches, and the unit stays in those states whatever firmware writes | 1, 8, 4 | 12 s, 3 s, 2 s |

Every assertion's trigger is reached in a cover trace from reset, so none passes vacuously. `formal/teeth.sh` plants
33 one-line bugs, one at a time: each of the 32 aimed at a proof makes it fail, with a trace from reset or, in RKIND
3's block, a state in which the block and the code differ, and the one aimed at the equivalence check below makes a
proved piece fail. An independent re-check (section 7) planted more of its own against the proofs, and each was
caught too.

`formal/chip.eqy` compares a gate netlist with the RTL using EQY, which cuts both designs at nets of the same name
and proves each piece between them. It runs on the synthesis output and on the final netlist after layout, the one
submitted, and proves **125 of 125 pieces on each**: 119 by k-induction, and by PDR the 6 that hold the host link's
command state machine, which synthesis re-encoded. A few stated rules make the two sides line up: flops that reset to
1 matched with their inversion, flops synthesis found constant matched to constants, one flop the netlist merged with
its twin, and the 40 half-cycle latches boxed on both sides. Each rule has a netlist bug planted in the piece it
closes, 12 in all, and each bug makes that piece fail. EQY ignores clock nets, so a separate check of the netlist
text shows every flop's clock and every latch's gate reaching `clk` through buffers only.

An earlier version of this check reported "90 of 109 pieces proved". Those came from EQY's own `sat` strategy, and
planting bugs showed they were not proofs: on this design the strategy's base case has no model at all, so it checks
nothing, and it passed two pieces with planted bugs, one an inverted output buffer (section 5, row 12).

### 3.7 Coverage

[`verif/coverage.sh`](../verif/coverage.sh) rebuilds the Verilator models with coverage, reruns every lockstep run
and every program bench on the RTL, and reports two kinds of coverage ([COVERAGE.md](COVERAGE.md)):

- **Code coverage** of `src/`: line points 312 of 313, branch points 660 of 688, toggle points 13,155 of 13,392
  (98.2%). Every point not hit is unreachable in this chip, and section 6.5 says how each was shown.
- **Functional coverage**: 917 points written from the specification, in six groups (rows, pins, shift units, host
  commands, events, mailbox), counted on the simulator side of the lockstep. 909 are hit. The 8 left are state
  changes of a unit's halves that the code of section 5.9 cannot make in one cycle, such as idle straight to sending.

The first stimulus left 7 reachable line and branch points and 40 reachable functional points unhit. New
generators, the pins mode and directed programs closed them, and section 4.4 of COVERAGE.md credits each to the run
that closed it.

### 3.8 Physical sign-off

The chip is built with the Tiny Tapeout flow (LibreLane 3.1.0.dev4, IHP-Open-PDK `89d42ee6`), pinned so that the local
and online builds are the same. Tiny Tapeout's GDS action is taken by its commit, not by its tag: the tag has moved
once, and with margins as thin as this build's, a changed flow could place and route the chip differently and fail
an enforced check ([DECISIONS.md](DECISIONS.md), 2026-11-29). The numbers below are from a local build of the current
RTL. The RTL and the flow settings are the same at `04f143e`, `ca6a4b9`, `e04056e`, `c339fe9` and
`d4b5b05`, and the online builds of `04f143e`, `e04056e`, `c339fe9` and `d4b5b05` match the local one on all 243
values of `metrics.json`
([STATUS.md](STATUS.md)). The online `gds` workflow passed on `c339fe9`, precheck and gate-level tests included (run
46150124361), and on `d4b5b05` (run 46302192600).

| # | Measure | Value |
|---|---|---|
| 1 | Setup slack, worst | +1.23 ns between flops and +0.61 ns from the half-cycle output latches to the pads, slow corner (1.08 V, 125 °C); the flow's overall worst, 0.00 ns, is on the paths from the pads into the latches of the falling-edge sample, which borrow time |
| 2 | Hold slack, worst | +0.035 ns, fast corner (1.32 V, −40 °C) |
| 3 | Max slew, max capacitance, every corner | 0, 0 |
| 4 | Route DRC, KLayout DRC, LVS, antenna, power grid | 0, 0, 0, 0, 0 |
| 5 | SRAM power columns, `tools/check_macro_power.py` on the GDS | 56 of 56 on the right supply, 0 bad |
| 6 | TT precheck | 10 checks pass, in the online build and with Tiny Tapeout's tools of 2026-11-25 (`21568ef7`), whose cell-name rule is stricter |

Every slack above is after the margins the timing check adds: 0.25 ns of clock uncertainty, and each path's early
and late delays derated by 5% (`CLOCK_UNCERTAINTY_CONSTRAINT` and `TIME_DERATING_CONSTRAINT`, as the PDK's LibreLane
settings give them; [STATUS.md](STATUS.md)).

The build stops on a setup or hold violation in any of the three corners, and, since 2026-11-07, on any max-slew or
max-capacitance violation too ([DECISIONS.md](DECISIONS.md), 2026-11-07). That is stricter than the template this
repository started from (`231f26a5`): there KLayout DRC was off in the flow and slew and capacitance were only
warnings. The SRAM needed its own power grid script, `src/pdn_cfg.tcl`, adapted with credit from another Tiny Tapeout
project, because the default macro grid cannot power it, and its own check, because "an unpowered macro passes DRC and
LVS, and precheck has no power check on this process" (`tools/check_macro_power.py`). The flow reports 276 max-fanout
warnings, all clock-tree leaf buffers driving 10 to 19 clock pins, which are explained rather than changed
([DECISIONS.md](DECISIONS.md), 2026-11-07).

A build is only evidence if it can be repeated. A fresh clone of `c339fe9` from GitHub, hardened on another
machine the way `.github/workflows/gds.yaml` does, gave the same chip as the online build: all 243 values of
`metrics.json`, and every file of the submission and of the run's `final/` folder identical apart from time stamps.
On that clone's own netlist the gate-level tests gave every test the same result and simulated time as online
([STATUS.md](STATUS.md)).

### 3.9 Continuous integration

Every push runs seven workflows on GitHub: `gds` (the flow, TT's precheck, the gate-level tests and the viewer),
`test` (the RTL tests on Ubuntu's Icarus 12.0), `programs` (the host library's own tests, then 1,336 bench checks,
one fewer than locally since the runner has no sigrok-cli for one USB checker test, then `sim/claims.py` and
`sim/compare.py`), `sigrok` (the sigrok checks on the simulator, and the trial judge's tests), `lockstep` (a share of
the lockstep runs, the half-cycle, RKIND 3, FCS and CAN images among them, and all the corner cases, on Verilator
5.046 pinned by digest),
`parsers` (the outside parsers on the simulator) and `docs`. Another, `setup`, runs when the setup script changes: it
installs every pinned tool on a fresh runner and runs the tests. The local runs are the full versions of the same
commands.

## 4. Proved, tested, assumed

Each important property, and what stands behind it. "Proved" means by k-induction from reset, for every reachable
state. "Tested" gives the size of the evidence. "Assumed" says what the result rests on and why it is not checked
here.

| # | Property | Proved, for every reachable state | Tested or checked, with numbers | Assumed, and why |
|---|---|---|---|---|
| 1 | An open-drain pin can't drive high | Whole chip, real host link, any program; depth 1 | Lockstep compares OD, OE and the pads every cycle; 432 scripted cases move pins in and out of open drain beside an ABORT | The pad cell does what its model says |
| 2 | Every pad follows the equations of section 5.2 | All 24 pads, in both halves of the cycle; depth 1 | Lockstep, every pad on every cycle of its runs (section 3.2); gate level, every output pin | Glitches between clock edges are undefined (ISA section 10, item 3) |
| 3 | A bypass lane is pad to pad, with no flop | For a free `ui_in`; depth 1 | `test_bypass_lanes`; the lockstep compares the lanes on each cycle's own `ui`; the demo of section 1.4, at RTL and gate level | Same as 2 |
| 4 | No thread moves another thread's pins | 114 rules; depth 3 | Lockstep compares every pin flop and owner every cycle; programs sharing one image drive only their own pins, matching their solo runs to the cycle | Firmware claims each pin once: `pcfg` takes a pin with no check, by design (ISA section 5.3) |
| 5 | A shift unit answers only to its own thread | The strobes into each unit, its commit and its outputs, but not the data the strobes carry; depth 3 | 31 of 31 wiring bugs caught by the lockstep and by `test/`; the lockstep compares the data | None |
| 6 | ABORT releases every `uio` pad | From the next cycle; depth 3 | `test_abort`, `test_unit_abort` | None |
| 7 | Reset values; no pad drives until a program asks | 543 flop cells and 24 latch cells, 4,053 bits; depths 2 and 3 | Icarus tests from reset, at RTL and gate level, which see X | The host keeps CS high or SCK low as reset ends (ISA section 9.1) |
| 8 | Shift unit timing | When the outputs move, and the first symbol's value, for every TPER, TFRAC and TAIL; depth 4; one unit with free inputs | Lockstep on every unit state, with settings over their whole ranges, which also covers the later symbols' values | None |
| 9 | Instruction and event timing: one instruction per 4 cycles per thread, events on their cycle, threads independent | Not proved | Lockstep against `sim/sim.py`, which has the fixed rotation by construction; benches run programs on every thread and alignment; a thread hammering memory leaves a UART's pad trace unchanged to the cycle | `sim/sim.py` is right; it agrees with two other simulators, one compiled from the text |
| 10 | The RTL does what the specification says, cycle by cycle | Not proved | The lockstep's runs of section 3.2, 0 differences; the RTL against each of the three simulators when the shift units were added (section 3.1); 126 of 129 planted bugs | An error shared by `sim/sim.py` and the RTL would not show; the benches and sigrok check behaviour against the standards instead |
| 11 | The host link follows section 9 | Not proved | Lockstep through the real SPI block at the pads; cocotb over SPI at each limit of section 9.1, and through the demo board's host library at the RP2350's own timing, at RTL and gate level; 6 of 8 link bugs, the other 2 equivalent within section 9.1; 5 of 5 in the link's timing through the host library | The host keeps section 9.1's timing: SCK phases of 2 cycles or more, CS high 3 or more, CS still while SCK is high; where the RP2350's SPI block samples MISO, which its datasheet doesn't say ([STATUS.md](STATUS.md)) |
| 12 | Each program speaks its protocol | Not proved | The benches, sigrok and the outside parsers of sections 3.4 and 3.5, on the simulator and on the RTL; their sizes and planted bugs are in section 3's table, rows 5, 6 and 11 | Most benches were written with the firmware; the checkers named in section 3.4 first. HDLC, the two Manchester receivers, 10BASE-T, XY2-100, the PRBS generator and the reaction test have no sigrok decoder, though dpkt reads 10BASE-T's frames (section 3.5); nothing has run on hardware |
| 13 | The netlist equals the RTL | 125 of 125 pieces, on the synthesis output and on the final netlist | Gate-level tests, every output pin against the RTL on every cycle | One clock: EQY ignores clock nets, which a netlist-text check covers; gate-level runs have no delays, so timing is left to static timing analysis (row 15) |
| 14 | The layout equals the netlist | Not proved | LVS 0 | The SRAM is a black box in LVS, because its insides are not LVS clean |
| 15 | Timing at 50 MHz | Not proved | Static timing after routing in 3 corners: setup +1.23 ns between flops and +0.61 ns from the output latches to the pads, hold +0.035 ns | The PDK's cell models and extraction are right; pad and board delays are outside the ISA (section 7.3) |
| 16 | Electrical limits | Not proved | 0 slew and 0 capacitance violations in every corner | Same models |
| 17 | The layout can be made | Not proved | Route DRC, KLayout DRC and antenna 0; TT precheck passes, with Tiny Tapeout's tools of 2026-11-25 too | The PDK's rule deck is complete |
| 18 | The SRAM is powered | Not proved | Power grid check 0; 56 of 56 power columns reached by the right net in the final GDS | None |
| 19 | The SRAM works | Not proved | Its simulation model and timing models | I know of no SRAM of this kind built on this process yet ([STATUS.md](STATUS.md)) |
| 20 | Inputs cross into the clock domain safely | Not proved | Not tested: a cycle-level model can't show it | Two flops, no glitch filter; which cycle first sees an edge, and metastability, are undefined (ISA section 10, item 2) |
| 21 | RKIND 3's decoder computes what section 5.9.6 says | In every state a reception reaches, whatever firmware writes in mid-reception; depths 1, 8 and 4 | Lockstep with images aimed at RKIND 3 and at 802.3 frames with real FCSs; the three simulators on images of the same kinds; the `test_eth_*` tests at the pins | That the code of 5.9.6 suits 802.3, within the limits of ISA sections 7.3 and 7.4: the 10BASE-T bench and its checker test it against the standard |
| 22 | The demo board's host library speaks the link | Not proved | `host/test_host.py` against the bytes of section 9.2; the `test_host_*` tests on the RTL and the submitted netlist; MicroPython's unix port sends the same transactions as CPython; 50 of 50 planted bugs in the library, the board script and the bring-up | MicroPython and the SDK on a real RP2350 behave as their stand-ins do: the host has not run on a board ([STATUS.md](STATUS.md)) |

## 5. What the verification found

The bugs and traps the layers found, with the layer that caught each and what I took from it:

| # | Found | Caught by | What I took from it |
|---|---|---|---|
| 1 | The I2C controller left a write's data word in the mailbox after a NACK, and the next transaction sent it as a device byte | sigrok's `i2c` decoder | Firmware and the bench written beside it share blind spots |
| 2 | The CEC initiator sent the rest of a refused frame as a frame of its own, and started frames with no signal free time | sigrok's `cec` decoder, with a free-time check on the record | Same as 1 |
| 3 | The CEC initiator read a broadcast's ACK like a direct frame's, where HDMI CEC 1.4 inverts it | Checking the fix for row 2 against the standard; sigrok's decoder now checks it | A fixed program deserves a second check against the standard |
| 4 | The CAN bench used identifier 0x7FF, which CAN 2.0 A forbids, and its own decoder misread the stuff bit after a CRC ending in five 0s | sigrok's `can` decoder | An independent checker tests the bench, too |
| 5 | Yosys's default reader breaks arrays of structs, and slang drops a bit written only by reset, both without an error | Small test designs before the core RTL, and the netlist-against-RTL test | Protocol tests can pass on a wrong netlist: compare the netlist with the RTL |
| 6 | Under Icarus 12.0 every IHP flop output stays X at gate level; cocotb 1.x silently runs 0 tests on the template | The gate-level job; a version guard in `test/Makefile` | Make a silent pass impossible |
| 7 | The default macro grid can't power the SRAM, and an unpowered macro passes DRC, LVS and precheck | The power grid script's own check, and `tools/check_macro_power.py` on the final GDS | Write the check the flow lacks |
| 8 | In three builds the SRAM's `A_MEN` input reached 74%, 108% and 96% of its slew limit, and its worst output load 93%, 123% and 87% of its limit | Enforcing slew and capacitance in every corner | A check that passes by chance is not a pass |
| 9 | With the shift units, long nets between the core and the units came out 2 to 3.5 times their estimated load, over the slew limit | Enforcing slew in every corner | Repair from the routes, not the placement estimate (section 6.6) |
| 10 | A 1-cycle SCK phase or CS pulse fails once a pad edge lands a cycle late, and three other link cases were unspecified | Stress tests of the RTL | Write the rule into the specification and keep the benches inside it |
| 11 | Gaps in the text: what `stop()` sees in an event's own cycle; `thread8` values of 4 and up; a pin moved from push-pull to open drain to input drove a stale 1; and which unit flops an instruction reads in the cycle the unit writes them | The simulator cross-check, and a check of section 5.9 by an independent re-check (section 7), with a model of its code | Two implementations of one text find its ambiguities |
| 12 | The equivalence tool's default `sat` strategy proved nothing on this design: its base case had no model at all, and it passed pieces with planted bugs, an inverted output buffer among them | Planting netlist bugs in the pieces it had "proved" | Measure the checker, the tool's own strategies included: a proof that can't fail isn't one |
| 13 | The 10BASE-T receiver lost frames inside 802.3's ±13.5 ns of jitter, its transmit edges were up to 5 ns off the 50 ns grid, and a USB packet with a dribble bit failed its CRC check | The 10BASE-T and USB programs run end to end, judged by checkers written from the standards before the firmware | Run the demonstrations end to end while the RTL can still change; all three were fixed in the hardware ([DECISIONS.md](DECISIONS.md), 2026-11-16 and 2026-11-20) |
| 14 | The first half-cycle decoders still lost frames inside 802.3's ±13.5 ns: under section 7.3's fixed pattern, and under its mirror at the slowest transceiver corner, for broadcast frames from a universally administered address, the shape of a real ARP request | Measurements of the decoder under section 7.3's patterns, and a second model of the 10BASE-T partner, written from 802.3 apart from the bench | Test the shapes the standard's limits allow, not only random jitter; the decoder of section 5.9.6 replaced them ([DECISIONS.md](DECISIONS.md), 2026-11-23) |
| 15 | A frame that ends 1 to 7 bits after its last whole octet failed its FCS check, where an 802.3 MAC truncates it to whole octets and keeps it (4.2.9) | Tracing a frame that the decoder lost in a measurement: it ended in excess bits | Trace every lost frame to its cause; a byte end for Manchester frames fixed it ([DECISIONS.md](DECISIONS.md), 2026-11-21) |
| 16 | A write of RXPER or RXOPT in the middle of a reception could make the text's decoder open two windows in one cycle and give two bits, where the RTL gives one | The lockstep: random images differed from the simulator | Settle each difference in the text, then in the RTL: a reception of RKIND 3 now keeps the settings it started with ([DECISIONS.md](DECISIONS.md), 2026-11-22) |
| 17 | The units' timed samples resynchronized on every edge, where CAN resynchronizes only on recessive-to-dominant ones, so the chip, as a third node behind two arbitrating ones, lost the winner's frame | A bench case with the chip behind two arbitrating nodes, against the Bosch specification's synchronization rules | Model the whole bus, not one partner; with RESYNC and RACQ the units now resynchronize only on recessive-to-dominant edges ([DECISIONS.md](DECISIONS.md), 2026-11-22) |
| 18 | The SD host lost the start bit when the card's output delay was H − 1 to H cycles at half clock H; at 1 Mbit/s some CAN error flags started a bit late, and a stuff error in SOF to DLC bit 3 got none | A sweep of the card's output delay in the SD bench; for CAN, stuff errors at many positions of a frame at 1 Mbit/s, then at every position that can hold one | Sweep a timing over its whole range; both were fixed in firmware ([DECISIONS.md](DECISIONS.md), 2026-11-27) |
| 19 | Programs first written from the specification alone broke rules of their own protocols' documents: the PDI programmer never checked a frame's first stop bit, sent a frame straight after a read with no IDLE bit, and could start its enable too late; the SWIM host left a failed command's words behind to run as commands; the NES pad put out its first button about 26 cycles after the latch, past the part's delay, and missed the first clock after the shortest latch | The PDI stop bit first by an independent re-check (section 7) on 2026-10-31; the rest, and that one again, by new benches whose checkers were written from each protocol's own document before the port: the PDI chapter of the XMEGA AU manual, ST's UM0470 and TI's CD4021B data sheet | Judge a program against its protocol's document, not only against the bench written with it; each was fixed in firmware, as each program's header says |

**The sigrok findings** (rows 1 to 4) are the clearest case for an independent oracle. After a write of 0x5A to an
absent I2C device, sigrok showed `S, AW:2D, NACK, P`: the data byte had gone out as a device address. The bench had
missed it. Each fix came with a new bench case that fails on the old program
([programs/sigrok/README.md](../programs/sigrok/README.md), Findings; [DECISIONS.md](DECISIONS.md), 2026-11-11).

**The tool traps** (row 5) were found on 2026-10-30, before the core RTL, by running small designs for each language
feature through synthesis and simulation. Protocol tests can pass on a wrong netlist, so the gate-level job also runs
the RTL core beside the netlist and compares every output pin on random stimulus (commit `bbfc79f`). The RTL avoids
both constructs, and `test_netlist_matches_rtl` is the one check that would see either.

**The SRAM pins** (row 8) have the tightest limits on the chip: 0.064 pF on each output and 0.5952 ns of slew on
each input at the slow corner. The flow's repair estimates slew from drive resistance and load alone, which misses
a weak gate's slow edge, and the routed output wires came out about 1.8 times its estimate. A buffer at each of the
44 signal pins, placed next to it, brought the worst input to 27% of its limit and the worst output to 10%
([DECISIONS.md](DECISIONS.md), 2026-11-07).

**The gaps in the text** (row 11) each ended as a sentence in the specification. `stop()` is the one read of a value
an earlier step of the same cycle wrote: a stop acting in the cycle an event fires must see the wait as finished,
and an RTL built from the earlier text would have left a flag set (ISA sections 3.2 and 3.6). In `thread8` only the
low 2 bits count, because the simulators disagreed on larger values (9.2). `pcfg` into open drain now clears the
pin's output enable and its shadow, so leaving open drain can never drive a stale value (5.3). And step 3 reads a
shift unit's flops as they were at the start of the cycle, so that a `txw` in the cycle the unit takes the buffer
still waits (3.2).

## 6. Techniques worth reusing

### 6.1 A simulator compiled from the specification

**What.** Write the normative behaviour as code blocks in a small notation inside the specification, and turn those
blocks into an executable simulator by mechanical translation. The document is then tested, not only read.

**How.**
1. Give every piece of state a name and a table, including state only the hardware needs (ISA section 2).
2. Write each behaviour as a function block in a restricted notation: Python expressions on unbounded integers, `:=`,
   no implicit blocks (ISA section 6.1). Keep the instruction table as rows with fixed columns between markers.
3. Translate each block by renaming state to the simulator's fields, and hand-write only what the text leaves as
   prose and tables: here, the step order, the pad equations, the reset values, the mailbox and the byte
   framing of the host link.
4. Write at least one more simulator by hand, compare them on every cycle, and fix every difference in the text.
5. Seed bugs and confirm that the comparison catches them.

**What it gave.** A specification that was run before it was implemented, a decoder generated from the same table
the assembler and the simulators read, and gaps found while they were cheap (section 5, row 11). The shift unit used the
same method: a model compiled from section 5.9 was the reference for `src/pe_shift.sv`, flop by flop.

### 6.2 Lockstep on hidden state

**What.** Run the RTL and a reference model on the same inputs and compare their internal state after every cycle,
not only their outputs.

**Why.** A fault that changes internal state without reaching a pin in the test's window passes a pin-level test,
"such as a read taken one pipeline stage early" ([ARCHITECTURE.md](ARCHITECTURE.md)). Against one list of bugs
planted in the core, the pin-level tests caught 50 of 81, and the lockstep caught 79 of the 80 that still apply
after the shift units were added ([STATUS.md](STATUS.md)).

**How.**
1. Name state the same way on both sides. The specification names every flop, and every RTL flop ends in `_q`, so a
   Verilator config file (`verif/public.vlt`) makes them readable, and a small C++ shim (`verif/shim.cpp`) hands them
   to Python by name through `ctypes`.
2. Put the RTL behind the reference model's interface (`verif/rtl_chip.py`), so the same bench drives either.
3. Where the RTL holds state in another form, compare a function of the reference's state. The RTL keeps two
   window points per unit in flops of their own (ISA section 5.9.6, implementation note); the bench compares them
   with *p* − *p*/4 and *p* − *p*/2 computed from the settings.
4. Where the specification allows freedom, check the freedom. The simulator serves a host command whole in its own
   cycle, while the RTL serves an RDREG 2 to 5 cycles later and a memory access up to 4 cycles later (ISA section 10,
   undefined 6). The bench compares at the RTL's cycle and checks that cycle against the window section 9 allows.
5. Print the first difference with the command that reruns only that image:

```
FAIL image 5: cycle 1167: SEL[10]: sim.py 2, RTL 0
    rerun: verif/lockstep.py --gen chips --first 5 --images 1 --cycles 6000 --depths 512 --host full
```

### 6.3 Independent decoders as oracles, on RTL waveforms

**What.** Check a program's bus with decoders written by other people from the protocol documents, instead of the
decoder written beside the firmware.

**How.**
1. Record what a logic analyzer on the board would see: the 24 lines, with each `uio` line as the wired-AND of the
   chip's pad, the device models' pulls and the pull-ups.
2. Write a VCD at two ticks per 20 ns cycle, so sigrok samples at 100 MHz.
3. Decode with `sigrok-cli` and a decoder stack whose options come only from the protocol and the scenario's rate,
   never from the program.
4. Compare the decoded payload with the stimulus: the words the host posted, the replies a device model was given.
   Any error annotation fails a good run; a planted fault must show in its place.
5. Run the same scenario on the RTL, and require its record to equal the simulator's on every line of every cycle.
6. List each place where the decoder reads the standard differently, and accept a difference only in that exact
   form. 22 decodes are known differences of this kind, each listed with its reason in
   [programs/sigrok/README.md](../programs/sigrok/README.md).

**What it gave.** Three findings the benches had missed (section 5, rows 1, 2 and 4), on 55 of 69 programs. Where
no decoder exists, as for 10BASE-T, the same idea works with an outside packet library (section 3.5).

### 6.4 Planted bugs measure each checker

**What.** For every checker, plant small edits in a copy of the design, one at a time, and count what it catches.
The count is published with the checker, and every miss is explained.

**How it was done here.** I measured every checker this way, and each count is published: the lockstep's bugs by
set in [COVERAGE.md](COVERAGE.md), 129 in all; the formal suite's 33, the equivalence check's 12 netlist bugs and
sigrok's 12 broken programs one by one with the check that caught each;
the outside parsers' 4 misreadings shared by a program and its checker; the benches' and the host library's in
[STATUS.md](STATUS.md) and section 3's table; and the bypass demo's 5 in its bench. A miss is either shown equivalent
within the specification (the lockstep's 3) or recorded as a known gap (the CAN sample point). An independent
re-check (section 7) then planted bugs of its own after each piece of work, none of them from the first list. Each
one that passed at first and changed something observable showed a case no test covered, and led to a new test that
catches it (section 7).

**What it gave.** A number for how much each checker can be trusted, and the clearest argument for the lockstep
(section 6.2).

### 6.5 Coverage holes closed by proof

**What.** Sort every coverage point that was never hit into one of three kinds, and close each kind its own way.

1. **Unreachable by construction.** The `default` arm of a case over a 2-bit field whose four values all have arms,
   and 27 points behind eight build options that are all 0 in this chip.
2. **Unreachable, proved.** One arm holds the send half's run-length counter at 7. A run that reaches 7 always has
   its stuff bit next, so the counter never meets an eighth equal bit. `verif/unreachable/tx_rl.sby` proves this by
   k-induction at depth 12, with a cover trace that reaches a run length of 7.
3. **Reachable but not stimulated.** These get new stimulus. Seven line and branch points were in this group, among
   them the RXIC counter saturating, which takes 65,535 cycles without an edge; a directed program now reaches it.

The 8 functional points left are argued the same way, from the code of section 5.9: each is a change of state in one
cycle that the code cannot make ([COVERAGE.md](COVERAGE.md) section 4.3).

### 6.6 Repair that sees the routes

**The problem.** With the four shift units, the flow's default synthesis script (`DELAY 4`) needed about 565,000 µm² of
cells, over the area budget, and the area script `AREA 0` about 430,000. `AREA 0` maps every driver at the smallest
size, and leaves the buffering to the repair steps after placement. Those steps estimate each wire's load from its
placement, and for long nets between the core and the units the routed load came out 2 to 3.5 times that estimate:
routes detour on the one horizontal signal layer, and the estimate has no coupling. Many failing drivers have no
larger size, so only a repeater helps ([DECISIONS.md](DECISIONS.md), 2026-11-11).

**What fixed it.** The flow's settings alone; the RTL stayed as tested. Eight local builds narrowed it down,
each replayed step by step to see why it failed:

1. Repair after placement to 60% of each limit, with a 300 µm wire length limit.
2. A global-router layer derate of 20%, not 30%, with the clock tree kept off Metal2 (`RT_CLOCK_MIN_LAYER` Metal3):
   at 30% nets crossing to the units went round on Metal4, three to four times their length; with the final
   decoder's denser layout, 25% let the last global route send a few nets round past the slew limit; and 20% had left
   Metal2 shorts only where the clock tree's trunks ran on Metal2.
3. A second repair after global routing, `RUN_POST_GRT_DESIGN_REPAIR`, **with buffering allowed**. With its wire
   length limit at 0 this step only resizes cells, and the failing drivers have no larger size. With a limit of 300
   µm it measures wires along their global routes, finds about 600 nets whose routes detour past 300 µm although
   placement repair had already split every net its estimate put over 300 µm, and splits them.

**Result.** Of the first eight builds two passed every enforced check, and the one kept then had no pin within 30%
of its slew limit. The final decoder's layout is denser, and the two settings of item 2 make it pass every enforced
check too, with thinner margins ([STATUS.md](STATUS.md); [`src/config.json`](../src/config.json), where each setting
carries its reason).

### 6.7 A flexibility trial drawn after the freeze

**What.** A chip meant to learn new protocols should be tested on protocols I did not choose. So I fixed the pool
before the hardware froze, in [`flex/`](../flex/README.md), and left the choice to a public random number that
nobody can know in advance.

**How.**
1. The pool: all 131 decoders of libsigrokdecode at commit `71f4514`, each marked in or out by eight published
   rules, none of which asks whether this chip can do the protocol. 21 are in: 25 when I published it on
   2026-10-31, and four left on 2026-11-27 by its rule 5, because testing the shift units had produced their
   firmware (I2S, TDM audio, SD cards in SD mode, XY2-100). An independent re-check (section 7) classified the
   pin-level decoders again without seeing the first list; each difference was settled, and
   [`flex/decoders.csv`](../flex/decoders.csv) gives every decoder's reason.
2. The tag `hw-freeze`, pushed on 2026-12-02.
3. drand quicknet round 34486475, published at 2026-12-03 01:53:09 UTC. The round named first, 34619812 of 2026-12-07,
   went with a freeze planned for 2026-12-06; the hardware froze earlier, and a public commit made after the tag
   moved the draw to round 34486475 before it existed, so the tag still came first. `flex/draw.py` ranks each
   pool name by the SHA-256 of `<randomness>:<name>` and takes the first 3. Anyone can repeat it; with 64 zeros
   it prints `dali`, `ir_rc5` and `dsi`.
4. Firmware for the 3, on the frozen hardware, from public documents only, with the hours logged. An RTL fix after
   the freeze goes in its own pull request and is listed with the results. Every result is published, "can't be
   done" included.
5. Each result is judged by rules I fixed and published before the draw:
   [How a result is judged](../flex/README.md#how-a-result-is-judged). The decoder is the protocol's own in
   libsigrokdecode's tree at the pool's commit, reading the chip's pins as `programs/sigrok/` records them. A pass
   needs all of these, in simulation and on the frozen RTL, with the two pin records equal on every cycle:
   - firmware in a real role of the protocol, with a partner model written from the public documents where the role
     has one;
   - the decoder reads the whole trace without an exception;
   - no annotation reports an error or a warning;
   - the decoded content equals what a script written before the run computes from the protocol's documents,
     checksums and parities included, never taken from the chip's own output.

   The conditions a protocol may rely on, such as a decoder option, a quiet lead before the first frame or legal
   traffic its decoder fails on, are listed in advance, and nothing else is excused. Timing is judged only as far as
   each decoder judges it.
6. Beside the rules, [flex/PREDICTIONS.md](../flex/PREDICTIONS.md) gives, for each of the 21, the role I would take,
   the riskiest part and my estimate of the chance that it passes, written before the draw. They rest on the
   protocols' public documents, each decoder's code, public captures of real devices, and records written straight
   from the documents for 15 of the decoders and run through the rules as written and with planted faults; for 12
   of them the records' timing was also varied. Each result is published next to its prediction.

**Result.** The round came out at 01:53:09 UTC on 2026-12-03 and drew DSI, DALI and S/PDIF. Firmware for all
three was written that day on the frozen hardware, from each protocol's public documents, with a checker written from
those documents before any of its firmware, and the hours logged. All three pass the published judge on the simulator
and on the frozen RTL, and none needed a change to the RTL ([flex/RESULTS.md](../flex/RESULTS.md); the statements,
pin records and verdicts are in [`flex/results/`](../flex/results)):

| Protocol | Role and rate | Program | My estimate | `judge.py` |
|---|---|---|---|---|
| DSI | Control unit, 600 bit/s, by Tridonic's DSI specification V2.0 | `extra/dsi_ctl.s`, 23 words, firmware alone | 0.90 | PASS, 24 content items |
| DALI | Control device through an isolated transceiver, 1200 bit/s, by Microchip AN1465 | `extra/dali.s`, 64 words, firmware alone | 0.95 | PASS, 73 content items |
| S/PDIF | Transmitter, 24-bit stereo at 22.05 kHz, and at 32, 44.1 and 48 kHz | `advanced/spdif_tx.s`, 138 words, on a shift unit | 0.88 | PASS, 386 content items |

The riskiest point I had named for each went this way. DSI's public descriptions disagree on its frame, but Tridonic's
own specification turned out to be public, and it agrees with the decoder and with a real controller's capture. DALI's
decoder does lose a first frame that starts within 0.6 ms of the record, and the program waits 26 Te (10.8 ms) of idle
bus before its first frame. S/PDIF's feeding thread needs about 74 of its 283 instruction slots in each subframe, and
the program keeps up to 56 kHz.

The judge sees less than the benches do. The DSI and S/PDIF decoders judge neither DSI's bit times and stop bits nor
S/PDIF's rate, so the checkers carry those limits, and the programs meet them. An independent check of each result
planted 43 bugs in the programs and their partner models; the benches caught 33 at first, and each of the other 10 led
to a new bench row, which catches it when it is planted again. Two findings are published with the results. S/PDIF's
edges sit on the 20 ns cycle grid, up to 0.028 unit intervals from the ideal at 22.05 kHz: over the 0.025 that EBU Tech
3250-E asks of a professional transmitter, and well inside what a receiver takes. And while looking up S/PDIF's
documents, its author consulted my unpublished notes on it from before the draw; every choice the program takes from
them is also in PREDICTIONS.md, published before the draw, but rule 4 asks for public documents only, so the deviation
is listed with the result.

**A first trial, on the document.** On 2026-10-31, firmware was written for three protocols the design had not been
written for: SWIM (the STM8's single-wire debug interface), AVR PDI (the XMEGA's programming interface) and the NES
gamepad, as console and as pad. It came from sections 1 to 11 of the specification, with an assembler and a simulator
to run it and each protocol's own manual, and nothing about the design beyond those sections. All three ran at their
real rates in simulation. On 2026-11-29 they were ported to today's instruction set, where two of the SWIM program's
labels had become instruction names. New benches judged them, with checkers written from each protocol's own document
before the port, and found defects that were fixed in firmware (section 5, row 19). They are in
[`programs/`](../programs/README.md) as `swim.s`, `avr_pdi.s`, `nes_console.s` and `nes_pad.s`, each also decoded
by sigrok, with the RTL's pins equal to the simulator's on every cycle of those runs. This is why the pool's rule 5
leaves those three protocols out.

## 7. How AI was used, and how its work was checked

I used AI coding assistants throughout the project, for code, tests, proofs and documentation.
[AI_USE.md](AI_USE.md) says how I ran the work with them and what they did, part by part.

I set the architecture's main choices and the scope: four threads in fixed rotation, one memory for code and data, a
general shift unit per thread for both directions, the 50 MHz clock, CRC and bit stuffing in hardware, and the move to
8 x 4 tiles.

I ran the work through one coordinating session, which split each job into stages, gave each stage to a separate
session with a written brief, re-checked the results before anything built on them, and brought me the main decisions,
each with a recommendation. The other design and build choices were the assistants' own; [DECISIONS.md](DECISIONS.md)
lists them with mine, each with its date and reason. Some of the turns that shaped the chip came from asking for
more than the assistants had planned: I made every protocol the competition names required, which led to the shift
units; I had 10BASE-T and USB tested end to end before the freeze rather than after, which found three shortfalls
against the standards in the hardware while the RTL could still change; and I chose to fix those in the hardware
rather than document them. The shift units got half-cycle timing from the cell library's latches: at a 50% clock it
puts 10BASE-T's transmit edges on the 50 ns grid, and it times every received edge to 10 ns. They also got a byte
end that takes USB's dribble bits. And with no hardware to try the chip on before the freeze, I asked for
everything else to be checked as rigorously as it could be, which brought the outside parsers and the clean-clone
rebuild.

The programs of section 6.7's first trial, for SWIM, AVR PDI and the NES gamepad, were first written on 2026-10-31
by a fresh assistant session that
had only sections 1 to 11 of the specification, a short README, an assembler and a simulator, the protocols' published
manuals and project notes that say no more about the design than section 1 does. A second session then tried to
refute that work: it confirmed that all three ran at their real rates in simulation and corrected some of the first
session's statements.

Every result was checked by machine, in three ways:

1. **Against independent references**: the simulators against each other, one compiled from the document; the RTL
   against `sim/sim.py` on every cycle, and against all three when the shift units were added; the programs against
   the protocol standards, through sigrok's decoders, outside packet libraries, `zlib` and the standards' published
   CRC check values; the netlist against the RTL; and the online build against a rebuild from a fresh clone.
2. **By planted bugs**, which measure each checker (section 6.4).
3. **By a second AI session**, which re-ran results and planted bugs of its own, none of them from the first list. It
   reproduced every proof, re-ran the lockstep with fresh seeds and the sigrok passes, checked the formal properties
   and the firmware fixes against the specification and the protocol documents, and classified the flexibility pool
   on its own. Some of the bugs planted after a piece of work passed at first, and [STATUS.md](STATUS.md) counts them
   for each piece. Each one that changed something observable showed a case no test sent and led to a new test,
   which now catches it: a USB endpoint check that ignored one bit of the endpoint number needed packets to
   endpoints 4 and 8, and a CAN node that restarted its hunt too late after an error flag needed a frame at the
   earliest start an error frame allows.

The second session is there so that a result does not rest on the word of the session that produced it. The limit
of the method is plain too: machine checks find what they compare, so a misreading that the specification, the
simulators and the RTL all share would pass them. The references this project did not write, sigrok's decoders, the
packet libraries, the standard libraries and the published check values, stand outside that loop.

## 8. Limits and what is next

What is not verified:

1. **Nothing has run on hardware.** All results are from simulation, formal tools and the physical flow. The host in
   `host/` has run in simulation and under MicroPython's unix port, not on a board, so two things wait for one:
   where the RP2350's SPI block samples MISO, which its datasheet doesn't say, and the clock's duty cycle at the
   chip's pad ([STATUS.md](STATUS.md)).
2. **The formal timing proofs** fix when a unit's outputs move and the first symbol's value; later symbol values are
   tested by the lockstep, not proved. The deepest cover traces ran on a reduced model and were not replayed on the
   chip.
3. **The bench of the CAN node in firmware (`can.s`) can't see a wrong sample point**: its transceiver model's
   longest loop delay is 22 cycles. The bench of the node on the shift units does.
4. **10BASE-T's receiver** loses frames to data-dependent jitter of the opposite sign beyond the bounds of ISA section
   7.3 (it takes up to 6 ns of it with random jitter making ±12.5 ns, IEEE 802.3 B.4.1's split for a short link), to
   steps of 21 ns or more and spikes, and to some frames whose 7 excess bits end in a 0; parts of what it decodes need
   a clock close to 50% duty (ISA sections 7.3 and 7.4). On the board, its transmitter needs an equalizing network for
   802.3's template, and its receiver a squelch that takes nothing under 300 mV peak as activity while the line is idle
   ([info.md](info.md); IEEE 802.3 14.3.1.3.2). `eth_arp.s` (ARP and ping) has no collision detection, link integrity
   test or jabber function, and uses 511 of the 512 words; its echo replies carry up to 57 data octets, with no IP
   options or reassembly. `eth_hd.s` has collision handling (CSMA/CD), the link integrity test and the jabber
   function, but no ICMP echo, and keeps frames of up to 64 octets. Its link test takes activity on the line only as
   a decoded 1, 0, 1 run, and it has no SQE Test (802.3 14.2.1.5), which checks the collision circuit between a
   station and an outside transceiver; a transceiver built into its station has no such circuit.
5. **The build's margins are thin**: utilization 59.2%, over the 58% target, hold +0.035 ns at the fast corner,
   +0.61 ns of setup from the half-cycle output latches to the pads, and detailed routing clean only at its 27th
   iteration of 30 ([STATUS.md](STATUS.md)).
6. **Small limits**: USB has endpoint 0 only and does nothing once a host has configured it; SPI target words framed
   by CS run to 3.57 MHz, a stream with CS held low runs to 8.33 MHz, where MISO has no setup left for the pads' own
   delay (6.25 MHz leaves 20 ns), and MISO isn't released while CS is high; the CAN node on the units keeps no error
   counters or error-passive state, sends no overload frames, doesn't check the end of frame's form and takes
   extended frames for errors; the SD host uses the 1-bit bus and only reads, with its clock up to 8.33 MHz; the LFSR
   starts only from all ones.
7. **Pad and board delays are outside the specification**, and I know of no SRAM macro of this kind built on this
   process yet.
8. **Builds with a `CUT_` option** of `pe_shift.sv` are not measured, and the 128-word latch-array memory the
   specification allows is not built.
9. **The flexibility trial's programs** have the limits [flex/RESULTS.md](../flex/RESULTS.md) lists: DSI's forward
   channel only, its back channel being analog; one DALI control device on its bus, with no collision detection,
   and the host sending twice each command that must come twice; S/PDIF from a looped 64-frame table, up to
   48 kHz, with its edges on the cycle grid. The judge judges timing only as far as each decoder does, so the
   protocols' timing rests on the benches' checkers.

What comes next:

1. **Submission** on 2027-01-13.

## Appendix: reproduce the results

| # | What | Command | Time |
|---|---|---|---|
| 1 | Install the pinned tools, run the program checks and RTL tests | `scripts/setup.sh` | about 65 min: a minute or two to install, then rows 5 and 8 |
| 2 | Run a program on the simulator | `python3 sim/example.py` | seconds |
| 3 | The three simulators side by side, every cycle | `python3 sim/compare.py --jobs 4` | about 90 s |
| 4 | The document's claims about itself | `python3 sim/claims.py` | 17 s |
| 5 | Every program bench | `python3 programs/check.py` | about 55 min, 4 cores |
| 6 | The bypass demo: its bench; its pin-level test | `python3 programs/check.py bypass`; `cd test && make -B COCOTB_TEST_FILTER=test_bypass_override` | 11 s; under 2 min |
| 7 | sigrok checks on the simulator; on the RTL too | `python3 programs/sigrok/check.py`; add `--rtl` | 509 s; 1,858 s |
| 8 | Pin-level tests at RTL; at gate level | `cd test && make`; `make GATES=yes` with a netlist, plus `LOCK_GATES=yes` for the lockstep test | about 7 min; 49 min at gate level |
| 9 | One lockstep run | `make -C verif JOBS=8`, then `python3 verif/lockstep.py --gen chips --images 200` | 10 s |
| 10 | Every lockstep run, coverage and reports | `verif/coverage.sh OUT` | 36 min for the lockstep runs and at least 163 min for the benches, with 4 threads ([COVERAGE.md](COVERAGE.md) section 1) |
| 11 | The proofs; the planted bugs | `formal/run.sh`; `formal/teeth.sh` | under 1 min for the proofs, about 50 min with covers |
| 12 | The netlist against the RTL | `FORMAL_NETLIST=<netlist> formal/run.sh chip.eqy`, with `PDK_ROOT` set | two to four minutes, 3 or 4 jobs |
| 13 | The flexibility draw | `python3 flex/draw.py <randomness>` | seconds |
| 14 | A local chip build | `scripts/setup.sh --harden`, then the TT flow from a shell with `~/ttsetup/env.sh` | 51.5 min from a fresh clone with 8 threads; the same flow takes 2 h 38 min to 3 h 44 min on GitHub's runner ([STATUS.md](STATUS.md)) |
| 15 | The demo board's host library | `python3 host/test_host.py` | seconds |
| 16 | The outside parsers, on the simulator; on the RTL too | `python3 -m pip install --require-hashes --no-deps --only-binary :all: -r programs/parsers/requirements.txt`, then `python3 programs/parsers/check.py`; add `--rtl` | about a minute; under 2 min |
| 17 | The flexibility trial's verdicts, from the published records | `python3 flex/judge.py dsi flex/results/dsi/statement.json --vcd sim=flex/results/dsi/sim.vcd --vcd rtl=flex/results/dsi/rtl.vcd`, and the same for `dali` and `spdif` ([flex/RESULTS.md](../flex/RESULTS.md)) | seconds to a minute each |

Every command above runs on open-source tools, among them Python 3, cocotb, Icarus Verilog, Verilator, sigrok-cli,
Yosys, SymbiYosys, EQY, bitwuzla, LibreLane, OpenROAD and KLayout.
