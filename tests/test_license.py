"""The license is one text, and every manifest agrees with it."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from _util import run_module

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_mcpb  # noqa: E402

LICENSE_ID = "LicenseRef-DummVinci-Proprietary"


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_license_text_is_proprietary_and_the_same_everywhere():
    text = _read("LICENSE")
    assert text.startswith("DummVinci Proprietary License")
    assert "All rights reserved" in text
    assert "Permission is hereby granted" not in text      # MIT, BSD-like
    assert _read("gateway/LICENSE") == text


def test_every_manifest_names_the_license():
    for name in ("pyproject.toml", "gateway/pyproject.toml"):
        text = _read(name)
        assert f'license = "{LICENSE_ID}"' in text, name
        assert "Private :: Do Not Upload" in text, name
    cargo = _read("Cargo.toml")
    assert 'license-file = "LICENSE"' in cargo
    assert "publish = false" in cargo
    assert build_mcpb.manifest()["license"] == LICENSE_ID
    assert {"LICENSE", "NOTICE"} <= set(build_mcpb.FILES)
    for name in ("pyproject.toml", "gateway/pyproject.toml", "Cargo.toml"):
        assert not re.search(r'^license = "MIT"', _read(name), re.M), name
    assert "MIT" not in json.dumps(build_mcpb.manifest()["license"])


def test_readmes_do_not_offer_the_old_license():
    for name in ("README.md", "gateway/README.md"):
        text = _read(name)
        assert not re.search(r"MIT[ -]licen[cs]e|license-MIT", text, re.I)
        assert re.search(r"proprietary", text, re.I), name


if __name__ == "__main__":
    run_module(globals())
