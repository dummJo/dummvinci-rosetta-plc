"""The README shows real output, real tools and real files."""
from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path

from _util import run_module, sample

from plc_mcp import __version__, server
from plc_mcp.analysis.semantics import flag_semantics
from plc_mcp.emitters.st import emit_st
from plc_mcp.parsers.melsec import parse_melsec_il

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import readme_art  # noqa: E402

README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_example_is_what_the_emitter_returns():
    shown = re.search(r"```iecst\n(.*?)```", README, re.S).group(1)
    prog = parse_melsec_il(sample("readme_rung.il"), name="README")
    assert shown in emit_st(prog)
    listed = re.search(r"```text\n(0 .*?)```", README, re.S).group(1)
    lines = [x.split() for x in listed.splitlines()]
    source = [i.raw.split() for i in prog.all_instructions()][:-1]
    assert [x[:len(y)] for x, y in zip(lines, source)] == source
    assert len(lines) == len(source)
    assert flag_semantics(prog)["summary"]["BLOCKER"] == 1


def test_every_tool_and_hazard_code_is_listed():
    tools = asyncio.run(server.mcp.list_tools())
    names = {t.name for t in getattr(tools, "tools", tools)}
    assert set(re.findall(r"`(plc_\w+)`", README)) == names
    assert re.findall(r"^\| (H\d+) \|", README, re.M) == \
        [f"H{n}" for n in range(1, 16)]
    assert f"![Version {__version__}](" in README


def test_links_and_anchors_resolve():
    anchors = {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-")
               for h in re.findall(r"^#+ (.+)$", README, re.M)}
    links = re.findall(r"\]\(([^)]+)\)", README)
    links += re.findall(r'(?:src|srcset)="([^"]+)"', README)
    for link in links:
        if link.startswith("http"):
            continue
        path, _, anchor = link.partition("#")
        if path:
            assert (ROOT / path).exists(), link
        else:
            assert anchor in anchors, link


def test_dark_drawings_match_the_light_ones():
    names = set()
    for light, dark in readme_art.pairs():
        assert dark.read_text("utf-8") == \
            readme_art.dark(light.read_text("utf-8")), dark.name
        names |= {light.name, dark.name}
    assert names == set(re.findall(r"docs/assets/([\w-]+\.svg)", README))


if __name__ == "__main__":
    run_module(globals())
