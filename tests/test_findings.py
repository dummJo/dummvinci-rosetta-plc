"""Findings and refusals: what the draft must say out loud.

Each case is a program that used to pass without a word. Run directly:
python tests/test_findings.py
"""
from __future__ import annotations

import json
import random
import re
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from _util import run_module  # noqa: F401  (sets sys.path)

from plc_mcp.analysis.semantics import (EmissionRefused, flag_semantics,
                                        reject_safety_text)
from plc_mcp.build import (BuildError, build_from_config, build_programs)
from plc_mcp.emitters.plcopen import emit_plcopen_xml, lint_st
from plc_mcp.emitters.project import ProjectOptions, emit_project
from plc_mcp.emitters.scl import emit_tia_scl
from plc_mcp.emitters.st import emit_st
from plc_mcp.ir import Device
from plc_mcp.parsers.melsec import parse_melsec_il
from plc_mcp.parsers.symbols import load_symbols, merge_symbols

PLAIN = "0 LD X0\n1 OUT Y0\n"


def _il(text: str) -> str:
    return "\n".join(f"{i} {t.strip()}" for i, t in enumerate(text.split("|")))


def _flags(il: str, symbols: str = "") -> list[dict]:
    prog = parse_melsec_il(il)
    if symbols:
        syms, stats = load_symbols(symbols, as_text=True)
        merge_symbols(prog, syms, stats=stats)
    return flag_semantics(prog)["flags"]


def _codes(il: str, symbols: str = "") -> set[str]:
    return {f["code"] for f in _flags(il, symbols)}


def _raises(kind, fn, *words: str) -> None:
    try:
        fn()
    except kind as e:
        for w in words:
            assert w in str(e), (w, str(e))
    else:
        raise AssertionError(f"accepted, expected {words}")


# ----------------------------------------------------------- device names

def test_leading_zeros_do_not_make_a_second_device():
    for written, name in (("X001", "X1"), ("M010", "M10"), ("D009", "D9"),
                          ("X08B", "X8B"), ("XC1", "X0C1"), ("Y0C1", "Y0C1"),
                          ("K4M010", "K4M10"), ("SM0400", "SM400"),
                          ("D010Z", "D10Z"), ("K05", "K5"), ("H0FF", "HFF")):
        assert Device.parse(written).raw == name, written
    assert Device.parse("M09036").special == "ALWAYS_ON"
    # double coil and H11 must see through the spelling as well
    assert "H8-MULTI-COIL" in _codes(_il("LD X0|OUT M010|LD X1|OUT M10"))
    assert "H11-SAFETY-BOUNDARY" in _codes(PLAIN, "X000,E-STOP")
    assert "H11-SAFETY-BOUNDARY" in _codes(
        "[SYMBOLS]\nX000 E-STOP\n[PROGRAM]\n" + PLAIN)


# ------------------------------------------------- nothing silent in the ST

def test_a_hole_is_never_a_valid_expression():
    for ins in ("- D0Z D1 D3", "- K4X0 D1 D3", "- V1 D1 D2", "+ V1 D1 D2"):
        il = _il(f"LD X0|{ins}")
        for text in (emit_st(parse_melsec_il(il)),
                     emit_tia_scl(parse_melsec_il(il))):
            assert re.search(r":= .*\bUNMAPPED_\w+", text), (ins, text)
            assert not lint_st(text)["ok"], ins


def test_every_hole_has_a_finding_at_its_step():
    r = random.Random(7)
    pool = ("D0 D10 D10Z K5 K-3 H10 V0 A0 A1 K4M0 R3 T1 C2 M9100 W5 "
            "D9008 X3 Y4 M5 L6 T0Z C1Z").split()
    ops = ("MOV:2 DMOV:2 BMOV:3 FMOV:3 +:2 +:3 -:3 *:3 /:3 D+:3 D*:3 D/:3 "
           "INC:1 DECP:1 RST:1 SET:1 OUT:1 PLS:1 PLF:1 TO:4 FROM:4 CJ:1 "
           "CALL:1 RET:0 MC:2 MAGIC:1 INV:0 WAND:2").split()
    seen = 0
    for _ in range(4000):
        op, n = r.choice(ops).split(":")
        args = [r.choice(pool) for _ in range(int(n))]
        il = f"0 LD X0\n1 {op} {' '.join(args)}\n2 END"
        prog = parse_melsec_il(il)
        at = [f for f in flag_semantics(prog)["flags"] if f["step"] == 1
              and f["severity"] != "MINOR"]
        for emit in (emit_st, emit_tia_scl):
            try:
                text = emit(prog)
            except EmissionRefused:
                continue
            code = text.split("OUTPUT")[-1]
            if re.search(r"\b(UNMAPPED|UNTRANSLATED)_\w+", code):
                seen += 1
                assert at, (il, code)
            else:       # and the other way: something was written for it
                assert ":=" in code.split("---- *)")[-1] or \
                    "//" in code, (il, code)
    assert seen > 1000, seen


def test_untranslated_output_stops_the_compiler():
    for ins, code in (("CALL P10", "H7-SUBROUTINE"),
                      ("RET", "H7-SUBROUTINE"), ("CJ P1", "H7-COND-JUMP"),
                      ("BMOV D0 D10 K3", "H10-BLOCK-OPERATION"),
                      ("FMOV K0 D10 K3", "H10-BULK-WIPE"),
                      ("TO H1 K0 D0 K1", "H6-MODULE-BUFFER"),
                      ("MC N0 M0", "H4-MC-ZONE"),
                      ("MAGIC D0", "H9-UNKNOWN-MNEMONIC"),
                      ("MOV K5 V0", "H5-INDEX-REGISTER")):
        il = _il(f"LD X0|{ins}")
        assert code in _codes(il), ins
        for emit, name in ((emit_st, "UNTRANSLATED_S1"),
                           (emit_tia_scl, "UNTRANSLATED_S1")):
            assert f"{name} := TRUE;" in emit(parse_melsec_il(il)), ins
    assert "Verdict" not in flag_semantics(parse_melsec_il(
        _il("LD X0|CALL P10")))["summary"]["verdict"]
    assert flag_semantics(parse_melsec_il(
        _il("LD X0|CALL P10")))["summary"]["verdict"].startswith("BLOCKED")


def test_never_true_contacts_on_both_constant_relays():
    for ins in ("LD M9037", "LDI M9036", "LD X0|AND M9037",
                "LD X0|ANI M9036", "LD X0|ANI SM400"):
        assert "H1-ALWAYS-OFF-SERIES" in _codes(_il(f"{ins}|OUT Y0")), ins
    for ins in ("LD M9036", "LDI M9037", "LD X0|ANI M9037"):
        assert "H1-ALWAYS-OFF-SERIES" not in _codes(_il(f"{ins}|OUT Y0")), ins


def test_step_numbers_that_do_not_run_on():
    def found(il):
        return {(f["code"], f["severity"]) for f in _flags(il)
                if f["code"].startswith("H9-STEP")}
    assert found("0 LD X0\n1 ANI X1\n40 OUT Y0") == {
        ("H9-STEP-GAP", "MAJOR")}
    assert found("0 LD X0\n5 ANI X1\n3 OUT Y0") >= {
        ("H9-STEP-ORDER", "BLOCKER")}
    assert found("7 LD X0\n8 OUT Y0\n2 LD X1\n3 OUT Y1") == {
        ("H9-STEP-ORDER", "MAJOR")}
    assert found("0 LD X0\n3 AND X1\n4 OUT Y0\n5 LD X1\n6 OUT Y1") == set()


def test_code_after_end_is_refused():
    il = _il("LD X0|OUT Y0|END|LD X1|OUT Y1|END")
    assert "H9-CODE-AFTER-END" in _codes(il)
    _raises(EmissionRefused, lambda: emit_st(parse_melsec_il(il)), "after END")
    assert "H9-CODE-AFTER-END" not in _codes(_il("LD X0|OUT Y0|END|NOP"))


def test_constants_must_fit_the_instruction():
    for ins in ("OUT T0 K-5", "OUT C0 K40000", "MOV K70000 D0",
                "MOV H12345 D0", "D+ K5000000000 D0"):
        il = _il(f"LD X0|{ins}")
        assert "H9-MALFORMED-INSTRUCTION" in _codes(il), ins
    for ins in ("OUT T0 K32767", "MOV K-32768 D0", "MOV HFFFF D0",
                "DMOV K70000 D0", "LDD> D0 K70000|OUT Y0"):
        assert "H9-MALFORMED-INSTRUCTION" not in _codes(
            _il(f"LD X0|OUT Y1|LD X0|{ins}" if "LDD" not in ins else ins)
        ), ins


def test_lint_counts_markers_in_scl_too():
    prog = parse_melsec_il(_il("LD X0|AND M9037|OUT Y0"))
    for text in (emit_st(prog), emit_tia_scl(prog)):
        assert any("H1-ALWAYS-OFF-SERIES" in w
                   for w in lint_st(text)["warnings"]), text


# ------------------------------------------------------------- strict IEC

def test_strict_target_does_not_rely_on_the_unit_of_time_casts():
    prog = parse_melsec_il(_il("LD X0|OUT T0 D4|LD X1|MOV T0 D5"))
    st = emit_st(prog, target="generic_plcopen")
    assert "tT0(IN := xDI_X0, PT := T#100ms * INT_TO_DINT(D4));" in st
    assert "D5 := UNMAPPED_T0_current_value;" in st
    assert "DINT_TO_TIME" not in st and "TIME_TO_DINT" not in st


def test_strict_target_refuses_what_its_name_space_cannot_hold():
    a, b = (parse_melsec_il(PLAIN + "2 LD X1\n3 OUT Y1", name=n)
            for n in ("P1", "P2"))
    _raises(ValueError, lambda: emit_project(
        [(a, {}), (b, {})], ProjectOptions(target="generic_plcopen")),
        "one project per program")
    _raises(ValueError, lambda: emit_project(
        [(a, {})], ProjectOptions(target="generic_plcopen",
                                  max_networks_per_pou=1)),
        "cannot call another PROGRAM")


def test_program_ids_are_safe_on_windows_and_in_iec():
    a, b = (parse_melsec_il(PLAIN, name=n) for n in ("Main", "MAIN"))
    _raises(ValueError, lambda: emit_project([(a, {}), (b, {})]), "collide")
    for name in ("CON", "aux", "COM1"):
        _raises(ValueError, lambda n=name: emit_project(
            [(parse_melsec_il(PLAIN, name=n), {})]), "Windows")


# -------------------------------------------------------------------- H11

def test_h11_reaches_devices_nobody_names():
    for ins, dev in (("BMOV D0 D10 K3", "D11"), ("BMOV D0 D10 K3", "D2"),
                     ("FMOV K0 M0 K20", "M19"), ("MOV K1M0 D0", "M3"),
                     ("BMOV K4M0 D0 K2", "M31"), ("DMOV D0 D4", "D5"),
                     ("* D0 D1 D2", "D3"), ("MOV D10Z D0", "D14"),
                     ("MOV D10Z D0", "D3"), ("BMOV D0 D10 D50", "D4000"),
                     ("FROM H0 K0 D20 K4", "D23"), ("BMOV W0 D0 K9", "W8"),
                     ("MOV D10Z1 D0", "D14")):
        il = _il(f"LD X0|{ins}")
        assert "H11-SAFETY-BOUNDARY" in _codes(il, f"{dev},E-STOP word"), (
            ins, dev)
    for ins, dev in (("BMOV D0 D10 K3", "D13"), ("MOV K1M0 D0", "M4"),
                     ("DMOV D0 D4", "D6"), ("MOV D0 D1", "D2")):
        il = _il(f"LD X0|{ins}")
        codes = _codes(il, f"{dev},E-STOP word")
        assert "H11-SAFETY-BOUNDARY" not in codes, (ins, dev)
        assert "H11-DESCRIBED-NOT-USED" in codes, (ins, dev)


def test_h11_vocabulary():
    hits = ("INTERLOCKS|INTERLOCKED|E-STOPS|E_STOP|ESTOP1|xESTOPReset|"
            "ESTOPPB|ESTOPBUTTON|EMGSTOP|EMERG STOP|EMERGENCYPB|SAFE STOP|"
            "SAFETYSTOP|SAFETYPLC|OVERLOADS|OVER-HOISTING|OVERWIND|load cells|"
            "LoadMoment|A2B1|light curtains|guard doors|guard interlocking|"
            "WATCHDOGTIMER|WDT2|2-hand control|ESD valve|STO1|SIL2|"
            "非常停止|非常ボタン|非常押釦|緊急停止|インターロック|インタロック|ｲﾝﾀﾛｯｸ|"
            "ﾋｼﾞｮｳﾃｲｼ|過負荷|巻過防止|DARURAT|PENGAMAN|BEBAN LEBIH|INTERLOK")
    for text in hits.split("|"):
        _raises(EmissionRefused, lambda t=text: reject_safety_text("", t))
    for text in ("TestOperation|RequestOpen|StorageLevel|Pump2Run|LINESTOP|"
                 "transfer pump|commuting|overflow|override|motor overtemp|"
                 "SILENCE HORN|2 hours|DI card|運転|停止").split("|"):
        reject_safety_text("", text)


def test_h11_reads_every_text_that_came_with_the_program():
    cases = [("[PROGRAM] E-STOP chain\n" + PLAIN, ""),
             ("0 LD X0\n1 ESTOP_FB D0\n", ""),
             (PLAIN, "X0,run\nX 1,E-STOP pressed\n")]     # broken row
    for il, symbols in cases:
        assert "H11-SAFETY-BOUNDARY" in _codes(il, symbols), il
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "estop.il").write_text(PLAIN, encoding="utf-8")
        (base / "plain.il").write_text(PLAIN, encoding="utf-8")

        def build(name, **more):
            (base / "p.json").write_text(json.dumps({
                "project": "demo", "output_dir": "out",
                "programs": [{"id": "MAIN", "source": name}], **more}),
                encoding="utf-8")
            return build_from_config(base / "p.json")
        assert build("plain.il").exit_code == 0
        assert build("estop.il").exit_code == 3
        _raises(BuildError, lambda: build(
            "plain.il", libraries=[{"name": "SafetyLib"}]), "SAFETY")


# ----------------------------------------------------------- symbol import

def test_symbol_import_loses_nothing():
    text = "Device,Label,Comment\nX0,PB1,start pump\nX1,,\nD0,x,x\n"
    syms, stats = load_symbols(text, as_text=True)
    assert syms == {"X0": "PB1 | start pump", "D0": "x"}
    assert stats["skipped_text"] == ["Device,Label,Comment"]
    assert "H9-SYMBOL-ROWS" in _codes(PLAIN, text)
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "c.csv"
        p.write_bytes("X0\t起動\r\n".encode("utf-16"))
        syms, stats = load_symbols(p)
        assert syms == {"X0": "起動"} and stats["encoding"] == "utf-16"
    # a path where text was expected used to load nothing, silently
    _raises(ValueError, lambda: load_symbols(r"C:\x\comments.csv",
                                             as_text=True), "source_is_path")


# ------------------------------------------------------------ config and XML

def test_config_errors_name_the_field():
    good = {"project": "demo", "programs": [{"id": "A", "source": "a.il"}]}
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "a.il").write_text(PLAIN, encoding="utf-8")
        for change, words in (
                ({"timer_base_ms": -100}, "timer_base_ms"),
                ({"timer_base_ms": "100"}, "timer_base_ms"),
                ({"timer_base_ms": 0}, "timer_base_ms"),
                ({"max_networks_per_pou": -1}, "max_networks_per_pou"),
                ({"programs": ["a.il"]}, "programs[0]"),
                ({"programs": {"id": "A"}}, "programs"),
                ({"project": 5}, "project"), ({"libraries": "x"}, "libraries"),
                ({"timestamp": "2026-12-24"}, "timestamp"),
                ({"programs": [{"id": "A", "source": "a.il",
                                "dialect": "MELSEC_A"}]}, "dialect")):
            (base / "p.json").write_text(json.dumps({**good, **change}),
                                         encoding="utf-8")
            _raises(BuildError, lambda: build_from_config(base / "p.json"),
                    words)
        (base / "p.json").write_text("[]", encoding="utf-8")
        _raises(BuildError, lambda: build_from_config(base / "p.json"),
                "JSON object")
        prog = parse_melsec_il(PLAIN)
        _raises(BuildError, lambda: build_programs(
            [prog], timer_base_ms=0, output_dir=base / "o"), "timer_base_ms")


def test_control_characters_do_not_break_the_xml():
    prog = parse_melsec_il("0 LD X0\n1 OUT Y0 ; feed\x01 on\x0b\n")
    xml = emit_plcopen_xml(emit_st(prog))
    ET.fromstring(xml)
    assert "\\x01" in xml
    assert xml == emit_plcopen_xml(emit_st(prog)), "no wall-clock time"


if __name__ == "__main__":
    run_module(globals())
