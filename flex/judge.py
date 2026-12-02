#!/usr/bin/env python3
"""Judges one result of the flexibility trial by the rules in README.md, "How a result is judged".

A result is the pin record of a run, as programs/sigrok/ writes it (a VCD with a 10 ns timescale, two ticks a
20 ns cycle, the 24 board lines uo0-uo7, ui0-ui7 and uio0-uio7), and a statement written before the run: which
pins carry the decoder's channels, the decoder options the conditions in PREDICTIONS.md leave to the board, and the
content the run must decode to. The script never reads the expected content from a record: the caller computes it
from the protocol's documents and from what the chip was asked to send, or what the partner sent when the chip
receives, checksums and parities included.

For each record the script:
  1. checks the decoder tree: libsigrokdecode at commit 71f4514, fetched once from GitHub's codeload into a cache
     folder, its sha256 and its commit comment checked, only decoders/ unpacked, and the unpacked files compared
     with the tarball on every run;
  2. checks the record: the timescale, the 24 line names, a level of 0 or 1 for every line from tick 0, and changes
     only at even ticks, as programs/sigrok/ writes them;
  3. runs sigrok-cli 0.7.2 with SIGROKDECODE_DIR set to that decoders folder, the protocol's decoder, the judged
     pins, the options the conditions allow, and sda2506's decode at 500 kHz (-I vcd:downsample=200);
  4. applies rule 3: no exception (a non-zero exit, or a Python traceback on standard error, which sigrok-cli prints
     and still exits 0); no annotation in the decoder's error or warning classes, and none of the error or warning
     texts the decoder puts in its ordinary classes; the decoded content equal to the expected content.
Given a simulation record and an RTL record, it also checks that they are equal on every cycle.

What it doesn't judge: whether the firmware takes a real role in the protocol, and whether a partner model follows
the protocol's documents (rule 3, first item). Those are stated with each result.

Usage:
  python3 flex/judge.py PROTOCOL STATEMENT.json --vcd sim=SIM.vcd --vcd rtl=RTL.vcd [--json OUT.json]
  python3 flex/judge.py --list                 the 21 adapters, one line each
  python3 flex/judge.py --show PROTOCOL        one adapter: decoder, channels, options, classes, content
  python3 flex/judge.py --tree                 fetch and check the decoder tree only

STATEMENT.json is an object: {"pins": {channel: line}, "options": {name: value}, "content": [...]}; "options" may
be left out where the conditions leave nothing to the board, and "role" and "partner" (text: the role the firmware
takes and the partner model with its documents) are copied into the verdict. For example, for RC-5:
  {"pins": {"ir": "uo0"}, "role": "transmitter", "content": [["Startbit1", 1], ["Startbit2", 1],
   ["Togglebit", 0], ["Address", 5], ["Command", 53]]} --pin CHANNEL=LINE and --option NAME=VALUE may stand in
for the first two. The cache folder is $PE_JUDGE_CACHE, or ~/.cache/pe-asic-judge, or --cache DIR; --tarball FILE
uses a copy of the tarball that is already on disk (it is checked the same way).

Exit status: 0 PASS, with a sim and an rtl record equal on every cycle; 1 FAIL; 2 the run could not be judged (a bad
statement, record or tree, or no sigrok-cli); 3 the records given pass, but rule 3 needs both a sim and an rtl record.
Python 3 standard library only, and sigrok-cli 0.7.2 on PATH.
"""
import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request

COMMIT = '71f451443029322d57376214c330b518efd84f88'
TARBALL_URL = 'https://codeload.github.com/sigrokproject/libsigrokdecode/tar.gz/' + COMMIT
TARBALL_SHA256 = 'a2fa2d6675775d64c43575febaf02c498a977c8bdc4a8dd3c7e5c87d1c5d7887'
SIGROK_VERSION = '0.7.2'

LINES = ['uo%d' % i for i in range(8)] + ['ui%d' % i for i in range(8)] + ['uio%d' % i for i in range(8)]
TIMESCALE = '10 ns'


class SetupError(Exception):
    """The run can't be judged: the statement, the record, the tree or the tools are wrong."""


# ---------------------------------------------------------------------------------------------------------------
# the decoder tree

def default_cache():
    if os.environ.get('PE_JUDGE_CACHE'):
        return os.environ['PE_JUDGE_CACHE']
    base = os.environ.get('XDG_CACHE_HOME') or os.path.join(os.path.expanduser('~'), '.cache')
    return os.path.join(base, 'pe-asic-judge')


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _read(path, mode='rb'):
    with open(path, mode) as fh:
        return fh.read()


def _tree_members(data):
    """The tarball's commit comment and its decoders/ files as {relative path: bytes}. Anything under decoders/ that
    is neither a folder nor a regular file, or that would leave the folder, is an error."""
    tf = tarfile.open(fileobj=io.BytesIO(data), mode='r:gz')
    comment = tf.pax_headers.get('comment')
    files = {}
    for m in tf.getmembers():
        parts = m.name.split('/')
        if len(parts) < 3 or parts[1] != 'decoders':
            continue
        rel = parts[2:]
        if m.isdir():
            continue
        if not m.isfile() or any(p in ('', '.', '..') for p in rel) or m.name.startswith('/'):
            raise SetupError('unexpected tarball member %r' % m.name)
        files['/'.join(rel)] = tf.extractfile(m).read()
    return comment, files


def tree(cache=None, tarball=None, fetch=True):
    """The checked decoders folder of libsigrokdecode at COMMIT. Returns (path, facts)."""
    cache = cache or default_cache()
    os.makedirs(cache, exist_ok=True)
    tar_path = os.path.join(cache, 'libsigrokdecode-%s.tar.gz' % COMMIT)
    if tarball:
        data = _read(tarball)
        if _sha256(data) != TARBALL_SHA256:
            raise SetupError('%s: sha256 %s, not %s' % (tarball, _sha256(data), TARBALL_SHA256))
        if not os.path.exists(tar_path):
            with open(tar_path + '.part', 'wb') as fh:
                fh.write(data)
            os.replace(tar_path + '.part', tar_path)
    if not os.path.exists(tar_path):
        if not fetch:
            raise SetupError('no tarball in %s and fetching is off' % cache)
        try:
            with urllib.request.urlopen(TARBALL_URL, timeout=120) as r:
                data = r.read()
        except OSError as e:
            raise SetupError('fetching %s: %s' % (TARBALL_URL, e))
        if _sha256(data) != TARBALL_SHA256:
            raise SetupError('fetched %s: sha256 %s, not %s' % (TARBALL_URL, _sha256(data), TARBALL_SHA256))
        with open(tar_path + '.part', 'wb') as fh:
            fh.write(data)
        os.replace(tar_path + '.part', tar_path)
    data = _read(tar_path)
    digest = _sha256(data)
    if digest != TARBALL_SHA256:
        raise SetupError('%s: sha256 %s, not %s (delete it to fetch again)' % (tar_path, digest, TARBALL_SHA256))
    try:
        comment, files = _tree_members(data)
    except (tarfile.TarError, OSError, EOFError) as e:
        raise SetupError('%s: %s' % (tar_path, e))
    if comment != COMMIT:
        raise SetupError('%s: commit comment %r, not %s' % (tar_path, comment, COMMIT))
    out = os.path.join(cache, 'libsigrokdecode-%s' % COMMIT[:7], 'decoders')
    if not os.path.isdir(out):
        tmp = out + '.part'
        if os.path.isdir(tmp):
            raise SetupError('%s exists from an unfinished unpack: delete it' % tmp)
        for rel, body in files.items():
            dest = os.path.join(tmp, *rel.split('/'))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, 'wb') as fh:
                fh.write(body)
        os.replace(tmp, out)
    have = set()
    for root, dirs, names in os.walk(out):
        for n in names:
            have.add(os.path.relpath(os.path.join(root, n), out).replace(os.sep, '/'))
    extra = sorted(have - set(files))
    missing = sorted(set(files) - have)
    changed = sorted(rel for rel in files if rel in have
                     and _read(os.path.join(out, *rel.split('/'))) != files[rel])
    if extra or missing or changed:
        raise SetupError('%s differs from the tarball: extra %s, missing %s, changed %s (delete the folder to unpack '
                         'it again)' % (out, extra[:5], missing[:5], changed[:5]))
    return out, {'commit': COMMIT, 'tarball_sha256': digest, 'files': len(files), 'path': out}


# ---------------------------------------------------------------------------------------------------------------
# the record

def read_vcd(path):
    """(timescale, names, changes, end): changes as [(tick, name, level)], end the last time stamp."""
    try:
        text = _read(path, 'r')
    except OSError as e:
        raise SetupError('%s: %s' % (path, e))
    head, sep, body = text.partition('$enddefinitions')
    if not sep:
        raise SetupError('%s: no $enddefinitions' % path)
    m = re.search(r'\$timescale\s+(.*?)\s*\$end', head, re.S)
    timescale = ' '.join(m.group(1).split()) if m else None
    ids = {}
    for m in re.finditer(r'\$var\s+(\S+)\s+(\d+)\s+(\S+)\s+(\S+)(?:\s+\[[^\]]*\])?\s+\$end', head):
        kind, width, ident, name = m.groups()
        if width != '1':
            raise SetupError('%s: %s is %s bits wide' % (path, name, width))
        ids[ident] = name
    body = body.split('$end', 1)[1] if '$end' in body else ''
    changes, t, end = [], 0, 0
    for tok in body.split():
        if tok.startswith('#'):
            t = int(tok[1:])
            end = max(end, t)
        elif tok.startswith('$'):
            continue
        elif tok[0] in '01' and tok[1:] in ids:
            changes.append((t, ids[tok[1:]], tok[0]))
        elif tok[0] in 'xXzZ' and tok[1:] in ids:
            raise SetupError('%s: %s is %s at tick %d (programs/sigrok/ records only 0 and 1)'
                             % (path, ids[tok[1:]], tok[0], t))
        else:
            raise SetupError('%s: unexpected token %r' % (path, tok))
    return timescale, list(ids.values()), changes, end


def check_record(path):
    """Rule 2: the timescale, the 24 board lines, every line's level at tick 0, and changes only at a cycle's start
    (an even tick), as programs/sigrok/ writes a record. Returns the parsed record."""
    timescale, names, changes, end = read_vcd(path)
    if timescale != TIMESCALE:
        raise SetupError('%s: timescale %r, not %r (programs/sigrok/ writes two ticks a 20 ns cycle)'
                         % (path, timescale, TIMESCALE))
    if sorted(names) != sorted(LINES) or len(names) != len(LINES):
        raise SetupError('%s: lines %s, not the 24 board lines' % (path, names))
    at0 = set(n for t, n, _ in changes if t == 0)
    if at0 != set(LINES):
        raise SetupError('%s: no level at tick 0 for %s' % (path, sorted(set(LINES) - at0)))
    odd = next((t for t, _, _ in changes if t % 2), None)
    if odd is not None or end % 2:
        raise SetupError('%s: a time stamp at odd tick %d (programs/sigrok/ writes two ticks a cycle and changes '
                         'only at a cycle\'s start)' % (path, end if odd is None else odd))
    return timescale, names, changes, end


def levels_by_tick(record):
    """The record as [(tick, levels of the 24 lines)] at each tick where a level changes, and its end tick."""
    _, names, changes, end = record
    cur = {n: None for n in LINES}
    out = []
    i = 0
    while i < len(changes):
        t = changes[i][0]
        while i < len(changes) and changes[i][0] == t:
            cur[changes[i][1]] = changes[i][2]
            i += 1
        lv = tuple(cur[n] for n in LINES)
        if not out or out[-1][1] != lv:
            out.append((t, lv))
    return out, end


def first_difference(a, b):
    """Where two records first differ, in ticks, or None when they are equal on every tick."""
    la, ea = levels_by_tick(a)
    lb, eb = levels_by_tick(b)
    for (ta, va), (tb, vb) in zip(la, lb):
        if ta != tb or va != vb:
            return min(ta, tb)
    if len(la) != len(lb):
        return (la[len(lb)][0] if len(la) > len(lb) else lb[len(la)][0])
    if ea != eb:
        return min(ea, eb)
    return None


# ---------------------------------------------------------------------------------------------------------------
# sigrok-cli

ANN = re.compile(r'^(\d+)-(\d+) ([A-Za-z0-9_]+)-(\d+): ([^:]+): (.*)$')
TEXT = re.compile(r'"((?:[^"\\]|\\.)*)"')


class Ann:
    __slots__ = ('ss', 'es', 'pd', 'cls', 'texts')

    def __init__(self, ss, es, pd, cls, texts):
        self.ss, self.es, self.pd, self.cls, self.texts = ss, es, pd, cls, texts

    @property
    def text(self):
        return self.texts[0] if self.texts else ''

    @property
    def last(self):
        return self.texts[-1] if self.texts else ''

    def summary(self):
        return {'sample': self.ss, 'class': self.cls, 'text': self.text}


def sigrok_cli():
    path = shutil.which('sigrok-cli')
    if not path:
        raise SetupError('sigrok-cli is not on PATH (the rules name sigrok-cli %s)' % SIGROK_VERSION)
    p = subprocess.run([path, '--version'], capture_output=True, text=True)
    m = re.search(r'sigrok-cli (\S+)', p.stdout)
    return path, (m.group(1) if m else 'unknown')


def run_decoder(vcd, decoder, channels, options, input_options, decoders_dir, sigrok=None):
    """One decoder over one VCD, every annotation with its class (sigrok-cli prints the class at log level 4).
    Returns (command, annotations, problems, exit status, standard error)."""
    sigrok = sigrok or sigrok_cli()[0]
    stack = ':'.join([decoder] + ['%s=%s' % kv for kv in list(channels.items()) + list(options.items())])
    cmd = [sigrok, '-l', '4', '-i', vcd]
    for opt in input_options:
        cmd += ['-I', opt]
    cmd += ['-P', stack, '-A', decoder]
    env = dict(os.environ, SIGROKDECODE_DIR=decoders_dir, PYTHONDONTWRITEBYTECODE='1')
    env.pop('PYTHONPATH', None)
    p = subprocess.run(cmd, capture_output=True, text=True, env=env)
    anns = []
    for line in p.stdout.splitlines():
        m = ANN.match(line)
        if m and m.group(3) == decoder:
            anns.append(Ann(int(m.group(1)), int(m.group(2)), m.group(3), m.group(5).strip(),
                            [t.replace('\\"', '"').replace('\\\\', '\\') for t in TEXT.findall(m.group(6))]))
    problems = []
    if p.returncode:
        tail = [ln for ln in p.stderr.strip().splitlines() if ln.strip()][-1:]
        problems.append('sigrok-cli exit %d: %s' % (p.returncode, tail))
    for line in p.stderr.splitlines():
        if ('Traceback' in line or 'No channel with name' in line or re.search(r'srd: \w*Error', line)
                or re.search(r'[Ff]ailed to (load|create|initiali)', line)):
            problems.append(line.strip())
    return ' '.join(cmd[1:]), anns, problems, p.returncode, p.stderr


# ---------------------------------------------------------------------------------------------------------------
# content: from a decoder's annotations to the list the expected content is compared with

def _hex(s):
    return int(s, 16)


def c_am230x(anns):
    """[class, text] of the humidity, temperature and checksum results, e.g. ['humidity', 'Humidity: 65.2 %'] and
    ['checksum', 'Checksum: OK']. The checksum result is content so that a reading without its checksum byte fails
    (README rule 3, "checksums and parities included"); 'Checksum: not OK' is also an error text."""
    return [[a.cls, a.text] for a in anns if a.cls in ('humidity', 'temperature', 'checksum')]


def c_dali(anns):
    """The texts of the 'raw' class: 'Startbit: 1' then 'Raw data: XX' twice for a forward frame, or 'Reply: XX' for a
    backward frame."""
    return [a.text for a in anns if a.cls == 'raw']


DCF77_FIELDS = ('start-of-minute', 'special-bit', 'call-bit', 'summer-time', 'cest', 'cet', 'leap-second',
                'start-of-time', 'minute', 'minute-parity', 'hour', 'hour-parity', 'day', 'day-of-week', 'month',
                'year', 'date-parity')


def c_dcf77(anns):
    """The texts of the decoder's field classes in order, e.g. 'Minutes: 0', 'Minute parity: OK', 'CET: in effect'.
    The three parity results are content so that a minute without a parity bit fails (README rule 3, "checksums and
    parities included"); 'INVALID!' is also an error text."""
    return [a.text for a in anns if a.cls in DCF77_FIELDS]


def c_dsi(anns):
    """'Data: XX' (raw) and 'Level: N%' (level) texts, in order."""
    return [a.text for a in anns if (a.cls == 'raw' and a.text.startswith('Data:'))
            or (a.cls == 'level' and a.text.startswith('Level'))]


def c_em4100(anns):
    """[tag ID, stop bit] for each Tag annotation, as integers (the decoder prints a Tag only when every parity
    passes). The stop bit is the bit the decoder read in the stop bit's place: it labels the stop bit without
    checking it."""
    out, last_bit, stop = [], None, None
    for a in anns:
        if a.cls == 'bit':
            last_bit = int(a.text) if a.text in ('0', '1') else None
        elif a.cls == 'stopbit':
            stop = last_bit
        elif a.cls == 'tag' and a.text.startswith('Tag: '):
            out.append([_hex(a.text.split(': ', 1)[1]), stop])
            stop = None
    return out


EM4305_CMDS = ('Login', 'Write word', 'Read word', 'Disable', 'Protect')


def c_em4305(anns):
    """The command name, then ['Bits', the command's bits as the decoder read them, e.g. '0010101...'], then 'Addr: N'
    as an integer and each 'Data: XX' as an integer (each row's bits in sent order read as an MSB-first byte), for
    every command; password fields as integers too. The bit string carries the parities, the stop bit and the
    address's two zero bits, which the decoder labels without checking."""
    out, cur, bits = [], [], ''
    for a in anns:
        if a.cls == 'bit_value':
            cur.append(a.text)
        elif a.cls == 'write_mode_exit':
            bits, cur = ''.join(cur), []
        elif a.cls == 'opcode' and a.text in EM4305_CMDS:
            out.append(a.text)
            out.append(['Bits', bits])
        elif a.cls in ('address', 'data', 'password', 'lock') and re.match(r'(Addr|Data|Password|Lock): ', a.text):
            k, v = a.text.split(': ', 1)
            out.append([k, int(v, 10) if k == 'Addr' else _hex(v)])
    return out


def c_ieee488(anns):
    """Each byte as the 'raw' class prints it ('/48' for a byte sent under ATN, '37' for a data byte) and 'EOI' where
    the decoder marks the end of a talker's data."""
    return [a.text for a in anns if a.cls in ('raw', 'eoi')]


def c_ir_rc5(anns):
    """[field, value] for Startbit1, Startbit2, Togglebit, Address and Command, in order."""
    out = []
    for a in anns:
        m = re.match(r'(Startbit1|Startbit2|Togglebit|Address|Command): (\d+)', a.text)
        if m:
            out.append([m.group(1), int(m.group(2))])
    return out


def c_ir_rc6(anns):
    """[field, toggle, address, data] per frame: the last Field and Toggle before each Address and Data, None where a
    frame printed none. The decoder prints its Field and Toggle lines again when a step leaves 6 bits, so those alone
    are not counted."""
    out, field, toggle, addr = [], None, None, None
    for a in anns:
        m = re.match(r'(Field|Toggle|Address|Data): ([0-9A-Fa-f]+)', a.text)
        if not m:
            continue
        k, v = m.groups()
        if k == 'Field':
            field = int(v)
        elif k == 'Toggle':
            toggle = int(v)
        elif k == 'Address':
            addr = _hex(v)
        else:
            out.append([field, toggle, addr, _hex(v)])
            field, toggle, addr = None, None, None
    return out


def c_ir_sirc(anns):
    """For each message: ['bits', the number of bits the decoder read after its start (12, 15 or 20)], then [class,
    value] for command, address and extended, the values as integers. The count tells a 12-bit message from a 15-bit
    one with the same values."""
    out, n = [], 0
    for a in anns:
        if a.cls == 'start':
            n = 0
        elif a.cls == 'bit':
            n += 1
        elif a.cls in ('command', 'address', 'extended'):
            if a.cls == 'command':
                out.append(['bits', n])
            m = re.search(r'0x([0-9A-Fa-f]+)', a.text)
            out.append([a.cls, _hex(m.group(1)) if m else a.text])
    return out


MAPLE_FIELDS = ('size', 'source', 'dest', 'command', 'data', 'checksum')
MAPLE_PATTERNS = ('start', 'start-with-crc', 'end', 'occupancy', 'reset')


def c_maple_bus(anns):
    """One list per frame or pattern, in the order they crossed the bus: a frame is its start pattern's class
    ('start' or 'start-with-crc'), its bytes as integers (size, source, destination, command, data and checksum, as
    the decoder classes them), then 'end' when the decoder saw the end pattern; an occupancy or reset pattern is a list
    of its own, ['occupancy'] or ['reset']."""
    frames = []
    for a in anns:
        if a.cls in ('start', 'start-with-crc', 'occupancy', 'reset'):
            frames.append([a.cls])
        elif a.cls == 'end':
            if not frames:
                frames.append([])
            frames[-1].append('end')
        elif a.cls in MAPLE_FIELDS and re.fullmatch(r'[A-Za-z]+: [0-9A-F]{2}', a.text):
            if not frames:
                frames.append([])
            frames[-1].append(_hex(a.text[-2:]))
    return frames


def c_mcs48(anns):
    """[address, data] for each ROM read the decoder prints as 'AAAA:DD', as integers."""
    out = []
    for a in anns:
        m = re.fullmatch(r'([0-9A-Fa-f]+):([0-9A-Fa-f]{2})', a.text)
        if a.cls == 'romdata' and m:
            out.append([_hex(m.group(1)), _hex(m.group(2))])
    return out


def c_pjdl(anns):
    """The text of each frame ('frame_bytes'), e.g. 'INIT 2c 06 07 41 42 5a WAIT 06'."""
    return [a.text for a in anns if a.cls == 'frame_bytes']


def c_qi(anns):
    """One list per packet, of its bytes as integers (header, message, checksum), closed by the decoder's checksum
    annotation."""
    packets, cur = [], []
    for a in anns:
        if a.cls == 'byte-data':
            cur.append(_hex(a.text))
        elif a.cls in ('packet-checksum-ok', 'packet-checksum-err'):
            packets.append(cur)
            cur = []
    if cur:
        packets.append(cur)
    return packets


def c_rc_encode(anns):
    """Each code word as its 12 bit letters (0, 1, f, or U for a bit the decoder couldn't read), ended by a sync; a
    word the trace ends inside gets ' (no sync)'."""
    bits, words = [], []
    for a in anns:
        if a.cls in ('bit-0', 'bit-1', 'bit-f', 'bit-U'):
            bits.append(a.text)
        elif a.cls == 'bit-sync':
            words.append(''.join(bits))
            bits = []
    if bits:
        words.append(''.join(bits) + ' (no sync)')
    return words


def c_sae_j1850_vpw(anns):
    """One list per frame (from a SOF), of its bytes as integers, the CRC byte included."""
    frames = []
    for a in anns:
        if a.cls == 'sof':
            frames.append([])
        elif a.cls == 'byte':
            if not frames:
                frames.append([])
            frames[-1].append(_hex(a.text))
    return frames


def c_sda2506(anns):
    """[class, text] for the 'cmd' class ('read', 'Write to AA: DD', 'Erase: AA') and the 'databyte' class (the
    fields 'addr: AA', 'CB: XX', 'read: AA', 'data: DD', and each byte read, 'DD'), as the decoder prints them."""
    return [[a.cls, a.text] for a in anns if a.cls in ('cmd', 'databyte')]


SLE_BYTES = ('atr_byte', 'cmd_byte', 'out_byte', 'proc_byte')


def c_sle44xx(anns):
    """[class, byte] for the answer to reset, command, outgoing data and processing bytes, as integers."""
    return [[a.cls, _hex(a.last)] for a in anns if a.cls in SLE_BYTES and re.fullmatch(r'[0-9a-fA-F]{2}', a.last)]


def c_spdif(anns):
    """One list per subframe: [preamble letter, audio sample as an integer, validity bit, user bit, channel status
    bit, parity bit], from the preamble to the parity bit; the decoder checks neither parity nor channel status. A
    subframe the trace ends inside, before the decoder has printed its parity bit, is not content."""
    out = []
    for a in anns:
        if a.cls == 'preamble':
            out.append([a.text.split()[-1] if a.text.startswith('Preamble') else 'U'])
        elif not out:
            continue
        elif a.cls == 'sample':
            out[-1].append(_hex(a.text.split('0x', 1)[1]))
        elif a.cls == 'validity':
            out[-1].append(0 if a.text == 'V' else 1)
        elif a.cls in ('subcode', 'chan_stat', 'parity'):
            out[-1].append(int(a.text.split(': ', 1)[1]))
    if out and len(out[-1]) < 6:
        out.pop()
    return out


def c_t55xx(anns):
    """For each write: the opcode as its two bits ('10'), the lock bit, the password (password write) and the data
    as integers, and the address."""
    out = []
    for a in anns:
        m = re.match(r'(Opcode|Lock|Password|Data|Addr): ([0-9A-Fa-f]+)$', a.text)
        if a.cls in ('opcode', 'lock', 'password', 'data', 'address') and m:
            k, v = m.groups()
            out.append(v if k == 'Opcode' else [k, _hex(v)])
    return out


def c_wiegand(anns):
    """The texts of the stream-state class, e.g. '26 bits 0011...' for a frame."""
    return [a.text for a in anns if a.cls == 'state']


# ---------------------------------------------------------------------------------------------------------------
# the adapters: what the conditions table and each protocol's section allow, and how each decoder reports

class Adapter:
    def __init__(self, name, channels, content, content_classes, error_classes=(), error_texts=(), optional=(),
                 fixed=None, stated=None, input_options=(), drop_first=None, notes=''):
        self.name = self.decoder = name
        self.channels = tuple(channels)            # decoder channels the statement must map to board lines
        self.optional = tuple(optional)            # decoder channels it may map
        self.fixed = dict(fixed or {})             # options the conditions fix (passed even where they are defaults)
        self.stated = dict(stated or {})           # options the board states before the run: {name: allowed values}
        self.input_options = tuple(input_options)  # sigrok-cli -I options
        self.content = content
        self.content_classes = tuple(content_classes)
        self.error_classes = tuple(error_classes)
        self.error_texts = tuple(error_texts)      # (class, text): the text inside any of the annotation's texts
        self.drop_first = drop_first               # the published sentence that lets the first item go undecoded
        self.notes = notes

    def describe(self):
        return {'protocol': self.name, 'decoder': self.decoder, 'channels': list(self.channels),
                'optional_channels': list(self.optional), 'fixed_options': self.fixed,
                'stated_options': {k: list(v) for k, v in self.stated.items()},
                'input_options': list(self.input_options), 'content_classes': list(self.content_classes),
                'content': ' '.join((self.content.__doc__ or '').split()),
                'error_classes': list(self.error_classes),
                'error_texts': [list(x) for x in self.error_texts], 'drop_first': self.drop_first,
                'notes': self.notes}


ADAPTERS = {a.name: a for a in [
    Adapter('maple_bus', ['sdcka', 'sdckb'], c_maple_bus, MAPLE_FIELDS + MAPLE_PATTERNS,
            error_classes=('frame-error', 'checksum-error', 'size-error'),
            error_texts=(('source', 'Frame error'),),
            notes='Both directions decode on the same two lines. The decoder files a frame error under its source '
                  'class, and checks a frame\'s size only at its end pattern, so the end pattern is content.'),
    Adapter('spdif', ['data'], c_spdif, ('preamble', 'sample', 'validity', 'subcode', 'chan_stat', 'parity'),
            error_texts=(('preamble', 'Unknown Prea'),),
            notes='The trace starts from idle at a block start (B preamble). The decoder spends the first pulses on '
                  'finding its three pulse widths: on a stream from idle at a B preamble whose first subframe has a '
                  '0 bit, the first decoded subframe is the second one. It decodes each bit at the edge after it, so '
                  'the subframe the trace ends in is incomplete. The expected content is the subframes sent from the '
                  'one the decoder can first decode to the last one followed by another.'),
    Adapter('mcs48', ['ale', 'psen'] + ['d%d' % i for i in range(8)] + ['a%d' % i for i in range(8, 12)], c_mcs48,
            ('romdata',), optional=('a12',),
            notes='The decoder reports no errors, so the address:data pairs are the whole judgement.'),
    Adapter('ieee488', ['atn', 'clk', 'dio1'], c_ieee488, ('raw', 'eoi'), error_classes=('warning',),
            notes='The serial (IEC) form: ATN, CLK and DATA, with DATA on the decoder\'s dio1.'),
    Adapter('sda2506', ['clk', 'd', 'ce'], c_sda2506, ('cmd', 'databyte'), error_classes=('warning',),
            input_options=('vcd:downsample=200',),
            notes='Decoded at 500 kHz (README rule 2). The decoder defines a warning class and never uses it.'),
    Adapter('sle44xx', ['rst', 'clk', 'io'], c_sle44xx, SLE_BYTES,
            notes='The decoder reports no errors; the bytes are the whole judgement.'),
    Adapter('qi', ['qi'], c_qi, ('byte-data', 'packet-checksum-ok'),
            error_classes=('byte-error', 'packet-checksum-err'),
            error_texts=(('packet-checksum-ok', 'Checksum error'), ('packet-checksum-ok', 'ERR')),
            notes='The decoder raises on packets 0x06 and 0x81 (the conditions: the firmware sends neither). It puts '
                  '"Checksum error" in its packet-checksum-ok class.'),
    Adapter('em4100', ['data'], c_em4100, ('tag', 'bit', 'stopbit'), error_classes=('rowparity-err', 'colparity-err'),
            error_texts=((None, 'ERROR'),), stated={'polarity': ('active-low', 'active-high')},
            drop_first='PREDICTIONS.md, em4100: "the first frame may be lost while it locks, so the trace carries '
                       'at least two frames"',
            notes='polarity is stated with the firmware, to match the board\'s modulator. The decoder labels the stop '
                  'bit without checking it, so its value is content.'),
    Adapter('em4305', ['data'], c_em4305, ('opcode', 'address', 'data', 'password', 'lock', 'bit_value',
                                           'write_mode_exit'),
            error_texts=(('opcode', 'failed'), ('opcode', 'Fail'), ('opcode', 'error'), ('opcode', 'Error'),
                         ('opcode', 'Invalid')),
            notes='The judged line carries the carrier. Parity and stop-bit errors share the opcode class with the '
                  'commands; the decoder names an undefined command "Invalid". It labels the address\'s two zero '
                  'bits without checking them, so each command\'s bits are content.'),
    Adapter('t55xx', ['data'], c_t55xx, ('opcode', 'lock', 'password', 'data', 'address'),
            notes='The judged line carries the carrier. The decoder reports no errors; the fields are the whole '
                  'judgement.'),
    Adapter('am230x', ['sda'], c_am230x, ('humidity', 'temperature', 'checksum'), error_texts=(('checksum', 'not OK'),),
            notes='"Checksum: not OK" is in the ordinary checksum class. The checksum result is content too, so a '
                  'reading without its checksum byte fails.'),
    Adapter('wiegand', ['d0', 'd1'], c_wiegand, ('state',), error_texts=(('state', 'invalid'),),
            stated={'bitwidth_ms': ('1', '2', '4', '8', '16', '32')},
            notes='bitwidth_ms is stated with the firmware, above its pulse interval, start to start. The decoder '
                  'checks neither parity, so the expected bit string carries them.'),
    Adapter('pjdl', ['data'], c_pjdl, ('frame_bytes',), error_classes=('sync_loss',), fixed={'mode': '1'},
            notes='Mode 1, the default. The decoder\'s sync-loss warning is switched off in its code and it checks no '
                  'CRC, so the expected bytes carry PJON\'s CRC.'),
    Adapter('sae_j1850_vpw', ['data'], c_sae_j1850_vpw, ('sof', 'byte'), error_classes=('warn',),
            notes='The judged line is active high. The decoder checks no CRC, so the expected bytes carry it.'),
    Adapter('dali', ['dali'], c_dali, ('raw',), stated={'polarity': ('active-low', 'active-high')},
            notes='polarity is stated with the firmware, to match the transceiver. The decoder reports no errors.'),
    Adapter('dsi', ['dsi'], c_dsi, ('raw', 'level'), fixed={'polarity': 'active-high'},
            notes='Active-high, the default. The decoder reports no errors.'),
    Adapter('dcf77', ['data'], c_dcf77, DCF77_FIELDS, error_classes=('warning',),
            error_texts=(('minute-parity', 'INVALID'), ('hour-parity', 'INVALID'), ('date-parity', 'INVALID')),
            notes='Parity results print in field classes as "INVALID!". They are content too, so a minute without '
                  'a parity bit fails.'),
    Adapter('ir_rc5', ['ir'], c_ir_rc5, ('startbit1', 'startbit2', 'togglebit-0', 'togglebit-1', 'address',
                                         'command'), fixed={'polarity': 'active-high'},
            notes='The envelope line, active-high; the carrier isn\'t judged. The decoder reports no errors.'),
    Adapter('ir_rc6', ['ir'], c_ir_rc6, ('field', 'togglebit', 'address', 'command'),
            notes='The envelope line; the carrier isn\'t judged. The decoder reports no errors.'),
    Adapter('ir_sirc', ['ir'], c_ir_sirc, ('command', 'address', 'extended', 'start', 'bit'),
            error_classes=('warning',),
            notes='The envelope line, the decoder\'s default polarity; the carrier isn\'t judged. The number of bits '
                  'in each message is content.'),
    Adapter('rc_encode', ['data'], c_rc_encode, ('bit-0', 'bit-1', 'bit-f', 'bit-sync'), error_classes=('bit-U',),
            fixed={'linecoding': 'SC52x2/HX22x2'},
            notes='The default line coding. A bit the decoder can\'t read shows only as U, in its own class.'),
]}

# the classes of each decoder that are neither content nor errors (bits, structure, results that repeat content)
IGNORED = {
    'maple_bus': ('bit',),
    'spdif': ('bitrate', 'bit', 'aux'),
    'mcs48': (),
    'ieee488': ('bit', 'cmd', 'laddr', 'taddr', 'saddr', 'data', 'pp', 'text', 'periph'),
    'sda2506': ('cmdbit', 'databit'),
    'sle44xx': ('reset_sym', 'intr_sym', 'start_sym', 'stop_sym', 'bit_sym', 'atr_data', 'cmd_data', 'out_data',
                'proc_data'),
    'qi': ('bit', 'byte-start', 'byte-info', 'packet-data'),
    'em4100': ('header', 'version-customer', 'data', 'rowparity-ok', 'colparity-ok'),
    'em4305': ('first_field_stop', 'write_gap', 'bit', 'bitrate'),
    't55xx': ('bit_value', 'start_gap', 'write_gap', 'write_mode_exit', 'bit', 'bitrate'),
    'am230x': ('start', 'response', 'bit', 'end', 'byte'),
    'wiegand': ('bit',),
    'pjdl': ('cs_busy', 'cs_idle', 'bit_pad', 'bit_low', 'bit_data', 'bit_short', 'byte', 'frame_init',
             'frame_wait'),
    'sae_j1850_vpw': ('bit', 'ifs', 'prio', 'dest', 'src', 'mode', 'data', 'csum', 'm1_pid'),
    'dali': ('bit', 'startbit', 'sbit', 'ybit', 'address', 'command', 'reply'),
    'dsi': ('bit', 'startbit'),
    'dcf77': ('raw-bit', 'unknown-bit'),
    'ir_rc5': ('bit',),
    'ir_rc6': ('bit', 'sync', 'startbit'),
    'ir_sirc': ('agc', 'pause', 'remote'),
    'rc_encode': ('pin', 'code-word-addr', 'code-word-data'),
}

ERRCLS = re.compile(r'err|warn|fail|invalid', re.I)   # a backstop: a class named so is an error class anywhere


# ---------------------------------------------------------------------------------------------------------------
# the rules

def _norm(x):
    return json.loads(json.dumps(x))


def options_for(adapter, stated):
    """The options to run with: the fixed ones and the stated ones, after checking each against the conditions."""
    stated = {k: str(v) for k, v in (stated or {}).items()}
    out = dict(adapter.fixed)
    bad = []
    for k, v in stated.items():
        if k in adapter.fixed:
            if v != adapter.fixed[k]:
                bad.append('%s=%s: the conditions fix %s=%s' % (k, v, k, adapter.fixed[k]))
        elif k in adapter.stated:
            if v not in adapter.stated[k]:
                bad.append('%s=%s: not one of %s' % (k, v, list(adapter.stated[k])))
            else:
                out[k] = v
        else:
            bad.append('%s=%s: the conditions allow no such option for %s' % (k, v, adapter.name))
    missing = [k for k in adapter.stated if k not in stated]
    if missing:
        bad.append('%s: stated with the firmware, and missing from the statement' % ', '.join(missing))
    return out, bad


def channels_for(adapter, pins):
    bad = []
    for ch in adapter.channels:
        if ch not in pins:
            bad.append('channel %s has no line' % ch)
    for ch, line in pins.items():
        if ch not in adapter.channels and ch not in adapter.optional:
            bad.append('%s is not a channel the conditions name for %s' % (ch, adapter.name))
        if line not in LINES:
            bad.append('%s=%s: not a board line' % (ch, line))
    lines = list(pins.values())
    if len(set(lines)) != len(lines):
        bad.append('two channels on one line: %s' % pins)
    return bad


def compare(adapter, got, expected):
    """None when the content agrees, else the evidence. The first item may be missing only where the adapter's
    published sentence allows it."""
    got, expected = _norm(got), _norm(expected)
    if got == expected:
        return None
    if adapter.drop_first and len(expected) >= 2 and got == expected[1:]:
        return None
    i = next((k for k, (g, e) in enumerate(zip(got, expected)) if g != e), min(len(got), len(expected)))
    return {'items_decoded': len(got), 'items_expected': len(expected), 'first_difference': i,
            'decoded_there': got[i] if i < len(got) else None, 'expected_there': expected[i] if i < len(expected)
            else None}


def judge_annotations(adapter, anns, problems, expected):
    """Rule 3, items 2 to 4, on one decode. Returns the broken rules, each with its evidence."""
    broken = []
    if problems:
        broken.append({'rule': 'exception', 'evidence': problems[:4]})
    errs = [a for a in anns if a.cls in adapter.error_classes or ERRCLS.search(a.cls)]
    if errs:
        broken.append({'rule': 'error class', 'evidence': [a.summary() for a in errs[:6]], 'count': len(errs)})
    texts = [a for a in anns if a not in errs and any((c is None or c == a.cls) and any(t in x for x in a.texts)
                                                      for c, t in adapter.error_texts)]
    if texts:
        broken.append({'rule': 'error text', 'evidence': [a.summary() for a in texts[:6]], 'count': len(texts)})
    got = adapter.content(anns)
    diff = compare(adapter, got, expected)
    if diff:
        broken.append({'rule': 'content', 'evidence': diff})
    return broken, _norm(got)


def classes_seen(anns):
    out = {}
    for a in anns:
        out[a.cls] = out.get(a.cls, 0) + 1
    return out


def judge(protocol, records, statement, cache=None, tarball=None, fetch=True):
    """The verdict on one result. records: {label: VCD path}, label 'sim' or 'rtl' (or any other word);
    statement: {'pins': ..., 'options': ..., 'content': [...]}. Raises SetupError when it can't judge."""
    if protocol not in ADAPTERS:
        raise SetupError('%s is not one of the 21: %s' % (protocol, ', '.join(sorted(ADAPTERS))))
    a = ADAPTERS[protocol]
    if not isinstance(statement, dict) or 'content' not in statement or not isinstance(statement['content'], list):
        raise SetupError('the statement needs "content", a list')
    pins = dict(statement.get('pins') or {})
    if not records:
        raise SetupError('no record given')
    decoders_dir, tree_facts = tree(cache, tarball, fetch)
    sigrok, version = sigrok_cli()
    out = {'protocol': protocol, 'decoder': a.decoder, 'tree': {k: tree_facts[k] for k in ('commit',
                                                                                         'tarball_sha256', 'files')},
           'sigrok_cli': version, 'pins': pins, 'stated_options': statement.get('options') or {},
           'role': statement.get('role'), 'partner': statement.get('partner'),
           'expected': _norm(statement['content']), 'records': {}, 'broken': []}
    if version != SIGROK_VERSION:
        out['broken'].append({'rule': 'tools', 'evidence': 'sigrok-cli %s, the rules name %s' % (version,
                                                                                                SIGROK_VERSION)})
    options, bad_opt = options_for(a, statement.get('options'))
    bad = bad_opt + channels_for(a, pins)
    out['options'] = options
    out['input_options'] = list(a.input_options)
    if bad:
        out['broken'].append({'rule': 'conditions', 'evidence': bad})
    parsed = {label: check_record(path) for label, path in records.items()}
    if not bad:
        for label, path in records.items():
            cmd, anns, problems, status, _ = run_decoder(path, a.decoder, pins, options, a.input_options,
                                                         decoders_dir, sigrok)
            broken, got = judge_annotations(a, anns, problems, statement['content'])
            out['records'][label] = {'vcd': path, 'command': cmd, 'exit': status,
                                     'verdict': 'FAIL' if broken else 'PASS', 'broken': broken, 'decoded': got,
                                     'classes': classes_seen(anns)}
            for b in broken:
                out['broken'].append(dict(b, record=label))
    labels = list(records)
    if len(labels) >= 2:
        diffs = {}
        for other in labels[1:]:
            d = first_difference(parsed[labels[0]], parsed[other])
            if d is not None:
                diffs[other] = d
        out['records_equal'] = not diffs
        if diffs:
            out['broken'].append({'rule': 'records differ', 'evidence': {
                '%s against %s' % (k, labels[0]): 'first at tick %d (cycle %d)' % (v, v // 2)
                for k, v in diffs.items()}})
    out['complete'] = 'sim' in records and 'rtl' in records and out.get('records_equal', False)
    out['verdict'] = 'FAIL' if out['broken'] else 'PASS'
    out['line'] = text_line(out)
    return out


def text_line(v):
    recs = ', '.join(v['records']) or 'no record decoded'
    if v['verdict'] == 'PASS':
        eq = ' (equal on every cycle)' if v.get('records_equal') else ''
        part = '' if v['complete'] else '; rule 3 asks for both the sim and the rtl record'
        n = len(next(iter(v['records'].values()))['decoded']) if v['records'] else 0
        return 'PASS %s: %s%s, %d content items as expected%s' % (v['protocol'], recs, eq, n, part)
    parts = []
    for b in v['broken']:
        ev = b['evidence']
        if b['rule'] == 'content':
            ev = 'item %d decoded %s, expected %s (%d decoded, %d expected)' % (
                ev['first_difference'], json.dumps(ev['decoded_there']), json.dumps(ev['expected_there']),
                ev['items_decoded'], ev['items_expected'])
        elif b['rule'] in ('error class', 'error text'):
            ev = '; '.join('%s %r at sample %d' % (e['class'], e['text'], e['sample']) for e in ev[:2])
        elif isinstance(ev, list):
            ev = '; '.join(str(e) for e in ev[:2])
        parts.append('%s%s: %s' % (b['rule'], ' (%s)' % b['record'] if 'record' in b else '', ev))
    return 'FAIL %s: %s' % (v['protocol'], ' | '.join(parts))


# ---------------------------------------------------------------------------------------------------------------
# command line

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('protocol', nargs='?')
    ap.add_argument('statement', nargs='?', help='a JSON file: {"pins": ..., "options": ..., "content": [...]}')
    ap.add_argument('--vcd', action='append', default=[], metavar='LABEL=FILE', help='a record: sim=..., rtl=...')
    ap.add_argument('--pin', action='append', default=[], metavar='CHANNEL=LINE')
    ap.add_argument('--option', action='append', default=[], metavar='NAME=VALUE')
    ap.add_argument('--json', metavar='FILE', help='write the verdict as JSON (- for standard output)')
    ap.add_argument('--cache', metavar='DIR')
    ap.add_argument('--tarball', metavar='FILE')
    ap.add_argument('--no-fetch', action='store_true', help='never download; the tarball must be in the cache')
    ap.add_argument('--list', action='store_true')
    ap.add_argument('--show', metavar='PROTOCOL')
    ap.add_argument('--tree', action='store_true')
    args = ap.parse_args(argv)
    try:
        if args.list:
            for name in sorted(ADAPTERS):
                a = ADAPTERS[name]
                print('%-14s channels %s; options %s%s' % (name, ','.join(a.channels), dict(a.fixed, **{
                    k: 'stated' for k in a.stated}) or '-', '; ' + ' '.join(a.input_options) if a.input_options
                    else ''))
            return 0
        if args.show:
            if args.show not in ADAPTERS:
                raise SetupError('%s is not one of the 21' % args.show)
            print(json.dumps(ADAPTERS[args.show].describe(), indent=1))
            return 0
        if args.tree:
            path, facts = tree(args.cache, args.tarball, not args.no_fetch)
            print('tree ok: commit %s, tarball sha256 %s, %d files in %s' % (facts['commit'], facts['tarball_sha256'],
                                                                           facts['files'], path))
            return 0
        if not args.protocol or not args.statement:
            ap.error('give PROTOCOL and STATEMENT, or --list, --show or --tree')
        try:
            statement = json.loads(_read(args.statement, 'r'))
        except (OSError, ValueError) as e:
            raise SetupError('%s: %s' % (args.statement, e))
        if not isinstance(statement, dict) or not isinstance(statement.get('pins', {}), dict) \
                or not isinstance(statement.get('options', {}), dict):
            raise SetupError('%s: give an object with "pins" and "options" objects and a "content" list'
                             % args.statement)
        for flag, key in ((args.pin, 'pins'), (args.option, 'options')):
            for kv in flag:
                k, sep, v = kv.partition('=')
                if not sep:
                    raise SetupError('%s: give NAME=VALUE' % kv)
                cur = statement.setdefault(key, {})
                if k in cur and str(cur[k]) != v:
                    raise SetupError('%s: the statement says %s=%s' % (kv, k, cur[k]))
                cur[k] = v
        records = {}
        for kv in args.vcd:
            k, sep, v = kv.partition('=')
            if not sep:
                k, v = 'record%d' % (len(records) + 1), kv
            if k in records:
                raise SetupError('two records labelled %s' % k)
            records[k] = v
        v = judge(args.protocol, records, statement, args.cache, args.tarball, not args.no_fetch)
    except SetupError as e:
        print('CANNOT JUDGE: %s' % e)
        return 2
    if args.json == '-':
        print(json.dumps(v, indent=1))
    elif args.json:
        with open(args.json, 'w') as fh:
            json.dump(v, fh, indent=1)
            fh.write('\n')
    print(v['line'])
    if v['verdict'] != 'PASS':
        return 1
    return 0 if v['complete'] else 3


if __name__ == '__main__':
    sys.exit(main())
