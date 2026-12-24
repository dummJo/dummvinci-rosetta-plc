"""Semantic hazard detection.

Finds every construct whose meaning does NOT survive a mechanical
translation to IEC 61131-3 and emits a [VERIFY]-style assumption register.
This encodes the lessons of the Tsukishima dossier (Section 4):

  H1  ALWAYS_OFF contact in series (or  -> rung can never be true; almost
      NC on ALWAYS_ON)                     always a commissioning disable.
                                           Human decision required.
  H2  ALWAYS_ON / first-scan specials   -> systematic replacement pass
                                           (TRUE literal / init flag).
  H3  Accumulator A0/A1 usage           -> rewrite divide/multiply pairs.
  H4  MC/MCR zones                      -> outputs-OFF semantics must be
                                           reproduced explicitly.
  H5  Index register V                  -> array indexing rewrite.
  H6  TO/FROM (special module buffer)   -> fieldbus/module code: no
                                           translation path, redesign.
  H7  CJ jumps, CALL/RET subroutines    -> restructure as conditional calls.
  H8  Multiple OUT coils on one device  -> scan-order dependency risk.
  H9  Unknown or damaged source         -> parser gap, exotic instruction,
                                           truncated line, missing operand,
                                           broken LD/ANB/MPS stack, step
                                           numbers that go back or jump,
                                           code after END.
  H10 BMOV / FMOV block operations      -> rewrite as array copy or fill;
                                           FMOV K0 is a bulk memory wipe.
  H12 Wide results / register pairs     -> 16-bit * writes a 32-bit product
                                           to Dn:Dn+1, / writes the remainder
                                           to Dn+1, 32-bit ops (D+, DMOV,
                                           LDD= ...) use pairs. The draft
                                           writes both words; other uses of
                                           the upper word need review.
  H13 Pulse-execution forms (MOVP ...)  -> run once per OFF->ON edge; the
                                           draft uses one R_TRIG per
                                           instruction, first-scan behaviour
                                           must be confirmed.
  H14 T200-T255 on A series             -> 10 ms time base by default, not
                                           100 ms: a factor of ten.
  H15 Timer/counter preset and value    -> a preset of 0 or in a register,
                                           and writes to a current value,
                                           do not carry over to IEC timers.
  H11 SAFETY-RELATED function           -> OUT OF SCOPE. Not a translation
                                            problem: safety-instrumented
                                            functions belong in a certified
                                            functional-safety toolchain, never
                                            in mechanically-generated code.

Design note on H11 (the safety boundary): this tool does NOT — and must not —
generate code for safety functions. A SIL rating is a property of the whole
safety loop (sensor + certified logic solver + final element + proof test) per
IEC 61508 / IEC 61511, not of a code fragment. When the program touches an
emergency-stop, overload/load-moment, anti-two-block, guard interlock, watchdog
or any safety-instrumented function, H11 fires as a BLOCKER and hands the work
off to a certified path (e.g. ABB AC500-S + SM560-S / PROFIsafe). Detection is
deliberately conservative — it flags for a human, it never clears.

Emission gate: require_emittable() refuses code when H11 fired, or when the
source itself is damaged (REFUSE_CODES) so that any ST would be a guess. All
other findings leave the draft available with TODO markers. The analysis
tools and the report always work, so the engineer can see why.
"""
from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from importlib.resources import files
from typing import Any

from ..ir import (Program, Op, DeviceClass, CONTACT_OPS, CMP_OPS, address,
                  implied_words, instruction_error, is_pulse_form,
                  is_wide_compare,
                  source_mnemonic, touched_spans)
from .xref import build_xref

SEVERITY = {"BLOCKER": 3, "MAJOR": 2, "MINOR": 1}

# Safety-function detection patterns (case-insensitive), matched against a
# device's symbol description and its raw name. Kept SPECIFIC on purpose: a
# false positive that halts a non-safety rung is cheap; a false negative that
# lets safety logic slip into mechanical translation is not. Generic process
# terms ("limit switch", "brake", "reset") are intentionally NOT here — only
# terms that denote a safety-instrumented function.
_SAFETY_PATTERNS: list[tuple[str, str]] = [
    tuple(item) for item in json.loads(
        files(__package__).joinpath("safety_patterns.json").read_text(encoding="utf-8")
    )
]
_SAFETY_RX = [(re.compile(p, re.IGNORECASE), cat) for p, cat in _SAFETY_PATTERNS]


def safety_forms(text: str) -> list[str]:
    """The spellings to screen: as written, NFKC for full-width and
    half-width input, and ASCII words split at case and digit changes.

    \\b alone sees no word start in EMERGENCY_STOP, ESTOP1 or ESTOPReset.
    The unsplit words stay in the list for names such as A2B.
    rust/src/routine.rs builds the same forms.
    """
    folded = unicodedata.normalize("NFKC", text)
    # Decompose accents so that they end a word instead of hiding its last
    # letter; the dotted and dotless i have no decomposition to ASCII.
    plain = unicodedata.normalize(
        "NFKD", text.translate({0x0130: "i", 0x0131: "i"}))
    words = " ".join(re.findall(r"[A-Za-z0-9]+", plain))
    split = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Za-z])(?=[0-9])"
                   r"|(?<=[0-9])(?=[A-Za-z])", " ", words)
    acronym = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", split)
    return [text, folded, words, split, acronym]


@lru_cache(maxsize=65536)
def _text_category(text: str) -> str | None:
    forms = list(dict.fromkeys(safety_forms(text)))
    return next((cat for rx, cat in _SAFETY_RX
                 if any(rx.search(form) for form in forms)), None)


def _safety_category(*texts: str) -> str | None:
    """First safety category any text matches."""
    return next((cat for text in texts if text
                 for cat in [_text_category(text)] if cat), None)


def _flag(code: str, severity: str, step: int, detail: str,
          action: str) -> dict[str, Any]:
    return {"code": code, "severity": severity, "step": step,
            "detail": detail, "required_action": action}


class EmissionRefused(ValueError):
    """Code emission stopped by the gate. `codes` lists the findings."""

    def __init__(self, message: str, codes: list[str]):
        super().__init__(message)
        self.codes = codes


# Findings that make any generated ST a guess about what the source said.
REFUSE_CODES = ("H9-EMPTY-PROGRAM", "H9-UNPARSED-LINE",
                "H9-MALFORMED-INSTRUCTION", "H9-INVALID-CONDITION-STACK",
                "H9-CODE-AFTER-END")

_SAFETY_REFUSAL = (
    "SAFETY BOUNDARY HIT [H11-SAFETY-BOUNDARY]: code emission refused. "
    "Engineer the safety function in a CERTIFIED IEC 61508/61511 toolchain "
    "(e.g. ABB AC500-S / PROFIsafe). For the standard remainder, export the "
    "non-safety networks separately and run them again.")


def refusal(flags: dict[str, Any]) -> tuple[str, list[str]] | None:
    """(message, codes) when these findings forbid emission, else None."""
    summary = flags["summary"]
    if summary["safety_boundary"]:
        nets = summary["safety_networks"]
        where = f" Networks at step {', '.join(map(str, nets))}." if nets \
            else ""
        return (_SAFETY_REFUSAL + where, ["H11-SAFETY-BOUNDARY"])
    hits = [f for f in flags["flags"] if f["code"] in REFUSE_CODES]
    if not hits:
        return None
    first = "; ".join(f"{f['code']} step {f['step']}: {f['detail']}"
                      for f in hits[:3])
    more = f" (+{len(hits) - 3} more)" if len(hits) > 3 else ""
    return (f"Code emission refused: the source export is damaged or "
            f"incomplete. {first}{more}",
            sorted({f["code"] for f in hits}))


def require_emittable(prog: Program, *names: str) -> dict[str, Any]:
    """Findings for prog, or EmissionRefused. Always recomputed: flags
    passed in by a caller must not be able to open the gate."""
    flags = flag_semantics(prog)
    stop = refusal(flags)
    if stop:
        raise EmissionRefused(*stop)
    reject_safety_text("", *names)
    return flags


# Our own header line; everything else in the text is screened.
DISCLAIMER = "NOT for safety-instrumented functions / SIL-rated loops."


def reject_safety_text(text: str, *names: str) -> None:
    """H11 for code and object names that did not come through the parser
    (plc_emit_plcopen_xml and plc_emit_scl accept any ST), and the last
    look at every text an emitter returns."""
    screened = text.replace(DISCLAIMER, "")
    if "SAFETY-BOUNDARY" in text or _safety_category(screened, *names):
        hit = next((t.strip() for t in [*names, *screened.splitlines()]
                    if _safety_category(t)), "")
        where = f" Found in: {hit[:120]!r}." if hit else ""
        raise EmissionRefused(_SAFETY_REFUSAL + where,
                              ["H11-SAFETY-BOUNDARY"])


def _condition_errors(prog: Program) -> list[tuple[int, str]]:
    """Networks whose LD/ANB/ORB/MPS sequence has no single condition."""
    errors: list[tuple[int, str]] = []
    unconditional = (Op.END, Op.MCR, Op.NOP, Op.RET, Op.UNKNOWN)
    for rung in prog.rungs:
        depth, saved, acted = 0, 0, False
        for instr in rung.instructions:
            op, name = instr.op, source_mnemonic(instr)
            if op in (Op.LD, Op.LDI, Op.LDP, Op.LDF) or (
                    op in CMP_OPS and name.startswith("LD")):
                depth += 1
            elif op in CONTACT_OPS or op in CMP_OPS:
                if not depth:
                    errors.append((instr.step, f"{name} without a preceding "
                                               "LD"))
            elif op in (Op.ANB, Op.ORB):
                if depth < 2:
                    errors.append((instr.step, f"{name} needs two LD blocks"))
                else:
                    depth -= 1
            elif op is Op.MPS:
                if not depth:
                    errors.append((instr.step, "MPS without a condition"))
                saved += 1
            elif op in (Op.MRD, Op.MPP):
                if not saved:
                    errors.append((instr.step, f"{name} without MPS"))
                saved -= op is Op.MPP and saved > 0
                depth = max(depth, 1)
            elif op in unconditional:
                acted = acted or op is not Op.NOP
            else:
                acted = True
                if depth != 1:
                    errors.append((instr.step, f"{name} has {depth} open LD "
                                               "blocks, expected 1"))
        if saved:
            errors.append((rung.start_step, "MPS not closed by MPP"))
        if depth and not acted:
            errors.append((rung.start_step, "condition without an output "
                                            "instruction"))
    return errors


# A bit contact takes 1 step on A CPUs and up to 3 on Q CPUs (extended
# device numbers): ACPU Programming Manual (Common Instructions),
# IB(NA)-66250, and QCPU Programming Manual, SH(NA)-080809ENG, number of
# steps. [VERIFY] pages. Other instructions differ too much to judge a gap.
_CONTACT_STEPS = 3


def _step_findings(prog: Program) -> list[tuple[str, str, int, str]]:
    """(code, severity, step, detail) for step numbers that do not run on
    and for instructions the PLC never reached."""
    out, last, ended = [], None, False
    starts = {id(r.instructions[0]) for r in prog.rungs if r.instructions}
    for instr in prog.all_instructions():
        name = source_mnemonic(instr)
        if ended and instr.op not in (Op.NOP, Op.END):
            out.append(("H9-CODE-AFTER-END", "BLOCKER", instr.step,
                        f"{name} stands after END, where the PLC scan "
                        f"stops ({instr.raw})."))
            ended = False                # one finding per END is enough
        if last is not None:
            jump = instr.step - last.step
            if jump <= 0:
                # excerpts put whole networks in any order
                out.append(("H9-STEP-ORDER", "MAJOR" if id(instr) in starts
                            else "BLOCKER", instr.step,
                            f"Step {instr.step} ({name}) follows step "
                            f"{last.step} ({source_mnemonic(last)})."))
            elif last.op in CONTACT_OPS and jump > _CONTACT_STEPS:
                out.append(("H9-STEP-GAP", "MAJOR", last.step,
                            f"{jump - 1} step numbers are missing after "
                            f"{source_mnemonic(last)} at step "
                            f"{last.step}."))
        last, ended = instr, ended or instr.op is Op.END
    return out


_STEP_ACTION = {
    "H9-CODE-AFTER-END": "Split the listing: a second program needs its own "
                         "source, a subroutine a manual conversion.",
    "H9-STEP-ORDER": "Check whether two listings were joined or lines were "
                     "moved. The order decides the result of the scan.",
    "H9-STEP-GAP": "Compare with the original listing. Lines may be missing "
                   "inside this network.",
}

# Default timer allocation: T0-T199 100 ms, T200-T255 10 ms. ACPU/QCPU-A
# Programming Manual (Fundamentals), IB(NA)-66249, "Timer T". [VERIFY] page.
_FAST_TIMERS = range(200, 256)

_TIMER_COUNTER = (DeviceClass.TIMER, DeviceClass.COUNTER)


def _timer_counter_findings(instr) -> list[tuple[str, str, str, str]]:
    """(code, severity, detail, action) for H15.

    Preset 0: "regarded as infinite" on A CPUs, ACPU Programming Manual
    (Common Instructions), IB(NA)-66250, p. 5-16; times out at once on Q,
    SH(NA)-080809ENG, p. 153. S7-1200/1500 take PT over when IN changes:
    STEP 7 V20 help, "TON: Generate on-delay".
    """
    op, ops = instr.op, instr.operands
    if not ops:
        return []
    first, out = ops[0], []
    if op is Op.OUT and len(ops) > 1 and first.dclass is DeviceClass.TIMER:
        preset = ops[1]
        if preset.raw in ("K0", "H0"):
            out.append((
                "H15-TIMER-PRESET", "MAJOR",
                f"{first.raw} has the preset 0. An A CPU never times out "
                f"with it, a Q CPU at once. The draft switches at once.",
                "Find out what the old controller did and correct PT."))
        elif preset.dclass not in (DeviceClass.CONST, DeviceClass.HCONST):
            out.append((
                "H15-TIMER-PRESET", "MINOR",
                f"{first.raw} takes its preset from {preset.raw}. "
                f"S7-1200/1500 keep the preset a running timer started "
                f"with, and an A CPU treats 0 as endless.",
                f"Check who writes {preset.raw}, whether it changes while "
                f"the timer runs, and whether it can be 0."))
    wide = is_wide_compare(instr) or op in (
        Op.DMOV, Op.DADD, Op.DSUB, Op.DMUL, Op.DDIV)
    written = [] if op in (Op.OUT, Op.RST) or op in CONTACT_OPS \
        or op in CMP_OPS else ops[-1:]
    for d in dict.fromkeys(d.raw for d in (ops if wide else written)
                           if d.dclass in _TIMER_COUNTER):
        out.append((
            "H15-CURRENT-VALUE", "BLOCKER",
            f"{source_mnemonic(instr)} uses the current value of {d} as "
            f"{'a register pair' if wide else 'its destination'}. An IEC "
            f"timer has no writable elapsed time.",
            "Decide what the program achieves with it (restart, shorten, "
            "preload) and write that by hand. The draft leaves a gap."))
    return out


_NO_DESCRIPTION = (DeviceClass.CONST, DeviceClass.HCONST, DeviceClass.NEST,
                   DeviceClass.POINTER, DeviceClass.UNKNOWN)
_WIDE_ACTION = ("Check every independent use of the upper word elsewhere "
                "(aliasing), then decide whether to redeclare the pair as "
                "one DINT.")


def _wide_result(instr) -> str | None:
    """Detail text if the instruction touches words its operand list does
    not name, else None."""
    reads, writes = implied_words(instr)
    if not reads and not writes:
        return None
    name = source_mnemonic(instr)
    words = ", ".join(dict.fromkeys(d.raw for d in reads + writes))
    if instr.op is Op.DMUL:
        return (f"{name} stores a 64-bit product; it also uses {words}. The "
                f"draft does not translate it.")
    if instr.op is Op.DIV:
        return (f"{name} stores the remainder in {words}. A zero divisor "
                f"is an operation error in the PLC; the draft has no guard.")
    if instr.op is Op.MUL:
        return f"{name} stores the upper half of the product in {words}."
    return f"{name} works on register pairs; it also uses {words}."


_H11_ACTION = (
    "STOP. Do not mechanically translate this function. Route it to a "
    "CERTIFIED functional-safety toolchain (e.g. ABB AC500-S + "
    "SM560-S / PROFIsafe) under the IEC 61508/61511 safety lifecycle "
    "(V-model, FMEDA, independent assessment). The SIL rating is a "
    "property of the whole loop, not of this code. For marine/offshore "
    "cranes also satisfy the classification-society rules (DNV / ABS / "
    "Lloyd's / BV) for the lifting appliance.")


def flag_semantics(prog: Program) -> dict[str, Any]:
    flags: list[dict[str, Any]] = []
    mc_stack: list[tuple[int, str]] = []

    if not any(True for _ in prog.all_instructions()):
        flags.append(_flag(
            "H9-EMPTY-PROGRAM", "BLOCKER", 0,
            "No instruction was parsed from the source.",
            "Provide the numbered instruction-list export."))
    for line in prog.meta.get("unparsed_lines", []):
        flags.append(_flag(
            "H9-UNPARSED-LINE", "BLOCKER", 0,
            f"Source line {line['line']} was not understood: {line['text']}",
            "Compare with the original export and correct the line. No "
            "source line may be dropped."))
    for c in prog.meta.get("symbol_conflicts", []):
        flags.append(_flag(
            "H9-SYMBOL-CONFLICT", "MAJOR", 0,
            f"{c['device']} is described as {c['kept']!r} and as "
            f"{c['external']!r} ({c['source']}).",
            "Decide which description is right; the first one is used."))
    for step, why in _condition_errors(prog):
        flags.append(_flag(
            "H9-INVALID-CONDITION-STACK", "BLOCKER", step, why + ".",
            "Restore the complete network from the vendor export. A missing "
            "condition is never guessed."))
    for code, severity, step, detail in _step_findings(prog):
        flags.append(_flag(code, severity, step, detail, _STEP_ACTION[code]))
    rows = prog.meta.get("skipped_symbol_rows", [])
    if rows:
        flags.append(_flag(
            "H9-SYMBOL-ROWS", "MINOR", 0,
            f"{len(rows)} row(s) of the symbol list name no device, first: "
            f"{rows[0]!r}.",
            "Headers and titles are fine. Correct any row that was meant to "
            "describe a device."))

    for rung in prog.rungs:
        contact_specials = []
        for instr in rung.instructions:
            op = instr.op
            error = instruction_error(instr)
            if error:
                flags.append(_flag(
                    "H9-MALFORMED-INSTRUCTION", "BLOCKER", instr.step,
                    f"{error} ({instr.raw}).",
                    "Correct the instruction against the vendor export."))
            if is_pulse_form(instr):
                flags.append(_flag(
                    "H13-PULSE-EXECUTION", "MINOR", instr.step,
                    f"{source_mnemonic(instr)} runs once per OFF->ON edge "
                    f"of its condition.",
                    "Confirm the behaviour when the condition is already ON "
                    "at the first scan after RUN."))

            if op in CONTACT_OPS:
                for d in instr.operands:
                    if (d.special == "ALWAYS_OFF" and op in (Op.LD, Op.AND)
                            or d.special == "ALWAYS_ON"
                            and op in (Op.LDI, Op.ANI)):
                        kind = "NO" if op in (Op.LD, Op.AND) else "NC"
                        state = d.special.lower().replace("_", "-")
                        flags.append(_flag(
                            "H1-ALWAYS-OFF-SERIES", "BLOCKER", instr.step,
                            f"{kind} contact on {d.raw} ({state}) in series "
                            f"— rung as written can never energize.",
                            "Open original in GX Developer: confirm NO vs NC "
                            "and whether this is a deliberate commissioning "
                            "disable. Document decision before porting."))
                    elif d.special:
                        contact_specials.append((instr.step, d))

            for d in instr.operands:
                if d.dclass is DeviceClass.UNKNOWN and op is not Op.UNKNOWN:
                    flags.append(_flag(
                        "H9-UNKNOWN-OPERAND", "BLOCKER", instr.step,
                        f"Operand {d.raw} is not a supported device "
                        f"({instr.raw}).",
                        "Convert this instruction by hand; digit-specified "
                        "bits (K4M0), link and buffer devices have no "
                        "mechanical equivalent here."))
                if d.dclass is DeviceClass.SPECIAL and not d.special:
                    flags.append(_flag(
                        "H2-UNSUPPORTED-SPECIAL", "BLOCKER", instr.step,
                        f"System device {d.raw} ({instr.raw}).",
                        "Look the device up in the CPU's special relay / "
                        "register list and use the target's own system "
                        "function. It is not ordinary memory."))
                if d.dclass == DeviceClass.ACCUM:
                    flags.append(_flag(
                        "H3-ACCUMULATOR", "MAJOR", instr.step,
                        f"Accumulator {d.raw} used ({op.value}). A0/A1 do "
                        f"not exist outside A-series.",
                        "Rewrite the divide/multiply + MOV pair as one "
                        "direct ST expression."))
                if d.indexed or d.dclass is DeviceClass.INDEX:
                    what = "Index-modified device" if d.indexed else \
                        "Index register"
                    flags.append(_flag(
                        "H5-INDEX-REGISTER", "MAJOR", instr.step,
                        f"{what} {d.raw}.",
                        "Rewrite as array indexing over a declared ARRAY "
                        "variable; verify bounds."))

            if op is Op.MC:
                nest = instr.operands[0].raw if instr.operands else "?"
                ctl = instr.operands[1].raw if len(instr.operands) > 1 else "?"
                mc_stack.append((instr.step, ctl))
                flags.append(_flag(
                    "H4-MC-ZONE", "MAJOR", instr.step,
                    f"MC zone opens (nest {nest}, control {ctl}). When the "
                    f"zone disables, coils inside go OFF and timers reset.",
                    "Convert to IF zone THEN ... ELSE explicit resets "
                    "END_IF — do NOT convert to plain conditional logic."))
            if op is Op.MCR:
                if mc_stack:
                    mc_stack.pop()
                else:
                    flags.append(_flag(
                        "H4-MCR-UNMATCHED", "MAJOR", instr.step,
                        "MCR without matching MC in parsed scope.",
                        "Verify zone pairing against full program listing."))

            if op in (Op.TO, Op.FROM):
                flags.append(_flag(
                    "H6-MODULE-BUFFER", "BLOCKER", instr.step,
                    f"{op.value} special-module buffer access "
                    f"({' '.join(x.raw for x in instr.operands)}). Typically "
                    f"legacy fieldbus (e.g. OPCN-1) — no translation path.",
                    "Redesign on the new network (Modbus TCP / PROFINET). "
                    "Exclude this block from mechanical conversion."))

            if op is Op.CJ:
                flags.append(_flag(
                    "H7-COND-JUMP", "MAJOR", instr.step,
                    f"CJ to {instr.operands[0].raw if instr.operands else '?'}.",
                    "Restructure as a conditional program/POU call; verify "
                    "no coil freeze-state assumptions across the jump."))

            if op in (Op.CALL, Op.RET):
                flags.append(_flag(
                    "H7-SUBROUTINE", "BLOCKER", instr.step,
                    f"{instr.raw}: subroutine call or return.",
                    "Convert the subroutine to its own POU by hand and call "
                    "it here. Check what its outputs and timers do while it "
                    "is not called."))

            if op is Op.UNKNOWN:
                flags.append(_flag(
                    "H9-UNKNOWN-MNEMONIC", "BLOCKER", instr.step,
                    instr.raw,
                    "Parser does not know this instruction. Extend parser "
                    "or convert this rung manually."))

            wipe = op is Op.FMOV and instr.operands and \
                instr.operands[0].raw in ("K0", "H0")
            if op in (Op.BMOV, Op.FMOV) and not wipe:
                flags.append(_flag(
                    "H10-BLOCK-OPERATION", "MAJOR", instr.step,
                    f"{source_mnemonic(instr)} block operation: "
                    f"{' '.join(x.raw for x in instr.operands)}.",
                    "Rewrite as an array copy or fill over declared ARRAY "
                    "variables; keep the execution condition."))
            if wipe:
                flags.append(_flag(
                    "H10-BULK-WIPE", "MAJOR", instr.step,
                    f"FMOV K0 bulk clear: {' '.join(x.raw for x in instr.operands)}.",
                    "Confirm which retained banks this wipes and guard the "
                    "trigger condition explicitly."))

            if (op is Op.OUT and prog.source_dialect == "melsec_a"
                    and instr.operands
                    and instr.operands[0].dclass is DeviceClass.TIMER
                    and (instr.operands[0].number or 0) in _FAST_TIMERS):
                flags.append(_flag(
                    "H14-TIMER-BASE", "MAJOR", instr.step,
                    f"{instr.operands[0].raw} is in the range the A series "
                    f"assigns to 10 ms timers by default.",
                    "Read the timer setting in the PLC parameters and "
                    "correct PT: the draft uses one time base for every T "
                    "device."))

            for code, severity, detail, todo in \
                    _timer_counter_findings(instr):
                flags.append(_flag(code, severity, instr.step, detail, todo))

            wide = _wide_result(instr)
            if wide:
                flags.append(_flag("H12-WIDE-RESULT", "MAJOR", instr.step,
                                   wide, _WIDE_ACTION))

        for step, d in contact_specials:
            flags.append(_flag(
                "H2-SPECIAL-RELAY", "MINOR", step,
                f"{d.raw} ({d.special}) contact.",
                "ALWAYS_ON -> TRUE; FIRST_SCAN_ON / RUN_AFTER_FIRST -> "
                "self-built bInit first-cycle flag. Do as one systematic "
                "pass across the whole program."))

    if mc_stack:
        for step, ctl in mc_stack:
            flags.append(_flag(
                "H4-MC-UNCLOSED", "MAJOR", step,
                f"MC zone (control {ctl}) never closed in parsed scope.",
                "Verify against full listing — parser may have received a "
                "partial export."))

    # H8 multi-coil from xref
    xref = build_xref(prog)
    for dev in xref["summary"]["multi_coil_devices"]:
        steps = [w["step"] for w in xref["devices"][dev]["writes"]]
        flags.append(_flag(
            "H8-MULTI-COIL", "MAJOR", steps[0],
            f"Device {dev} has OUT coils at steps {steps} — scan-order "
            f"dependent double coil.",
            "Merge into one assignment with OR of both conditions, or "
            "verify intentional last-write-wins behavior."))

    # H11 safety boundary. Every operand is screened, including those of
    # unknown instructions, which the xref cannot classify.
    safety_categories: set[str] = set()
    safety_networks: set[int] = set()
    names_of: dict[str, list[str]] = {
        dev: [text] for dev, text in prog.symbols.items()}
    for c in prog.meta.get("symbol_conflicts", []):
        names_of.setdefault(c["device"], []).append(c["external"])
    used: dict[str, int] = {}
    networks: dict[str, set[int]] = {}
    describable: set[str] = set()   # devices a comment export can name
    spans: list[tuple[tuple, int, int]] = []
    for rung in prog.rungs:
        for instr in rung.instructions:
            for d in instr.operands:
                used[d.raw] = min(used.get(d.raw, instr.step), instr.step)
                networks.setdefault(d.raw, set()).add(rung.start_step)
                if d.dclass not in _NO_DESCRIPTION and not d.special:
                    describable.add(d.raw)
            spans += [(span, instr.step, rung.start_step)
                      for span in touched_spans(instr)]
    unnamed = sum(1 for dev in describable if not prog.symbols.get(dev))
    elsewhere: list[str] = []
    for dev in dict.fromkeys([*used, *names_of]):
        cat = _safety_category(dev, *names_of.get(dev, []))
        if not cat:
            continue
        at = address(dev)
        inside = [(step, net) for (letters, first, last), step, net in spans
                  if at and at[0] == letters
                  and (first is None or first <= at[1])
                  and (last is None or at[1] <= last)]
        if dev in used:
            inside.append((used[dev], min(networks[dev])))
        if not inside:
            elsewhere.append(dev)
            continue
        safety_categories.add(cat)
        safety_networks |= {net for _, net in inside} \
            | networks.get(dev, set())
        sym = prog.symbols.get(dev, "")
        how = "" if dev in used else ", inside a block, pair or indexed " \
            "access,"
        flags.append(_flag(
            "H11-SAFETY-BOUNDARY", "BLOCKER", min(s for s, _ in inside),
            f"{dev}{' (' + sym + ')' if sym else ''}{how} matches a "
            f"safety-instrumented pattern [{cat}]. Safety functions are OUT "
            f"OF SCOPE for mechanical translation.", _H11_ACTION))
    if elsewhere:
        flags.append(_flag(
            "H11-DESCRIBED-NOT-USED", "MAJOR", 0,
            f"{len(elsewhere)} device(s) with a safety description do not "
            f"appear in this listing: {', '.join(elsewhere[:10])}"
            f"{' ...' if len(elsewhere) > 10 else ''}.",
            "Confirm that the safety networks were left out on purpose and "
            "are engineered in the certified toolchain."))
    texts = [(r.start_step, r.comment) for r in prog.rungs if r.comment]
    texts += [(r.start_step, i.raw) for r in prog.rungs
              for i in r.instructions if i.op is Op.UNKNOWN]
    commented = set(texts)
    texts += [(0, ln["text"]) for ln in prog.meta.get("unparsed_lines", [])]
    texts += [(0, t) for key in ("other_text", "skipped_symbol_rows")
              for t in prog.meta.get(key, [])]
    for step, text in texts + [(0, prog.name)]:
        cat = _safety_category(text)
        if not cat:
            continue
        safety_categories.add(cat)
        if (step, text) in commented:
            safety_networks.add(step)
        flags.append(_flag(
            "H11-SAFETY-BOUNDARY", "BLOCKER", step,
            f"Text or program name {text!r} matches a "
            f"safety-instrumented pattern [{cat}].", _H11_ACTION))
    if unnamed:
        flags.append(_flag(
            "H11-COVERAGE-UNKNOWN", "MAJOR", 0,
            f"{unnamed} of {len(describable)} devices have no description. H11 "
            f"screens text, so it cannot recognise a function nobody named.",
            "Load the device-comment export, or have the site engineer "
            "confirm which devices belong to safety functions. No H11 flag "
            "is not a clearance."))

    flags.sort(key=lambda f: (-SEVERITY[f["severity"]], f["step"]))
    counts = {s: sum(1 for f in flags if f["severity"] == s) for s in SEVERITY}
    safety_hit = bool(safety_categories)
    n_safety = sum(1 for f in flags if f["code"] == "H11-SAFETY-BOUNDARY")
    if safety_hit:
        verdict = (
            f"SAFETY BOUNDARY HIT — {n_safety} safety-related function(s) "
            f"detected {sorted(safety_categories)}. These are OUT OF SCOPE: "
            f"hand them to a certified safety toolchain (IEC 61508/61511). "
            f"Code emission is refused; export the non-safety networks "
            f"separately and run them again.")
    elif counts["BLOCKER"]:
        verdict = ("BLOCKED — resolve BLOCKER items before emitting final "
                   "code")
    else:
        verdict = "OK to emit draft code; review MAJOR items"
    if unnamed and not safety_hit:
        verdict += ". H11 SCREENING INCOMPLETE — not cleared for safety"
    return {
        "summary": {
            "total": len(flags), **counts,
            "safety_boundary": safety_hit,
            "safety_categories": sorted(safety_categories),
            "safety_networks": sorted(safety_networks),
            "safety_screening_limited": bool(unnamed),
            "verdict": verdict,
        },
        "flags": flags,
    }
