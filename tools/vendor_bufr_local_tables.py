"""Make custom_components/live_track_weather/vendor/bufr_local_tables/: a centre's local BUFR tables, in pybufrkit's form.

Some services put their own (local) descriptors in the BUFR they publish; a decoder cannot read past one it does not
know. Deutscher Wetterdienst's national SYNOP collection on WMO WIS2 uses DWD's local descriptors (centre 78,
sub-centre 0, local table version 8 in December 2026). DWD publishes its local descriptors for people to read
(dwd.de, Meteorological Codes, "BUFR extensions national"); ecCodes (ECMWF, Apache-2.0) carries them as tables a
program can read. This tool converts ecCodes' element.table and sequence.def for one centre, sub-centre and local
version into pybufrkit's TableB.json and TableD.json, which bufr_obs hands the decoder as its local tables.

Input: the two files from ecmwf/eccodes at a stated commit, definitions/bufr/tables/0/local/<version>/<centre>/<sub>/,
and that commit's LICENSE and NOTICE.

    python tools/vendor_bufr_local_tables.py --src <folder holding element.table, sequence.def, LICENSE, NOTICE>
        --commit <ecCodes commit> --centre 78 --subcentre 0 --version 8
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re

DEST = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "live_track_weather" / "vendor" / "bufr_local_tables"

README = """# Local BUFR tables

Local descriptors some services use in the BUFR they publish, in pybufrkit's table form
(`0/<centre>_<sub-centre>/<local table version>/`). Made by `tools/vendor_bufr_local_tables.py`; do not edit by hand.

| Folder | Centre | From |
|---|---|---|
{rows}

The tables come from ecCodes (ECMWF, <https://github.com/ecmwf/eccodes>, Apache-2.0: `LICENSE` and `NOTICE` in this
folder), `definitions/bufr/tables/0/local/`, converted from ecCodes' `element.table` and `sequence.def` without
changing an entry. Deutscher Wetterdienst publishes its local descriptors on dwd.de (Meteorological Codes, BUFR
extensions national). Code and flag table texts are not included: `code_and_flag.json` is empty, and a code is
decoded as its number.
"""


def element_table(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        f = line.split("|")
        if len(f) < 8 or not re.fullmatch(r"\d{6}", f[0]):
            raise SystemExit(f"element.table: a line this tool does not read: {line!r}")
        crex = (f[8] if len(f) > 8 and f[8] else "NA",
                int(f[9]) if len(f) > 9 and f[9] else 0,
                int(f[10]) if len(f) > 10 and f[10] else 0)
        out[f[0]] = [f[3], f[4], int(f[5]), int(f[6]), int(f[7]), *crex]
    return out


def sequence_def(text: str) -> dict:
    out = {}
    for code, body in re.findall(r'"(\d{6})"\s*=\s*\[([^\]]*)\]', text):
        members = re.findall(r"\d{6}", body)
        if not members:
            raise SystemExit(f"sequence.def: {code} has no members")
        out[code] = ["", members]
    if not out:
        raise SystemExit("sequence.def: no sequences read")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, type=pathlib.Path)
    ap.add_argument("--commit", required=True)
    ap.add_argument("--centre", required=True, type=int)
    ap.add_argument("--subcentre", required=True, type=int)
    ap.add_argument("--version", required=True, type=int)
    a = ap.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", a.commit):
        raise SystemExit("--commit: the full 40-character ecCodes commit")
    raw = {n: (a.src / n).read_bytes() for n in ("element.table", "sequence.def", "LICENSE", "NOTICE")}
    table_b = element_table(raw["element.table"].decode("utf-8"))
    table_d = sequence_def(raw["sequence.def"].decode("utf-8"))
    folder = DEST / "0" / f"{a.centre}_{a.subcentre}" / str(a.version)
    folder.mkdir(parents=True, exist_ok=True)
    dump = lambda o: (json.dumps(o, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    (folder / "TableB.json").write_bytes(dump(table_b))
    (folder / "TableD.json").write_bytes(dump(table_d))
    (folder / "code_and_flag.json").write_bytes(b"{}\n")
    source = {"from": "ecmwf/eccodes", "commit": a.commit,
              "path": f"definitions/bufr/tables/0/local/{a.version}/{a.centre}/{a.subcentre}/",
              "sha256": {n: hashlib.sha256(raw[n]).hexdigest() for n in ("element.table", "sequence.def")},
              "elements": len(table_b), "sequences": len(table_d)}
    (folder / "SOURCE.json").write_bytes(dump(source))
    for n in ("LICENSE", "NOTICE"):
        (DEST / n).write_bytes(raw[n].replace(b"\r\n", b"\n"))
    rows = []
    for src in sorted(DEST.glob("0/*/*/SOURCE.json")):
        s = json.loads(src.read_text(encoding="utf-8"))
        rel = src.parent.relative_to(DEST).as_posix()
        centre = rel.split("/")[1].split("_")[0]
        name = {"78": "Deutscher Wetterdienst (DWD)"}.get(centre, f"centre {centre}")
        rows.append(f"| `{rel}/` | {name} | ecCodes `{s['commit'][:12]}`, `{s['path']}`: {s['elements']} elements, "
                    f"{s['sequences']} sequences |")
    (DEST / "README.md").write_bytes(README.format(rows="\n".join(rows)).encode("utf-8"))
    print(f"{folder}: {len(table_b)} elements, {len(table_d)} sequences")


if __name__ == "__main__":
    main()
