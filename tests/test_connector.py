"""The server as a local connector: the .mcpb bundle and its guidance."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from _util import ROOT, SRC, run_module
from test_server_stdio import PROTOCOL, READ_ONLY_TOOLS, WRITE_TOOLS

from plc_mcp import __version__, server

_spec = importlib.util.spec_from_file_location(
    "build_mcpb", Path(ROOT) / "scripts" / "build_mcpb.py")
build_mcpb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_mcpb)


def test_bundle_is_complete_reproducible_and_clean():
    with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() \
            as b:
        one, two = build_mcpb.build(Path(a)), build_mcpb.build(Path(b))
        assert one.read_bytes() == two.read_bytes()
        with zipfile.ZipFile(one) as z:
            names = z.namelist()
            man = json.loads(z.read("manifest.json"))
    assert {"manifest.json", "pyproject.toml", "server.py", "README.md",
            "src/plc_mcp/server.py", "src/plc_mcp/schemas/tc6_xml_v201.xsd",
            "src/plc_mcp/analysis/safety_patterns.json"} <= set(names)
    assert not [n for n in names if "__pycache__" in n or ".venv" in n
                or "egg-info" in n]
    assert man["version"] == __version__
    assert {t["name"] for t in man["tools"]} == READ_ONLY_TOOLS | WRITE_TOOLS
    assert man["server"]["entry_point"] in names


def test_extracted_bundle_answers_a_client():
    """Started from the unpacked bundle alone, not from this checkout."""
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": PROTOCOL, "capabilities": {},
        "clientInfo": {"name": "t", "version": "0"}}}
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(build_mcpb.build(Path(tmp))) as z:
            z.extractall(Path(tmp) / "x")
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        env["PYTHONPATH"] = str(Path(tmp) / "x" / "src")
        proc = subprocess.Popen(
            [sys.executable, "server.py"], cwd=Path(tmp) / "x", env=env,
            text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL)
        try:
            proc.stdin.write(json.dumps(init) + "\n")
            proc.stdin.flush()
            answer = json.loads(proc.stdout.readline())["result"]
        finally:
            proc.kill()
            proc.wait()
            proc.stdin.close()
            proc.stdout.close()
    assert answer["serverInfo"]["name"] == "dummvinci-rosetta-plc"
    assert answer["instructions"] == server.INSTRUCTIONS


def test_guidance_names_real_tools_and_the_safety_line():
    named = set(re.findall(r"plc_[a-z_]*[a-z]\b(?!\*)", server.INSTRUCTIONS))
    assert named - {"plc_emit"} <= READ_ONLY_TOOLS | WRITE_TOOLS
    assert "H11" in server.INSTRUCTIONS
    assert Path(SRC).is_dir()


if __name__ == "__main__":
    run_module(globals())
