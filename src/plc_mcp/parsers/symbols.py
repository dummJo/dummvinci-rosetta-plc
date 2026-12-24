"""External device-comment import.

Real projects keep device comments outside the instruction list: GX Developer
/ GX Works export them separately as CSV (often Shift-JIS on Japanese-origin
machines). This loader is deliberately tolerant about layout and strict about
content:

  * delimiter per line: tab, comma or semicolon (quotes honoured), else the
    first whitespace run;
  * first field must look like a MELSEC device (X8B, M500, D279, ZR10...);
    title rows, headers and junk are never guessed at. They are kept as
    skipped rows, which H9 reports and H11 screens;
  * every filled field after the device belongs to the description: exports
    can carry a label or a second language next to the comment;
  * encoding: UTF-16 with BOM, UTF-8 (with or without BOM), then cp932
    (Shift-JIS), then latin-1 as a lossless last resort — the one used is
    reported.

Merging never silently overwrites: when a device already has a comment
(e.g. from an inline [SYMBOLS] section) and the external text differs, the
existing comment is kept and the disagreement is recorded in
prog.meta["symbol_conflicts"] for the engineer.
"""
from __future__ import annotations

import codecs
import csv
import re
import unicodedata
from pathlib import Path
from typing import Optional, Union

from ..ir import Program, device_key

# incl. SM, SD, ZR. A digit is required so that a header such as "FACE"
# is no device; XA and YB are.
_DEVICE_RX = re.compile(r"^(?=[XY]|.*\d)[A-Z]{1,2}[0-9A-F]+$")


def decode_bytes(data: bytes) -> tuple[str, str]:
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        try:
            return data.decode("utf-16"), "utf-16"
        except UnicodeDecodeError:
            pass
    for enc, label in (("utf-8-sig", "utf-8"), ("cp932", "cp932")):
        try:
            return data.decode(enc), label
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1"), "latin-1"


def read_text_file(path: Union[str, Path]) -> tuple[str, str]:
    return decode_bytes(Path(path).read_bytes())


def _fields(line: str) -> list[str]:
    for delim in ("\t", ",", ";"):
        if delim in line:
            row = next(csv.reader([line], delimiter=delim), [])
            return [f.strip() for f in row]
    return line.strip().split(None, 1)


def load_symbols(source: Union[str, Path], as_text: bool = False
                 ) -> tuple[dict[str, str], dict]:
    """Load device comments from a file path or from raw text. `as_text`
    turns off path detection (server: a client must opt in to file reads)."""
    if not as_text and (isinstance(source, Path) or (
            isinstance(source, str) and "\n" not in source
            and len(source) < 1024 and Path(source).is_file())):
        text, encoding = read_text_file(source)
    else:
        text, encoding = str(source), "text"
    symbols: dict[str, str] = {}
    empty = 0
    skipped: list[str] = []
    duplicates = []
    for line in text.splitlines():
        if not line.strip():
            continue
        f = _fields(line)
        dev = unicodedata.normalize("NFKC", f[0]).upper() if f else ""
        comment = " | ".join(dict.fromkeys(x for x in f[1:] if x))
        if not _DEVICE_RX.match(dev):
            skipped.append(line.strip())
            continue
        if not comment:                  # a device nobody described
            empty += 1
            continue
        dev = device_key(dev)
        if symbols.setdefault(dev, comment) != comment:
            duplicates.append({"device": dev, "kept": symbols[dev],
                               "external": comment})
    if not symbols and not empty and text.strip():
        raise ValueError(
            "no device comments found in the symbol list. Expected one "
            "device per line, such as 'X10,pump start'. First line: "
            f"{text.strip().splitlines()[0][:80]!r}. For a file, check the "
            "path option (source_is_path)")
    return symbols, {"loaded": len(symbols), "skipped_rows": len(skipped),
                     "encoding": encoding, "duplicates_in_file": duplicates,
                     "skipped_text": skipped}


def merge_symbols(prog: Program, symbols: dict[str, str],
                  source: str = "external",
                  stats: Optional[dict] = None) -> list[dict]:
    """`stats` is the second result of load_symbols."""
    stats = stats or {}
    rows = stats.get("skipped_text", [])
    if rows:
        prog.meta.setdefault("skipped_symbol_rows", []).extend(rows)
    conflicts = prog.meta.setdefault("symbol_conflicts", [])
    new = []
    for dev, comment in symbols.items():
        cur = prog.symbols.get(dev)
        if cur is None:
            prog.symbols[dev] = comment
        elif cur.strip() != comment.strip():
            c = {"device": dev, "kept": cur, "external": comment,
                 "source": source}
            conflicts.append(c)
            new.append(c)
    for d in stats.get("duplicates_in_file", []):
        c = {**d, "source": source}
        conflicts.append(c)
        new.append(c)
    prog.meta.setdefault("symbol_sources", []).append(source)
    return new
