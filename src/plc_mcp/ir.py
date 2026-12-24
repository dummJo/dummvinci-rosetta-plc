"""Vendor-neutral Intermediate Representation (IR) for PLC programs.

Every parser (Mitsubishi MELSEC, Siemens, ...) produces this IR.
Every emitter (ABB AC500 ST, PLCopen XML, Siemens SCL, ...) consumes it.
The IR is deliberately close to relay-ladder semantics because that is the
lowest common denominator of legacy programs being migrated.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Optional
import json
import re


class DeviceClass(str, Enum):
    INPUT = "X"          # physical input
    OUTPUT = "Y"         # physical output
    INTERNAL = "M"       # internal relay / marker
    LATCH = "L"          # retained relay
    SPECIAL = "SM"       # special/system relay (M9xxx on A-series)
    TIMER = "T"
    COUNTER = "C"
    DATA = "D"           # data register
    FILE = "R"           # file register (retained)
    INDEX = "V"          # index register
    ACCUM = "A"          # accumulator (A-series only)
    CONST = "K"          # decimal constant
    HCONST = "H"         # hex constant
    POINTER = "P"        # jump pointer
    NEST = "N"           # MC/MCR nesting level
    UNKNOWN = "?"


# Special relays with a defined ST replacement. Names and behaviour:
# A series - ACPU/QCPU-A Programming Manual (Fundamentals), IB(NA)-66249,
#   appendix "Special relay list";
# Q series - QCPU User's Manual (Hardware Design, Maintenance and
#   Inspection), SH(NA)-080483ENG, appendix "Special relay list".
# [VERIFY] page numbers were not checked against a specific revision.
SPECIAL_RELAYS = {
    "M9036": "ALWAYS_ON", "SM400": "ALWAYS_ON",
    "M9037": "ALWAYS_OFF", "SM401": "ALWAYS_OFF",
    "M9038": "FIRST_SCAN_ON", "SM402": "FIRST_SCAN_ON",
    "M9039": "RUN_AFTER_FIRST", "SM403": "RUN_AFTER_FIRST",
}

# A-series CPUs reserve M9000-M9255 and D9000-D9255 for the system (same
# appendices). Reading one is reading CPU state (clocks, error flags, ...),
# so it must never become an ordinary variable that nothing writes. On Q
# CPUs D9000+ is ordinary data memory (system registers are SD), hence the
# dialect argument of Device.parse.
_SYSTEM_RANGE = range(9000, 9256)

_HEX_CLASSES = (DeviceClass.INPUT, DeviceClass.OUTPUT)

# Device letters this tool can place on a number line, for range checks.
# Hexadecimal ones: X, Y, B, W, SB, SW, DX, DY (QCPU User's Manual,
# SH(NA)-080483ENG, device list). [VERIFY] page.
_ADDRESS = re.compile(r"(SM|SD|SB|SW|ZR|DX|DY|[A-Z])([0-9A-F]+)")
_HEX_LETTERS = {"X", "Y", "B", "W", "SB", "SW", "DX", "DY"}
_DIGITS = re.compile(r"K([1-8])((?:SM|SB|[A-Z])[0-9A-F]+)")


def _hex_digits(number: int) -> str:
    """GX puts a 0 before a leading letter: Y0C1, not YC1."""
    text = f"{number:X}"
    return text if text[0].isdigit() else "0" + text


def strip_zeros(name: str) -> str:
    """X001 and M010 are the devices X1 and M10."""
    m = re.match(r"(K[1-8])?(SM|SD|SB|SW|ZR|DX|DY|[A-Z])0+(?=[0-9A-F])", name)
    if not m:
        return name
    rest = name[m.end():]
    return name[:m.end(2)] + ("" if rest[0].isdigit() else "0") + rest


def device_key(name: str) -> str:
    """The spelling Device.parse uses, for names from comment lists."""
    return Device.parse(name).raw


def address(name: str) -> Optional[tuple[str, int]]:
    """("D", 10) for "D10"; None when the text is not a plain address."""
    m = _ADDRESS.fullmatch(name)
    if not m:
        return None
    letters, digits = m.groups()
    try:
        return letters, int(digits, 16 if letters in _HEX_LETTERS else 10)
    except ValueError:
        return None


@dataclass
class Device:
    raw: str                     # "M9036", "X8B", "K10", "R0V"; the name
                                 # as GX writes it: M010 -> M10, XC1 -> X0C1
    dclass: DeviceClass
    number: Optional[int] = None # numeric part where applicable (hex for X/Y)
    indexed: bool = False        # trailing V/Z index modifier (R0V, D10Z)
    special: Optional[str] = None  # value of SPECIAL_RELAYS, else None

    # One-letter prefixes except SM: a greedy two-letter prefix swallows the
    # first hex digit of XA0, YB2 or HFF and turns a real address into junk.
    _RX = re.compile(r"^(SM|[A-Z])([0-9A-F]+)([VZ]?)$")
    _DEC_CONST = re.compile(r"^K([+-]?\d+)$")

    @classmethod
    def parse(cls, token: str, dialect: str = "melsec_a") -> "Device":
        """Never raises: anything malformed comes back as UNKNOWN with the
        raw text kept, and flag_semantics reports it."""
        token = token.strip().upper()
        unknown = cls(raw=strip_zeros(token), dclass=DeviceClass.UNKNOWN)
        const = cls._DEC_CONST.match(token)
        if const:
            value = int(const.group(1))
            return cls(raw=f"K{value}", dclass=DeviceClass.CONST,
                       number=value)
        m = cls._RX.match(token)
        if not m:
            return unknown
        prefix, num, idx = m.groups()
        if prefix == "K":                    # K1A: not a decimal constant
            return unknown
        if prefix == "H":
            return unknown if idx else cls(
                raw=f"H{int(num, 16):X}", dclass=DeviceClass.HCONST,
                number=int(num, 16))
        try:
            dcls = DeviceClass(prefix)
            number = int(num, 16 if dcls in _HEX_CLASSES else 10)
        except ValueError:                   # unknown class, or D1A
            return unknown
        name = prefix + (_hex_digits(number) if dcls in _HEX_CLASSES
                         else str(number))
        special = SPECIAL_RELAYS.get(name)
        system = {DeviceClass.INTERNAL} if dialect == "melsec_q" else {
            DeviceClass.INTERNAL, DeviceClass.DATA}
        if special or (dcls in system and number in _SYSTEM_RANGE):
            dcls = DeviceClass.SPECIAL
        return cls(raw=name + idx, dclass=dcls, number=number,
                   indexed=bool(idx), special=special)


class Op(str, Enum):
    # contacts
    LD = "LD"; LDI = "LDI"; AND = "AND"; ANI = "ANI"; OR = "OR"; ORI = "ORI"
    LDP = "LDP"; LDF = "LDF"; ANDP = "ANDP"; ANDF = "ANDF"; ORP = "ORP"; ORF = "ORF"
    ANB = "ANB"; ORB = "ORB"; MPS = "MPS"; MRD = "MRD"; MPP = "MPP"
    # coils
    OUT = "OUT"; SET = "SET"; RST = "RST"; PLS = "PLS"; PLF = "PLF"
    # master control
    MC = "MC"; MCR = "MCR"
    # compare (as LD-type contacts): e.g.  LD= D0 K1
    CMP_EQ = "CMP_EQ"; CMP_NE = "CMP_NE"; CMP_GT = "CMP_GT"
    CMP_LT = "CMP_LT"; CMP_GE = "CMP_GE"; CMP_LE = "CMP_LE"
    # data transfer / math (applied instructions)
    MOV = "MOV"; DMOV = "DMOV"; BMOV = "BMOV"; FMOV = "FMOV"
    ADD = "+"; SUB = "-"; MUL = "*"; DIV = "/"; DMUL = "D*"; DDIV = "D/"
    DADD = "D+"; DSUB = "D-"; INC = "INC"; DEC = "DEC"
    INCP = "INCP"; DECP = "DECP"
    # module & flow
    TO = "TO"; FROM = "FROM"; CJ = "CJ"; CALL = "CALL"; RET = "RET"
    END = "END"; NOP = "NOP"
    UNKNOWN = "UNKNOWN"


CONTACT_OPS = {Op.LD, Op.LDI, Op.AND, Op.ANI, Op.OR, Op.ORI,
               Op.LDP, Op.LDF, Op.ANDP, Op.ANDF, Op.ORP, Op.ORF}
COIL_OPS = {Op.OUT, Op.SET, Op.RST, Op.PLS, Op.PLF}
CMP_OPS = {Op.CMP_EQ, Op.CMP_NE, Op.CMP_GT, Op.CMP_LT, Op.CMP_GE, Op.CMP_LE}
APPLIED_OPS = {Op.MOV, Op.DMOV, Op.BMOV, Op.FMOV, Op.ADD, Op.SUB, Op.MUL,
               Op.DIV, Op.DMUL, Op.DDIV, Op.DADD, Op.DSUB, Op.INC, Op.DEC,
               Op.INCP, Op.DECP, Op.TO, Op.FROM, Op.CJ, Op.CALL}


@dataclass
class Instruction:
    step: int
    op: Op
    operands: list[Device] = field(default_factory=list)
    raw: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"step": self.step, "op": self.op.value,
                "operands": [d.raw for d in self.operands], "raw": self.raw}


def source_mnemonic(instr: Instruction) -> str:
    """Mnemonic as written in the export (LDD=, MOVP ...), not the Op."""
    parts = instr.raw.split()
    return parts[1].upper() if len(parts) > 1 and parts[0].isdigit() \
        else instr.op.value


# Pulse-execution forms: the instruction runs once per OFF->ON edge of its
# execution condition (ACPU Programming Manual (Common Instructions),
# IB(NA)-66250, "Execution condition").
PULSE_FORMS = {"MOVP", "DMOVP", "BMOVP", "FMOVP", "+P", "-P", "*P", "/P",
               "D+P", "D-P", "D*P", "D/P", "INCP", "DECP", "TOP", "FROMP"}


def is_pulse_form(instr: Instruction) -> bool:
    return (source_mnemonic(instr) in PULSE_FORMS
            or instr.op in (Op.INCP, Op.DECP))


_PAIR_CLASSES = (DeviceClass.DATA, DeviceClass.FILE, DeviceClass.ACCUM)


def next_word(d: Device, offset: int = 1) -> Optional[Device]:
    """Dn+offset, or None when d has no plain word address. A0/A1 are the
    only accumulators, so A1 has no successor."""
    if d.dclass not in _PAIR_CLASSES or d.number is None or d.indexed:
        return None
    if d.dclass is DeviceClass.ACCUM and d.number + offset > 1:
        return None
    return Device(raw=f"{d.dclass.value}{d.number + offset}",
                  dclass=d.dclass, number=d.number + offset)


def is_wide_compare(instr: Instruction) -> bool:
    return instr.op in CMP_OPS and source_mnemonic(instr).startswith(
        ("LDD", "ANDD", "ORD"))


def implied_words(instr: Instruction) -> tuple[list[Device], list[Device]]:
    """(reads, writes) the operand list does not spell out: the upper words
    of 32-bit operands and results. BIN 32-bit data sits in Dn (lower 16
    bits) and Dn+1 (upper); * stores a 32-bit product in D:D+1 and / stores
    quotient in D, remainder in D+1 (ACPU Programming Manual (Common
    Instructions), IB(NA)-66250, BIN arithmetic)."""
    op, ops = instr.op, instr.operands
    if not ops:
        return [], []

    def upper(ds, *offsets):
        found = (next_word(d, o) for d in ds for o in offsets)
        return [d for d in found if d]

    if is_wide_compare(instr):
        return upper(ops, 1), []
    if op in (Op.MUL, Op.DIV):
        return [], upper(ops[2:3], 1)
    if op in (Op.DMUL, Op.DDIV):
        return upper(ops[:2], 1), upper(ops[2:3], 1, 2, 3)
    if op in (Op.DMOV, Op.DADD, Op.DSUB):
        return upper(ops[:-1], 1), upper(ops[-1:], 1)
    return [], []


# (device letters, first number, last number); None = no limit known
Span = tuple[str, Optional[int], Optional[int]]


def touched_spans(instr: Instruction) -> list[Span]:
    """Devices an instruction works on without naming each one: the rest of
    a block (BMOV, FMOV, FROM, TO), the bits of K1M0, and whatever an
    index-modified operand reaches at run time."""
    op, ops = instr.op, instr.operands
    count: Optional[int] = 1
    if op in (Op.BMOV, Op.FMOV, Op.FROM, Op.TO) and len(ops) > 2:
        count = ops[-1].number if ops[-1].dclass in (
            DeviceClass.CONST, DeviceClass.HCONST) else None
    spans: list[Span] = []
    for i, d in enumerate(ops):
        name, indexed = d.raw, d.indexed
        if not indexed and re.search(r"[0-9A-F][VZ][0-9]*$", name):
            name, indexed = re.sub(r"[VZ][0-9]*$", "", name), True
        elif indexed:
            name = name[:-1]
        bits = 1
        digits = _DIGITS.fullmatch(name)
        if digits:
            bits, name = 4 * int(digits.group(1)), digits.group(2)
        at = address(name)
        if at is None or at[0] in ("K", "H", "P", "N"):
            continue
        letters, first = at
        if indexed:                      # V may be negative as well
            spans.append((letters, None, None))
        elif op is Op.FMOV and i == 0:   # one source value, repeated
            spans.append((letters, first, first + bits - 1))
        elif count is None:
            spans.append((letters, first, None))
        elif count * bits > 1:
            spans.append((letters, first, first + count * bits - 1))
    for d in (w for words in implied_words(instr) for w in words):
        at = address(d.raw)
        if at:
            spans.append((*at, at[1]))
    return spans


_MANY = 99
_OPERAND_COUNT = {
    **{op: (1, 1) for op in CONTACT_OPS | COIL_OPS},
    **{op: (2, 2) for op in CMP_OPS},
    Op.MC: (2, 2), Op.MCR: (1, 1),
    Op.MOV: (2, 2), Op.DMOV: (2, 2), Op.BMOV: (3, 3), Op.FMOV: (3, 3),
    Op.ADD: (2, 3), Op.SUB: (2, 3), Op.DADD: (2, 3), Op.DSUB: (2, 3),
    Op.MUL: (3, 3), Op.DIV: (3, 3), Op.DMUL: (3, 3), Op.DDIV: (3, 3),
    Op.INC: (1, 1), Op.DEC: (1, 1), Op.INCP: (1, 1), Op.DECP: (1, 1),
    Op.TO: (4, 4), Op.FROM: (4, 4), Op.CJ: (1, 1), Op.CALL: (1, _MANY),
}


def instruction_error(instr: Instruction) -> Optional[str]:
    """Why this instruction cannot be what the PLC ran, or None.

    Checks operand count and operand role for the supported subset. Unknown
    mnemonics and unknown operands have findings of their own.
    """
    op, ops = instr.op, instr.operands
    if op is Op.UNKNOWN:
        return None
    name = source_mnemonic(instr)
    lo, hi = _OPERAND_COUNT.get(op, (0, _MANY))
    if op is Op.OUT and ops and ops[0].dclass in (DeviceClass.TIMER,
                                                  DeviceClass.COUNTER):
        lo = hi = 2                          # preset is part of the coil
    if not lo <= len(ops) <= hi:
        want = str(lo) if lo == hi else f"{lo} to {hi}"
        return f"{name} takes {want} operand(s), found {len(ops)}"
    if any(d.dclass is DeviceClass.UNKNOWN for d in ops):
        return None
    return _operand_role_error(op, name, ops) or _constant_error(instr)


def _constant_error(instr: Instruction) -> Optional[str]:
    """Constants outside the register width, or a preset outside 0..32767
    (valid presets end at 32767: same manual, OUT, p. 5-14;
    SH(NA)-080809ENG, OUT T and OUT C, p. 153 and 156).
    (16-bit K is -32768..32767, H is 0..FFFF; 32-bit forms double that:
    ACPU Programming Manual (Common Instructions), IB(NA)-66250, BIN data)."""
    op, name = instr.op, source_mnemonic(instr)
    wide = is_wide_compare(instr) or op in (
        Op.DMOV, Op.DADD, Op.DSUB, Op.DMUL, Op.DDIV)
    bits = 32 if wide else 16
    for d in instr.operands:
        n = d.number
        if op is Op.OUT and d.dclass in (DeviceClass.CONST,
                                         DeviceClass.HCONST):
            if not 0 <= n <= 32767:
                return f"{name} preset {d.raw} is outside 0..32767"
        elif d.dclass is DeviceClass.CONST:
            if not -(1 << bits - 1) <= n < 1 << bits - 1:
                return f"{d.raw} does not fit the {bits} bits of {name}"
        elif d.dclass is DeviceClass.HCONST and n >= 1 << bits:
            return f"{d.raw} does not fit the {bits} bits of {name}"
    return None


def _operand_role_error(op: Op, name: str,
                        ops: list[Device]) -> Optional[str]:
    c = DeviceClass
    # SPECIAL: some system relays are user-writable; the read-only ones that
    # have a defined replacement are refused through Device.special below
    coils = {c.OUTPUT, c.INTERNAL, c.LATCH, c.SPECIAL}
    contacts = coils | {c.INPUT, c.TIMER, c.COUNTER}
    sources = {c.DATA, c.FILE, c.ACCUM, c.CONST, c.HCONST, c.TIMER,
               c.COUNTER, c.INDEX, c.SPECIAL}
    registers = {c.DATA, c.FILE, c.ACCUM, c.INDEX, c.SPECIAL}
    # MOV and INC may write a T or C current value: IB(NA)-66250, p. 6-34
    # and 6-47; SH(NA)-080809ENG, p. 267 and 299
    words = registers | {c.TIMER, c.COUNTER}
    reads: list[Device] = []
    dest: Optional[Device] = None
    allowed: set = set()
    if op in CONTACT_OPS:
        if ops[0].dclass not in contacts:
            return f"{name} needs a bit device, found {ops[0].raw}"
        return None
    if op in CMP_OPS:
        reads = ops
    elif op is Op.OUT:
        dest, allowed = ops[0], coils | {c.TIMER, c.COUNTER}
        reads = ops[1:]
        # no T or C as set value: SH(NA)-080809ENG, p. 152 and 156
        if reads and reads[0].dclass in (c.TIMER, c.COUNTER):
            return f"{name} cannot take its preset from {reads[0].raw}"
    elif op in (Op.SET, Op.PLS, Op.PLF):
        dest, allowed = ops[0], coils
    elif op is Op.RST:
        dest, allowed = ops[0], coils | registers | {c.TIMER, c.COUNTER}
    elif op in (Op.MOV, Op.DMOV, Op.ADD, Op.SUB, Op.MUL, Op.DIV, Op.DMUL,
                Op.DDIV, Op.DADD, Op.DSUB):
        reads, dest, allowed = ops[:-1], ops[-1], words
    elif op in (Op.INC, Op.DEC, Op.INCP, Op.DECP):
        dest, allowed = ops[0], words
    elif op is Op.MC:
        dest, allowed = ops[1], coils
    for d in reads:
        if d.dclass not in sources:
            return f"{name} needs a numeric source, found {d.raw}"
    if dest is not None and (dest.dclass not in allowed or dest.special):
        return f"{name} cannot write {dest.raw}"
    return None


_IEC_RESERVED = frozenset(
    "ACTION AND ARRAY AT BY CASE CONFIGURATION CONSTANT DO ELSE ELSIF "
    "END_ACTION END_CASE END_CONFIGURATION END_FOR END_FUNCTION "
    "END_FUNCTION_BLOCK END_IF END_PROGRAM END_REPEAT END_RESOURCE "
    "END_STEP END_STRUCT END_TRANSITION END_TYPE END_VAR END_WHILE EXIT "
    "FALSE FOR FUNCTION FUNCTION_BLOCK IF INITIAL_STEP MOD NOT OF OR "
    "PROGRAM REPEAT RESOURCE RETAIN RETURN STEP STRUCT TASK THEN TO "
    "TRANSITION TRUE TYPE UNTIL VAR VAR_EXTERNAL VAR_GLOBAL VAR_INPUT "
    "VAR_IN_OUT VAR_OUTPUT VAR_TEMP WHILE WITH XOR BOOL BYTE WORD DWORD "
    "LWORD SINT INT DINT LINT USINT UINT UDINT ULINT REAL LREAL TIME DATE "
    "STRING WSTRING TON TOF TP CTU CTD CTUD R_TRIG F_TRIG SR RS".split())


def validate_iec_identifier(name: str, field: str = "name") -> str:
    """Refuse a caller-supplied object name the target IDE cannot accept."""
    if (not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name)
            or "__" in name or name.upper() in _IEC_RESERVED):
        raise ValueError(
            f"{field} {name!r} is not an IEC identifier: 1 to 64 letters, "
            "digits or single underscores, not starting with a digit, not "
            "a reserved word")
    return name


@dataclass
class Rung:
    """One network: everything from a rung-starting LD/LDI up to (and
    including) its output instruction(s)."""
    start_step: int
    instructions: list[Instruction] = field(default_factory=list)
    comment: str = ""

    @property
    def coils(self) -> list[Instruction]:
        return [i for i in self.instructions
                if i.op in COIL_OPS or i.op in APPLIED_OPS
                or i.op in (Op.MC, Op.MCR)]

    def to_dict(self) -> dict[str, Any]:
        return {"start_step": self.start_step, "comment": self.comment,
                "instructions": [i.to_dict() for i in self.instructions]}


@dataclass
class Program:
    name: str
    source_dialect: str                      # "melsec_a", "melsec_q", ...
    rungs: list[Rung] = field(default_factory=list)
    symbols: dict[str, str] = field(default_factory=dict)  # device -> name
    meta: dict[str, Any] = field(default_factory=dict)

    def to_json(self, indent: int = 2) -> str:
        return json.dumps({
            "name": self.name,
            "source_dialect": self.source_dialect,
            "symbols": self.symbols,
            "meta": self.meta,
            "rungs": [r.to_dict() for r in self.rungs],
        }, indent=indent)

    def all_instructions(self):
        for r in self.rungs:
            yield from r.instructions
