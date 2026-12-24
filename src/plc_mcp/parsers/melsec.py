"""Parser for Mitsubishi MELSEC instruction-list (IL) text exports.

Supported input: the plain-text "list" export from GX Developer / GX Works2
(Project -> Export / print-to-text), one instruction per line:

    0    LD      M500
    1    ANI     T99
    2    OUT     L1000
    5    OUT     T99 K1          ; timer with constant preset
    95   LD=     R5119 K1374     ; inline compare contact
    113  MOV     K1000 R5001

Also tolerated: lines with only "STEP INSTR OPERANDS", comment lines starting
with ';' or '//', symbol lines of the form "X8B  LSW-11" in an optional
[SYMBOLS] section, and blank lines.

This parser targets the A-series dialect first (project JMR/DSI) but the
grammar is shared with Q/FX list exports for the instruction subset we
support. Unknown instructions are preserved as Op.UNKNOWN so nothing is
silently dropped — they surface in flag_semantics.

Network boundaries: an LD-type instruction starts a new network only when it
follows an output/applied instruction with no MPS branch open. An LD that
follows contacts opens a parallel block (closed later by ANB/ORB) and stays
in the same network — splitting there would silently drop the block.
"""
from __future__ import annotations

import re
from ..ir import (Program, Rung, Instruction, Device, Op,
                 CONTACT_OPS, CMP_OPS, device_key)

# Instructions that only build the logic result; anything else is an action
# (coil, applied instruction, MC/MCR, unknown) that may end a network.
_LOGIC_OPS = CONTACT_OPS | CMP_OPS | {Op.ANB, Op.ORB, Op.MPS, Op.MRD,
                                      Op.MPP, Op.NOP}
_LD_OPS = {Op.LD, Op.LDI, Op.LDP, Op.LDF}

_CMP_MAP = {
    "LD=": Op.CMP_EQ, "LD<>": Op.CMP_NE, "LD>": Op.CMP_GT,
    "LD<": Op.CMP_LT, "LD>=": Op.CMP_GE, "LD<=": Op.CMP_LE,
    "AND=": Op.CMP_EQ, "AND<>": Op.CMP_NE, "AND>": Op.CMP_GT,
    "AND<": Op.CMP_LT, "AND>=": Op.CMP_GE, "AND<=": Op.CMP_LE,
    "OR=": Op.CMP_EQ, "OR<>": Op.CMP_NE, "OR>": Op.CMP_GT,
    "OR<": Op.CMP_LT, "OR>=": Op.CMP_GE, "OR<=": Op.CMP_LE,
    # 32-bit variants
    **{f"{gate}D{sym}": op for gate in ("LD", "AND", "OR")
       for sym, op in (("=", Op.CMP_EQ), ("<>", Op.CMP_NE), (">", Op.CMP_GT),
                       ("<", Op.CMP_LT), (">=", Op.CMP_GE),
                       ("<=", Op.CMP_LE))},
}

_OP_ALIASES = {
    "D+P": Op.DADD, "D-P": Op.DSUB, "MOVP": Op.MOV, "DMOVP": Op.DMOV,
    "BMOVP": Op.BMOV, "FMOVP": Op.FMOV, "TOP": Op.TO, "FROMP": Op.FROM,
    "*P": Op.MUL, "/P": Op.DIV, "+P": Op.ADD, "-P": Op.SUB,
    "D*P": Op.DMUL, "D/P": Op.DDIV,
}

_LINE_RX = re.compile(r"^\s*(\d+)\s+(\S+)(?:\s+(.*))?$")
_SYMBOL_RX = re.compile(
    r"^\s*((?=[XY]|\S*\d)[A-Z]{1,2}[0-9A-F]+V?)\s+(\S.*)$", re.I)
_HEADER_RX = re.compile(r"^\[(SYMBOLS|PROGRAM)\]\s*(.*)$", re.I)


def _to_op(mnemonic: str) -> Op:
    mnemonic = mnemonic.upper()
    if mnemonic in _CMP_MAP:
        return _CMP_MAP[mnemonic]
    if mnemonic in _OP_ALIASES:
        return _OP_ALIASES[mnemonic]
    if mnemonic.startswith("CMP_"):   # internal Op names, not MELSEC
        return Op.UNKNOWN
    try:
        return Op(mnemonic)
    except ValueError:
        return Op.UNKNOWN


def _join(first: str, second: str) -> str:
    return "; ".join(c for c in (first, second) if c)


def _add_symbol(prog: Program, device: str, text: str, lineno: int) -> None:
    """First description wins; a different second one is kept as a conflict
    (never overwritten, so H11 screens both)."""
    kept = prog.symbols.setdefault(device, text)
    if kept != text:
        prog.meta.setdefault("symbol_conflicts", []).append(
            {"device": device, "kept": kept, "external": text,
             "source": f"[SYMBOLS] line {lineno}"})


def parse_melsec_il(text: str, name: str = "MAIN",
                    dialect: str = "melsec_a") -> Program:
    prog = Program(name=name, source_dialect=dialect)
    current: Rung | None = None
    in_symbols = False
    pending_comment = ""
    unknown_count = 0
    unparsed: list[dict] = []
    prev_op: Op | None = None   # last non-NOP instruction in current rung
    mps_depth = 0

    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped:
            continue
        header = _HEADER_RX.match(stripped)
        if header:
            in_symbols = header.group(1).upper() == "SYMBOLS"
            if header.group(2):     # not code, but H11 has to read it
                prog.meta.setdefault("other_text", []).append(
                    header.group(2))
            continue
        # comments
        if stripped.startswith(";") or stripped.startswith("//"):
            note = stripped.lstrip(";/ ").strip()
            pending_comment = _join(pending_comment, note)
            continue
        if in_symbols:
            sm = _SYMBOL_RX.match(stripped)
            if sm:
                _add_symbol(prog, device_key(sm.group(1)),
                            sm.group(2).strip(),
                            lineno)
            else:
                unparsed.append({"line": lineno, "text": stripped})
            continue

        # strip trailing inline comment
        for marker in (";", "//"):
            if marker in stripped:
                head, _, tail = stripped.partition(marker)
                if head.strip():
                    stripped, inline = head.strip(), tail.strip()
                else:
                    inline = ""
                pending_comment = _join(pending_comment, inline)
                break

        m = _LINE_RX.match(stripped)
        if not m:
            unparsed.append({"line": lineno, "text": stripped})
            continue
        step = int(m.group(1))
        op = _to_op(m.group(2))
        if op is Op.UNKNOWN:
            unknown_count += 1
        operand_str = (m.group(3) or "").strip()
        operands = [Device.parse(t, dialect) for t in operand_str.split()]
        instr = Instruction(step=step, op=op, operands=operands, raw=stripped)
        if op is Op.UNKNOWN:
            instr.raw = f"{stripped}  <<UNKNOWN MNEMONIC '{m.group(2)}'>>"

        is_load = op in _LD_OPS or (
            op in CMP_OPS and m.group(2).upper().startswith("LD"))
        if op in (Op.MCR, Op.END):
            rung_start = True       # MCR/END stand as their own network
        elif is_load:
            # block-start LD (after contacts) or LD inside an open MPS
            # branch belongs to the current network
            rung_start = (prev_op is not None
                          and prev_op not in _LOGIC_OPS and mps_depth == 0)
        else:
            rung_start = False
        if rung_start or current is None:
            current = Rung(start_step=step, comment=pending_comment)
            pending_comment = ""
            prev_op, mps_depth = None, 0
            prog.rungs.append(current)
        elif pending_comment:
            # comment inside a network: keep it with that network
            current.comment = _join(current.comment, pending_comment)
            pending_comment = ""
        current.instructions.append(instr)
        if op is Op.MPS:
            mps_depth += 1
        elif op is Op.MPP:
            mps_depth = max(0, mps_depth - 1)
        if op is not Op.NOP:
            prev_op = op

    if pending_comment and current is not None:   # after the last line
        current.comment = _join(current.comment, pending_comment)
    if unparsed:
        prog.meta["unparsed_lines"] = unparsed
    prog.meta["instruction_count"] = sum(
        len(r.instructions) for r in prog.rungs)
    prog.meta["rung_count"] = len(prog.rungs)
    prog.meta["unknown_mnemonics"] = unknown_count
    return prog
