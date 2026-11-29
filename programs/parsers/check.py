#!/usr/bin/env python3
"""Checks the 10BASE-T and USB programs' traffic with outside parsers.

programs/bench/eth_check.py and programs/bench/usb_check.py judge the chip's lines against IEEE 802.3, the RFCs and
USB 2.0, but they are this project's own readings of those documents, and sigrok has no 10BASE-T decoder. This
script runs scenarios of the benches (bench/eth.py for advanced/eth_arp.s, bench/eth_hd.py for advanced/eth_hd.s,
bench/usb_enum.py for advanced/usb_enum.s), decodes the chip's lines with decode.py, which shares no code with the
benches, and reads every frame and packet with libraries other people wrote:

  10BASE-T   every frame the chip sends and every partner frame: the FCS by zlib.crc32; Ethernet, ARP, IPv4 and ICMP
             by dpkt, its IPv4 and ICMP checksums by dpkt.in_cksum; each field against eth_check.parse's; each
             reply against the request it answers (RFC 826's swap, RFC 792's echo with the data returned, the
             Ethernet addresses), and each request that needs a reply answered once
  USB        every packet: its bytes against usb_check's, the PID's check nibble by usb-protocol's USBPacketID, the
             CRC5 and CRC16 by crccheck's CRC-5/USB and CRC-16/USB; every control transfer (USB 2.0 8.5.3), its
             SETUP bytes named by usb-protocol's request, recipient, type and descriptor enums and compared with
             usb_check's; every reply read by usb-protocol's descriptor formats, the device and configuration
             descriptors field by field against the bench's, and against USB 2.0's own rules for them
  shared     teeth: a broken copy of a program together with the same mistake made in its bench's checker, for
             that run only. The bench passes such a run, as it would a misreading of a standard that program and
             checker share, and this check must fail it

Usage, from the repository root:
    python3 programs/parsers/check.py              every group (eth, eth_hd, usb, shared), on sim/sim.py
    python3 programs/parsers/check.py eth usb      only the groups whose names contain one of the words
    python3 programs/parsers/check.py --rtl        on the RTL through verif/rtl_chip.py (--build DIR, default
                                                   verif/build or $PE_BUILD)

Needs dpkt, usb-protocol (with construct) and crccheck, at the versions and hashes of requirements.txt:
    python3 -m pip install --require-hashes --no-deps --only-binary :all: -r programs/parsers/requirements.txt
Without them it says so and exits 0.
"""
import os
import sys
import time
import traceback
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..', '..'))
sys.dont_write_bytecode = True
sys.path.insert(0, HERE)

try:
    import construct
    import dpkt
    from crccheck.crc import Crc5Usb, Crc16Usb
    from usb_protocol.types import (USBDirection, USBPacketID, USBRequestRecipient, USBRequestType,
                                    USBStandardRequests, DescriptorTypes)
    from usb_protocol.types.descriptors.standard import (DeviceDescriptor, ConfigurationDescriptor,
                                                         InterfaceDescriptor, StandardDescriptorNumbers)
    MISSING = None
except ImportError as e:
    MISSING = str(e)

import decode                                                           # noqa: E402

GROUPS = ('eth', 'eth_hd', 'usb', 'shared')


class Log:
    def __init__(self):
        self.rows = []

    def check(self, name, ok, detail=''):
        self.rows.append((name, bool(ok)))
        print('%s  %s%s' % ('PASS' if ok else 'FAIL', name, '  ' + detail if detail else ''), flush=True)


# ---------------------------------------------------------------------------------------------------------------
# 10BASE-T

def fcs_ok(o):
    return len(o) >= 18 and zlib.crc32(o[:-4]) == int.from_bytes(o[-4:], 'little')


def eth_fields(o):
    """dpkt's reading of a frame (DA to FCS), in eth_check.parse's layout."""
    e = dpkt.ethernet.Ethernet(o[:-4] if len(o) >= 18 else o)
    f = dict(dst=bytes(e.dst), src=bytes(e.src), type=e.type, fcs_ok=fcs_ok(o))
    if isinstance(e.data, dpkt.arp.ARP):
        a = e.data
        f['arp'] = dict(hrd=a.hrd, pro=a.pro, hln=a.hln, pln=a.pln, op=a.op, sha=bytes(a.sha), spa=bytes(a.spa),
                        tha=bytes(a.tha), tpa=bytes(a.tpa), pad=o[14 + 28:-4])
    elif isinstance(e.data, dpkt.ip.IP):
        q = e.data
        hl = q.hl * 4
        ip = dict(version=q.v, ihl=hl, total=q.len, ttl=q.ttl, proto=q.p, src=bytes(q.src), dst=bytes(q.dst),
                  mf=1 if q.mf else 0, offset=q.offset >> 3, hdr_ok=dpkt.in_cksum(o[14:14 + hl]) == 0,
                  pad=o[14 + q.len:-4])
        if isinstance(q.data, dpkt.icmp.ICMP):
            m = q.data
            msg = o[14 + hl:14 + q.len]
            icmp = dict(type=m.type, code=m.code, csum_ok=dpkt.in_cksum(msg) == 0, data=msg[8:])
            if m.type in (0, 8):
                icmp.update(id=m.data.id, seq=m.data.seq, data=bytes(m.data.data))
            ip['icmp'] = icmp
        f['ip'] = ip
    return f


def field_diff(a, b):
    """[(field, dpkt's, the checker's)] for every field eth_check.parse gives that dpkt reads otherwise."""
    out = [(k, a.get(k), b.get(k)) for k in ('dst', 'src', 'type', 'fcs_ok') if a.get(k) != b.get(k)]
    for top in ('arp', 'ip'):
        x, y = a.get(top), b.get(top)
        if y is None:
            continue
        if x is None:
            out.append((top, None, 'parsed'))
            continue
        for k, v in y.items():
            if k == 'icmp':
                xi = x.get('icmp')
                if xi is None:
                    out.append(('icmp', None, 'parsed'))
                    continue
                out += [('icmp.' + kk, xi.get(kk), vv) for kk, vv in v.items() if xi.get(kk) != vv]
            elif x.get(k) != v:
                out.append(('%s.%s' % (top, k), x.get(k), v))
    return out


def needs_reply(f, o, mac, ip, echo):
    """'arp', 'icmp' or None: what a correct node must answer, from dpkt's fields: a frame of 64 octets or more with
    a good FCS to the station or broadcast (802.3 4.2.4; whole octets, 4.2.9), an ARP request for its IP (RFC 826),
    or, if the node answers echoes, a whole echo request to its IP and MAC with good checksums (RFC 792, RFC 791
    3.2; RFC 1122 3.2.2.6 lets a host leave an echo to the broadcast MAC unanswered)."""
    if len(o) < 64 or not f['fcs_ok'] or f['dst'] not in (mac, b'\xff' * 6):
        return None
    a = f.get('arp')
    if a is not None:
        return 'arp' if (a['hrd'], a['pro'], a['hln'], a['pln'], a['op'], a['tpa']) == (1, 0x0800, 6, 4, 1, ip) else None
    q = f.get('ip')
    if echo and q and q.get('icmp') and f['dst'] == mac and q['dst'] == ip and q['icmp']['type'] == 8 and \
            q['icmp']['code'] == 0 and not q['mf'] and not q['offset'] and q['hdr_ok'] and q['icmp']['csum_ok']:
        return 'icmp'
    return None


def reply_faults(r, q, mac, ip):
    """What is wrong with reply r to request q (dpkt fields): RFC 826's swap, RFC 792's echo, the addresses."""
    bad = []
    # RFC 826 sends the reply to the request's sender hardware address (ar$sha), which need not be the request's
    # Ethernet source; an echo reply goes back to the request's Ethernet source
    to = q['arp']['sha'] if 'arp' in q else q['src']
    if r['dst'] != to:
        bad.append('DA %s, the requester is %s' % (r['dst'].hex(), to.hex()))
    if r['src'] != mac:
        bad.append('SA %s' % r['src'].hex())
    if 'arp' in q:
        a, b = r.get('arp'), q['arp']
        if a is None:
            return bad + ['not ARP']
        for k, want in (('hrd', 1), ('pro', 0x0800), ('hln', 6), ('pln', 4), ('op', 2), ('sha', mac), ('spa', ip),
                        ('tha', b['sha']), ('tpa', b['spa'])):
            if a[k] != want:
                bad.append('%s %r, want %r' % (k, a[k], want))
    else:
        x, y = r.get('ip'), q['ip']
        if x is None or x.get('icmp') is None:
            return bad + ['not ICMP']
        for k, want in (('src', ip), ('dst', y['src']), ('proto', 1)):
            if x[k] != want:
                bad.append('IP %s %r' % (k, x[k]))
        i, j = x['icmp'], y['icmp']
        for k, want in (('type', 0), ('code', 0), ('id', j['id']), ('seq', j['seq']), ('data', j['data'])):
            if i.get(k) != want:
                bad.append('ICMP %s differs' % k)
        if not x['hdr_ok'] or not i['csum_ok']:
            bad.append('a checksum is wrong')
        if x['ttl'] == 0:
            bad.append('TTL 0')
    return bad


def eth_run(res, mac, ip, echo, collisions):
    """Problems in one run: [(what, detail)], and counts."""
    import eth_check
    probs, n = [], dict(frames=0, replies=0, requests=0, attempts=0)
    mine, _ = decode.manchester_frames(res.tx)
    pads, _ = decode.manchester_frames(decode.pads_line(res.di, res.de))
    mo = [(f['octets'], f['extra']) for f in mine if f['octets'] is not None]
    if mo != [(f['octets'], f['extra']) for f in pads if f['octets'] is not None]:
        probs.append(('decode', 'the transmit pair and the DI and DE pads decode differently'))
    ck = [(f.octets, f.extra_bits) for f in res.rep.tx_frames if f.octets is not None]
    if mo != ck:
        probs.append(('decode', '%d frames decoded here, %d by the checker, or their octets differ' % (len(mo), len(ck))))
    rx = []
    for f in res.rep.rx_frames:
        if f.octets is None:
            continue
        try:
            d = eth_fields(f.octets)
        except (dpkt.UnpackError, dpkt.NeedData):
            continue                    # a partner frame dpkt refuses (an IPv4 header of 0 words): never answered
        rx.append((f, d, needs_reply(d, f.octets, mac, ip, echo)))
        chk = eth_check._wants_reply_frame(f, mac, ip, eth_check.DEFAULTS)[0]
        chk = None if chk is None or chk.endswith('?') or (chk == 'icmp' and not echo) else chk
        if chk != rx[-1][2]:
            probs.append(('need', 'a partner frame at %.1f us: dpkt\'s fields say %s, the checker %s' % (
                f.start / 1e3, rx[-1][2], chk)))
    taken = set()
    for (o, extra), cf in zip(mo, [f for f in res.rep.tx_frames if f.octets is not None]):
        n['attempts'] += 1
        if not fcs_ok(o):
            if not collisions:
                probs.append(('fcs', 'a frame sent with a bad FCS at %.1f us' % (cf.start / 1e3)))
            continue
        n['frames'] += 1
        if not 64 <= len(o) <= 1518:
            probs.append(('size', 'a frame of %d octets at %.1f us (64 to 1518, 802.3 4.4.2)' % (len(o), cf.start / 1e3)))
        if extra:
            probs.append(('size', '%d bits after the last octet of the frame at %.1f us' % (extra, cf.start / 1e3)))
        f = eth_fields(o)
        d = field_diff(f, cf.fields)
        if d:
            probs.append(('fields', 'at %.1f us: %s' % (cf.start / 1e3, '; '.join('%s dpkt %r, checker %r' % x
                                                                                  for x in d[:3]))))
        if not ('arp' in f and f['arp']['op'] == 2) and not (f.get('ip', {}).get('icmp', {}).get('type') == 0):
            probs.append(('reply', 'a frame that is no ARP or echo reply at %.1f us' % (cf.start / 1e3)))
            continue
        n['replies'] += 1
        cands = [(rf, d2) for rf, d2, need in rx if need and rf.stop <= cf.start and
                 ('arp' in f) == (need == 'arp') and not reply_faults(f, d2, mac, ip)]
        free = [c for c in cands if id(c[0]) not in taken]
        if not cands:
            probs.append(('reply', 'the reply at %.1f us answers no request' % (cf.start / 1e3)))
        elif not free:
            probs.append(('reply', 'the reply at %.1f us answers a request already answered' % (cf.start / 1e3)))
        else:
            taken.add(id(free[0][0]))
    for rf, d2, need in rx:
        if need:
            n['requests'] += 1
            if id(rf) not in taken:
                probs.append(('reply', 'the %s request at %.1f us has no reply' % (need, rf.start / 1e3)))
    return probs, n


def group_eth(log, Chip):
    import eth
    eth.Chip = Chip
    cases = [('the exchange at the typical transceiver corner', lambda: eth.run(*eth.exchange(seed=2), corner='typ',
                                                                                    phase=5.0)),
             ('the exchange at the slowest corner', lambda: eth.run(*eth.exchange(seed=2), corner='max', phase=7.5,
                                                                     align=2, threads=(2, 1))),
             ('the exchange at the fastest corner', lambda: eth.run(*eth.exchange(seed=2), corner='min', phase=2.5,
                                                                     align=0, threads=(3, 0))),
             ('the exchange with the partner 0.01% fast', lambda: eth.run(*eth.exchange(seed=3, bt=eth.BT * 1.0001),
                                                                          phase=7.5)),
             ('frames with 1 to 7 bits after their FCS', lambda: eth.run(*eth.excess_line(), corner='typ', phase=3.7))]
    for what, fn in cases:
        res = fn()
        probs, n = eth_run(res, eth.MAC, eth.IP, True, False)
        log.check('advanced/eth_arp.s, %s: %d frames sent, every field as dpkt reads it; %d replies, one to each '
                  'request that needs one (%d)' % (what, n['frames'], n['replies'], n['requests']),
                  not probs and n['replies'] == n['requests'] > 0, '; '.join('%s: %s' % p for p in probs[:3]))


def group_eth_hd(log, Chip):
    import eth
    import eth_hd
    eth.Chip = eth_hd.Chip = Chip
    cases = [('a collision %d bit times in' % off,
              (lambda off=off: eth_hd.one([(off, 'frag')], seed=off * 7 + 3, after=1.2e6))) for off in (2, 100, 300, 560)]
    cases.append(('six requests, each reply colliding once', eth_hd.carry_run))

    def stray():
        # bench/eth_hd.py's own scenario for its 'stray' tooth: the second request's ARP sender address is not its
        # Ethernet source, and RFC 826 sends the reply to the ARP sender
        L = eth.Line(8)
        L.frame(eth_hd.request(), 0.4e6)
        L.frame(eth.arp_req(sha=eth.OTHER_MAC, spa=bytes([192, 168, 0, 78])), 1.2e6)
        return eth_hd.run(eth_hd.Partner(L.changes, [(576, 'frag')], seed=576), 2.0e6)
    cases.append(('a collision 576 bit times in, then a request whose ARP sender is not its Ethernet source', stray))
    for what, fn in cases:
        res = fn()
        probs, n = eth_run(res, eth_hd.MAC, eth_hd.IP, False, True)
        log.check('advanced/eth_hd.s, %s: %d attempts on the line, %d of them whole, every field as dpkt reads it; '
                  'one reply to each request (%d)' % (what, n['attempts'], n['frames'], n['requests']),
                  not probs and n['replies'] == n['requests'] > 0,
                  '; '.join('%s: %s' % p for p in probs[:3]))


# ---------------------------------------------------------------------------------------------------------------
# USB

# the SETUP data, USB 2.0 Table 9-2: bmRequestType, bRequest, then wValue, wIndex and wLength little-endian (9.3)
SETUP = None if MISSING else construct.Struct('bmRequestType' / construct.Int8ul, 'bRequest' / construct.Int8ul,
                                              'wValue' / construct.Int16ul, 'wIndex' / construct.Int16ul,
                                              'wLength' / construct.Int16ul)
TOKEN_RESIDUE = 0x19    # CRC-5/USB over ADDR, ENDP and CRC5 (16 bits): the catalogue's residue 0x06 after its xorout


def usb_view(pk):
    o = pk['octets']
    v = dict(pk, name=None, crc_ok=None, bad_pid=True)
    if not o:
        return v
    p = USBPacketID.from_int(o[0], skip_checks=False)
    v['bad_pid'] = bool(p.is_invalid())
    v['name'] = (p & USBPacketID.PID_CORE_MASK).name
    if not v['bad_pid'] and p.is_token():
        v['crc_ok'] = len(o) == 3 and Crc5Usb.calc(o[1:3]) == TOKEN_RESIDUE
        if len(o) == 3:
            v['addr'], v['endp'] = o[1] & 0x7F, (o[1] >> 7) | ((o[2] & 7) << 1)
    elif not v['bad_pid'] and p.is_data():
        v['crc_ok'] = len(o) >= 3 and Crc16Usb.calc(o[1:-2]) == int.from_bytes(o[-2:], 'little')
        v['payload'] = o[1:-2]
    return v


def fields(c):
    """A parsed descriptor's fields, without construct's and usb-protocol's own entries (names starting with _)."""
    return {k: v for k, v in c.items() if not k.startswith('_')}


def descriptor_rules(kind, data, wl):
    """What USB 2.0 asks of a low-speed device's descriptors, whatever the bench expects (usb-protocol's formats
    check each bLength and bDescriptorType): the device descriptor's bcdUSB a release number, bMaxPacketSize0 8 at
    low speed (5.5.3) and at least one configuration (9.6.1); a configuration read whole is wTotalLength bytes, its
    bmAttributes has bit 7 set and bits 4 to 0 clear (Table 9-10), its bConfigurationValue is not 0 (9.4.7), it has
    bNumInterfaces interfaces, and each interface's bNumEndpoints endpoint descriptors follow it (9.6.3, 9.6.5)."""
    bad = []
    if kind == 'device' and len(data) >= 18:
        d = fields(DeviceDescriptor.parse(data))
        if d['bcdUSB'] not in (1.0, 1.1, 2.0):
            bad.append('bcdUSB %s' % d['bcdUSB'])
        if d['bMaxPacketSize0'] != 8:
            bad.append('bMaxPacketSize0 %d at low speed' % d['bMaxPacketSize0'])
        if d['bNumConfigurations'] < 1:
            bad.append('no configuration')
    if kind == 'configuration' and len(data) >= 9:
        c = fields(ConfigurationDescriptor.parse(data))
        whole = wl >= c['wTotalLength']
        if whole and len(data) != c['wTotalLength']:
            bad.append('%d bytes for a wTotalLength of %d' % (len(data), c['wTotalLength']))
        if c['bmAttributes'] & 0x9F != 0x80:
            bad.append('bmAttributes %02X' % c['bmAttributes'])
        if c['bConfigurationValue'] == 0:
            bad.append('bConfigurationValue 0')
        if whole:
            k, ifs, eps = data[0], [], []
            while k + 1 < min(len(data), c['wTotalLength']):
                if data[k + 1] == StandardDescriptorNumbers.INTERFACE:
                    ifs.append(fields(InterfaceDescriptor.parse(data[k:k + 9])))
                    eps.append(0)
                elif data[k + 1] == StandardDescriptorNumbers.ENDPOINT and eps:
                    eps[-1] += 1
                if data[k] < 2:
                    bad.append('a descriptor of length %d' % data[k])
                    break
                k += data[k]
            if len({i['bInterfaceNumber'] for i in ifs if i['bAlternateSetting'] == 0}) != c['bNumInterfaces']:
                bad.append('bNumInterfaces %d for %d interfaces' % (c['bNumInterfaces'], len(ifs)))
            for i, n in zip(ifs, eps):
                if i['bNumEndpoints'] != n:
                    bad.append('interface %d: bNumEndpoints %d, %d endpoint descriptors' % (
                        i['bInterfaceNumber'], i['bNumEndpoints'], n))
    return bad


def usb_good(v):
    return (v['name'] is not None and v['sync_ok'] and not v['bad_pid'] and v['crc_ok'] is not False and
            not v['stuff_errors'] and set(v['extra']) <= {1})


def transfers(pv):
    """Control transfers (USB 2.0 8.5.3): a SETUP, the host's DATA0 of 8 bytes and the device's ACK open one; device
    data in IN transactions the host ACKs, taken once per toggle, make its data stage; the status stage is an OUT
    with a zero-length DATA1 the device ACKs, or for a request with no data stage or a host-to-device one, an IN
    answered by a zero-length DATA1 the host ACKs. A STALL in either stage is a Request Error (9.2.7)."""
    out, cur, k, n = [], None, 0, len(pv)
    while k < n:
        p = pv[k]
        nxt = pv[k + 1] if k + 1 < n else None
        nx2 = pv[k + 2] if k + 2 < n else None
        if p['sender'] == 'host' and p['name'] == 'SETUP' and usb_good(p) and nxt and nxt['sender'] == 'host' and \
                nxt['name'] == 'DATA0' and usb_good(nxt) and nx2 and nx2['sender'] == 'dev' and nx2['name'] == 'ACK':
            if cur:
                out.append(cur)
            su = nxt['payload']
            cur = dict(addr=p['addr'], setup=su, data=b'', outcome='open', toggle=None,
                       data_in=bool(su[0] & 0x80) and (su[6] | su[7] << 8) > 0)
            k += 3
            continue
        if cur and p['sender'] == 'host' and p['name'] in ('IN', 'OUT') and usb_good(p) and p['addr'] == cur['addr'] \
                and p['endp'] == 0 and nxt and nxt['sender'] in ('dev', 'host'):
            if p['name'] == 'IN' and nxt['sender'] == 'dev':
                if nxt['name'] == 'STALL':
                    cur['outcome'] = 'stall'
                elif nxt['name'] in ('DATA0', 'DATA1') and usb_good(nxt):
                    acked = nx2 is not None and nx2['sender'] == 'host' and nx2['name'] == 'ACK'
                    if cur['data_in'] and acked and nxt['name'] != cur['toggle']:
                        cur['data'] += nxt['payload']
                        cur['toggle'] = nxt['name']
                    elif not cur['data_in'] and acked and nxt['name'] == 'DATA1' and not nxt['payload']:
                        cur['outcome'] = 'done'
            elif p['name'] == 'OUT' and cur['data_in'] and nxt['sender'] == 'host' and nx2 and nx2['sender'] == 'dev':
                if nx2['name'] == 'ACK' and nxt['name'] == 'DATA1' and not nxt.get('payload'):
                    cur['outcome'] = 'done'
                elif nx2['name'] == 'STALL':
                    cur['outcome'] = 'stall'
        k += 1
    if cur:
        out.append(cur)
    return out


def usb_run(res, desc, conf):
    probs, n = [], dict(packets=0, device=0, requests=0, descriptors=0)
    rec = res.rec
    pv = [usb_view(p) for p in decode.usb_packets(rec['dp'], rec['dm'])]
    for v in pv:
        v['sender'] = decode.usb_sender(v, rec.get('dev'), rec.get('host'))
    ck = res.rep.packets
    j = 0
    for v in pv:
        while j < len(ck) and ck[j].sop < v['sop'] - decode.USB_BIT / 2:
            probs.append(('packet', 'the checker has a packet at %.2f us that is not decoded here' % (ck[j].sop / 1e3)))
            j += 1
        if j >= len(ck) or abs(ck[j].sop - v['sop']) > decode.USB_BIT / 2:
            probs.append(('packet', 'a packet at %.2f us that the checker has not' % (v['sop'] / 1e3)))
            continue
        c = ck[j]
        j += 1
        n['packets'] += 1
        if v['octets'] != c.octets and not (v['stuff_errors'] or c.stuff_errors):
            probs.append(('packet', 'at %.2f us: %s here, %s by the checker' % (v['sop'] / 1e3, v['octets'].hex(),
                                                                               c.octets.hex())))
        if v['sender'] != c.sender:
            probs.append(('packet', 'at %.2f us: sent by %s here, by %s for the checker' % (v['sop'] / 1e3, v['sender'],
                                                                                           c.sender)))
        if v['sender'] == 'dev':
            n['device'] += 1
            if not usb_good(v) or v['name'] not in ('DATA0', 'DATA1', 'ACK', 'NAK', 'STALL') or v['extra']:
                probs.append(('device', 'the device\'s packet at %.2f us: %s, PID check %s, CRC %s' % (
                    v['sop'] / 1e3, v['octets'].hex(), not v['bad_pid'], v['crc_ok'])))
    if j < len(ck):
        probs.append(('packet', '%d packets of the checker\'s after the last decoded here' % (len(ck) - j)))
    mine = transfers(pv)
    theirs = [(c['bm'], c['b'], c['wv'], c['wi'], c['wl'], b''.join(c['first'][k] for k in sorted(c['first'])),
               'done' if 'done' in c else 'stall' if c.get('stalled') else 'open') for c in res.rep.transfers]
    have = []
    for x in mine:
        s = SETUP.parse(x['setup'])
        have.append((s.bmRequestType, s.bRequest, s.wValue, s.wIndex, s.wLength, x['data'], x['outcome']))
        n['requests'] += 1
        bm = s.bmRequestType
        names = (USBDirection.from_request_type(bm), USBRequestType.from_request_type(bm),
                 USBRequestRecipient.from_integer(bm & 0x1F))
        if names[1] == USBRequestType.STANDARD and s.bRequest == USBStandardRequests.GET_DESCRIPTOR and x['data']:
            kind = DescriptorTypes(s.wValue >> 8) if (s.wValue >> 8) in (1, 2) else None
            try:
                for b in descriptor_rules('device' if kind == DescriptorTypes.DEVICE else 'configuration',
                                          x['data'], s.wLength) if kind else ():
                    probs.append(('descriptor', b))
                if kind == DescriptorTypes.DEVICE:
                    fmt = DeviceDescriptor if len(x['data']) >= 18 else DeviceDescriptor.Partial
                    got, want = fields(fmt.parse(x['data'])), fields(fmt.parse(desc[:len(x['data'])]))
                    n['descriptors'] += 1
                    if got != want:
                        probs.append(('descriptor', 'the device descriptor reads %s' % got))
                elif kind == DescriptorTypes.CONFIGURATION:
                    k, subs = 0, []
                    while k + 1 < len(x['data']):
                        ln, ty = x['data'][k], x['data'][k + 1]
                        chunk = x['data'][k:k + ln]
                        fmt = {StandardDescriptorNumbers.CONFIGURATION: ConfigurationDescriptor,
                               StandardDescriptorNumbers.INTERFACE: InterfaceDescriptor}.get(ty)
                        if fmt is None or ln < 2:
                            probs.append(('descriptor', 'a descriptor of type %d, length %d, in the configuration'
                                          % (ty, ln)))
                            break
                        subs.append(fields((fmt if len(chunk) >= ln and ln >= 9 else fmt.Partial).parse(chunk)))
                        k += ln
                    want = []
                    k = 0
                    cw = conf[:len(x['data'])]
                    while k + 1 < len(cw):
                        fmt = ConfigurationDescriptor if cw[k + 1] == 2 else InterfaceDescriptor
                        want.append(fields((fmt if len(cw) - k >= 9 else fmt.Partial).parse(cw[k:k + cw[k]])))
                        k += cw[k]
                    n['descriptors'] += 1
                    if subs != want:
                        probs.append(('descriptor', 'the configuration reads %s' % subs))
            except construct.ConstructError as e:
                probs.append(('descriptor', 'usb-protocol refuses the reply %s: %s' % (x['data'].hex(),
                                                                                       str(e).splitlines()[0])))
    if have != theirs:
        probs.append(('requests', '%d control transfers here, %d for the checker, or they differ' % (len(have),
                                                                                                  len(theirs))))
    return probs, n


def group_usb(log, Chip):
    import usb_enum as U
    U.Chip = Chip
    cases = [('an enumeration with two resets', U.enumerate_, {}), ('faults the host plants', U.faults, {}),
             ('lost ACKs', U.lost, {}), ('a SETUP and a reset in the middle of transfers', U.interrupted, {}),
             ('one dribble bit before each kind of EOP', U.dribble, {}), ('the configuration read', U.conf, {}),
             ('to the Configured state and back', U.configure, {}), ('22 requests in each state', U.requests, {}),
             ('the states as a host moves through them', U.states, {}), ('tokens to other endpoints', U.endpoints, {}),
             ('a host 0.05% fast with 70 ns of jitter', U.quick, dict(host_kw=dict(period=U.BIT / 1.0005,
                                                                                    jitter=70.0)))]
    for what, script, kw in cases:
        res = U.run(script, 80e6, **kw)
        probs, n = usb_run(res, res.desc, U.CONF)
        log.check('advanced/usb_enum.s, %s: %d packets (%d from the device) as usb_check reads them, every device '
                  'packet\'s PID and CRC right, %d control transfers as usb_check reads them, %d descriptors as '
                  'usb-protocol reads them' % (what, n['packets'], n['device'], n['requests'], n['descriptors']),
                  not probs and res.finished and n['requests'] > 0, '; '.join('%s: %s' % p for p in probs[:3]))


# ---------------------------------------------------------------------------------------------------------------
# teeth: misreadings that a program and its bench's checker share, so that the bench passes the run

def broken(prog, old, new):
    import report
    text = report.src(prog)
    assert text.count(old) == 1, old
    return text.replace(old, new)


def group_shared(log, Chip):
    """Each tooth is a broken copy of a program, made in memory from its source text, together with the same mistake
    made in the bench's checker or its copy of a descriptor, for this run only. The bench must pass the run, which is
    what a shared misreading looks like, and this check must fail it."""
    import eth
    import eth_check
    import usb_enum as U
    eth.Chip = U.Chip = Chip

    def no_icmp_sum(orig):
        def judge(tf, rf, mac, ip, rep):        # the checker never looks at an echo reply's ICMP checksum
            c = tf.fields.get('ip', {}).get('icmp')
            keep = c.get('csum_ok') if c else None
            if c:
                c['csum_ok'] = True
            try:
                orig(tf, rf, mac, ip, rep)
            finally:
                if c:
                    c['csum_ok'] = keep
        return judge

    def no_paddr(orig):
        def judge(tf, rf, mac, ip, rep):        # the checker skips an ARP reply's spa and tpa
            a = tf.fields.get('arp')
            keep = (a.get('spa'), a.get('tpa')) if a else None
            if a:
                a['spa'], a['tpa'] = ip, rf.fields['arp']['spa']
            try:
                orig(tf, rf, mac, ip, rep)
            finally:
                if a:
                    a['spa'], a['tpa'] = keep
        return judge

    conf = U.CONF
    cases = [
        ('advanced/eth_arp.s with the ICMP checksum updated by 9, not 8; a checker that never checks an echo reply\'s '
         'ICMP checksum', 'eth', 'advanced/eth_arp.s', 'li    R4, 0xFFF7', 'li    R4, 0xFFF6',
         (eth_check, '_judge_icmp', no_icmp_sum)),
        ('advanced/eth_arp.s with the protocol addresses half swapped (4 words moved, not 5); a checker that skips '
         'spa and tpa', 'eth', 'advanced/eth_arp.s', 'ldi   R5, 5\n        call  xmv',
         'ldi   R5, 4\n        call  xmv', (eth_check, '_judge_arp', no_paddr)),
        ('advanced/usb_enum.s with bNumInterfaces 2 for its one interface, and the bench\'s copy of the configuration '
         'the same', 'usb', 'advanced/usb_enum.s', '.data 0x0101         ; bNumInterfaces 1',
         '.data 0x0102         ; bNumInterfaces 1', (U, 'CONF', lambda c: c[:4] + bytes([2]) + c[5:])),
        ('advanced/usb_enum.s with bmAttributes 0x00, bit 7 clear (USB 2.0 Table 9-10 asks it set), and the bench\'s '
         'copy the same', 'usb', 'advanced/usb_enum.s', '.data 0x8000         ; iConfiguration none',
         '.data 0x0000         ; iConfiguration none', (U, 'CONF', lambda c: c[:7] + bytes([0]) + c[8:])),
    ]
    for what, kind, prog, old, new, (mod, name, make) in cases:
        text = broken(prog, old, new)
        keep = getattr(mod, name)
        setattr(mod, name, make(keep))
        try:
            if kind == 'eth':
                res = eth.run(*eth.exchange(seed=2), corner='typ', phase=5.0, text=text)
                bench = eth.verdict(res)
                probs, _ = eth_run(res, eth.MAC, eth.IP, True, False)
            else:
                res = U.run(U.conf, 80e6, text=text)
                bench = U.verdict(res)
                probs, _ = usb_run(res, res.desc, U.CONF)
        finally:
            setattr(mod, name, keep)
        log.check('a tooth is caught here and not by the bench: %s' % what, not bench and probs,
                  'the bench: %s; here: %s' % (bench[:120] or 'passes', '; '.join('%s: %s' % p for p in probs[:2])
                                               or 'passes'))
    assert U.CONF == conf


# ---------------------------------------------------------------------------------------------------------------

def main(argv):
    if MISSING:
        print('SKIP  a parser is not installed (%s): python3 -m pip install --require-hashes --no-deps '
              '--only-binary :all: -r programs/parsers/requirements.txt' % MISSING)
        return 0
    opts = [a for a in argv if a.startswith('--')]
    picks = [a for a in argv if not a.startswith('-')]
    build = None
    if '--build' in argv:
        build = argv[argv.index('--build') + 1]
        picks = [p for p in picks if p != build]
    sys.path.insert(0, os.path.join(ROOT, 'programs', 'bench'))
    import report                                       # puts sim/ on the path
    Chip = report.Chip
    if '--rtl' in opts:
        sys.path.insert(0, os.path.join(ROOT, 'verif'))
        import rtl_chip
        if build or os.environ.get('PE_BUILD'):
            rtl_chip.BUILD = os.path.abspath(build or os.environ['PE_BUILD'])
        Chip = report.Chip = rtl_chip.Chip
    log = Log()
    t0 = time.time()
    crashed = []
    for g in GROUPS:
        if picks and not any(p in g for p in picks):
            continue
        print('--- %s' % g, flush=True)
        try:
            {'eth': group_eth, 'eth_hd': group_eth_hd, 'usb': group_usb, 'shared': group_shared}[g](log, Chip)
        except Exception:
            traceback.print_exc()
            crashed.append(g)
            log.check('group %s ran to its end' % g, False, 'see the traceback above')
    bad = sum(1 for _, ok in log.rows if not ok)
    print('=== %d checks: %d PASS, %d FAIL; %.0f s on %s' % (len(log.rows), len(log.rows) - bad, bad, time.time() - t0,
                                                         'the RTL' if '--rtl' in opts else 'sim/sim.py'))
    return 1 if bad or crashed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
