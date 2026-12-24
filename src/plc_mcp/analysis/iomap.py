"""I/O mapping: Mitsubishi X/Y devices -> ABB AC500 S500 module channels.

Default hardware profile mirrors the JMR/DSI centrifugal dossier BOM:
  DI524 x2   (64 DI)               <- X inputs
  DO524 x1   (32 DO, 24VDC source) <- Y DC outputs (lamps, drive cmds)
  DX522 x4   (32 relay outputs)    <- Y AC loads (solenoids, contactors)

Electrical hazards flagged automatically:
  - A1SY41 sink (NPN) -> DO524 source (PNP): every DC load re-referenced.
  - A1SY22 triac -> DX522 relay: high-cycle outputs need SSR interposing.
  - DI524 expects PNP/dry-contact-to-+24V field wiring.
"""
from __future__ import annotations

from typing import Any

from ..ir import Device, DeviceClass, Program
from .xref import build_xref

DEFAULT_PROFILE = {
    "di_modules": [{"name": "DI524_1", "channels": 32},
                   {"name": "DI524_2", "channels": 32}],
    "do_dc_modules": [{"name": "DO524_1", "channels": 32}],
    "do_relay_modules": [{"name": f"DX522_{i}", "channels": 8}
                         for i in range(1, 5)],
    # Y ranges (hex) that drive AC loads on the legacy A1SY22 triac cards.
    # Dossier: Y0C0-Y0DF = solenoids/bell/contactors (2x A1SY22).
    "relay_y_ranges": [(0xC0, 0xDF)],
    "profile_name": "AC500 S500 (JMR/DSI dossier BOM)",
    "di_note": "DI524 expects PNP/source wiring — verify field common",
    "do_relay_note": "relay contact for AC load",
    "do_dc_note": ("POLARITY: legacy A1SY41 is sink (NPN), DO524 is source "
                   "(PNP) — re-reference load to 0V"),
}

# Vendor-neutral profile for non-ABB targets: one large channel pool per
# direction and no module-specific electrical claims. Supply a real profile
# (profile_json / io_profile) once the new I/O hardware is chosen.
GENERIC_PROFILE = {
    "di_modules": [{"name": "DI", "channels": 4096}],
    "do_dc_modules": [{"name": "DO", "channels": 4096}],
    "do_relay_modules": [],
    "relay_y_ranges": [],
    "profile_name": "generic (no hardware profile supplied)",
    "di_note": ("verify sensor type (PNP/NPN/dry contact) against the new "
                "input module"),
    "do_relay_note": "relay contact for AC load",
    "do_dc_note": ("verify output polarity (sink/source) against the legacy "
                   "card and the new module"),
}


def _in_ranges(n: int, ranges) -> bool:
    return any(lo <= n <= hi for lo, hi in ranges)


def _checked_profile(profile: dict | None) -> dict:
    """Defaults plus overrides; structure only, no ratings are guessed."""
    if profile is not None and not isinstance(profile, dict):
        raise ValueError("I/O profile must be a JSON object")
    unknown = sorted(set(profile or {}) - set(DEFAULT_PROFILE))
    if unknown:
        raise ValueError(f"unknown I/O profile keys {unknown}; allowed: "
                         f"{sorted(DEFAULT_PROFILE)}")
    p = {**DEFAULT_PROFILE, **(profile or {})}
    names: set[str] = set()
    for key in ("di_modules", "do_dc_modules", "do_relay_modules"):
        if not isinstance(p[key], list):
            raise ValueError(f"{key} must be a list of modules")
        for m in p[key]:
            if (not isinstance(m, dict) or not isinstance(m.get("name"), str)
                    or not m["name"].strip()
                    or type(m.get("channels")) is not int
                    or m["channels"] < 0):
                raise ValueError(f"{key} entries need a name and a "
                                 f"channel count of 0 or more, found {m!r}")
            if m["name"] in names:
                raise ValueError(f"I/O module {m['name']!r} is listed twice")
            names.add(m["name"])
    ranges = p["relay_y_ranges"]
    if not isinstance(ranges, (list, tuple)) or any(
            not isinstance(r, (list, tuple)) or len(r) != 2
            or any(type(v) is not int for v in r) or not 0 <= r[0] <= r[1]
            for r in ranges):
        raise ValueError("relay_y_ranges must be [low, high] integer pairs")
    p["relay_y_ranges"] = [tuple(r) for r in ranges]
    return p


def map_io(prog: Program, profile: dict | None = None) -> dict[str, Any]:
    p = _checked_profile(profile)
    xref = build_xref(prog)
    parsed = [Device.parse(d, prog.source_dialect) for d in xref["devices"]]

    def points(dclass: DeviceClass) -> list[str]:
        return [d.raw for d in sorted(
            (d for d in parsed if d.dclass is dclass and not d.indexed),
            key=lambda d: d.number)]

    xs, ys = points(DeviceClass.INPUT), points(DeviceClass.OUTPUT)
    odd = [d.raw for d in parsed if d.raw.startswith(("X", "Y"))
           and d.raw not in xs and d.raw not in ys]

    mapping: list[dict[str, Any]] = []
    warnings: list[str] = []

    for dev in odd:
        mapping.append({"legacy": dev,
                        "symbol": xref["devices"][dev]["symbol"],
                        "direction": "UNKNOWN", "module": "UNMAPPED",
                        "channel": -1, "iec_var": "",
                        "note": "not a plain X/Y address; map by hand"})
    if odd:
        warnings.append(f"{len(odd)} X/Y operand(s) are not plain "
                        f"addresses: {', '.join(odd)}")

    # inputs
    di_slots = [(m["name"], ch) for m in p["di_modules"]
                for ch in range(m["channels"])]
    if len(xs) > len(di_slots):
        warnings.append(f"{len(xs)} X devices exceed {len(di_slots)} DI "
                        f"channels in profile — add DI modules.")
    for i, dev in enumerate(xs):
        slot = di_slots[i] if i < len(di_slots) else ("UNMAPPED", -1)
        mapping.append({
            "legacy": dev, "symbol": xref["devices"][dev]["symbol"],
            "direction": "DI", "module": slot[0], "channel": slot[1],
            "iec_var": f"xDI_{dev}",
            "note": p["di_note"],
        })

    # outputs, split relay vs DC by configured ranges
    relay_devs = [d for d in ys if _in_ranges(int(d[1:], 16), p["relay_y_ranges"])]
    dc_devs = [d for d in ys if d not in relay_devs]

    relay_slots = [(m["name"], ch) for m in p["do_relay_modules"]
                   for ch in range(m["channels"])]
    dc_slots = [(m["name"], ch) for m in p["do_dc_modules"]
                for ch in range(m["channels"])]
    if len(relay_devs) > len(relay_slots):
        warnings.append("Relay outputs exceed DX522 capacity — add module "
                        "or interposing strip.")
    if len(dc_devs) > len(dc_slots):
        warnings.append("DC outputs exceed DO524 capacity — add module.")

    HIGH_CYCLE_HINTS = ("MVMOV", "VS-7", "VS7")
    for i, dev in enumerate(relay_devs):
        slot = relay_slots[i] if i < len(relay_slots) else ("UNMAPPED", -1)
        sym = xref["devices"][dev]["symbol"]
        note = p["do_relay_note"]
        if any(h in sym.upper() for h in HIGH_CYCLE_HINTS):
            note = ("HIGH-CYCLE output — fit SSR interposing relay to avoid "
                    "contact wear (dossier item 10)")
        mapping.append({"legacy": dev, "symbol": sym, "direction": "DO_RELAY",
                        "module": slot[0], "channel": slot[1],
                        "iec_var": f"xDO_{dev}", "note": note})
    for i, dev in enumerate(dc_devs):
        slot = dc_slots[i] if i < len(dc_slots) else ("UNMAPPED", -1)
        mapping.append({"legacy": dev,
                        "symbol": xref["devices"][dev]["symbol"],
                        "direction": "DO_DC", "module": slot[0],
                        "channel": slot[1], "iec_var": f"xDO_{dev}",
                        "note": p["do_dc_note"]})

    warnings.append("Every mapping row is a proposal — cold I/O checkout "
                    "against the wiring diagram is mandatory (dossier item 13a).")
    return {
        "summary": {"profile": p["profile_name"], "di_used": len(xs), "do_relay_used": len(relay_devs),
                    "do_dc_used": len(dc_devs),
                    "di_capacity": len(di_slots),
                    "do_relay_capacity": len(relay_slots),
                    "do_dc_capacity": len(dc_slots)},
        "warnings": warnings,
        "mapping": mapping,
    }
