"""Siemens SCL external source for TIA Portal (S7-1200/S7-1500).

One legacy program becomes one FUNCTION_BLOCK. What differs from the CODESYS
draft, with the source for each rule ("TIA help" = docs.tia.siemens.cloud,
STEP 7 V20/V21.1 information system):

  - file encoding UTF-8 *with BOM*: TIA help, "Basics of using external
    source files" does not list UTF-8 without BOM
  - only RETAIN and DB_SPECIFIC exist as section attributes, and single-tag
    retentivity needs optimized access: TIA help, "Declaration sections"
  - on-delay timers are TON_TIME multi-instances: TIA help, "TON: Generate
    on-delay". The {InstructionName ...} pragma is what exported sources
    carry; whether it is mandatory is not documented [VERIFY]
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

from typing import Optional

from ..analysis.semantics import require_emittable
from ..ir import Device, DeviceClass, Program, validate_iec_identifier
from ..targets import Target, get_target
from .st import (FIRST_SCAN, Translator, VarDecl, draft_header,
                 flags_by_step, neutralize_comment, network_header,
                 sorted_decls)

TIA_TARGET = "siemens_tia"
BOM = "\ufeff"

_PREFIX = {DeviceClass.INTERNAL: "x", DeviceClass.LATCH: "x",
           DeviceClass.DATA: "i", DeviceClass.FILE: "i"}
_TIA_FB = {"TON": "TON_TIME", "R_TRIG": "R_TRIG", "F_TRIG": "F_TRIG"}
_TIA_TYPE = {"BOOL": "Bool", "INT": "Int", "DINT": "DInt"}


class SclTranslator(Translator):

    def _base_name(self, d: Device) -> str:
        return _PREFIX.get(d.dclass, "") + super()._base_name(d)

    def _q(self, name: str, kind: str) -> str:
        self.used.add(name)
        return f"#{name}"

    def _local_fb(self, name: str, fb: str, comment: str) -> str:
        return "#" + super()._local_fb(name, fb, comment)

    def _temp(self, name, a) -> str:
        return "#" + super()._temp(name, a)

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
        edge = self._local_fb(f"rtS{step}", "R_TRIG",
                              f"{d.raw} count edge (step {step})")
        cv, q = self.counter_value(d), self.counter_contact(d)
        return [f"{edge}(CLK := {cond});",
                f"IF {edge}.Q AND ({cv} < 32767) THEN {cv} := {cv} + 1; "
                f"END_IF;",
                f"{q} := ({cv} >= {pv});"]

    def counter_reset(self, d: Device) -> str:
        return (f"{self.counter_value(d)} := 0; "
                f"{self.counter_contact(d)} := FALSE;")


def _decl(v: VarDecl) -> str:
    fb = _TIA_FB.get(v.iec_type)
    kind = (f" {{InstructionName := '{fb}'; LibVersion := '1.0'}} : {fb}"
            if fb else f" : {_TIA_TYPE[v.iec_type]}")
    init = f" := {v.init}" if v.init is not None else ""
    com = f"   // {neutralize_comment(v.comment)}" if v.comment else ""
    return f"      {v.name}{kind}{init};{com}"


def _section(keyword: str, decls) -> list[str]:
    decls = list(decls)
    if not decls:
        return []
    return [f"   {keyword}", *map(_decl, decls), "   END_VAR", ""]


def emit_tia_scl(prog: Program, fb_name: str = "FB_Converted",
                 naming: str = "legacy", timer_base_ms: int = 100,
                 target: Optional[Target] = None) -> str:
    """SCL source text without BOM (writers of .scl files must add it).
    Raises EmissionRefused like every other emitter."""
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
    return text.replace("(/*", "(/ *"), of("input", "output")
