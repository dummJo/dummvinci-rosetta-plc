#!/usr/bin/env python3
"""Pack the MCP server as a one-click Claude Desktop extension (.mcpb).

    PYTHONPATH=src python scripts/build_mcpb.py [output directory]

Format: MCPB manifest 0.4, server type "uv"
(github.com/modelcontextprotocol/mcpb, MANIFEST.md, "UV Runtime"). The host
installs the dependencies from pyproject.toml, so the bundle holds source
files only and the same file serves Windows, macOS and Linux. Tool names and
titles come from the running server; the bytes are reproducible.
"""
from __future__ import annotations

import asyncio
import json
import sys
import zipfile
from pathlib import Path

from plc_mcp import __version__, server

ROOT = Path(__file__).resolve().parents[1]
NAME = "dummvinci-rosetta-plc"
ENTRY = "server.py"
ENTRY_TEXT = '''"""Entry point of the desktop extension."""
from plc_mcp.server import main

if __name__ == "__main__":
    main()
'''
FILES = ("pyproject.toml", "README.md", "SAFETY.md", "LICENSE", "NOTICE")
SUFFIXES = {".py", ".json", ".xsd", ".md"}


def manifest() -> dict:
    tools = asyncio.run(server.mcp.list_tools())
    return {
        "manifest_version": "0.4",
        "name": NAME,
        "display_name": "DummVinci Rosetta PLC",
        "version": __version__,
        "description": "Local PLC migration workbench: MELSEC to CODESYS "
                       "family and TIA Portal, with a hazard register.",
        "author": {"name": "DummVinci"},
        "repository": {"type": "git", "url":
                       f"https://github.com/dummJo/{NAME}.git"},
        "license": "LicenseRef-DummVinci-Proprietary",
        "keywords": ["plc", "iec-61131-3", "melsec", "codesys", "plcopen",
                     "tia-portal", "scl"],
        "server": {
            "type": "uv",
            "entry_point": ENTRY,
            "mcp_config": {
                "command": "uv",
                "args": ["run", "--directory", "${__dirname}", ENTRY]},
        },
        "tools": [{"name": t.name, "description": t.annotations.title}
                  for t in getattr(tools, "tools", tools)],
        "compatibility": {"platforms": ["darwin", "win32", "linux"],
                          "runtimes": {"python": ">=3.10"}},
    }


def build(out_dir: Path) -> Path:
    content = {name: (ROOT / name).read_bytes() for name in FILES}
    for path in (ROOT / "src").rglob("*"):
        if path.suffix in SUFFIXES and path.is_file():
            if not any(p.endswith(".egg-info") for p in path.parts):
                content[path.relative_to(ROOT).as_posix()] = path.read_bytes()
    content[ENTRY] = ENTRY_TEXT.encode()
    content["manifest.json"] = (
        json.dumps(manifest(), indent=2) + "\n").encode()
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{NAME}-{__version__}.mcpb"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(content):
            info = zipfile.ZipInfo(name)      # fixed 1980 timestamp
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, content[name])
    return out


if __name__ == "__main__":
    print(build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist"))
