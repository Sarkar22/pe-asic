# Predictions, made before the draw

Written on 2026-11-29, before the draw's random value existed (drand round 34486475, named on 2026-12-02 in place of round 34619812), for all 21 protocols in the pool. For each: whether we
expect the frozen hardware to carry it, our estimate of the chance that it passes by the rules in
[README.md](README.md#how-a-result-is-judged), the role we would take, what it needs, the riskiest part, and the
conditions the judging allows it.

We wrote no firmware for any of them (rule 5). The predictions come from the protocols' public documents, each
decoder's own code at libsigrokdecode `71f4514`, public captures of real devices from
[sigrok-dumps](https://github.com/sigrokproject/sigrok-dumps), records we wrote straight from the documents for 15 of
the decoders and ran through the judging script as written and with planted faults or changed timing, and the
[ISA](../docs/ISA.md). The estimates are our judgement, not measured odds. They average 0.91, so if they are right,
all three drawn protocols pass about three times in four. After the draw, each result is published next to its
prediction here.

**We expect all 21 to be feasible on the hardware as it will freeze, with no change to it.** In every case the
riskiest part is the decoder or the firmware's work, not something the chip lacks.

| Protocol | Our estimate | Role | Riskiest part |
|---|---|---|---|
| [maple_bus](#maple_bus) | 0.85 | host, with a Dreamcast controller | receiving a real peripheral's fastest bits, about 350 ns each |
| [spdif](#spdif) | 0.88 | transmitter at 22.05 kHz | keeping the send half fed for the whole stream |
| [mcs48](#mcs48) | 0.95 | bus master reading a ROM | the 5 V bus's translator takes the last free output |
| [ieee488](#ieee488) | 0.93 | device or controller, serial (IEC) form | the handshake order the decoder expects |
| [sda2506](#sda2506) | 0.85 | controller | the decode rate: judged at 500 kHz |
| [sle44xx](#sle44xx) | 0.92 | reader | moving I/O only while CLK is low |
| [qi](#qi) | 0.90 | power receiver | the decoder fails on packets 0x06 and 0x81 |
| [em4100](#em4100) | 0.95 | tag emulator | the decoder's polarity and its lock on the first frame |
| [em4305](#em4305) | 0.87 | reader writing to the tag | the decoder's narrow windows, and no runs of 9 ones |
| [t55xx](#t55xx) | 0.90 | writer | the write gap: the decoder needs more than 20 RF, the ATA5577C allows 20 at most |
| [am230x](#am230x) | 0.95 | host, or the sensor | the decoder resets silently outside its windows |
| [wiegand](#wiegand) | 0.95 | sender, a card reader's output | idle levels from the first sample |
| [pjdl](#pjdl) | 0.90 | PJON node, mode 1 | the decoder's windows |
| [sae_j1850_vpw](#sae_j1850_vpw) | 0.85 | node, such as a scan tool | the decoder fails on some legal frames |
| [dali](#dali) | 0.95 | control device | the decoder's start rule |
| [dsi](#dsi) | 0.90 | controller | framing: public descriptions disagree |
| [dcf77](#dcf77) | 0.90 | time-code source | the trace: a judged minute is 3.0 x 10^9 cycles |
| [ir_rc5](#ir_rc5) | 0.93 | transmitter | judged on the envelope pin, not the carrier |
| [ir_rc6](#ir_rc6) | 0.92 | transmitter, mode 0 | the decoder prints only after a quiet time |
| [ir_sirc](#ir_sirc) | 0.95 | transmitter | polarity and the lead before the first word |
| [rc_encode](#rc_encode) | 0.93 | encoder, as a PT2262 | alignment: the first edge must be A0 |

## Conditions

Every decoder runs with its default options, except where this table names one; where it leaves an option to the
board, the firmware states its choice before the judged run. These are the only allowances. A trace that fails its
decoder for any other reason fails the protocol, even where the decoder is the one at fault.

| Protocol | Decoder options, judged pin | Trace | Traffic the firmware avoids |
|---|---|---|---|
| maple_bus | - | - | - |
| spdif | - | starts from idle at a block start (B preamble); compared from the second subframe sent to the one before the last | - |
| mcs48 | - | - | - |
| ieee488 | the serial (IEC) channels | - | - |
| sda2506 | - | decoded at 500 kHz (`-I vcd:downsample=200`); D steady from 2 µs before each CLK rise | - |
| sle44xx | - | - | - |
| qi | - | - | packets 0x06 and 0x81 |
| em4100 | `polarity` to match the board's modulator, stated with the firmware | at least two frames | - |
| em4305 | the judged pin carries the carrier | carrier on for more than 300 RF before the first field stop and after each command | commands with 9 or more 1 bits in a row |
| t55xx | the judged pin carries the carrier | carrier on for more than 64 RF before the start gap and after the last write gap | - |
| am230x | - | - | - |
| wiegand | `bitwidth_ms` above the pulse interval, start to start, stated with the firmware | lines idle high from the first sample; an idle of at least `bitwidth_ms` after a frame | - |
| pjdl | `mode` 1 (the default) | - | - |
| sae_j1850_vpw | the judged pin active high | - | frames of 4 bytes or fewer, a 4th byte of 0x01, in-frame responses |
| dali | `polarity` to match the transceiver, stated with the firmware | an idle lead of at least 1 ms | - |
| dsi | `polarity` active-high (the default) | first edge at least 3 ms after the first sample | - |
| dcf77 | - | low for about 2 s before second 0's mark; a minute is 60.2 s | a leap-second minute |
| ir_rc5 | the envelope pin, the carrier not judged; `polarity` active-high | - | - |
| ir_rc6 | the envelope pin, the carrier not judged | runs on at least 12t (5.3 ms) after the last edge; frames at least 15t (6.7 ms) apart, end to leader | - |
| ir_sirc | the envelope pin, the carrier not judged | with active-low on a pin that starts low, first word at least 1 ms after idle | - |
| rc_encode | `linecoding` SC52x2/HX22x2 (the default) | line idles low; each word starts with A0 and ends with the sync | - |

The traffic in the last column is legal in the protocol and optional for the role; each decoder fails on it, as its
section below says.

## Each protocol

### maple_bus

**Feasible**, our estimate 0.85.

**Role:** the host (console side) with a Dreamcast controller. The decoder reads both directions.

**Lines:** SDCKA and SDCKB on two bidirectional pins, push-pull while sending and released for the reply (ISA 5.2 to 5.4), at 3.3 V.

Sending is at the host's own pace. In the public capture sigrok-dumps maple_bus/bus_enumeration.sr, a controller, a memory card and a rumble pack all answer a host whose bits are 7.7 to 15.5 µs long.

Receiving is the hard part. In that capture:

- the controller's data bits are 700 to 750 ns, but its checksum byte comes at about 350 ns a bit, with the other line moving 50 ns after each clock fall;
- the memory card sends 450 to 500 ns bits.

350 ns is 17.5 cycles at 50 MHz, or 4.4 instruction slots of one thread (ISA 3.1), and firmware waits need about 3 slots a bit.

Two shift units with an outside clock take every bit in hardware: each samples one line at the other line's falling edges (ISA 5.9.6, RKIND 2). A 50 ns data hold is enough for the input synchroniser (ISA 5.7).

The decoder files 'Frame error' under its source-address class, so a check must search the annotation text. Checksum and size errors are reported normally.

### spdif

**Feasible**, our estimate 0.88.

**Role:** transmitter at 22.05 kHz, 1.4112 Mbit/s. The TI DIX4192 receiver's PLL locks from 20 kHz (data sheet SBFS031F).

A half bit is 17.715 cycles at 50 MHz: TPER 17 with TFRAC 183 (ISA 5.9.3).

One shift unit sends one unit bit per half bit with toggle coding (SYMS 0, TGLA 1). Data bits and the B, M and W preambles, which break biphase mark on purpose, are then all toggle patterns. A unit in biphase-mark mode can't make the preambles (ISA 5.9.3).

The parity bit's second half can be the CRC register's append at width 1 (ISA 5.9.7, Parity).

The decoder spends the first subframe finding its pulse widths and decodes each bit at the next edge, so a result is compared from the second subframe sent to the one before the last.

The feeding thread has about 283 instruction slots per subframe against an estimated 60 to 155 needed. It must never fall behind, because an underrun ends the send (ISA 5.9.5).

THALF is not needed.

Start the stream from idle at a block start (B preamble). The decoder syncs on the first three distinct pulse widths, and a sync that ends on a B preamble's first pulse prints one 'Unknown Preamble'.

The decoder checks neither parity nor channel status.

### mcs48

**Feasible**, our estimate 0.95.

**Role:** bus master, the CPU side of the external program-memory interface, reading a ROM.

**Pins:** ALE, /PSEN and A8-A11 on 6 of the 7 outputs, and D0-D7 on the 8 bidirectional pins (ISA 5.1, 5.3). A 5 V bus needs a translator, whose direction takes the 7th output (allowed by the trial's rule 7).

The master sets all timing. Intel's 8048-family data sheet asks for ALE of at least 400 ns and /PSEN of at least 700 ns at 6 MHz, which are 20 and 35 cycles.

The decoder takes the address at ALE's falling edge and the data at /PSEN's rising edge, so the memory or its model must hold D past /PSEN's rise. It reports no errors, so a pass compares the address:data pairs with the ROM.

As the ROM of a real 8039 the chip would be tight and limited to 2 KB. A public HP 3478A capture shows 250 ns from ALE's fall to /PSEN's fall and 2.5 µs cycles.

### ieee488

**Feasible**, our estimate 0.93.

**Role:** a device or the controller on the 3-line Commodore serial (IEC) form.

ATN, CLK and DATA sit on bidirectional pins in open drain (ISA 5.2, 5.3), with a 5 V open-collector interface on the board.

Timing is tens of microseconds to milliseconds: 60 µs bit holds, a 200 µs EOI delay and 1 ms acknowledge windows (pagetable.com, Commodore Peripheral Bus part 4). The chip's untimed reaction is 9 to 12 cycles (ISA 7.3).

The decoder's serial mode decodes a public capture of a real CBM 1571 drive (sigrok-dumps gpib/serial/cbm1571) with no warning. Its only warnings are for ATN bytes 0x00-0x1F, which IEC doesn't use, and for parity when that option is on.

**Riskiest:** the handshake sequence (EOI, the TALK turnaround) as the decoder's state machine expects it.

### sda2506

**Feasible**, our estimate 0.85.

**Role:** the controller (microcontroller side).

**Pins:** CLK and CE on outputs, and D on a bidirectional pin in open drain with a pull-up. The part's inputs need 2.4 V (Siemens SDA 2506-5 data sheet, 06.94, p. 21), so 3.3 V drive works.

Timing is clock high 2.5 to 60 µs, clock low at least 5 µs, and writes of 10 to 20 ms: thousands of cycles and more.

The decoder takes each read bit int(2.5 x 10^6 / samplerate) samples after the clock's fall. At 100 MHz that is 0 samples, before the EEPROM moves D (tDD 2.5 µs).

A public capture of a real radio reading this EEPROM (sigrok-dumps nonstandard_eeproms/siemens_sda2506) decodes 37 56 13 81 at its own 500 kHz. Rescaled to 100 MHz, it decodes 3F 2C 03 01 with no error. Downsampled to 1 MHz or 500 kHz, it decodes right again.

So reads are judged on the 100 MHz record downsampled to 500 kHz. Writes and erases decode at any rate.

There the decoder reads D at the clock's next rise or 10 µs after its fall, whichever comes first, so any clock low of the part's 5 µs or more reads after tDD. The controller keeps D steady from 2 µs (one sample) before each clock rise, so the downsampled record keeps the order of its own edges.

### sle44xx

**Feasible**, our estimate 0.92.

**Role:** the reader (interface device).

**Pins:** RST and CLK on outputs, and I/O on a bidirectional pin in open drain. The SLE 4442 runs at 5 V with VIH 3.5 V, so a translator sits between (the trial's rule 7).

**Timing:** CLK up to 50 kHz, with high and low phases of at least 9 µs (Siemens SLE 4432/4442 data sheet, 3.2.4).

The decoder needs libsigrokdecode 71f4514's tree; it isn't in 0.5.3. It samples I/O at CLK's rising edge while RST is low, and takes I/O moving while CLK is high as START or STOP. So the reader moves I/O only while CLK is low, except for those two.

The decoder reports no errors, so a pass compares the ATR, command and data bytes.

The decoder decodes the public SLE4442 captures in sigrok-dumps.

### qi

**Feasible**, our estimate 0.90.

**Role:** power receiver sending packets by load modulation.

One shift unit sends biphase mark (SYMS 1, TGLA 1, codes 1 then b, ISA 5.9.3) at TPER 12,500 cycles: exactly 2 kbit/s, against 2 kHz plus or minus 4% (Qi v1.3 Communications Physical Layer 2.2).

Bytes are a start bit, 8 data bits LSB first, odd parity and a stop bit, after a preamble of 11 to 25 ones. The parity can come from the CRC register at width 1 (ISA 5.9.7).

**Riskiest:** the decoder raises an exception on Power Control Hold-off (0x06) and Extended Identification (0x81) packets. Both are optional in the Qi v1.3 Communications Protocol, so the firmware sends neither. A wrong checksum shows as 'Checksum error' in the decoder's 'packet-checksum-ok' class, so a check reads the texts.

The decoder decodes a public receiver capture (sigrok-dumps qi/gpmq8005a-nexus5) with every checksum OK.

### em4100

**Feasible**, our estimate 0.95.

**Role:** tag emulator. The decoder reads the tag's Manchester baseband, the modulation-control output.

RF/64 at 125 kHz is 512 µs a bit, a half bit of 12,800 cycles, within the send half's 16-bit TPER (ISA 5.9.3, 5.9.5).

The 64-bit frame repeats: a 9-one header, 10 rows with even parity, 4 column parities and a stop bit.

The decoder classes intervals as short or long at 0.75 bit, a ±25% window, and prints a Tag only when every parity passes.

**Riskiest:** its polarity option must match the board's modulator, and the first frame may be lost while it locks, so the trace carries at least two frames.

On records we wrote from the data sheet, its Fig. 6 modulation control line (a 1 low, then high) decodes with active-low, and two frames give one Tag; with the default polarity the decoder prints bits only, with no error. A data bit that disagrees with its parities, or a wrong parity bit, prints 'Row parity: ERROR' or 'Column parity N: ERROR' and no Tag; a wrong ID with its parities right prints its Tag, so a pass compares the ID. The bit periods we tried from 56 to 96 RF decode without a warning.

### em4305

**Feasible**, our estimate 0.87.

**Role:** reader writing to the tag (Login, Write Word).

The judged line must carry the 125 kHz carrier itself. The decoder measures only intervals between edges, so a steady modulation-control level decodes nothing.

The carrier is 400 cycles a period, made by the send half (return-to-zero code at TPER 200) or by timed edges (ISA 5.9.3, 7.3).

The EM4205/4305 data sheet (rev B 07/07, reader-to-tag recommendations) proposes a 0 as 18 RF on then a 14 RF field stop, with stops up to 23 RF for robustness. Timing that passes the decoder and follows it:

- a first field stop of 55 RF;
- each 0 as 18 RF on and 15 to 23 RF off;
- each 1 as 32 RF on.

Proxmark3's EM4x05 writer does this, with 23 off and 18 on. The data sheet's 14 RF stop loses every 0 that follows a 1 in this decoder.

**Riskiest:** the decoder ends write mode after 300 RF of carrier with no gap. A command with 9 or more 1 bits in a row is cut, so judged commands keep runs of ones to 8, and the carrier stays on more than 300 RF after the command. The count also runs from the trace's first sample: the line is low at reset, so the carrier's first edge looks like a first field stop, and the carrier runs more than 300 RF before the first command's field stop (on our records, 310 RF decoded and 299 decoded nothing).

Errors ('Row parity failed', 'Column parity failed', 'Stop bit error') share a class with OK results, so a check searches the texts: a bad row parity alone prints its text with every field right. A 0 with 24 RF on instead of 18 decodes without a warning.

### t55xx

**Feasible**, our estimate 0.90.

**Role:** writer (standard write, 38 bits, or password write, 70 bits).

The judged line carries the 125 kHz carrier, as for the EM4305.

Timing inside both the decoder's defaults and the parts' data sheets:

- a start gap of 30 RF;
- write gaps of 20 RF, the ATA5577C's maximum (Microchip DS70005357B Table 4-4; the T5557 allows 8 to 30);
- a 0 as 24 RF and a 1 as 56 RF of carrier, the ATA5577C's nominal values.

The decoder measures a 20 RF gap as 20.5 and needs more than 20. So Proxmark3's generic timing (start 31, gap 20, 0 = 18, 1 = 50) passes, and its RDV4 timing (gap 17) doesn't; nor does the ATA5577C's typical gap of 10.

The decoder also counts 64 RF of carrier from the trace's first sample, and prints the fields only after 64 RF of carrier with no gap. So the carrier runs more than 64 RF before the start gap and after the last write gap (on our records, 70 RF decoded and 50 decoded nothing). Write gaps of 25 RF and a start gap of 60 RF, outside the ATA5577C's limits, decode without a warning.

The decoder reports no errors, so a pass compares the opcode, data and address fields.

### am230x

**Feasible**, our estimate 0.95.

**Role:** host reading an AM2302, or the sensor itself.

One bidirectional pin in open drain with a pull-up, at 3.3 V (the AM2302 runs from 3.3 to 5.5 V).

All decoder windows are tens of microseconds. Nominal timing keeps at least 5 µs of margin: start low at least 1 ms, response 80 and 80 µs, bit low 50 µs, bit high 26 to 28 or 70 µs (AM2302 data sheet).

**Riskiest:** the decoder resets silently on any duration outside a window and reports only the checksum, as 'Checksum: not OK' in its ordinary checksum class when it fails, so a pass compares the humidity and temperature values and needs its checksum result. Its windows also take timing outside the data sheet without a warning, such as a 0 held high for 33 µs or a host start low of 0.8 ms.

### wiegand

**Feasible**, our estimate 0.95.

**Role:** sender (a card reader's output).

D0 and D1 sit on bidirectional pins in open drain, released at reset (ISA 5.3, 8), so the lines idle high from the trace's first sample. Output pins reset low, which the decoder would read as both lines active ('invalid').

Pulses are 50 µs long and 2 ms apart. SIA's interface allows pulses of 20 to 100 µs and intervals of 200 µs to 20 ms, as vendors' documents quote it. The decoder's `bitwidth_ms` option must exceed the interval from one pulse's start to the next, and the lines stay idle at least that long after the frame: with the default 4 ms, pulses 5 ms apart split into one-bit frames, with no error.

A pass compares the bit string, parities included, as the script computes them from the format: the decoder checks neither parity. A 150 µs pulse decodes without a warning.

### pjdl

**Feasible**, our estimate 0.90.

**Role:** a PJON node in PJDL mode 1, sending a frame and taking the synchronous acknowledge, or answering one. PJDL v4.1 mode 1: data 44 µs, pad 116 µs.

One bidirectional pin, driven while sending and released while listening, on the bus's pull-down.

The responder's pad must follow the transmitter's last short high at once; a pre-armed reaction is 3 cycles (ISA 5.7). The response is an additional sync pad and then the byte with its own (PJDL v4.1, synchronous response); without the extra pad the decoder drops the response byte, with no error.

**Riskiest:** the decoder's windows. Mode 3 can't be decoded, because a run of three ones falls in its pad window. The decoder prints no errors and checks no CRC, so a pass compares the frame bytes, with PJON's CRC as the script computes it. Data bits of 50 µs, or pads of 100 or 130 µs, against 44 and 116, lose the frame with no error.

### sae_j1850_vpw

**Feasible**, our estimate 0.85.

**Role:** a node such as a scan tool, with TX and RX through a transceiver. The judged pin is active high: the decoder takes the SOF as a high pulse of 164 to 245 µs.

Symbols are 64 and 128 µs (3,200 and 6,400 cycles), and the SOF is 200 µs. The CRC-8 with polynomial x^8+x^4+x^3+x^2+1 is available in the CRC register (ISA 5.9.7).

**Riskiest:** the decoder:

- raises an exception on any frame whose 4th byte is 0x01 (a TypeError when data follows, a NameError when not), such as SAE J1979 service 01 requests;
- warns 'Short data phase' on frames of 4 bytes or fewer;
- reads an in-frame response as 'Unknown condition'.

So the judged traffic has frames of at least 5 bytes, no 4th byte of 0x01 and no in-frame response.

The decoder checks no CRC, so a pass compares the bytes with the CRC the script computes. Short symbols of 90 µs and an SOF of 170 µs, outside SAE J1850's transmit limits, decode without a warning.

### dali

**Feasible**, our estimate 0.95.

**Role:** control device sending 16-bit forward frames and reading 8-bit backward frames, with TX and RX through a DALI transceiver.

Te is 416.67 µs, or 20,833 cycles (Microchip AN1465).

The decoder reports no errors and decodes only 16-bit forward and 8-bit backward frames, so a pass compares the fields.

With the active-high polarity option it loses a first frame that starts within 1.5 Te (625 µs) of the trace's first sample, so the trace has an idle lead of at least 1 ms.

### dsi

**Feasible**, our estimate 0.90.

**Role:** controller sending level frames on a line driver.

Symbols are 833 µs (600 bit/s), or 41,667 cycles.

Framing as the decoder and a real controller (sigrok-dumps dsi/rako_wda-600_dsi) use it: idle low, a start bit of low then high, 8 data bits MSB first with 1 as high then low, then at least 2 low symbols. A frame built to one public description fails the decoder: one low start symbol, as in Lutron EP1108346B1.

With the decoder's default polarity, the first frame's first edge comes at least 2.1 ms after the trace's first sample (say 3 ms).

No errors are reported, so a pass compares the level byte. Symbols 20% short to 25% long decode without a warning.

### dcf77

**Feasible**, our estimate 0.90.

**Role:** time-code source, the demodulated time-mark output: high for 100 or 200 ms at each second but the 59th (PTB's DCF77 time-code description).

A second is 5 x 10^7 cycles, made by loops of ticks with no error (ISA 3.5, 7.3).

**Riskiest:** the trace. The decoder numbers bits only after a 1.6 to 2.4 s rise-to-rise gap counted from its first sample, so the line starts low for about 2 s before second 0's mark. A judged minute is then 60.2 s: 3.0 x 10^9 cycles at 50 MHz, about 10 hours of RTL simulation.

Avoid a leap-second minute.

Parity results print as 'INVALID!' in field classes, so a check reads the texts. Marks for a 0 held 150 ms, against PTB's 0.1 s, decode without a warning.

### ir_rc5

**Feasible**, our estimate 0.93.

**Role:** transmitter (remote).

The decoder has no carrier option, so it is judged on the unmodulated envelope pin, as the Philips SAA3010's DATA output. The 36 kHz carrier for the LED goes on a second pin (timed edges or one unit's two outputs, ISA 5.9.3) and isn't judged: the SAA3010 data sheet gives its duty factor as 25% in one place and 50% in another, with no frequency tolerance, so a carrier check would rest on numbers of our own.

A half bit is 888.9 µs, or 44,444 cycles.

Use the active-high polarity option on a pin that idles low. With active-low on a line that starts low, the first frame must come more than 2.3 ms after the line goes idle.

No errors are reported, so a pass compares the system, command and toggle fields. Half bits 25% long decode without a warning.

### ir_rc6

**Feasible**, our estimate 0.92.

**Role:** transmitter, mode 0, judged on the envelope pin; the decoder has no carrier option, and the carrier isn't judged: RC-6 isn't public (see the sources below), so there is no first-hand carrier figure to judge it by.

t is 444.4 µs, or 22,222 cycles. A frame is a leader of 6t + 2t, a start bit, the mode, a double-length toggle bit, then 8 + 8 bits.

**Riskiest:** the decoder prints Address and Data only after 6t or 12t (up to 5.3 ms) of quiet after the last edge, so the trace runs on that long after the last frame. Frames are at least 15t (6.7 ms) apart, from the end of one to the next leader: after a frame that ends in a 1, our records lost the next frame at some gaps up to 14.5t, though the signal free time is 6t.

It reports no errors, and decodes a trailer bit of normal length as if it were right. Its leader must round to 6t, so it decodes only within 8% of t.

### ir_sirc

**Feasible**, our estimate 0.95.

**Role:** transmitter, judged on the envelope pin; the decoder has no carrier option, and the carrier isn't judged: SIRC isn't public either, so there is no first-hand carrier figure to judge it by.

A 600 µs unit is 30,000 cycles, and the decoder's windows are ±30%.

With active-low polarity on a pin that starts low, the first word comes at least 1 ms after the line goes idle.

This decoder needs libsigrokdecode 71f4514's tree; it isn't in 0.5.3.

### rc_encode

**Feasible**, our estimate 0.93.

**Role:** encoder as a PT2262, driving an OOK transmitter's data input. Princeton Technology data sheet V3.8: 12 tri-state bits of 4 pulses each, then a sync of 4 alpha high and 124 low.

**Riskiest:** alignment. The decoder takes its first edge as bit A0's rise, so the line idles low, each transmission starts with A0, and each word ends with the sync.

Use the default coding: the xx1527 option misaligns after an EV1527 preamble.

A bad bit shows only as 'U'. Long pulses 4.5 times the short ones, against the data sheet's 3, decode without a warning.

## Sources we could not get first-hand

- EM4205/4305 data sheet: a third-party copy of rev B 07/07, not the maker's own.
- SAE J1850: not public; its numbers come from an Intel paper that quotes the SAE J1850 table.
- Wiegand (SIA AC-01): not public; its numbers come from vendors' documents and patents that cite it.
- DALI (IEC 62386), DSI, RC-6 and SIRC: not public; vendors' application notes, a patent, secondary descriptions
  and captures of real devices instead.
- IEC 60958 (S/PDIF) and AES3: not public; Cirrus Logic's AN22 and TI's DIX4192 data sheet instead.
- The SDA 2506-5 and SAA3010 data sheets: copies of the original Siemens and Philips documents on other hosts.
