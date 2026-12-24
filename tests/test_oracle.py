"""Semantic oracle: execute source IL and emitted ST, compare the traces.

Two interpreters that share no code with the converter run side by side:
tests/oracle/melsec_vm.py (raw IL text) and tests/oracle/st_vm.py (emitted
ST). See their docstrings for which semantics are documented and which are
assumed.

    python tests/test_oracle.py                       the committed tests
    python tests/test_oracle.py --campaign N [SEED]   large random campaign

What is compared: after every scan, every M/L/Y bit, T/C contact and D/R word
the program names. Equality is exact. The random programs run at scan time =
timer base, where the two timer models coincide, so NO timer tolerance is
needed or applied there. The real-clock difference is measured separately in
test_timer_switching_time_tolerance with an explicit bound.

Every draft now carries TODO [Hx|severity] findings. ADVISORY names the codes
that sit on a network the emitter did translate; they do not stop the
comparison. "equal" therefore means: the translated text behaves like the
source. It does not close the finding. Any other marker (UNTRANSLATED,
UNMAPPED, H3, H4, ...) makes a program not comparable.

KNOWN_DEFECTS lists silent mistranslations that are still open. It is a
ratchet: a defect that no longer reproduces fails the test until its entry is
moved to CASES (translated correctly) or LOUD (now carries a marker). Random
programs may differ from the source only in ways one of those entries
explains, and the explanation is checked by execution, not by pattern.
"""
from __future__ import annotations

import random
import re
import sys
from collections import Counter
from dataclasses import dataclass
from itertools import combinations

from _util import run_module, sample  # noqa: F401  (sets sys.path)

from oracle.melsec_vm import (MelsecVM, QUIRKS, canon, devices, read_list,
                              written_words)
from oracle.st_vm import NotComparable, StCompileError, StVM

from plc_mcp.analysis.semantics import EmissionRefused
from plc_mcp.emitters.project import ProjectOptions, emit_project
from plc_mcp.emitters.scl import emit_tia_scl, scl_file_text
from plc_mcp.emitters.st import emit_st
from plc_mcp.parsers.melsec import parse_melsec_il

BASE_MS = 100
ABB, STRICT, TIA = "abb_ac500_v3", "generic_plcopen", "siemens_tia"
CDS4 = "codesys_v4"
# (target, networks per POU); None = single-POU emitter
MODES = [(ABB, None), (STRICT, None), (ABB, 0), (ABB, 2), (STRICT, 0),
         (CDS4, None), (CDS4, 2), (TIA, None)]
ADVISORY = ("H1-ALWAYS-OFF-SERIES", "H2-SPECIAL-RELAY", "H8-MULTI-COIL",
            "H9-STEP-ORDER", "H9-STEP-GAP", "H12-WIDE-RESULT",
            "H13-PULSE-EXECUTION", "H14-TIMER-BASE", "H15-TIMER-PRESET")


# A T device anywhere but in a contact, OUT T or RST T is its current value,
# which the strict target leaves as an open name (unit of TIME_TO_DINT)
_T_VALUE = re.compile(r"^\s*\d+\s+(?!(?:LD|AND|OR)[PF]?\s|LDI\s|ANI\s|ORI\s|"
                      r"OUT\s|RST\s).*\bT\d", re.M)


def modes(il: str) -> list:
    return [m for m in MODES
            if m[0] != STRICT or not _T_VALUE.search(il)]


# ------------------------------------------------------------------- harness
def st_name(tok: str, scl: bool = False) -> tuple[str, str | None]:
    """Device token -> (variable, FB member) under legacy naming."""
    kind, n = canon(tok)
    tok = f"{n:X}" if kind in "XY" else str(n)
    tok = kind + ("" if tok[0].isdigit() else "0") + tok
    if scl and kind == "T":
        return f"t{tok}_Q", None
    if scl and kind in "MLDR":
        return {"D": "i", "R": "i"}.get(kind, "x") + tok, None
    return {"X": (f"xDI_{tok}", None), "Y": (f"xDO_{tok}", None),
            "T": (f"t{tok}", "Q"), "C": (f"c{tok}_Q", None)}.get(
                kind, (tok, None))


def build_st(il: str, mode=(ABB, None), advisory=ADVISORY) -> StVM:
    target, seg = mode
    prog = parse_melsec_il(il)
    if target == TIA:
        return StVM(scl_file_text(emit_tia_scl(prog))[0], advisory=advisory)
    kw = {"fb_namespace": "Standard" if target == CDS4 else "",
          "advisory": advisory}
    if seg is None:
        text = emit_st(prog, target=target)
        # matiec converts in seconds (iec_std_lib.h), this VM in ms
        assert target != STRICT or "DINT_TO_TIME" not in text
        return StVM(text, **kw)
    m = emit_project([(prog, {})],
                     ProjectOptions(target=target, max_networks_per_pou=seg))
    files = m.codesys4_files() if target == CDS4 else m.st_files()
    return StVM(files, main=m.main_pous[0], **kw)


def il_trace(il: str, stim, watch, scan_ms=BASE_MS, **kw) -> list[tuple]:
    vm = MelsecVM(il, base_ms=BASE_MS, **kw)
    out = []
    for xs in stim:
        vm.scan({canon(t)[1]: v for t, v in xs.items()}, scan_ms)
        out.append(tuple(vm.read(t) for t in watch))
    return out


def st_trace(vm: StVM, stim, watch, scan_ms=BASE_MS) -> list[tuple]:
    cells = []
    for tok in watch:
        name, member = st_name(tok, vm.scl)
        obj = vm.find(name)
        cells.append(obj.io[member] if member else obj)
    out = []
    for xs in stim:
        vm.scan({st_name(t)[0]: v for t, v in xs.items()}, scan_ms)
        out.append(tuple(c.v for c in cells))
    return out


def stimulus(**bits: str) -> list[dict[str, bool]]:
    """stimulus(X0="0110") -> one dict per scan."""
    n = {len(v) for v in bits.values()}
    assert len(n) == 1, "stimulus strings differ in length"
    return [{k: v[i] == "1" for k, v in bits.items()} for i in range(n.pop())]


def idle(scans: int) -> list[dict[str, bool]]:
    return [{} for _ in range(scans)]


def show(column) -> str:
    return "".join("01"[v] if isinstance(v, bool) else f"{v} "
                   for v in column).strip()


def watched(il: str) -> list[str]:
    """Everything the program names except inputs and accumulators. The
    contact of a T or C no OUT drives is constant OFF and SCL does not
    declare it, so it is left out."""
    driven = {ops[0] for _, mn, ops in read_list(il) if mn == "OUT"}
    return [t for t in devices(il) if canon(t)[0] not in "XA"
            and (canon(t)[0] not in "TC" or t in driven)]


def explain(il, stim, watch, st, quirks=tuple(QUIRKS)):
    """Smallest set of named quirks that turns the MELSEC trace into exactly
    the ST trace; () if equal; None if nothing explains it. Quirks of open
    KNOWN_DEFECTS are tried first, because two quirks can coincide on one
    trace and only the others mean a new defect."""
    quirks = sorted(quirks, key=lambda q: q not in OPEN_QUIRKS)
    for n in range(len(quirks) + 1):
        for qs in combinations(quirks, n):
            if il_trace(il, stim, watch, quirks=qs) == st:
                return qs
    return None


# --------------------------------------------------------- hand-written cases
@dataclass
class Case:
    """expected: hand-derived from the instruction definitions, one string of
    0/1 per bit device or a list of ints per word device."""
    name: str
    il: str
    stim: list
    expected: dict


def _il(text: str) -> str:
    """Number the instructions so cases stay readable: 'LD X0 | OUT Y0'."""
    return "\n".join(f"{i} {t.strip()}"
                     for i, t in enumerate(text.split("|")))


CASES = [
    Case("series-parallel blocks",
         _il("LD X0|OR X1|LD X2|ORI X3|ANB|OUT Y0|"
             "LD X0|AND X1|LDI X2|AND X3|ORB|OUT Y1"),
         stimulus(X0="0110", X1="0011", X2="0101", X3="0110"),
         {"Y0": "0101", "Y1": "0010"}),
    Case("MPS/MRD/MPP branch conditions",
         _il("LD X0|MPS|AND X1|OUT Y0|MRD|LD X2|OR X3|ANB|OUT Y1|"
             "MPP|ANI X1|OUT Y2"),
         stimulus(X0="01111", X1="10101", X2="11010", X3="10000"),
         {"Y0": "00101", "Y1": "01010", "Y2": "01010"}),
    Case("nested MPS",
         _il("LD X0|MPS|AND X1|MPS|AND X2|OUT Y0|MPP|ANI X2|OUT Y1|"
             "MPP|OUT Y2"),
         stimulus(X0="0111", X1="1011", X2="1101"),
         {"Y0": "0001", "Y1": "0010", "Y2": "0111"}),
    Case("seal-in with stop",
         _il("LD X0|OR M0|ANI X1|OUT M0|LD M0|OUT Y0"),
         stimulus(X0="0100010", X1="0001000"),
         {"M0": "0110011", "Y0": "0110011"}),
    Case("coil read before and after its network: one scan delay",
         _il("LD M0|OUT Y0|LD X0|OUT M0|LD M0|OUT Y1"),
         stimulus(X0="01100"),
         {"Y0": "00110", "Y1": "01100"}),
    Case("double coil: last write wins, contact between sees the first",
         _il("LD X0|OUT M0|LD M0|OUT Y0|LD X1|OUT M0|LD M0|OUT Y1"),
         stimulus(X0="0110", X1="0011"),
         {"Y0": "0110", "Y1": "0011", "M0": "0011"}),
    Case("rising edges incl. first scan",
         _il("LDP X0|OUT Y0|LD X1|ANDP X0|OUT Y1|LD X1|ORP X0|OUT Y2|"
             "LD X0|PLS M0"),
         stimulus(X0="1101100", X1="1001001"),
         {"Y0": "1001000", "Y1": "1001000", "Y2": "1001001",
          "M0": "1001000"}),
    Case("falling edges: never in the first scan, once per ON->OFF",
         _il("LD X0|PLF M0|LD M0|SET Y0|LDF X0|OUT Y1|LD X1|ANDF X0|OUT Y2|"
             "LD X1|ORF X0|OUT Y3"),
         stimulus(X0="0011001", X1="0000100"),
         {"M0": "0000100", "Y0": "0000111", "Y1": "0000100",
          "Y2": "0000100", "Y3": "0000100"}),
    Case("two pulses to one device keep separate edge memories",
         _il("LD X0|PLS M0|LD M0|OUT Y0|LD X1|PLS M0|LD M0|OUT Y1"),
         stimulus(X0="01110", X1="00100"),
         {"Y0": "01000", "Y1": "00100"}),
    Case("falling edge of an input that is ON at power-up",
         _il("LD X0|PLF M0"), stimulus(X0="1001"), {"M0": "0100"}),
    Case("SET dominated by a later RST",
         _il("LD X0|SET M0|LD X1|RST M0"),
         stimulus(X0="010010", X1="000110"), {"M0": "011000"}),
    Case("first-scan relays",
         _il("LD M9038|MOV K7 D0|LD M9039|OUT Y0|LD M9036|OUT Y1|"
             "LD M9037|OUT Y2|LDI M9038|OUT Y3"),
         idle(3),
         {"D0": [7, 7, 7], "Y0": "011", "Y1": "111", "Y2": "000",
          "Y3": "011"}),
    Case("on-delay timer, contact and current value",
         _il("LD X0|OUT T0 K3|LD T0|OUT Y0|LD M9036|MOV T0 D0"),
         stimulus(X0="0110111110"),
         {"T0": "0000000110", "Y0": "0000000110",
          "D0": [0, 0, 1, 0, 0, 1, 2, 3, 3, 0]}),
    Case("timer with register preset",
         _il("LD M9038|MOV K2 D8|LD X0|OUT T0 D8"),
         stimulus(X0="011110"), {"T0": "000110"}),
    Case("RST T restarts a running timer",
         _il("LD X0|OUT T0 K2|LD X1|RST T0"),
         stimulus(X0="1111111", X1="0001000"), {"T0": "0010001"}),
    Case("counter: edge counting, latch until RST with the input OFF",
         _il("LD X0|OUT C0 K2|LD X1|RST C0|LD C0|OUT Y0"),
         stimulus(X0="0110101000", X1="0000000010"),
         {"C0": "0000111100", "Y0": "0000111100"}),
    Case("16-bit arithmetic, both operand forms, wrap and truncation",
         _il("LD M9038|MOV K32767 D0|- D1 K7 D1|MOV K2 D2|"
             "LD X0|+ K1 D0|- D2 D1 D4|- K1 D2 |/ D1 K2 D6|* D1 K3 D10|"
             "INC D12|DEC D13"),
         stimulus(X0="010"),
         {"D0": [32767, -32768, -32768], "D4": [0, 9, 9], "D2": [2, 1, 1],
          "D6": [0, -3, -3], "D10": [0, -21, -21], "D12": [0, 1, 1],
          "D13": [0, -1, -1]}),
    Case("signed compare contacts",
         _il("LD M9038|- D0 K5 D0|LD< D0 K0|OUT Y0|LD X0|AND>= D0 K0|OUT Y1|"
             "LD X0|OR<> D0 K0|OUT Y2|LD<= D0 K1|AND= D1 K0|OUT Y3"),
         stimulus(X0="01"),
         {"Y0": "11", "Y1": "00", "Y2": "11", "Y3": "11"}),
    Case("32-bit pairs: carry into and borrow from the upper word",
         _il("LD M9038|DMOV K65535 D0|LD X0|D+ K1 D0|LD X1|D- D0 K2 D2|"
             "LD X0|D/ D0 K-7 D4"),
         stimulus(X0="010", X1="001"),
         # 65536 / -7 = -9362 remainder 2
         {"D0": [-1, 0, 0], "D1": [0, 1, 1], "D2": [0, 0, -2],
          "D3": [0, 0, 0], "D4": [0, -9362, -9362], "D5": [0, -1, -1],
          "D6": [0, 2, 2], "D7": [0, 0, 0]}),
    Case("16-bit product and remainder land in the next word",
         _il("LD M9038|MOV K300 D0|MOV K-400 D1|LD X0|* D0 D1 D2|"
             "/ D1 K7 D4|MOV D3 D6|MOV D5 D7"),
         stimulus(X0="010"),
         # -120000 = 16#FFFE_2B40; -400 / 7 = -57 remainder -1
         {"D2": [0, 0x2B40, 0x2B40], "D3": [0, -2, -2], "D4": [0, -57, -57],
          "D5": [0, -1, -1], "D6": [0, -2, -2], "D7": [0, -1, -1]}),
    Case("destination pair overlaps a source",
         _il("LD M9038|MOV K200 D0|MOV K300 D1|LD X0|* D0 D1 D1|LD X1|"
             "DMOV D1 D0"),
         stimulus(X0="0100", X1="0010"),
         {"D0": [200, 200, 60000 - 65536, 60000 - 65536],
          "D1": [300, 60000 - 65536, 0, 0], "D2": [0, 0, 0, 0]}),
    Case("32-bit compare uses both words",
         _il("LD M9038|DMOV K70000 D0|LDD> D0 K69999|OUT Y0|"
             "LD X0|ANDD= D0 K4464|OUT Y1|LD X0|ORD< D0 K0|OUT Y2|"
             "LD= D0 K4464|OUT Y3"),
         stimulus(X0="01"), {"Y0": "11", "Y1": "00", "Y2": "01",
                             "Y3": "11"}),
    Case("pulse forms run once per edge",
         _il("LD M9036|INC D9|LD X0|INCP D0|DECP D1|+P K10 D2|-P K1 D3|"
             "MOVP D9 D4|D+P K1 D6|*P D9 K2 D10|/P D9 K2 D12"),
         stimulus(X0="0111011"),
         {"D0": [0, 1, 1, 1, 1, 2, 2], "D1": [0, -1, -1, -1, -1, -2, -2],
          "D2": [0, 10, 10, 10, 10, 20, 20],
          "D3": [0, -1, -1, -1, -1, -2, -2], "D4": [0, 2, 2, 2, 2, 6, 6],
          "D6": [0, 1, 1, 1, 1, 2, 2], "D10": [0, 4, 4, 4, 4, 12, 12],
          "D12": [0, 1, 1, 1, 1, 3, 3]}),
    Case("Q special relays",
         _il("LD SM400|OUT Y0|LD X0|AND SM401|OUT Y1|LD SM402|OUT Y2|"
             "LDI SM403|OUT Y3|LDI M9039|OUT Y4"),
         stimulus(X0="111"),
         {"Y0": "111", "Y1": "000", "Y2": "100", "Y3": "100",
          "Y4": "100"}),
    Case("hex and negative constants",
         _il("LD X0|MOV H0FFFF D0|LD= D0 H0FFFF|OUT Y0|LD= D0 K-1|OUT Y1|"
             "LD XA|- D0 K-5 D1|LD X0|OUT T0 H3"),
         stimulus(X0="0111111", XA="0000100"),
         {"D0": [0] + [-1] * 6, "Y0": "0111111", "Y1": "0111111",
          "D1": [0, 0, 0, 0, 4, 4, 4], "T0": "0000111"}),
    # Seven mistranslations this oracle found, all corrected since
    Case("D01 one-shot: contact read before its own coil is set",
         _il("LD X0|ANI M0|SET M0|OUT Y0"), stimulus(X0="01100"),
         {"Y0": "01000"}),
    Case("D02 self-resetting timer drives a second output",
         _il("LDI T0|OUT T0 K2|OUT Y0"), idle(7), {"Y0": "1110111"}),
    # documented for Q/QnU/iQ-R/FX5; [VERIFY] for ACPU
    Case("D03 RST C with the count input still ON counts again",
         _il("LD X0|OUT C0 K2|LD X1|RST C0"),
         stimulus(X0="1110110", X1="0100000"), {"C0": "0000111"}),
    Case("D04 repeated step numbers keep their own edge memory",
         "0 LDP X0\n1 OUT Y0\n0 LDP X1\n1 OUT Y1",
         stimulus(X0="0111", X1="0000"), {"Y0": "0100"}),
    Case("D05 counter value stops at the preset",
         _il("LD X0|OUT C0 K2|LD M9036|MOV C0 D0"), stimulus(X0="10101010"),
         {"D0": [1, 1, 2, 2, 2, 2, 2, 2]}),
    Case("D06 counter contact stays ON when the preset is raised",
         _il("LD M9038|MOV K2 D8|LD X1|MOV K9 D8|LD X0|OUT C0 D8"),
         stimulus(X0="1010000", X1="0000100"), {"C0": "0011111"}),
    Case("D07 M010 and M10 are one device",
         _il("LD X0|OUT M010|LD M10|OUT Y0"), stimulus(X0="0110"),
         {"Y0": "0110"}),
    Case("result saved by MPS survives a write to its device",
         _il("LD M9038|SET M0|LD M0|MPS|RST M0|MRD|OUT Y0|MPP|ANI X0|OUT Y1"),
         stimulus(X0="010"), {"Y0": "100", "Y1": "100"}),
    Case("compare result survives a write to its register",
         _il("LD= D0 K0|INC D0|OUT Y0"), idle(3), {"Y0": "100"}),
]


@dataclass
class Defect:
    """actual: the recorded wrong trace, the same in every MODE."""
    id: str
    severity: str               # CRITICAL | HIGH | MEDIUM | LOW
    title: str
    il: str
    stim: list
    device: str
    expected: object
    actual: object
    src: str
    quirk: str = ""             # named quirk that reproduces it, if any
    note: str = ""
    same_as: str = ""           # same program in a layout the oracle reads


KNOWN_DEFECTS: list[Defect] = []


@dataclass
class Loud:
    """Not (or not fully) translated, but the draft or the gate says so."""
    name: str
    il: str
    marker: str


LOUD = [
    Loud("block after an output (LD..ANB behind OUT); valid IL, refused",
         _il("LD X0|OUT Y0|LD X1|OR X2|ANB|OUT Y1"),
         "H9-INVALID-CONDITION-STACK"),
    Loud("preset on a continuation line",
         "0 LD X0\n1 OUT T0\n  K3\n4 LD T0\n5 OUT Y0", "H9-"),
    Loud("line without a step number", "0 LD X0\nANI X1\n2 OUT Y0",
         "H9-UNPARSED-LINE"),
    Loud("clock relay M9032", _il("LD M9032|OUT Y0"), "H2-UNSUPPORTED"),
    Loud("clock relay SM412", _il("LD SM412|OUT Y0"), "H2-UNSUPPORTED"),
    Loud("digit-designated destination", _il("LD X0|MOV K1 K1Y0"),
         "H9-UNKNOWN-OPERAND"),
    Loud("64-bit product", _il("LD X0|D* D0 D2 D4"), "H12-WIDE-RESULT"),
    Loud("upper word of a 16-bit product",
         _il("LD X0|* D0 D1 D2|MOV D3 D4"), "H12-WIDE-RESULT"),
    Loud("pulse form", _il("LD X0|INCP D0"), "H13-PULSE-EXECUTION"),
    Loud("always-OFF contact in series", _il("LD X0|AND M9037|OUT Y0"),
         "H1-ALWAYS-OFF-SERIES"),
    Loud("MC zone", _il("LD X0|MC N0 M0|LD X1|OUT Y0|MCR N0"), "H4-MC-ZONE"),
    Loud("accumulator", _il("LD X0|/ T0 K10 A0|MOV A0 D0"),
         "H3-ACCUMULATOR"),
    Loud("double coil", _il("LD X0|OUT M0|LD X1|OUT M0"), "H8-MULTI-COIL"),
    Loud("10 ms timer range", _il("LD X0|OUT T200 K10"), "H14-TIMER-BASE"),
    Loud("preset 0", _il("LD X0|OUT T0 K0"), "H15-TIMER-PRESET"),
    Loud("preset from a register", _il("LD X0|OUT T0 D8"),
         "H15-TIMER-PRESET"),
    Loud("timer value written", _il("LD X0|MOV K0 T0"),
         "H15-CURRENT-VALUE"),
    Loud("counter value written", _il("LD X0|INCP C0"),
         "H15-CURRENT-VALUE"),
    Loud("timer value as register pair", _il("LDD> D0 T0|OUT Y0"),
         "H15-CURRENT-VALUE"),
    Loud("timer as preset", _il("LD X0|OUT C0 T0"),
         "H9-MALFORMED-INSTRUCTION"),
    Loud("preset above 32767", _il("LD X0|OUT C0 HFFFF"),
         "H9-MALFORMED-INSTRUCTION"),
]


def _column(trace):
    return [row[0] for row in trace]


def _as_list(v):
    return [c == "1" for c in v] if isinstance(v, str) else v


def test_hand_cases_match_in_every_emitter_mode():
    for c in CASES:
        watch = list(c.expected)
        want = [_as_list(v) for v in c.expected.values()]
        want = [tuple(col[i] for col in want) for i in range(len(c.stim))]
        src = il_trace(c.il, c.stim, watch)
        assert src == want, (c.name, "oracle vs hand-derived", src, want)
        for mode in modes(c.il):
            got = st_trace(build_st(c.il, mode), c.stim, watch)
            assert got == want, (c.name, mode, got, want)


def defect_status(d: Defect, mode) -> str:
    """'open' | 'fixed' | 'changed: ...'. The source side must always
    reproduce the hand-derived expectation."""
    want = _as_list(d.expected)
    src = _column(il_trace(d.il, d.stim, [d.device]))
    assert src == want, (d.id, "oracle vs hand-derived", src, want)
    try:
        got = _column(st_trace(build_st(d.il, mode), d.stim, [d.device]))
    except (NotComparable, EmissionRefused, StCompileError) as e:
        return f"changed: now loud ({e})"
    if got == want:
        return "fixed"
    if got != _as_list(d.actual):
        return f"changed: {show(got)}"
    if d.quirk:
        quirk = _column(il_trace(d.il, d.stim, [d.device],
                                 quirks=[d.quirk]))
        assert quirk == got, (d.id, "quirk does not reproduce it", quirk)
    return "open"


def test_known_defects_are_exactly_the_open_ones():
    moved = []
    for d in KNOWN_DEFECTS:
        status = {defect_status(d, mode) for mode in MODES}
        print(f"  KNOWN_DEFECT {d.id} [{d.severity}] {sorted(status)}: "
              f"{d.title}")
        if status != {"open"}:
            moved.append((d.id, sorted(status)))
    assert not moved, (f"no longer reproduce as recorded: {moved} - move the "
                       f"entry to CASES (fixed) or LOUD (marked)")


def test_untranslated_constructs_are_loud():
    for c in LOUD:
        for mode in ((ABB, None), (CDS4, 0), (TIA, None)):
            try:
                build_st(c.il, mode, advisory=())
            except NotComparable as e:
                assert c.marker in str(e), (c.name, mode, str(e))
            except EmissionRefused as e:
                assert any(x.startswith(c.marker) for x in e.codes), (
                    c.name, mode, e.codes)
            else:
                raise AssertionError(f"{c.name} {mode}: no marker")


def test_samples_differ_only_by_known_defects():
    """The repo samples, minus the networks the oracle has no semantics for
    (MC zone, TO, accumulator); those are covered by LOUD. Relays the program
    only reads are forced to random values and only-read registers to a small
    positive constant, on both sides."""
    drop = {"process_excerpt.il": [(2131, 2159), (3488, 3492), (3333, 3335)],
            "stack_blocks.il": []}
    for name, gone in drop.items():
        il = "\n".join(f"{n} {mn} {' '.join(ops)}"
                       for n, mn, ops in read_list(sample(name))
                       if not any(a <= n <= b for a, b in gone))
        r, watch = random.Random(name), watched(il)
        written = {ops[0] if mn in ("OUT", "SET", "RST", "PLS", "PLF")
                   else ops[-1] for _, mn, ops in read_list(il)
                   if ops and mn[:2] not in ("LD", "AN", "OR")}
        named = {t for _, _, ops in read_list(il) for t in ops}
        free = [t for t in watch if t in named - written
                and canon(t)[0] in "MLDR"]
        regs = {t: r.randint(1, 5) for t in free if canon(t)[0] in "DR"}
        xs = [t for t in devices(il) if canon(t)[0] == "X"]
        stim = [{x: r.random() < 0.5 for x in xs} for _ in range(150)]
        force = [{t: regs.get(t, r.random() < 0.5) for t in free}
                 for _ in stim]

        def source(quirks=()):
            vm, out = MelsecVM(il, quirks=quirks), []
            for x, forced in zip(stim, force):
                for t, v in forced.items():
                    k = canon(t)
                    (vm.words if k[0] in "DR" else vm.bits)[k] = v
                vm.scan({canon(t)[1]: v for t, v in x.items()}, BASE_MS)
                out.append(tuple(vm.read(t) for t in watch))
            return out

        reasons = {}
        for mode in modes(il):
            st, got = build_st(il, mode), []
            for x, forced in zip(stim, force):
                for t, v in forced.items():
                    st.find(st_name(t, st.scl)[0]).v = v
                got += st_trace(st, [x], watch)
            why = next((qs for n in range(len(QUIRKS) + 1)
                        for qs in combinations(QUIRKS, n)
                        if source(qs) == got), None)
            assert why is not None and set(why) <= OPEN_QUIRKS, (name, mode,
                                                                 why)
            reasons[mode] = why
        print(f"  {name}: {len(stim)} scans, {len(watch)} devices, "
              f"differences: {sorted(set(reasons.values()))}")


def test_st_vm_rejects_what_it_does_not_know():
    from oracle.st_vm import StError
    head = "PROGRAM P\nVAR\n a : BOOL; i : INT; t1 : TON; {}\nEND_VAR\n"
    for decl, body in [
            ("", "FOR i := 0 TO 3 DO a := TRUE; END_FOR;"),
            ("", "a := i;"), ("", "i := 70000;"), ("", "b := TRUE;"),
            ("", "a := t1;"), ("", "t1(IN := a, XX := a);"),
            ("", "t1.Q := FALSE;"), ("", "a := SHL(i, 1);"),
            ("", "IF a THEN i := 1;"), ("r : REAL;", ""), ("a : BOOL;", ""),
            ("", "a := NOT NOT a;"), ("", "(* a (* b *) *)"),
            ("", "a := TRUE")]:
        text = head.format(decl) + body + "\nEND_PROGRAM\n"
        try:
            StVM(text)
        except StError:
            continue
        raise AssertionError(f"accepted {decl} {body}")
    for note in ("TODO [H3] x", "UNTRANSLATED: y", "UNMAPPED D0"):
        try:
            StVM(head.format("") + f"(* {note} *)\nEND_PROGRAM\n")
        except NotComparable:
            continue
        raise AssertionError(note)


# ------------------------------------------------------------- timer tolerance
# A base-clock timer started between two clock ticks is up to one base early
# compared with an elapsed-time timer; both can only switch at a scan. With
# END processing the contact is visible one scan later still.
def timer_tolerance_ms(scan_ms: int, update: str) -> int:
    return BASE_MS + scan_ms * (2 if update == "end" else 1)


def test_timer_switching_time_tolerance():
    il = _il("LD X0|OUT T0 K5|LD T0|OUT Y0")
    worst = 0
    for scan_ms in (7, 10, 30, 100):
        on = 900 // scan_ms
        stim = ([{"X0": False}] * 3 + [{"X0": True}] * on
                + [{"X0": False}] * 5)
        st = _column(st_trace(build_st(il), stim, ["Y0"], scan_ms))
        for update in ("out", "end"):
            tol = timer_tolerance_ms(scan_ms, update)
            for phase in range(0, BASE_MS, 9):
                src = _column(il_trace(
                    il, stim, ["Y0"], scan_ms, timer_model="tick",
                    timer_update=update, tick_phase_ms=phase))
                assert src.count(True) and st.count(True)
                dt = (st.index(True) - src.index(True)) * scan_ms
                assert abs(dt) <= tol, (scan_ms, update, phase, dt, tol)
                worst = max(worst, abs(dt))
                # switch-off is not a tolerance matter: same scan
                assert src[3 + on:] == st[3 + on:]
    print(f"  worst timer switching difference {worst} ms (K5, base "
          f"{BASE_MS} ms)")


def test_high_speed_timer_range_is_flagged_not_modelled():
    """T200..T255 are 10 ms on AnS CPUs: the draft is 10x too slow. H14 says
    so (see LOUD), hence this is an open decision, not a silent defect."""
    il = _il("LD X0|OUT T200 K10")
    stim = [{"X0": True}] * 12
    src = _column(il_trace(il, stim, ["T200"], timer_base="ans"))
    got = _column(st_trace(build_st(il), stim, ["T200"]))
    assert src.index(True) == 1
    if got != src:
        assert got.index(True) == 10


# ----------------------------------------------------------- random programs
XS = [f"X{i}" for i in range(10)] + ["X0A", "XB"]


class Gen:
    """Random but well-formed IL. full=False leaves out every construct an
    open KNOWN_DEFECT is about, so such programs must match exactly."""

    def __init__(self, seed: int, full: bool):
        self.r = random.Random(seed)
        self.full = full
        self.steps: list[str] = []
        self.step = 0
        self.timers = [f"T{i}" for i in range(4)]
        self.counters = [f"C{i}" for i in range(3)]
        self.free_t, self.free_c = self.timers[:], self.counters[:]
        self.r.shuffle(self.free_t)
        self.r.shuffle(self.free_c)
        self.count_input: dict[str, str] = {}
        self.xs = XS
        self.ms = [f"M{i}" for i in range(8)] + ["L0", "L1", "L2"]
        self.ys = ["Y10", "Y11", "Y1A", "Y1B"]
        self.ds = [f"D{i}" for i in range(7)]
        self.live: list[str] = []   # devices written so far: read these

    def pick(self, pool: list) -> str:
        """Prefer a device some earlier network drives, so that conditions
        actually move instead of comparing constants."""
        live = [d for d in pool if d in self.live]
        if live and self.r.random() < 0.85:
            return self.r.choice(live)
        return self.r.choice(pool)

    # one network under construction: list of (mnemonic, operands)
    def contact(self, how: str) -> tuple:
        r, x = self.r, self.r.random()
        if x < 0.14:
            sym = r.choice(["=", "<>", ">", "<", ">=", "<="])
            b = r.choice([f"K{r.randint(-2, 6)}", "H0FFFF",
                          self.pick(self.ds)])
            if r.random() < 0.25:
                return how + "D" + sym, self.pick(self.ds), b
            a = self.pick(self.ds + self.timers
                          + (self.counters if self.full else []))
            return how + sym, a, b
        if x < 0.17:
            s = r.choice(["M9036", "M9038", "M9039", "M9037"])
            inv = r.random() < 0.3
            return ("AN" if how == "AND" else how) + "I" if inv else how, s
        d = r.choice(self.xs) if r.random() < 0.5 else self.pick(
            self.ms + self.ys + self.timers + self.counters)
        y = r.random()
        if y < 0.10:
            return how + "P", d
        if y < 0.16:
            return how + "F", d
        if y < 0.45:
            return ("AN" if how == "AND" else how) + "I", d
        return how, d

    def block(self, depth: int) -> list:
        r = self.r
        if depth == 0 or r.random() < 0.3:
            return [self.contact("LD")]
        how, join = r.choice([("AND", "ANB"), ("OR", "ORB")])
        out = self.block(depth - 1)
        for _ in range(r.randint(1, 2)):
            if r.random() < 0.6:
                out.append(self.contact(how))
            else:
                out += self.block(depth - 1) + [(join,)]
        return out

    def action(self) -> list:
        r, k = self.r, self.r.random()
        bit = r.choice(self.ms + self.ys)
        p = "P" if r.random() < 0.4 else ""
        src = [self.pick(self.ds + self.timers
                         + (self.counters if self.full else [])),
               r.choice(["K0", "K1", "K2", "K7", "K300", "K32767", "K-5",
                         "K-32768", "H0FFFF", "H1F"])]
        d = r.choice(self.ds)
        if k < 0.30:
            return [("OUT", bit)]
        if k < 0.44:
            return [(r.choice(["SET", "RST"]), bit)]
        if k < 0.52:
            return [("PLF" if r.random() < 0.4 else "PLS",
                     bit)]
        if k < 0.60 and self.free_t:
            return [("OUT", self.free_t.pop(), r.choice(
                ["K1", "K2", "K3", "K5", "H2", "D8"]))]
        if k < 0.64:
            return [("RST", r.choice(self.timers))]
        if k < 0.67:
            return [("RST", d)]
        if k < 0.73:
            return [("MOV" + p, r.choice(src), d)]
        if k < 0.80:
            return [(r.choice(["INC", "DEC"]) + p, d)]
        # Results may overlap any other register, upper words included; D8
        # and D9 hold presets and are out of reach (D3 + 3 words = D6, ...)
        wide = "D" if k > 0.91 else ""
        op = r.choice(["+", "-", "+", "-", "*", "/"])
        if wide and r.random() < 0.3:
            return [("DMOV" + p, r.choice([self.pick(self.ds), "K70000",
                                           "K-3", "H12345678"]),
                     r.choice(self.ds))]
        if wide:
            src = [self.pick(self.ds), r.choice(["K1", "K65535", "K-70000",
                                                 "H0FFFF"])]
        if op == "/" and wide:
            return [("D/" + p, self.pick(self.ds), self.divisor(),
                     f"D{r.randint(0, 4)}")]
        if op == "/":
            return [("/" + p, r.choice(src), self.divisor(), d)]
        if op == "*":
            return [("*" + p, r.choice(self.ds), r.choice(
                [self.pick(self.ds), "K-3", "K300"]), d)]
        if r.random() < 0.5:
            return [(wide + op + p, r.choice(src), d)]
        return [(wide + op + p, self.pick(self.ds), r.choice(src), d)]

    def divisor(self) -> str:
        """Never 0 (operation error) or -1 (quotient overflow)."""
        return "K" + str(self.r.choice([2, 3, 7, 10, 300, -2, -7]))

    def branch(self, depth: int) -> list:
        r, out = self.r, []
        x = r.random()
        if x < 0.5:
            out.append(self.contact("AND"))
        elif x < 0.75:
            out += self.block(1) + [("ANB",)]
        if depth and r.random() < 0.25:
            return out + self.fork(depth - 1)
        return out + self.action()

    def fork(self, depth: int) -> list:
        out = [("MPS",)] + self.branch(depth)
        for _ in range(self.r.choice([0, 0, 1, 2])):
            out += [("MRD",)] + self.branch(depth)
        return out + [("MPP",)] + self.branch(depth)

    def network(self) -> list:
        r, x = self.r, self.r.random()
        if x < 0.10 and self.free_c:
            c, inp = self.free_c.pop(), r.choice(self.xs)
            self.count_input[c] = inp
            return [("LD", inp), ("OUT", c, r.choice(["K1", "K3", "D9"]))]
        if x < 0.20 and self.count_input:
            c = r.choice(sorted(self.count_input))
            net = [self.contact("LD")]
            if not self.full:       # avoid D11: reset only with input OFF
                net.append(("ANI", self.count_input[c]))
            return net + [("RST", c)]
        out = self.block(r.choice([0, 1, 1, 2, 3]))
        if x < 0.65:
            return out + self.action()
        if x < 0.72:                # several outputs on one condition
            return out + self.action() + self.action()
        if x < 0.84:                # outputs in series
            out += self.action()
            for _ in range(r.randint(1, 2)):
                out.append(self.contact("AND"))
                out += self.action()
            return out
        return out + self.fork(1)

    @staticmethod
    def feeds_itself(net: list) -> bool:
        """A device written by a non-final output is read by a contact of the
        same network (KNOWN_DEFECT D02/D03 territory)."""
        read, written = set(), set()
        for i, (mn, *ops) in enumerate(net):
            if mn[:2] in ("LD", "AN", "OR"):
                read.update(ops)
                if re.match(r"(LD|AND|OR)D\W", mn):
                    read.update(f"D{int(t[1:]) + 1}" for t in ops
                                if t[0] == "D")
            elif i == len(net) - 1:
                continue
            elif mn in ("OUT", "SET", "RST", "PLS", "PLF"):
                written.add(ops[0])
            elif ops:
                first = int(ops[-1][1:])
                written.update(f"D{first + k}"
                               for k in range(written_words(mn)))
        return bool(read & written)

    def program(self) -> str:
        r = self.r
        nets = [[("LD", "M9038"), ("MOV", f"K{r.randint(1, 4)}", "D8"),
                 ("MOV", f"K{r.randint(1, 4)}", "D9"),
                 ("MOV", f"K{r.randint(0, 9)}", "D0")]]
        self.live = ["D0"]
        for _ in range(r.randint(4, 12)):
            while True:
                keep = self.free_t[:], self.free_c[:], dict(self.count_input)
                net = self.network()
                if self.full or not self.feeds_itself(net):
                    break
                self.free_t, self.free_c, self.count_input = keep
            nets.append(net)
            for mn, *ops in net:
                if ops and mn[:2] not in ("LD", "AN", "OR"):
                    self.live.append(ops[0] if mn in (
                        "OUT", "SET", "PLS", "PLF") else ops[-1])
        return render(nets)


def render(nets: list) -> str:
    lines = [" ".join(i) for net in nets for i in net]
    return "\n".join(f"{n} {t}" for n, t in enumerate(lines + ["END"]))


def networks(il: str) -> list:
    """Inverse of render, for shrinking: split before a first-level LD."""
    nets, cur, depth, action = [], [], 0, True
    for _, mn, ops in read_list(il):
        if mn == "END":
            break
        logic = mn[:2] in ("LD", "AN", "OR") or mn in ("MPS", "MRD", "MPP")
        if mn.startswith("LD") and action and not depth and cur:
            nets.append(cur)
            cur = []
        cur.append((mn, *ops))
        depth += (mn == "MPS") - (mn == "MPP")
        action = not logic
    return nets + [cur]


def random_stimulus(r: random.Random, scans: int) -> list[dict]:
    state = {x: r.random() < 0.4 for x in XS}
    out = []
    for _ in range(scans):
        out.append(dict(state))
        for k in state:
            if r.random() < 0.3:
                state[k] = not state[k]
    return out


def used_inputs(il: str, stim: list) -> list:
    names = {t for t in devices(il) if canon(t)[0] == "X"}
    return [{k: v for k, v in xs.items() if k in names} for xs in stim]


def check_random(seed: int, full: bool, scans: int = 40):
    """-> (il, stim, mode, verdict): 'equal', 'not comparable', 'refused', or
    the tuple of quirks that explains the difference (None = unexplained)."""
    r = random.Random(f"stim{seed}")
    il = Gen(seed, full).program()
    stim = used_inputs(il, random_stimulus(r, scans))
    mode = r.choice(modes(il))
    return il, stim, mode, judge(il, stim, mode)


def judge(il, stim, mode):
    watch = watched(il)
    src = il_trace(il, stim, watch)
    try:
        st = st_trace(build_st(il, mode), stim, watch)
    except NotComparable:
        return "not comparable"
    except EmissionRefused:
        return "refused"
    if src == st:
        return "equal"
    return explain(il, stim, watch, st)


def shrink(il, stim, mode, verdict):
    """Drop networks and trailing scans while the verdict stays the same."""
    changed = True
    while changed:
        changed = False
        nets = networks(il)
        for i in range(len(nets)):
            cand = render(nets[:i] + nets[i + 1:])
            try:
                if cand != "0 END" and judge(
                        cand, used_inputs(cand, stim), mode) == verdict:
                    il, changed = cand, True
                    break
            except Exception:       # e.g. a preset register lost its MOV
                continue
    return il


OPEN_QUIRKS = {d.quirk for d in KNOWN_DEFECTS if d.quirk}


def is_bad(verdict, full: bool) -> bool:
    """Not explained by an open defect. The clean profile allows nothing; the
    full one also allows 'refused' (LD..ANB behind an output, see LOUD)."""
    if isinstance(verdict, str):
        return verdict != "equal" and not (full and verdict == "refused")
    return not full or verdict is None or not set(verdict) <= OPEN_QUIRKS


def _random_run(seeds, full: bool, scans: int = 40) -> Counter:
    tally: Counter = Counter()
    for seed in seeds:
        il, stim, mode, verdict = check_random(seed, full, scans)
        if is_bad(verdict, full):
            raise AssertionError(
                f"seed {seed} full={full} mode={mode}: "
                f"{verdict or 'unexplained difference'}\n"
                + shrink(il, stim, mode, verdict))
        tally[verdict if isinstance(verdict, str)
              else " + ".join(verdict)] += 1
    return tally


def test_random_programs_without_known_defects_are_identical():
    tally = _random_run(range(300), full=False)
    print(f"  {dict(tally)}")
    assert tally["equal"] == 300, tally


def test_random_programs_differ_only_by_known_defects():
    tally = _random_run(range(10_000, 10_250), full=True)
    print(f"  {dict(tally)}")
    assert sum(tally.values()) == 250


FAULT_IL = _il(
    "LD X0|OR X1|LD X2|ORI X3|ANB|OUT Y0|LD X0|OUT T0 K3|LDP X1|SET M0|"
    "LD X2|RST M0|LD> D0 K2|OUT Y1|LD X3|INC D0|LD X3|+P K7 D1|"
    "* D1 K9999 D2|LDF X1|OUT Y2|LD X2|OUT C0 K2|LD X1|AND X3|RST C0|"
    "LD M0|RST M0|OUT Y3|LD M9036|MOV C0 D5")
FAULTS = {
    ABB: [(" OR xDI_X1", " AND xDI_X1"), ("NOT xDI_X3", "xDI_X3"),
          ("T#300ms", "T#400ms"), ("rtS8.Q", "xDI_X1"),
          ("M0 := FALSE", "M0 := TRUE"), ("D0 > 2", "D0 >= 2"),
          ("D0 + 1", "D0 + 2"), ("IF rtS17.Q", "IF xDI_X3"),
          (", 16)", ", 15)"), ("DINT#9999", "DINT#9998"),
          ("ftS19_M AND NOT (xDI_X1)", "NOT (xDI_X1)"),
          ("ftS19_M := xDI_X1", "ftS19_M := TRUE"),
          ("xDO_Y3 := xS27", "xDO_Y3 := M0"),
          ("cC0_CU := FALSE", "cC0_CU := TRUE"),
          (" AND NOT cC0_Q THEN", " THEN")],
    TIA: [("AND NOT #rtS8_M", ""), ("#rtS8_M := #xDI_X1", "#rtS8_M := FALSE"),
          ("#ftS19_M AND NOT (#xDI_X1)", "(#xDI_X1) AND NOT #ftS19_M"),
          (">= 2", "> 2"), ("N := 16", "N := 15")],
}
FAULTS[CDS4] = FAULTS[ABB]


def test_oracle_detects_injected_emitter_faults():
    """The comparison has teeth: corrupt the emitted text, expect a miss."""
    prog = parse_melsec_il(FAULT_IL)
    stim = used_inputs(FAULT_IL, random_stimulus(random.Random(5), 60))
    watch = watched(FAULT_IL)
    src = il_trace(FAULT_IL, stim, watch)
    for target, faults in FAULTS.items():
        good = emit_tia_scl(prog) if target == TIA else \
            emit_st(prog, target=target)
        kw = {"advisory": ADVISORY,
              "fb_namespace": "Standard" if target == CDS4 else ""}
        assert st_trace(StVM(good, **kw), stim, watch) == src, target
        for old, new in faults:
            assert old in good, (target, old)
            bad = StVM(good.replace(old, new), **kw)
            assert st_trace(bad, stim, watch) != src, (target, old)


def campaign(n: int, seed: int) -> int:
    failures = 0
    for full in (False, True):
        tally: Counter = Counter()
        for s in range(seed, seed + n):
            il, stim, mode, v = check_random(s, full, scans=60)
            if is_bad(v, full):
                failures += 1
                if failures <= 5:
                    print(f"seed {s} full={full} {mode} {v}\n"
                          + shrink(il, stim, mode, v))
            tally[" + ".join(v) if isinstance(v, tuple) else str(v)] += 1
        print(f"full={full}: {n} programs x 60 scans")
        for k, c in tally.most_common():
            print(f"  {c:7d}  {k}")
    return failures


if __name__ == "__main__":
    if "--campaign" in sys.argv:
        args = [int(a) for a in sys.argv[2:]]
        sys.exit(1 if campaign(args[0], (args + [1_000_000])[1]) else 0)
    run_module(globals())
