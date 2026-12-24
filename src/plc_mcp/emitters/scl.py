"""Siemens SCL external source for TIA Portal (S7-1200/S7-1500).

One legacy program becomes one FUNCTION_BLOCK. What differs from the CODESYS
draft, with the source for each rule ("TIA help" = docs.tia.siemens.cloud,
STEP 7 V20/V21.1 information system):

  - one text for TIA Portal V12 to V21.1: only wording documented or seen in
    all releases is used. docs/IDE-HANDOFF.md lists the evidence per release
  - 7-bit ASCII when the comments allow it, else UTF-8 with BOM. V20 help,
    "Basics of using external source files" lists no UTF-8 without BOM; the
    Openness manuals V15 and V16 support ASCII only
  - comments start with "//": V21.1 help, rules for external source files.
    Only an (*UNMAPPED ...*) hole inside a statement stays as it is
  - only RETAIN and DB_SPECIFIC exist as section attributes, and single-tag
    retentivity needs optimized access: TIA help, "Declaration sections"
  - on-delay timers are TON_TIME multi-instances: TIA help, "TON: Generate
    on-delay". No {InstructionName ...} pragma: exports before V15 call it
    OriginalPartName, and before V15 a source with a pinned instruction
    version changed the whole program to it (V15 readme, p. 47)
  - edges are stored bits, not R_TRIG/F_TRIG, which an S7-1200 only has from
    firmware V4.0 (S7-1200 Easy Book, 03/2014)
  - counters are plain edge-and-count logic, not CTU_INT. TIA help, "CTU:
    Count up" says to use a counter at a single point of the program (MELSEC
    counts and resets in different networks) and makes an optimized
    multi-instance retentive (a non-latched MELSEC C is not)
  - SHL/SHR with named IN/N parameters: TIA help, "SHL: Shift left"
  - local names carry '#' and a type prefix, because M100, D10 or A0 are
    address identifiers: TIA help, "Keywords and reserved identifiers"

Not generated in TIA Portal yet; see feature_list.json
`tia-source-import-validation`.
"""
from __future__ import annotations

import re
from typing import Optional

from ..analysis.semantics import require_emittable
from ..ir import Device, DeviceClass, Program, validate_iec_identifier
from ..targets import TIA_UNICODE_FROM, TIA_VERSIONS, Target, get_target
from .st import (FIRST_SCAN, Translator, VarDecl, draft_header,
                 flags_by_step, neutralize_comment, network_header,
                 sorted_decls)

TIA_TARGET = "siemens_tia"
BOM = "\ufeff"

_PREFIX = {DeviceClass.INTERNAL: "x", DeviceClass.LATCH: "x",
           DeviceClass.DATA: "i", DeviceClass.FILE: "i"}
_TIA_TYPE = {"BOOL": "Bool", "INT": "Int", "DINT": "DInt",
             "TON": "TON_TIME"}
# signs this tool writes itself, in plain ASCII
_PLAIN = str.maketrans({"\u2122": "(TM)", "\u2014": "-", "\u2013": "-",
                        "\u2192": "->", "\u2264": "<=", "\u2265": ">=",
                        "\u00d7": "x"})
# a (* comment *) with nothing but blanks after it on its line
_TAIL_COMMENT = re.compile(r"\(\*((?:(?!\*\)).)*)\*\)[ \t]*$", re.S | re.M)


class SclTranslator(Translator):

    rising_fb = False

    def _base_name(self, d: Device) -> str:
        return _PREFIX.get(d.dclass, "") + super()._base_name(d)

    def _q(self, name: str, kind: str) -> str:
        self.used.add(name)
        return f"#{name}"

    def _local(self, name: str, iec_type: str, comment: str) -> str:
        return "#" + super()._local(name, iec_type, comment)

    def _shift(self, fn: str, value: str) -> str:
        return f"{fn}(IN := {value}, N := 16)"

    # ------------------------------------------------- counters without CTU
    def _counter_var(self, d: Device, prefix: str, iec_type: str) -> str:
        name = prefix + self._base_name(d)
        what = {"x": "contact", "i": "current value"}[prefix]
        sym = self.prog.symbols.get(d.raw, "")
        self._declare(name, iec_type, "mem",
                      comment=f"{d.raw} {what} {sym}".strip())
        return self._q(name, "mem")

    def counter_contact(self, d: Device) -> str:
        return self._counter_var(d, "x", "BOOL")

    def counter_value(self, d: Device) -> str:
        return self._counter_var(d, "i", "INT")

    def counter_call(self, d: Device, cond: str, pv: str, step: int
                     ) -> list[str]:
        run, edge = self._edge(f"rtS{step}", cond, True,
                               f"{d.raw} count edge (step {step})")
        cv, q = self.counter_value(d), self.counter_contact(d)
        return run + [
            f"IF {edge} AND ({cv} < 32767) THEN {cv} := {cv} + 1; END_IF;",
            f"{q} := ({cv} >= {pv});"]

    def counter_reset(self, d: Device) -> str:
        return (f"{self.counter_value(d)} := 0; "
                f"{self.counter_contact(d)} := FALSE;")


def _decl(v: VarDecl) -> str:
    init = f" := {v.init}" if v.init is not None else ""
    com = f"   // {neutralize_comment(v.comment)}" if v.comment else ""
    return f"      {v.name} : {_TIA_TYPE[v.iec_type]}{init};{com}"


def _line_comments(text: str) -> str:
    def convert(m: re.Match) -> str:
        lines = [ln.strip() for ln in m.group(1).strip().split("\n")]
        return "\n".join(f"// {ln}".rstrip() for ln in lines)
    return _TAIL_COMMENT.sub(convert, text)


def scl_file_text(text: str, ide_version: Optional[str] = None
                  ) -> tuple[str, bool]:
    """(file content, True when characters had to be escaped).

    Emitted code is ASCII; only comments copied from the source program can
    hold other characters. For a release before TIA_UNICODE_FROM they are
    written as escapes like \\u5165, so nothing is lost or guessed.
    """
    if text.isascii():
        return text, False
    if ide_version and TIA_VERSIONS.index(ide_version) \
            < TIA_VERSIONS.index(TIA_UNICODE_FROM):
        return text.encode("ascii", "backslashreplace").decode("ascii"), True
    return BOM + text, False


def _section(keyword: str, decls) -> list[str]:
    decls = list(decls)
    if not decls:
        return []
    return [f"   {keyword}", *map(_decl, decls), "   END_VAR", ""]


def emit_tia_scl(prog: Program, fb_name: str = "FB_Converted",
                 naming: str = "legacy", timer_base_ms: int = 100,
                 target: Optional[Target] = None) -> str:
    """SCL source text. Writers of .scl files pass it through
    scl_file_text(). Raises EmissionRefused like every other emitter."""
    return translate_scl(prog, fb_name, naming, timer_base_ms, target)[0]


def translate_scl(prog: Program, fb_name: str, naming: str,
                  timer_base_ms: int, target: Optional[Target]
                  ) -> tuple[str, list[VarDecl]]:
    """(source text, input and output declarations)."""
    validate_iec_identifier(fb_name, "fb_name")
    flags = require_emittable(prog, fb_name)
    tgt = target or get_target(TIA_TARGET, for_emit=True)
    tr = SclTranslator(prog, tgt, naming=naming, timer_base_ms=timer_base_ms)
    by_step = flags_by_step(flags)
    body: list[str] = []
    for rung in prog.rungs:
        body += network_header(rung, by_step) + tr.translate_rung(rung) + [""]
    body.append(f"#{FIRST_SCAN} := FALSE;  // end of scan")

    def of(*kinds):
        return sorted_decls(v for v in tr.decls.values() if v.kind in kinds)

    static = of("mem", "fb") + sorted_decls(tr.locals.values())
    text = "\n".join([
        f'FUNCTION_BLOCK "{fb_name}"',
        "{ S7_Optimized_Access := 'TRUE' }",
        "VERSION : 0.1",
        *_section("VAR_INPUT", of("input")),
        *_section("VAR_OUTPUT", of("output")),
        *_section("VAR RETAIN", of("retain")),
        *_section("VAR", static),
        "BEGIN",
        draft_header(fb_name, prog, tgt, timer_base_ms, flags),
        *body,
        "END_FUNCTION_BLOCK", ""])
    # "(/*" would open a TIA multilingual comment
    text = _line_comments(text.translate(_PLAIN).replace("(/*", "(/ *"))
    return text, of("input", "output")
