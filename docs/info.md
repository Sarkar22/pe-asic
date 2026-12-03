<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

One programmable core emulates digital protocols after fabrication. Each protocol is a program, not a block of hardware. Four hardware threads take turns in a fixed rotation, one instruction per 4 clock cycles for each thread, and share one 512-word memory for code and data.

A thread changes the outside world only at an event. It prepares pin values, names the cycle or the input pattern at which they should land, and carries on. In that one cycle the hardware commits the prepared pins, snapshots all inputs and records the cycle number. So edges land on exact cycles whatever the code around them is doing.

Each thread also has a shift unit for protocols faster than one instruction every 4 cycles allows. It sends and receives bit streams on its own bit timing, with NRZI, Manchester and similar line codes, a CRC of up to 32 bits and bit stuffing. For 10BASE-T it times edges to the half cycle, from the clock's falling edge: a send puts every half bit at exactly 2.5 cycles at 50 MHz, and a receive samples each input at both clock edges.

A host loads and starts programs over an SPI link: `HOST_CS`, `HOST_SCK`, `HOST_MOSI` and `HOST_MISO`, mode 0, MSB first, SCK up to a sixth of the clock. Eight mailbox words carry data between the host and the threads. See [docs/ARCHITECTURE.md](https://github.com/Sarkar22/pe-asic/blob/main/docs/ARCHITECTURE.md) for the blocks and how a command lands, and the repository's README for the protocols its programs speak.

## How to test

Run the clock at 50 MHz, with a duty cycle close to 50%: the half-cycle timing takes its second edge from the falling clock edge. From the host, after reset:

1. Write a program with `WRMEM`: CS low, `0x01`, the address as 2 bytes, then 2 bytes per word, then CS high.
2. Set the thread's program counter with `SETPC`: `0x11`, thread, PC as 2 bytes.
3. Start it with `RUN`: `0x10`, a stop mask, a start mask. Bit *i* is thread *i*.
4. Read `STATUS`, `0x12` and 4 dummy bytes, to see which threads run. `POST` (`0x20 + n`, 2 data bytes) and `TAKE` (`0x28 + n`, 3 dummy bytes) move data through mailbox word *n*.

`test/test.py` does all of this at the pins, including a UART frame sent by a program, and runs the 10BASE-T, USB and CAN programs end to end. `sim/` has an assembler and a simulator to try a program first.

`host/` is a host for the demo board's RP2350, in MicroPython: it selects the project, makes the 50 MHz clock with the PWM from a 100 MHz system clock (10 ns high and 10 ns low), holds reset, drives the link on SPI0 at 5 MHz with CS on a plain GPIO, and runs a first power-on test of the memory, the threads, the mailbox, the `uio` pads and the registers. `host/README.md` says how to copy it to the board and run it.

## External hardware

None for a loopback test: a `uio` input reads the pad even while the chip drives it. The demo board's RP2350 can act as the host on SPI0; drive CS from a GPIO, not from the SPI block's own chip select. Lines that must stay recessive through reset belong on a `uio` pin in open-drain mode with an outside pull-up. Everything else depends on the protocol: low-speed USB needs D+ on `io0`, D- on `io1` and a 1.5 kΩ pull-up on D-; CAN needs a transceiver: for the node on a shift unit (`can_unit.s`), TXD on `io0` in open drain and RXD on `ui6`; 10BASE-T, on the bench's board that `eth_arp.s`'s header draws, needs a line driver and receiver with an enable, such as the ISL3176E, 1:1 magnetics, and in front of the receiver a squelch that takes nothing under 300 mV peak as activity while the line is idle (IEEE 802.3 14.3.1.3.2), which the ISL3176E's receiver, with its threshold between -200 and -50 mV, doesn't give: without it, noise or crosstalk from the transmit pair can read as activity, and `eth_hd.s` takes activity while it sends as a collision; for 802.3's transmit template, shift outputs A and B instead drive TD+ and TD- through two buffered legs and the equalizing network of ISA section 7.3, with the transmit settings that section gives.

The demo board runs the pins at 3.3 V, so a bus at another level needs a part between it and the chip: an EIA-485 transceiver for DMX512 (ANSI E1.11, 4.1); a LIN transceiver for LIN, whose single wire idles near the battery's voltage (TI's TLIN1029-Q1 is one); level shifting for PS/2, whose open-collector lines sit at 5 V; for a parallel port at 5 V, a bus interface made for IEEE 1284, such as TI's SN74LVC161284; level shifting for WS2812B LEDs on a 5 V supply, whose input high is 0.7 of their supply; and level shifting both ways for an NES gamepad's port, which runs at 5 V (a CD4021B there needs 3.5 V for an input high: TI SCHS024C). I2C needs pull-ups on SDA and SCL (UM10204, 3.1.1), and MDIO a station's pull-down and, for a PHY on the MII connector, its pull-up (IEEE 802.3 22.2.2.14, with their values in 22.4.4.2). A JTAG or SWD target must run its I/O at 3.3 V. SWIM's wire needs a pull-up that rises in under 125 ns, one sampling period of the STM8's 8 MHz SWIM clock (UM0470 3.9). For low-speed USB the edges on D+ and D- must take 75 to 300 ns (USB 2.0 Table 7-10). DSI's bus runs at 10 to 15 V for a 1 (Tridonic's DSI specification V2.0, 3.1), so `extra/dsi_ctl.s` drives it from `uo1` through a non-inverting line driver. DALI needs an isolated transceiver such as the one in Microchip's AN1465, Figure 5, with TX on `uo1` and RX on `ui3`, and a bus supply. S/PDIF from `uo6` takes an optical transmitter with a 3.3 V logic input as it is; a coaxial output needs a divider to 0.4 to 0.6 V peak to peak into 75 ohms (ST AN5073, Table 1).
