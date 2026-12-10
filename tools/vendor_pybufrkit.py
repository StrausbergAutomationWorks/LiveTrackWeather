"""Vendor pybufrkit's decoding side into custom_components/live_track_weather/vendor/pybufrkit/.

pybufrkit (https://github.com/ywangd/pybufrkit, MIT, Yang Wang) decodes WMO BUFR in pure Python. As published it
cannot run inside Home Assistant: it reads bits with the bitstring package, and Home Assistant's own Python ships
bitstring 5, which no longer has the BitStream class pybufrkit uses (pybufrkit issue #49). This copy:

- keeps the 16 modules the decoder and the query need, and drops the command line, encoder, renderer and table
  download tool;
- replaces bitops.py with a bit reader on Python's own int (no bitstring);
- replaces six (Python 2 compatibility) with a two-line local shim, so it needs nothing outside the standard library;
- makes its imports relative, so it lives inside this integration;
- ships the WMO tables of master version 43 only, and reads every message with them (WMO only adds to the tables, so
  the newest reads older messages); pybufrkit's own fallback went to version 33 and logged a warning each time,
  which is now a debug line.

Input: the release's source tarball from PyPI, checked against PyPI's SHA-256 below.

    python tools/vendor_pybufrkit.py --sdist <path to pybufrkit-0.2.25.tar.gz> --sha256 <PyPI's SHA-256 for it>
"""

from __future__ import annotations

import argparse
import hashlib
import io
import pathlib
import re
import shutil
import tarfile

VERSION = "0.2.25"
TABLES = "43"
KEEP = ["bufr", "coder", "constants", "dataprocessor", "dataquery", "decoder", "descriptors", "errors", "mdquery",
        "query", "script", "tables", "templatecompiler", "templatedata", "utils"]
DEST = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "live_track_weather" / "vendor" / "pybufrkit"

BITOPS = '''"""
pybufrkit.bitops, reader only, on Python's own int (vendored; see VENDORED.md).

The published module read bits with the bitstring package, whose version 5 (shipped inside Home Assistant) no
longer has BitStream. Encoding is not vendored, so there is no writer.
"""
import abc

from .constants import NBITS_PER_BYTE, NUMERIC_MISSING_VALUES
from .errors import BitReadError


class BitReader(object):
    @abc.abstractmethod
    def get_pos(self):
        """Retrieve the bit position for next read"""

    def read(self, data_type, nbits):
        """Read nbits for value of given type"""
        func = getattr(self, 'read_' + data_type)
        if data_type == 'bytes':
            return func(nbits // NBITS_PER_BYTE)
        elif data_type == 'bool':
            return func()
        else:
            return func(nbits)

    def read_uint_or_none(self, nbits):
        value = self.read_uint(nbits)
        if nbits > 1 and value == NUMERIC_MISSING_VALUES[nbits]:
            value = None
        return value


class IntBitReader(BitReader):
    """Reads big-endian bit fields from bytes held as one Python int."""

    def __init__(self, s):
        self.nbits_total = len(s) * NBITS_PER_BYTE
        self.value = int.from_bytes(s, 'big')
        self.pos = 0

    def get_pos(self):
        return self.pos

    def read_uint(self, nbits):
        if nbits <= 0:
            return 0
        if self.pos + nbits > self.nbits_total:
            raise BitReadError('cannot read {} bits at bit {} of {}'.format(nbits, self.pos, self.nbits_total))
        self.pos += nbits
        return (self.value >> (self.nbits_total - self.pos)) & ((1 << nbits) - 1)

    def read_bytes(self, nbytes):
        return self.read_uint(nbytes * NBITS_PER_BYTE).to_bytes(nbytes, 'big') if nbytes > 0 else b''

    def read_bool(self):
        return bool(self.read_uint(1))

    def read_bin(self, nbits):
        return format(self.read_uint(nbits), '0{}b'.format(nbits)) if nbits > 0 else ''

    def read_int(self, nbits):
        return (-1 if self.read_bool() else 1) * self.read_uint(nbits - 1)


def get_bit_reader(s):
    """Initialise and return a BitReader for the given byte string."""
    return IntBitReader(s)
'''

SIX = '''"""The few names of six (Python 2 compatibility) pybufrkit uses, on Python 3 (vendored; see VENDORED.md)."""
PY2 = False
text_type = str
binary_type = bytes
'''

INIT = '''"""pybufrkit {v}, decoding side, vendored into Live Track Weather.

Source: https://github.com/ywangd/pybufrkit (MIT, Copyright (c) 2016 Yang Wang; LICENSE in this folder). What was
changed and why: VENDORED.md in this folder. Import modules directly, e.g. ``from .decoder import Decoder``.
"""
'''.format(v=VERSION)

VENDORED = '''# pybufrkit, vendored

pybufrkit {v} by Yang Wang, <https://github.com/ywangd/pybufrkit>, MIT (LICENSE in this folder). Made by
`tools/vendor_pybufrkit.py` from the release's source tarball on PyPI (SHA-256 `{{sha}}`). Run it again to remake this
folder; do not edit the files here by hand.

Changed from the release, and why:

- **bitops.py** is a bit reader on Python's own int. The published one read bits with the bitstring package, and
  bitstring 5, which Home Assistant ships in its own Python, no longer has the BitStream class it used (pybufrkit
  issue #49). Encoding is not vendored, so there is no writer.
- **six** (Python 2 compatibility) is replaced by `_six.py`, which names the three things used; `six.moves` imports of
  built-ins are dropped. Nothing outside the standard library is needed.
- Imports are relative, so the package lives inside this integration.
- **Tables:** only the WMO tables of master version {t} are shipped, and every message is read with them (WMO adds
  to the tables and does not change entries, so the newest reads older messages). tables.py's default master
  version is {t} (it was 33), and its fallback messages are debug lines, not a warning for every message.
- Not vendored: the command line, the encoder, the renderer, the table download tool and the tests.
'''.format(v=VERSION, t=TABLES)

EDITS = {
    # file: [(old, new, expected count)]
    "tables.py": [("DEFAULT_MASTER_TABLE_VERSION = 33", "DEFAULT_MASTER_TABLE_VERSION = " + TABLES, 1),
                  ("log.warning('Fallback to default master table version", "log.debug('Fallback to default master table version", 1),
                  ("log.warning('Fallback to default local sub-centre", "log.debug('Fallback to default local sub-centre", 1)],
}


def _rewrite(name: str, src: str) -> tuple[str, list]:
    notes = []
    out = src
    out, n = re.subn(r"^(\s*)from pybufrkit\.(\w+) import", r"\1from .\2 import", out, flags=re.M)
    notes.append(f"{n} relative imports")
    if re.search(r"^\s*import pybufrkit", out, re.M):
        raise SystemExit(f"{name}: an 'import pybufrkit' this tool does not handle")
    out, n = re.subn(r"^import six$", "from . import _six as six", out, flags=re.M)
    notes.append(f"six shim {n}")
    m = re.findall(r"^from six\.moves import (.+)$", out, re.M)
    for names in m:
        builtins = {"range", "zip", "map", "filter", "input"}
        got = {x.strip() for x in names.split(",")}
        if not got <= builtins:
            raise SystemExit(f"{name}: six.moves names this tool does not handle: {got - builtins}")
    out, n = re.subn(r"^from six\.moves import .+\n", "", out, flags=re.M)
    notes.append(f"six.moves lines dropped {n}")
    if "six.moves." in out:
        for attr in set(re.findall(r"six\.moves\.(\w+)", out)):
            if attr not in ("range", "zip", "map", "filter"):
                raise SystemExit(f"{name}: six.moves.{attr} not handled")
        out = re.sub(r"six\.moves\.(\w+)", r"\1", out)
        notes.append("six.moves.<builtin> -> builtin")
    for old, new, count in EDITS.get(name, []):
        if out.count(old) != count:
            raise SystemExit(f"{name}: {out.count(old)} matches of {old!r}, expected {count}")
        out = out.replace(old, new)
        notes.append(f"edit: {new[:50]}")
    if re.search(r"\bsix\.(?!text_type|binary_type|PY2)\w+", out):
        raise SystemExit(f"{name}: a six name the shim does not provide: {re.findall(r'six\.\w+', out)}")
    return out, notes


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sdist", required=True, type=pathlib.Path)
    ap.add_argument("--sha256", required=True, help="the SHA-256 PyPI lists for the tarball")
    a = ap.parse_args()
    raw = a.sdist.read_bytes()
    if hashlib.sha256(raw).hexdigest() != a.sha256.lower():
        raise SystemExit("the tarball's SHA-256 does not match")
    tf = tarfile.open(fileobj=io.BytesIO(raw))
    root = f"pybufrkit-{VERSION}/"
    get = lambda p: tf.extractfile(root + p).read()
    files: dict[str, bytes] = {}
    report = []
    for k in KEEP:
        text, notes = _rewrite(f"{k}.py", get(f"pybufrkit/{k}.py").decode("utf-8"))
        files[f"{k}.py"] = text.encode("utf-8")
        report.append(f"{k}.py: " + "; ".join(notes))
    files["bitops.py"] = BITOPS.encode("utf-8")
    files["_six.py"] = SIX.encode("utf-8")
    files["__init__.py"] = INIT.encode("utf-8")
    files["LICENSE"] = get("LICENSE")
    files["VENDORED.md"] = VENDORED.format(sha=a.sha256.lower()).encode("utf-8")
    for m in tf.getmembers():
        rel = m.name[len(root):]
        if m.isfile() and (rel.startswith("pybufrkit/definitions/")
                           or rel.startswith(f"pybufrkit/tables/0/0_0/{TABLES}/")):
            files[rel[len("pybufrkit/"):]] = tf.extractfile(m).read()
    if DEST.exists():
        shutil.rmtree(DEST)
    for rel, b in sorted(files.items()):
        p = DEST / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b.replace(b"\r\n", b"\n") if rel.endswith((".py", ".json", ".md")) or rel == "LICENSE" else b)
    vendor_init = DEST.parent / "__init__.py"
    vendor_init.write_text('"""Third-party code vendored into Live Track Weather; each folder carries its licence."""\n',
                           encoding="utf-8")
    print(f"{len(files)} files, {sum(len(b) for b in files.values())} bytes into {DEST}")
    print("\n".join(report))


if __name__ == "__main__":
    main()
