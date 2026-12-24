"""TIA Portal SCL source: rules from the Siemens documentation, checked on
text. No TIA Portal is involved."""
from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path

from _util import run_module, sample

from plc_mcp.analysis.semantics import EmissionRefused
from plc_mcp.build import EXIT_SAFETY, BuildError, build_programs
from plc_mcp.emitters.plcopen import lint_st
from plc_mcp.emitters.project import ProjectOptions, emit_project
from plc_mcp.emitters.scl import _line_comments, emit_tia_scl
from plc_mcp.emitters.st import emit_st
from plc_mcp.parsers.melsec import parse_melsec_il
from plc_mcp.targets import TIA_VERSIONS

SAMPLES = ("process_excerpt.il", "stack_blocks.il")


def _prog(name):
    return parse_melsec_il(sample(name), name=Path(name).stem.upper())


def _code(text):
    """Source without comments."""
    return re.sub(r"\(\*.*?\*\)|//[^\n]*", "", text, flags=re.S)


def test_block_frame_and_sections():
    scl = emit_tia_scl(_prog("process_excerpt.il"), "FB_Process")
    assert scl.startswith('FUNCTION_BLOCK "FB_Process"\n'
                          "{ S7_Optimized_Access := 'TRUE' }\n"
                          "VERSION : 0.1\n")
    assert scl.rstrip().endswith("END_FUNCTION_BLOCK")
    assert scl.count("\nBEGIN\n") == 1
    decl = scl.split("\nBEGIN\n")[0]
    # documented section attributes only
    heads = re.findall(r"^   (VAR\w*(?: \w+)*)\s*$", decl, re.M)
    assert set(heads) <= {"VAR_INPUT", "VAR_OUTPUT", "VAR", "VAR RETAIN"}
    retain = decl.split("VAR RETAIN")[1].split("END_VAR")[0]
    assert "xL1000 : Bool" in retain and "iR5119 : Int" in retain
    assert "bInitFirstScan : Bool := TRUE;" in decl


def test_every_name_is_declared_and_prefixed():
    for name in SAMPLES:
        scl = emit_tia_scl(_prog(name))
        decl, body = scl.split("\nBEGIN\n")
        declared = set(re.findall(r"^      (\w+)[ :]", decl, re.M))
        # "#" after a word character belongs to a literal: T#1s, 16#FF
        used = set(re.findall(r"(?<!\w)#(\w+)", _code(body)))
        assert used <= declared, (name, sorted(used - declared))
        # no bare device or variable name left in the statements
        bare = {w for w in re.findall(r"(?<![#\w.])([A-Za-z_]\w*)",
                                      _code(body)) if w in declared}
        assert not bare, (name, bare)
        # address identifiers are not legal tag names
        assert not [d for d in declared if re.fullmatch(r"[A-Z]\d+", d)]


def test_only_tia_instructions_are_used():
    for name in SAMPLES:
        code = _code(emit_tia_scl(_prog(name)))
        assert not re.search(r": (TON|CTU|TP)\b|RESET :=|INT_TO_WORD\(|"
                             r"END_PROGRAM|GVL_|\bCTU", code), name
        for shift in re.findall(r"\bSH[LR]\([^,]*,[^)]*\)", code):
            assert "IN :=" in shift and "N := 16" in shift, shift
        types = set(re.findall(r"^      \w+ : (\w+)", code, re.M))
        assert types <= {"Bool", "Int", "DInt", "TON_TIME"}, types


def test_text_works_for_every_release():
    """V12..V21.1 get one text: no pragma that a release does not know, no
    edge block that needs firmware V4.0, ASCII, '//' comments only."""
    for name in SAMPLES:
        scl = emit_tia_scl(_prog(name))
        assert "InstructionName" not in scl and "PartName" not in scl
        assert not re.search(r"\b[RF]_TRIG\b", scl)
        assert scl.isascii()
        assert not re.search(r"\(\*(?!UNMAPPED|TODO \[H3\])", scl), name


def test_comment_rewrite_never_swallows_code():
    prog = parse_melsec_il("0 LD X0\n1 OUT M0 ; a\n2 LD M0\n3 OUT Y0")
    st = _code(emit_tia_scl(prog))
    assert "#xM0 := #xDI_X0;" in st and "#xDO_Y0 := #xM0;" in st
    text = "a := (*UNMAPPED Q1*) + b; (* x *)\n(* y\n   z *)\nc := 1;"
    assert _line_comments(text) == (
        "a := (*UNMAPPED Q1*) + b; // x\n// y\n// z\nc := 1;")


def test_edges_are_stored_bits():
    scl = emit_tia_scl(parse_melsec_il(
        "0 LDP X0\n1 OUT Y0\n2 LDF X1\n3 OUT Y1\n4 LD X2\n5 PLS M1"))
    assert ("#rtS0_Q := (#xDI_X0) AND NOT #rtS0_M;\n#rtS0_M := #xDI_X0;\n"
            "#xDO_Y0 := #rtS0_Q;") in scl
    assert ("#ftS2_Q := #ftS2_M AND NOT (#xDI_X1);\n#ftS2_M := #xDI_X1;\n"
            "#xDO_Y1 := #ftS2_Q;") in scl
    assert "#xM1 := #trigM1_Q;" in scl


def test_counter_is_explicit_and_not_retentive():
    prog = parse_melsec_il("0 LD X0\n1 OUT C1 K5\n2 LD X1\n3 RST C1\n"
                           "4 LD C1\n5 OUT Y0\n6 LD> C1 K2\n7 OUT Y1")
    scl = emit_tia_scl(prog)
    assert ("#rtS1_Q := (#xDI_X0) AND NOT #rtS1_M;\n"
            "#rtS1_M := #xDI_X0;\n"
            "IF #rtS1_Q AND (#icC1 < 32767) THEN #icC1 := #icC1 + 1; "
            "END_IF;\n"
            "#xcC1 := (#icC1 >= 5);") in scl
    assert "IF #xDI_X1 THEN #icC1 := 0; #xcC1 := FALSE; END_IF;" in scl
    assert "#xDO_Y0 := #xcC1;" in scl and "#xDO_Y1 := (#icC1 > 2);" in scl
    assert "VAR RETAIN" not in scl


def test_comment_cannot_open_a_multilingual_comment():
    prog = parse_melsec_il("[SYMBOLS]\nX0 /* feed */\nY0 run\n[PROGRAM]\n"
                           "0 LD X0\n1 OUT Y0 ; (/* x */)")
    assert "(/*" not in emit_tia_scl(prog)


def test_gate_applies_to_scl_too():
    crane = _prog("marine_crane_safety_excerpt.il")
    for fn in (lambda: emit_tia_scl(crane),
               lambda: emit_tia_scl(_prog("process_excerpt.il"),
                                    "EmergencyStop")):
        try:
            fn()
        except EmissionRefused as e:
            assert e.codes == ["H11-SAFETY-BOUNDARY"]
        else:
            raise AssertionError("SCL emitted past the safety boundary")


def test_wrong_tool_for_the_target_is_explained():
    prog = _prog("process_excerpt.il")
    for fn in (lambda: emit_st(prog, target="siemens_tia"),
               lambda: emit_project([(prog, {})],
                                    ProjectOptions(target="siemens_tia"))):
        try:
            fn()
        except ValueError as e:
            assert "plc_emit_scl" in str(e)
        else:
            raise AssertionError("CODESYS code emitted for TIA Portal")


def test_build_writes_importable_encoding_and_names():
    progs = [_prog(n) for n in SAMPLES]
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "a"
        res = build_programs(progs, project="line", target="siemens_tia",
                             naming="symbolic", output_dir=out)
        files = sorted(p.name for p in (out / "scl").iterdir())
        assert files == ["FB_PROCESS_EXCERPT.scl", "FB_STACK_BLOCKS.scl"]
        assert res.manifest["main_pous"] == [f[:-4] for f in files]
        assert not (out / "plcopen").exists() and not (out / "st").exists()
        assert not (out / "ide").exists()
        for f in files:
            raw = (out / "scl" / f).read_bytes()
            assert raw.startswith(b"FUNCTION_BLOCK")
            issues = lint_st(raw.decode("ascii"))["issues"]
            assert not [i for i in issues if "mismatch" in i], issues
        # the I/O worksheet names the variables of the block
        csv = (out / "analysis/PROCESS_EXCERPT/iomap.csv").read_text()
        scl = (out / "scl/FB_PROCESS_EXCERPT.scl").read_text("ascii")
        for row in csv.splitlines()[1:]:
            assert re.search(rf"^      {row.split(',')[5]} :", scl, re.M), row
        assert "Generate blocks from source" in (out / "IMPORT.md"
                                                 ).read_text()
        again = build_programs(progs, project="line", target="siemens_tia",
                               naming="symbolic", output_dir=Path(d) / "b")
        assert again.manifest["outputs"] == res.manifest["outputs"]
        try:
            build_programs(progs, target="siemens_tia", output_dir=out,
                           max_networks_per_pou=5)
        except BuildError as e:
            assert "max_networks_per_pou" in str(e)
        else:
            raise AssertionError("segmentation silently ignored")


def _build(out, prog, **kw):
    res = build_programs([prog], target="siemens_tia", output_dir=out, **kw)
    return res, (out / "scl/FB_P.scl").read_bytes()


def test_non_ascii_comments_per_release():
    prog = parse_melsec_il("[SYMBOLS]\nX0 \u5165\u529b\nY0 run\n[PROGRAM]\n"
                           "0 LD X0\n1 OUT Y0", name="P")
    with tempfile.TemporaryDirectory() as d:
        texts = {}
        for i, ver in enumerate((None, *TIA_VERSIONS)):
            out = Path(d) / str(i)
            res, raw = _build(out, prog, ide_version=ver)
            assert res.manifest["options"]["ide_version"] == ver
            note = "outside ASCII" in (out / "IMPORT.md").read_text("utf-8")
            old = ver is not None and int(re.findall(r"\d+", ver)[0]) < 20
            assert note is old and raw.isascii() is old, ver
            assert raw.startswith(b"\xef\xbb\xbf") is not old, ver
            texts.setdefault(old, set()).add(raw)
        assert len(texts[True]) == len(texts[False]) == 1
        assert b"\\u5165\\u529b" in texts[True].pop()
        assert "\u5165\u529b" in texts[False].pop().decode("utf-8-sig")


def test_ide_version_is_checked():
    prog = parse_melsec_il("0 LD X0\n1 OUT Y0", name="P")
    with tempfile.TemporaryDirectory() as d:
        res, _ = _build(Path(d) / "a", prog, ide_version="15.1")
        assert res.manifest["options"]["ide_version"] == "V15.1"
        for target, ver in (("siemens_tia", "V11"), ("siemens_tia", "V22"),
                            ("codesys_v35", "V17")):
            try:
                build_programs([prog], target=target, ide_version=ver,
                               output_dir=Path(d) / "b")
            except BuildError as e:
                assert "ide_version" in str(e)
            else:
                raise AssertionError((target, ver))
            assert not (Path(d) / "b").exists()


def test_refused_build_has_no_scl():
    with tempfile.TemporaryDirectory() as d:
        res = build_programs([_prog("marine_crane_safety_excerpt.il")],
                             target="siemens_tia", output_dir=Path(d) / "o")
        assert res.exit_code == EXIT_SAFETY
        assert not (Path(d) / "o/scl").exists()
        man = json.loads((Path(d) / "o/MANIFEST.json").read_text())
        assert man["code_emitted"] is False


if __name__ == "__main__":
    run_module(globals())
