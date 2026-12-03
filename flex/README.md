# Flexibility trial

The chip has to learn new protocols after fabrication. We test that on protocols we don't choose, and this folder lets anyone check the choice.

## How it works

1. **The pool is fixed first.** `decoders.csv` lists all 131 decoders of [libsigrokdecode](https://github.com/sigrokproject/libsigrokdecode/tree/71f451443029322d57376214c330b518efd84f88) at commit `71f4514`, each marked `pool` or `out` with its reason. 21 are in the pool: 25 when it was published on 2026-10-31, and four left on 2026-11-27 by rule 5. The `rule` column gives the first rule below that a decoder fails. The file can change only before `hw-freeze`, in a public commit that says why.
2. **The hardware freezes.** We pushed the tag `hw-freeze` with a GitHub Release on 2026-12-02.
3. **A public random value makes the draw.** [drand](https://drand.love) quicknet round 34486475 comes out at 2026-12-03 01:53:09 UTC, and nobody can know it before then. `draw.py` turns it into 3 protocols.
4. **Firmware comes last.** The 3 protocols get firmware with the hardware frozen. Authors work from the public documents only and log their hours. A bug fix to the RTL after the freeze goes in its own pull request and is listed with the results.
5. **Every result is published,** including "can't be done, because ...", next to what [PREDICTIONS.md](PREDICTIONS.md) expected for it.

A protocol passes when firmware takes a real role in it and its pin trace passes that protocol's sigrok decoder, in simulation and on the frozen RTL, by the rules in [How a result is judged](#how-a-result-is-judged). [PREDICTIONS.md](PREDICTIONS.md) gives what we expect for each of the 21, written before the draw.

The tag always comes first. The round named first was 34619812, at 2026-12-07 17:00:00 UTC, with the freeze planned for 2026-12-06. The hardware froze earlier, on 2026-12-02, so a public commit made after the tag moved the draw to round 34486475, before that round existed. Round 34619812 is no longer used.

## How a result is judged

We fixed these rules on 2026-11-29, before anyone can know the draw. On 2026-12-02, still before, we published the judge that applies them, with two clarifications in [PREDICTIONS.md](PREDICTIONS.md) (am230x and spdif). Until then the rule was one sentence, "the pin
trace decodes with no errors", and nine of the pool's decoders never report an error, so it couldn't judge them alone.

1. **The decoder** is the protocol's decoder in libsigrokdecode's tree at commit `71f4514`, the pool's own, run by
   sigrok-cli 0.7.2 with `SIGROKDECODE_DIR` set to that tree's `decoders` folder; libsigrokdecode searches that folder
   ahead of its installed decoders. Four of the pool's decoders (pjdl, sae_j1850_vpw, sle44xx and ir_sirc) aren't in
   libsigrokdecode 0.5.3, the version `programs/sigrok/` uses.
2. **The trace** is the chip's pins as `programs/sigrok/` records them: a VCD with a 10 ns timescale and two ticks a
   cycle, which sigrok samples at 100 MHz. One decoder reads it downsampled. sda2506's decoder takes each read bit
   `int(2.5e6 / samplerate)` samples after the clock falls, which is 0 samples at 100 MHz, before any real EEPROM has
   moved its data. A public capture of a radio reading that EEPROM decodes right at its own 500 kHz, and wrong, with no
   error, when its edges are written out at 100 MHz. So sda2506 is decoded with `-I vcd:downsample=200`, at 500 kHz.
3. **A pass** needs all of these, in simulation (`sim/sim.py`) and on the frozen RTL, with the two pin records equal on
   every cycle:
   - firmware in a real role of the protocol, with a partner model written from the public documents where the role
     has one;
   - the decoder reads the whole trace without raising an exception (sigrok-cli still exits 0 when a decoder raises
     while it decodes, so the script reads its standard error for a Python traceback; a decoder decodes nothing after
     one);
   - no annotation in the decoder's error or warning classes, and none whose text reports an error or a warning
     (several decoders print those in their ordinary classes);
   - the decoded content (bytes, fields, commands, values) equals what the chip was asked to send, or what the partner
     sent when the chip receives, as a script written before the run computes it from the protocol's documents,
     checksums and parities included, and compares them. Several decoders check no checksum or parity, so the
     script never takes these from the chip's own output.
4. **The conditions** each protocol may rely on are in [PREDICTIONS.md](PREDICTIONS.md#conditions): decoder options
   such as which pin and which polarity, a quiet lead at the start of the trace, how long the trace runs on, and legal
   traffic the decoder fails on (qi's decoder, for one, raises an exception on the optional packets 0x06 and 0x81, so
   the firmware sends neither). Nothing else is excused.

Timing is judged only as far as each decoder judges it. We varied the timing of records written from the protocols'
documents for 12 of the decoders: 11 decoded some timing outside their documents without a warning, and pjdl lost
the frame, with no error, at every change we tried. [PREDICTIONS.md](PREDICTIONS.md) gives what we measured for each
of them.

[`judge.py`](judge.py) applies these rules to a result, and [`test_judge.py`](test_judge.py) tests it on records written
from the protocols' documents and on the decoders' own outputs; both were public before the draw's random value
existed.

## What is in the pool

A decoder is in the pool only if all of these hold. None of them asks whether our chip can do the protocol.

1. It reads pins directly. A decoder stacked on another decoder is out.
2. It's one protocol with framing. sigrok tags tools and bare codes `Util` or `Encoding`, and those are out. So are pin patterns with no framing.
3. It isn't UART, SPI or I2C, or anything a stock UART, SPI or I2C controller can carry with only a changed word length or bit order and one extra pin. Those are the starting point.
4. It isn't named in the competition brief: USB, Ethernet, JTAG, SWD, PS/2 and CAN, including members of those families.
5. Its firmware doesn't exist yet. We wrote firmware for WS2812, 1-Wire (which TI's SDQ matches), MDIO, DMX512, HDMI CEC, LIN, NEC infrared, 8-bit parallel capture, SWIM, AVR PDI and NES gamepad while developing the design, so those wouldn't be a fair test; the last three were first written from the instruction set's document alone, and are published as `programs/advanced/swim.s`, `programs/advanced/avr_pdi.s`, `programs/extra/nes_console.s` and `programs/extra/nes_pad.s`. Testing the shift units before the freeze added firmware for I2S, TDM audio, SD cards in SD mode and XY2-100, so those four left the pool on 2026-11-27, before anyone could know the draw's random value. S/PDIF stays in: only its line code has run, biphase mark with random bits in a pin test, and none of its framing exists.
6. It fits the free pins in at least one real role: 5 inputs, 7 outputs and 8 bidirectional pins. The host link takes the other 4.
7. Its signals are digital at 3.3 V at the chip's pins. A level shifter, transceiver or demodulator may sit between the chip and a real bus.
8. Real devices run it at 2 Mbit/s or less, counted in data bits on one line.

## Repeat the draw

The draw has been made: round 34486475 picked dsi, dali and spdif ([DRAW.md](DRAW.md)). Their results, as `judge.py` gives them, are in [RESULTS.md](RESULTS.md).

```sh
curl -s https://api.drand.sh/52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971/public/34486475
python3 flex/draw.py <randomness>
```

`draw.py` ranks each pool name by the SHA-256 of `<randomness>:<name>` and prints the first 3. It needs only Python. drand's own tools can check the round's signature against the quicknet public key.

To check your copy of the script: with 64 zeros as the randomness it prints `dali`, `ir_rc5` and `dsi`.
