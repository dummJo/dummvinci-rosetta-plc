#!/usr/bin/env python3
"""Write the dark README drawings from the light ones.

Edit docs/assets/*-light.svg, then run this script. Only colours differ.
"""
from __future__ import annotations

import re
from pathlib import Path

ART = Path(__file__).resolve().parents[1] / "docs" / "assets"
# DummVinci codex palette: parchment by day, walnut by night. Red chalk marks
# what the engineer has to decide, and nothing else.
DARK = {
    "#f2e6ca": "#1d150f",  # paper
    "#eadbb8": "#2f2319",  # parts
    "#3b2618": "#f2e6ca",  # ink
    "#5c4230": "#cdb88f",  # notes
    "#8a6a4a": "#8d7253",  # fine lines
    "#b79f78": "#5d4833",  # guide lines
    "#9c4325": "#e9916c",  # red chalk
}


def dark(svg: str) -> str:
    return re.sub(r"#[0-9a-f]{6}\b", lambda m: DARK[m.group()], svg)


def pairs() -> list[tuple[Path, Path]]:
    return [(p, p.with_name(p.name.replace("-light", "-dark")))
            for p in sorted(ART.glob("*-light.svg"))]


if __name__ == "__main__":
    for light, target in pairs():
        target.write_text(dark(light.read_text("utf-8")), "utf-8",
                          newline="\n")
        print(target.name)
