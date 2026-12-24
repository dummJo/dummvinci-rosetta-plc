"""Emission gate and operand handling: input that must be refused, flagged or
left as a compiler-visible hole, and never turned into plausible code."""
from __future__ import annotations

import re

from _util import run_module, sample

from plc_mcp.analysis.iomap import map_io
from plc_mcp.analysis.report import generate_report
from plc_mcp.analysis.semantics import EmissionRefused, flag_semantics
from plc_mcp.analysis.xref import build_xref
from plc_mcp.emitters.plcopen import emit_plcopen_xml, emit_scl, lint_st
from plc_mcp.emitters.scl import emit_tia_scl
from plc_mcp.emitters.st import emit_st
from plc_mcp.ir import Device, DeviceClass
from plc_mcp.parsers.melsec import parse_melsec_il
from plc_mcp.parsers.symbols import load_symbols, merge_symbols


def _p(src, **kw):
    return parse_melsec_il(src, **kw)


def _codes(prog):
    return {f["code"] for f in flag_semantics(prog)["flags"]}


def _refused(fn, *args, **kw):
    try:
        fn(*args, **kw)
    except EmissionRefused as e:
        return e.codes
    raise AssertionError(f"not refused: {args!r} {kw!r}")


def _rung(*instrs):
    return _p("\n".join(f"{n} {i}" for n, i in enumerate(instrs)))


# ------------------------------------------------------------- operands

def test_hex_address_starting_with_a_letter_is_a_real_address():
    for tok, cls, num in (("XA0", DeviceClass.INPUT, 0xA0),
                          ("YFF", DeviceClass.OUTPUT, 0xFF),
                          ("HAB", DeviceClass.HCONST, 0xAB)):
        d = Device.parse(tok)
        assert (d.dclass, d.number) == (cls, num), tok
    prog = _rung("LD XA0", "OUT YB2")
    assert "xDO_Y0B2 := xDI_X0A0;" in emit_st(prog)
    assert {r["legacy"] for r in map_io(prog)["mapping"]} == {"X0A0", "Y0B2"}


def test_malformed_device_is_a_finding_not_an_exception():
    for tok in ("D1A", "K1A", "K", "H", "T", "X", "Y", "K4M0", "", "@"):
        assert Device.parse(tok).dclass is DeviceClass.UNKNOWN, tok
    prog = _rung("LD M0", "MOV K4X0 D0", "LD M1", "OUT Y0")
    assert "H9-UNKNOWN-OPERAND" in _codes(prog)
    st = emit_st(prog)
    assert "D0 := UNMAPPED_K4X0_as_word;" in st and "xDO_Y0 := M1;" in st
    assert lint_st(st)["ok"] is False


def test_signed_and_hex_constants_keep_their_16_bit_value():
    st = emit_st(_rung("LD M0", "MOV K-1 D0", "MOV HFFFF D1", "MOV H7F D2",
                       "+ K-5 D3"))
    assert "D0 := -1;" in st
    assert "D1 := WORD_TO_INT(WORD#16#FFFF);" in st   # -1, not 65535
    assert "D2 := 16#7F;" in st
    assert "D3 := D3 + (-5);" in st


def test_system_devices_never_become_ordinary_memory():
    prog = _rung("LD M9012", "OUT Y0", "LD M0", "MOV D9008 D0")
    assert "H2-UNSUPPORTED-SPECIAL" in _codes(prog)
    st = emit_st(prog)
    assert "UNMAPPED_M9012" in st and "UNMAPPED_D9008" in st
    assert "M9012 :" not in st and "D9008 :" not in st
    # D9008 is ordinary data memory on a Q CPU, SM400 is its always-ON
    q = _p("0 LD SM400\n1 MOV D9008 D0", dialect="melsec_q")
    assert "H2-UNSUPPORTED-SPECIAL" not in _codes(q)
    assert "D0 := D9008;" in emit_st(q)


def test_index_modified_device_is_a_hole_not_a_fixed_address():
    st = emit_st(_rung("LD M0", "MOV D10Z D0", "MOV K1 R0V"))
    assert "D0 := UNMAPPED_D10Z_index_modified;" in st
    assert "UNTRANSLATED_S2 := TRUE;" in st
    assert "D10Z :" not in st and "R0V :" not in st


# --------------------------------------------------------- damaged source

def test_damaged_source_is_refused_with_the_reason():
    cases = {
        "": "H9-EMPTY-PROGRAM",
        "LD X0\nOUT Y0\n": "H9-UNPARSED-LINE",
        "0 LD X0\nAND X1\n1 OUT Y0\n": "H9-UNPARSED-LINE",
        "[SYMBOLS]\nX0\n[PROGRAM]\n0 LD X0\n1 OUT Y0": "H9-UNPARSED-LINE",
    }
    for bad in (("LD", "OUT Y0"), ("LD X0", "OUT"), ("LD X0", "MOV K1"),
                ("LD= D0", "OUT Y0"), ("LD X0", "OUT T0"),
                ("LD X0 X1", "OUT Y0"), ("LD X0", "/ D0 D1"),
                ("LD X0", "TO H0"), ("LD X0", "OUT X1"), ("LD X0", "OUT D0"),
                ("LD X0", "OUT M9036"), ("LD X0", "MOV K1 K2"),
                ("LD X0", "MOV K1 M0"), ("LD X0", "INC X0"),
                ("LD D0", "OUT Y0"), ("LD= X0 K1", "OUT Y0")):
        cases["\n".join(f"{n} {i}" for n, i in enumerate(bad))] = \
            "H9-MALFORMED-INSTRUCTION"
    for bad in (("OUT Y0",), ("AND X0", "OUT Y0"), ("LD X0", "ANB", "OUT Y0"),
                ("LD X0", "LD X1", "OUT Y0"), ("MRD", "OUT Y0"),
                ("LD X0", "MPS", "AND X1", "OUT Y0"), ("LD X0",),
                ("AND= D0 K1", "OUT Y0")):
        cases["\n".join(f"{n} {i}" for n, i in enumerate(bad))] = \
            "H9-INVALID-CONDITION-STACK"
    for src, code in cases.items():
        prog = _p(src)
        assert code in _codes(prog), (src, _codes(prog))
        assert code in _refused(emit_st, prog), src
        # a caller cannot open the gate with its own findings
        _refused(emit_st, prog, {"flags": [], "summary": {}})
        assert code in generate_report(prog), src   # analysis still works


def test_nested_branches_are_accepted():
    st = emit_st(_rung(
        "LD X0", "MPS", "AND X1", "MPS", "AND X2", "OUT Y0", "MRD", "AND X3",
        "OUT Y1", "MPP", "AND X4", "OUT Y2", "MPP", "LD X5", "OR X6", "ANB",
        "OUT Y3"))
    for out, last in (("Y0", "X2"), ("Y1", "X3"), ("Y2", "X4")):
        assert (f"xDO_{out} := ((xDI_X0 AND xDI_X1) AND xDI_{last});"
                in st), out
    assert "xDO_Y3 := (xDI_X0 AND (xDI_X5 OR xDI_X6));" in st


def test_unknown_mnemonic_poisons_the_condition_after_it():
    # INV inverts the logic result; guessing "no effect" would be wrong
    st = emit_st(_rung("LD X0", "INV", "OUT Y0", "LD X1", "OUT Y1"))
    assert "UNTRANSLATED_S1 := TRUE;" in st
    assert "xDO_Y0 := UNMAPPED_condition_after_S1;" in st
    assert "xDO_Y1 := xDI_X1;" in st


# --------------------------------------------------- pulse and 32-bit

def test_pulse_forms_run_once_per_edge():
    for ins, stmt in (("MOVP K1 D0", "D0 := 1;"), ("INCP D0", "D0 := D0 + 1;"),
                      ("DECP D0", "D0 := D0 - 1;"),
                      ("+P K2 D0", "D0 := D0 + 2;"),
                      ("-P K2 K3 D0", "D0 := 2 - 3;")):
        prog = _rung("LD X0", ins)
        st = emit_st(prog)
        assert "rtS1 : R_TRIG;" in st, ins
        assert "rtS1(CLK := xDI_X0);" in st, ins
        assert f"IF rtS1.Q THEN {stmt} END_IF;" in st, (ins, st)
        assert "H13-PULSE-EXECUTION" in _codes(prog)
    st = emit_st(_rung("LD X0", "INC D0", "MOV K1 D1"))
    assert "R_TRIG" not in st and "IF xDI_X0 THEN D0 := D0 + 1;" in st


def test_register_pairs_are_read_and_written_whole():
    prog = _rung("LD X0", "D- D0 D2 D4", "LDD> D10 K100000", "OUT Y0",
                 "LD X1", "/ D20 K7 D22")
    st = emit_st(prog)
    lo, hi = "INT_TO_DWORD(D0) AND DWORD#16#FFFF", "SHL(INT_TO_DWORD(D1), 16)"
    assert f"DWORD_TO_DINT({hi} OR ({lo})) - " in st
    assert "D4 := " in st and "D5 := " in st
    assert "INT_TO_DWORD(D11)" in st and "> DINT#100000)" in st
    assert "diS5R := INT_TO_DINT(D20) MOD DINT#7;" in st
    assert "D23 := DINT_TO_INT(diS5R);" in st
    x = build_xref(prog)["devices"]
    assert x["D5"]["write_count"] == 1 and x["D1"]["read_count"] == 1
    assert x["D23"]["write_count"] == 1
    # a 64-bit product has no faithful form here
    assert "UNTRANSLATED_S1 := TRUE;" in emit_st(_rung("LD X0", "D* D0 D2 D4"))


def test_fast_timer_range_is_flagged_on_a_series_only():
    src = "0 LD X0\n1 OUT T200 K5\n2 LD X0\n3 OUT T199 K5"
    hits = [f for f in flag_semantics(_p(src))["flags"]
            if f["code"] == "H14-TIMER-BASE"]
    assert [f["step"] for f in hits] == [1]
    assert "H14-TIMER-BASE" not in _codes(_p(src, dialect="melsec_q"))


# ---------------------------------------------------------------- H11

def _with_symbol(text):
    return _p(f"[SYMBOLS]\nX0 {text}\n[PROGRAM]\n0 LD X0\n1 OUT Y0\n")


def test_h11_sees_through_naming_styles_and_languages():
    for text in ("EMERGENCY_STOP", "E_STOP", "EMERGENCYSTOP", "EmergencyStop",
                 "LOAD_MOMENT", "GuardDoor", "Guard-Door", "watch_dog",
                 "F_DI", "ENABLE_SWITCH", "ＥＭＧ stop", "非常停止",
                 "過負荷", "ｲﾝﾀｰﾛｯｸ", "インターロック", "tombol darurat",
                 "PENGAMAN_PINTU", "beban lebih motor",
                 "ESTOP1", "ESTOPReset", "M1estop", "WDT2", "LMIAlarm",
                 "A2B_Switch", "MyESTop", "E/STOP", "E\u2013STOP",
                 "EMG\u0301", "EM\u01f4", "ﾗｲﾄｶｰﾃﾝ"):
        prog = _with_symbol(text)
        assert flag_semantics(prog)["summary"]["safety_boundary"], text
        assert _refused(emit_st, prog) == ["H11-SAFETY-BOUNDARY"], text
    for text in ("brake release", "limit switch", "SILO level", "reset",
                 "conveyor run", "stop lamp", "TestOperation",
                 "RequestOpen", "StorageLevel", "Pump2Run"):
        assert not flag_semantics(
            _with_symbol(text))["summary"]["safety_boundary"], text


def test_h11_screens_every_comment_position():
    for src in ("; EMERGENCY STOP\n; run command\n0 LD X0\n1 OUT Y0\n",
                "0 LD X0\n1 OUT Y0 ; GUARD_DOOR\n",
                "0 LD X0 // E-STOP\n; note\n1 OUT Y0\n",
                "0 LD X0\n1 OUT Y0\n; WATCHDOG below\n",
                "0 LD X0\n1 OUT Y0\nEMERGENCY STOP chain\n"):
        assert "H11-SAFETY-BOUNDARY" in _refused(emit_st, _p(src)), src


def test_h11_screens_the_description_that_lost_a_conflict():
    for a, b in (("RUN", "E-STOP"), ("E-STOP", "RUN")):
        prog = _p(f"[SYMBOLS]\nX0 {a}\nX0 {b}\n[PROGRAM]\n0 LD X0\n"
                  "1 OUT Y0\n")
        assert prog.symbols["X0"] == a
        assert "H9-SYMBOL-CONFLICT" in _codes(prog)
        _refused(emit_st, prog)
        ext = _p("0 LD X0\n1 OUT Y0\n")
        syms, stats = load_symbols(f"X0,{a}\nX0,{b}\n", as_text=True)
        merge_symbols(ext, syms, stats=stats)
        _refused(emit_st, ext)


def test_h11_screens_operands_of_unknown_instructions():
    _refused(emit_st, _p("[SYMBOLS]\nX0 E-STOP\n[PROGRAM]\n0 LD X1\n"
                         "1 MAGIC X0\n"))


def test_missing_descriptions_are_reported_as_missing_coverage():
    prog = _p("0 LD X0\n1 OUT Y0\n")
    s = flag_semantics(prog)["summary"]
    assert s["safety_screening_limited"] is True
    assert "SCREENING INCOMPLETE" in s["verdict"]
    assert "H11-COVERAGE-UNKNOWN" in emit_st(prog)
    named = _p("[SYMBOLS]\nX0 start\nY0 run\n[PROGRAM]\n0 LD X0\n1 OUT Y0\n")
    assert "H11-COVERAGE-UNKNOWN" not in _codes(named)


def test_h11_covers_object_names_and_foreign_st():
    prog = _p("0 LD X0\n1 OUT Y0\n")
    for name in ("EmergencyStop", "Guard_Door"):
        _refused(emit_st, prog, pou_name=name)
        _refused(emit_plcopen_xml, "PROGRAM P\nEND_PROGRAM", pou_name=name)
        _refused(emit_scl, "PROGRAM P\nEND_PROGRAM", fb_name=name)
    for st in ("PROGRAM P\nVAR\nEmergency_Stop : BOOL;\nEND_VAR\n"
               "END_PROGRAM\n",
               "PROGRAM P\n(* GUARD_DOOR *)\nEND_PROGRAM\n",
               "(* TODO [H11-SAFETY-BOUNDARY] *)\nPROGRAM P\nEND_PROGRAM\n"):
        _refused(emit_plcopen_xml, st)
        _refused(emit_scl, st)


def test_our_own_drafts_pass_the_foreign_text_screen():
    for name in ("process_excerpt.il", "stack_blocks.il"):
        st = emit_st(_p(sample(name)))
        assert emit_plcopen_xml(st) and emit_scl(st)


# ------------------------------------------------------------ interfaces

def test_object_names_must_be_iec_identifiers():
    prog = _p("0 LD X0\n1 OUT Y0\n")
    for name in ('foo"bar', "1bad", "bad name", "", "x" * 65, "PROGRAM",
                 "a__b", "ton"):
        for fn, args, kw in (
                (emit_st, (prog,), {"pou_name": name}),
                (emit_plcopen_xml, ("PROGRAM A\nEND_PROGRAM",),
                 {"pou_name": name}),
                (emit_scl, ("PROGRAM A\nEND_PROGRAM",), {"fb_name": name})):
            try:
                fn(*args, **kw)
            except ValueError as e:
                assert "IEC identifier" in str(e), e
            else:
                raise AssertionError((fn.__name__, name))


def test_bad_io_profiles_are_explained():
    prog = _p("0 LD X0\n1 OUT Y0\n")
    for bad in ([], {"di_modules": None}, {"di_modules": ["DI"]},
                {"di_modules": [{"name": "DI", "channels": -1}]},
                {"di_modules": [{"name": "DI", "channels": True}]},
                {"relay_y_ranges": [[10, 1]]}, {"unexpected": []}):
        try:
            map_io(prog, bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def test_xref_reads_presets_and_understands_block_writes():
    x = build_xref(_rung("LD X0", "OUT T0 D0", "LD M0", "FMOV K0 D10 K5",
                         "LD M1", "MOV D12 D30", "MOV D15 D31", "+ D1 D2"))
    d = x["devices"]
    assert (d["D0"]["read_count"], d["D0"]["write_count"]) == (1, 0)
    assert (d["D2"]["write_count"], d["D1"]["read_count"]) == (1, 1)
    never = x["summary"]["read_never_written"]
    assert "D12" not in never and "D15" in never



def test_every_gap_in_a_draft_has_a_finding_of_major_or_worse():
    """Each operand class in each operand place. An undeclared name without
    a finding would only surface in the vendor IDE."""
    words = ["D0", "R5", "A0", "V0", "Z0", "K5", "K-3", "H10", "HFFFF", "T0",
             "C1", "D9000", "K4M0", "D5Z", "W10"]
    bits = ["X0", "Y0", "M0", "L5", "T0", "C0", "S5", "M9036", "M9012"]
    lines = [f"OUT {t} {w}" for t in ("T0", "C0", "T5Z") for w in words]
    lines += [f"{m} {b}" for m in ("OUT", "SET", "RST", "PLS", "PLF")
              for b in bits]
    lines += [f"{m} {a} {b}" for m in ("MOV", "DMOV", "+", "D-")
              for a in words for b in words]
    lines += [f"{m} {w}" for m in ("INC", "DECP") for w in words]
    drafts = 0
    for line in lines + [f"AND{c} {a} {b}\n2 OUT Y1" for c in ("=", "D>")
                         for a in words for b in words]:
        prog = _p(f"0 LD X1\n1 {line}")
        try:
            st, scl = emit_st(prog), emit_tia_scl(prog)
        except EmissionRefused:
            continue
        drafts += 1
        code = re.sub(r"\(\*.*?\*\)|//[^\n]*", "", st + scl, flags=re.S)
        if "UNMAPPED_" in code or "UNTRANSLATED_" in code:
            assert any(f["severity"] != "MINOR"
                       and not f["code"].startswith("H11")
                       for f in flag_semantics(prog)["flags"]), (line, code)
    assert drafts > 300, drafts


if __name__ == "__main__":
    run_module(globals())
