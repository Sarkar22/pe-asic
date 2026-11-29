# Checks with outside parsers

The benches judge the 10BASE-T and USB programs with checkers written in this project from IEEE 802.3, the RFCs and
USB 2.0 ([`../bench/eth_check.py`](../bench/eth_check.py), [`../bench/eth_hd_check.py`](../bench/eth_hd_check.py),
[`../bench/usb_check.py`](../bench/usb_check.py)). A misreading of a standard that a program and its checker share
passes both, and sigrok ([`../sigrok/`](../sigrok)), which reads USB and the other buses, has no 10BASE-T
decoder. This folder reads the traffic of `advanced/eth_arp.s`, `advanced/eth_hd.s` and `advanced/usb_enum.s` with
libraries that other people wrote and maintain:

| Library | Version | Licence | Reads |
|---|---|---|---|
| [dpkt](https://pypi.org/project/dpkt/) | 1.9.8 | BSD-3-Clause | Ethernet, ARP, IPv4 and ICMP frames; the IPv4 and ICMP checksums (`dpkt.in_cksum`) |
| [usb-protocol](https://pypi.org/project/usb-protocol/) | 0.9.2 | BSD-3-Clause | USB packet identifiers and their check nibbles, request fields, device, configuration and interface descriptors |
| [construct](https://pypi.org/project/construct/) | 2.10.70 | MIT | usb-protocol's descriptor formats, and the SETUP data's layout (USB 2.0 Table 9-2) |
| [crccheck](https://pypi.org/project/crccheck/) | 1.3.1 | MIT | CRC-5/USB and CRC-16/USB, from its catalogue |

The 802.3 FCS is checked with Python's `zlib.crc32`.

## Running

From the repository root:

```
python3 -m pip install --require-hashes --no-deps --only-binary :all: -r programs/parsers/requirements.txt
python3 programs/parsers/check.py            # every group on sim/sim.py: about a minute on one core
python3 programs/parsers/check.py usb        # only the groups whose names contain one of the words
python3 programs/parsers/check.py --rtl      # on the RTL through verif/rtl_chip.py
```

- [`requirements.txt`](requirements.txt) pins each library by version and by the sha256 that PyPI publishes for its
  wheel. Without them the script prints `SKIP` and exits 0.
- The groups are `eth` (`advanced/eth_arp.s`), `eth_hd` (`advanced/eth_hd.s`), `usb` (`advanced/usb_enum.s`) and
  `shared` (the teeth below).
- `--rtl` needs the `stub` Verilator models of [`verif/Makefile`](../../verif/Makefile) at depth 512, in
  `verif/build/`, or in the folder `--build DIR` or `$PE_BUILD` names.
- Each check prints one `PASS` or `FAIL` line. The exit status is non-zero if any check fails or a group crashes.

## How a run is checked

1. **The scenario** is a bench's own, run with its own models: for `eth_arp.s`, `bench/eth.py`'s exchange of every
   kind of partner frame at the three transceiver corners and with the partner 0.01% fast, and its frames with 1 to
   7 bits after the FCS; for `eth_hd.s`, `bench/eth_hd.py`'s single collisions at 2, 100, 300 and 560 bit times, its
   six requests whose replies each collide once, and a collision 576 bit times in followed by a request whose ARP
   sender address is not its Ethernet source; for `usb_enum.s`, eleven of `bench/usb_enum.py`'s host scripts, from an
   enumeration with two resets to 22 requests in each device state.
2. **The line.** [`decode.py`](decode.py) decodes the chip's 10BASE-T transmit pair, and the pair made from its DI
   and DE pads alone, which must decode the same, and the USB bus, with decoders written from 802.3 7.3.1.1, 14.2.1.1,
   3.2.2 and 3.3 and from USB 2.0 7.1.4.1, 7.1.7.4.1, 7.1.8 to 7.1.10 and 8.1. They share no code with the benches.
   The 10BASE-T decoder decides each bit by the line's level a quarter bit either side of the cell's middle, where
   `eth_check.py` takes the direction of the nearest transition; the USB decoder takes the bit time from each
   packet's SYNC, where `usb_check.py` fits it over the packet. Their octets must equal the checkers'.
3. **10BASE-T.** Every frame's FCS by `zlib.crc32`, and every whole frame the chip sends 64 to 1518 octets with no
   bits after its last octet (802.3 4.4.2, 3.4). dpkt reads every frame the chip sends whole and every frame of
   the partner, and every field that `eth_check.parse` gives must equal dpkt's reading, the IPv4 and ICMP checksums
   recomputed by dpkt included. Every whole frame the chip sends must be an ARP or echo reply that answers one
   request before it: RFC 826's swap (sha and spa the chip's, tha and tpa the requester's, sent to the requester's
   ARP sender address, which need not be its Ethernet source), RFC 792's echo (sent back to the request's Ethernet
   source, the IPv4 addresses swapped, the identifier, sequence number and data returned, both checksums right, TTL
   not 0), and the chip's own Ethernet address as the source. Every partner frame that needs a reply by dpkt's fields (802.3 4.2.4 and 4.2.9, RFC 826, RFC
   792, RFC 791 3.2, RFC 1122 3.2.2.6) must get exactly one, and the checker's own rule for which frames need one must
   agree. `eth_hd.s`'s attempts cut by a collision fail their FCS and are counted, not read.
4. **USB.** Every packet is paired with `usb_check.py`'s by its start and must have the same bytes. Every packet the
   device sends must have a PID whose check nibble usb-protocol accepts, of DATA0, DATA1, ACK, NAK or STALL, and a
   CRC-16 that crccheck's CRC-16/USB gives; a token's CRC-5 is checked with CRC-5/USB over its address, endpoint and
   CRC (the catalogue's residue). The control transfers are grouped as USB 2.0 8.5.3 lays them out, and each one's
   SETUP bytes, data and outcome (completed, STALLed, or left open) must equal `usb_check.py`'s. usb-protocol reads
   every descriptor the device returns, which must equal the bench's copy field by field and keep USB 2.0's own
   rules whatever the bench expects: bcdUSB a release number, bMaxPacketSize0 8 at low speed (5.5.3), at least one
   configuration (9.6.1), a configuration read whole of wTotalLength bytes, bmAttributes with bit 7 set and bits 4
   to 0 clear (Table 9-10), a bConfigurationValue that isn't 0 (9.4.7), bNumInterfaces interfaces and each
   interface's bNumEndpoints endpoint descriptors (9.6.3, 9.6.5).

## Teeth

A tooth here is a misreading that a program and its checker share. Each is a broken copy of a program, made in
memory from its source text, together with the same mistake made in the bench's checker, or in the bench's copy of
the descriptor, for that run only. The bench must pass the run, which is what a shared misreading looks like, and this
check must fail it.

| Program | Broken copy | The same mistake in the bench | What this check shows |
|---|---|---|---|
| `advanced/eth_arp.s` | The ICMP checksum updated by 9, not 8 (RFC 1624) | An echo reply's ICMP checksum never checked | Every echo reply answers no request: its checksum is wrong |
| `advanced/eth_arp.s` | The protocol addresses half swapped: 4 words moved, not 5 | An ARP reply's spa and tpa never checked | Every ARP reply answers no request |
| `advanced/usb_enum.s` | bNumInterfaces 2 for the one interface | The same byte in the bench's copy of the configuration | bNumInterfaces 2 for 1 interface |
| `advanced/usb_enum.s` | bmAttributes 0x00, bit 7 clear | The same byte in the bench's copy | bmAttributes 00 |

## Results

One run on sim/sim.py: **26 checks, 26 PASS** in 52 s on one core; with `--rtl` the same 26, with the same counts,
in 86 s:

- 5 for `eth_arp.s`: 86 frames sent, every one read by dpkt as the checker reads it, 86 replies, one to each of the
  86 requests that need one;
- 6 for `eth_hd.s`: 22 attempts on the line, 12 of them whole and read by dpkt as the checker reads them, 12
  replies, one to each request;
- 11 for `usb_enum.s`: 966 packets, 318 of them from the device, each as `usb_check.py` reads it and each device
  packet's PID and CRC right; 108 control transfers as `usb_check.py` reads them; 27 descriptors as usb-protocol
  reads them;
- the 4 teeth, all caught.

## What it doesn't check

- Timing: edge positions, the gaps between frames and packets, link test pulses, TP_IDL, EOP widths and response
  times are the benches' checkers' alone. dpkt and usb-protocol read structure and fields.
- The board: every decoder here reads the line that the benches' board model ([`../bench/frontend.py`](../bench/frontend.py))
  makes from the pads, so a mistake in that model is common to all of them. Decoding the pads alone covers the
  chip's own pins, not the analog line.
- Fields these scenarios never vary: no request carries DF, a TOS or an IP option, so how the firmware copies those
  is not exercised here.
