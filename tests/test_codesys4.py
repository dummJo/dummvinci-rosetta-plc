"""CODESYS 4 project files: names, encoding and layout from the CODESYS 4
help. No CODESYS 4 is involved."""
from __future__ import annotations

import re
import tempfile
from pathlib import Path

from _util import run_module, sample

from plc_mcp.build import EXIT_SAFETY, build_programs
from plc_mcp.emitters.project import ProjectOptions, emit_project
from plc_mcp.emitters.st import emit_st
from plc_mcp.analysis.semantics import flag_semantics
from plc_mcp.parsers.melsec import parse_melsec_il

T = "codesys_v4"


def _prog(name="stack_blocks.il"):
    return parse_melsec_il(sample(name), name=Path(name).stem.upper())


def _build(d, progs=None, **kw):
    out = Path(d) / "o"
    return out, build_programs(progs or [_prog()], target=T, output_dir=out,
                               **kw)


def test_one_text_file_per_object():
    with tempfile.TemporaryDirectory() as d:
        out, res = _build(d, [_prog(), _prog("process_excerpt.il")],
                          max_networks_per_pou=3)
        files = {p.name: p.read_bytes() for p in (out / "codesys4").iterdir()}
        for name, raw in files.items():
            obj, cls = name.split(".", 1)
            text = raw.decode("utf-8")
            assert not raw.startswith(b"\xef\xbb\xbf") and b"\r" not in raw
            assert "#" not in name and cls in ("prg.st", "gvl"), name
            if cls == "prg.st":
                assert re.search(rf"^PROGRAM {obj}$", text, re.M), name
                assert text.endswith("\nEND_PROGRAM\n"), name
            else:
                assert re.search(r"^VAR_GLOBAL( RETAIN)?$", text, re.M)
                assert text.rstrip().endswith("END_VAR"), name
        for main in res.manifest["main_pous"]:
            assert f"{main}.prg.st" in files
        assert "PRG_STACK_BLOCKS_S01.prg.st" in files


def test_no_codesys_3_artefacts():
    with tempfile.TemporaryDirectory() as d:
        out, _ = _build(d)
        for absent in ("plcopen", "ide", "st", "scl"):
            assert not (out / absent).exists(), absent
        guide = (out / "IMPORT.md").read_text("utf-8")
        assert "c4-cli bootapp compile" in guide
        assert "import_build.py` does" not in guide


def test_library_blocks_are_qualified():
    """Unqualified library access is off by default in CODESYS 4."""
    prog = _prog()
    model = emit_project([(prog, flag_semantics(prog))],
                         ProjectOptions(target=T))
    joined = "\n".join([*model.codesys4_files().values(),
                        emit_st(prog, target=T)])
    assert "Standard.TON" in joined and "Standard.R_TRIG" in joined
    assert not re.search(r": (TON|CTU|R_TRIG)\b", joined)
    assert "Standard.BOOL" not in joined and "Standard.INT" not in joined


def test_plcopen_is_refused_for_codesys_4():
    prog = _prog()
    model = emit_project([(prog, flag_semantics(prog))],
                         ProjectOptions(target=T))
    try:
        model.plcopen_xml()
    except ValueError as e:
        assert "plc_build_project" in str(e)
    else:
        raise AssertionError("PLCopen XML written for CODESYS 4")


def test_gate_applies():
    with tempfile.TemporaryDirectory() as d:
        out, res = _build(d, [_prog("marine_crane_safety_excerpt.il")])
        assert res.exit_code == EXIT_SAFETY
        assert not (out / "codesys4").exists()


if __name__ == "__main__":
    run_module(globals())
