"""Emit IEC 61131-3 Structured Text (CODESYS-family dialect) from IR.

The MELSEC instruction list is a stack machine. Each network is walked in
order: contacts build the current logic result (LD/AND/OR/ANB/ORB, MPS/MRD/
MPP restore a stored branch point), and every output instruction is rendered
with the result *at its own position* — so outputs in series and multi-output
MPS rungs keep their individual conditions.

    OUT M10        ->  M10 := <expr>;
    OUT T40 K70    ->  tT40(IN := <expr>, PT := T#7000ms);   (TON instance)
    OUT T42 D4     ->  tT42(IN := <expr>,
                            PT := DINT_TO_TIME(INT_TO_DINT(D4) * 100));
    OUT C10 D279   ->  cC10(CU := <expr>, RESET := FALSE, PV := ...);
    RST T40 / C10  ->  tT40(IN := FALSE) / cC10(RESET := TRUE)
    SET/RST L1000  ->  IF <expr> THEN L1000 := TRUE/FALSE; END_IF;
    LDP/ANDP X0    ->  rtS<step>(CLK := xDI_X0);  ... rtS<step>.Q
    PLS/PLF M119   ->  trigM119(CLK := <expr>); M119 := trigM119.Q;
    MOV T40 D80    ->  D80 := DINT_TO_INT(TIME_TO_DINT(tT40.ET) / 100);

Output is a DRAFT: every semantic hazard found by flag_semantics is injected
as a (* TODO [Hx] ... *) comment at the exact location. The emitter never
silently "fixes" ALWAYS_OFF rungs, MC zones, accumulators or wide results.
Generated text never nests comments (portability across CODESYS-family and
strict IEC compilers).

The Translator below is shared by the single-POU emitter (emit_st) and the
multi-POU project emitter (emitters/project.py).
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Optional

from ..branding import GENERATOR
from ..analysis.semantics import DISCLAIMER, require_emittable
from ..ir import (Program, Rung, Instruction, Device, Op, DeviceClass,
                  CMP_OPS, is_pulse_form, is_wide_compare, next_word,
                  source_mnemonic, validate_iec_identifier)
from ..targets import Target, get_target

_CMP_SYM = {Op.CMP_EQ: "=", Op.CMP_NE: "<>", Op.CMP_GT: ">",
            Op.CMP_LT: "<", Op.CMP_GE: ">=", Op.CMP_LE: "<="}
_EDGE_RISE = {Op.LDP, Op.ANDP, Op.ORP}
_EDGE_FALL = {Op.LDF, Op.ANDF, Op.ORF}
_LOADS = {Op.LD, Op.LDI, Op.LDP, Op.LDF}
_ANDS = {Op.AND, Op.ANI, Op.ANDP, Op.ANDF}
_ORS = {Op.OR, Op.ORI, Op.ORP, Op.ORF}
_NEGATED = {Op.LDI, Op.ANI, Op.ORI}
_CONTACTS = _LOADS | _ANDS | _ORS
_ADD_SUB = {Op.ADD, Op.SUB, Op.DADD, Op.DSUB}
_INCDEC = {Op.INC, Op.DEC, Op.INCP, Op.DECP}
_PAIR_OPS = {Op.DMOV, Op.DADD, Op.DSUB, Op.MUL, Op.DIV, Op.DDIV}

ELEMENTARY_TYPES = {"BOOL", "BYTE", "WORD", "DWORD", "LWORD", "SINT", "INT",
                    "DINT", "LINT", "USINT", "UINT", "UDINT", "ULINT",
                    "REAL", "LREAL", "TIME", "DATE", "DT", "TOD"}

FIRST_SCAN = "bInitFirstScan"


def neutralize_comment(text: str) -> str:
    """Make text safe to place inside (* ... *): no nested delimiters."""
    return text.replace("(*", "(.").replace("*)", ".)")


def sanitize_ident(text: str, max_len: int = 40) -> str:
    """ASCII IEC identifier fragment: letters/digits joined by single '_'."""
    s = re.sub(r"[^A-Za-z0-9]+", "_", text)
    s = re.sub(r"_+", "_", s).strip("_")
    return s[:max_len].rstrip("_")


@dataclass
class VarDecl:
    name: str
    iec_type: str
    kind: str              # input | output | mem | retain | fb | local
    legacy: str = ""       # MELSEC device, e.g. "X8B"
    comment: str = ""
    init: Optional[str] = None

    @property
    def is_fb(self) -> bool:
        return self.iec_type not in ELEMENTARY_TYPES


def _natural_key(v: VarDecl):
    if v.legacy:
        d = Device.parse(v.legacy)
        return (0, d.dclass.value, d.number if d.number is not None else -1,
                v.name)
    return (1, "", -1, v.name)


def sorted_decls(decls) -> list[VarDecl]:
    return sorted(decls, key=_natural_key)


class Translator:
    """Turns IR networks into ST statements and collects declarations.

    qualify(kind) -> GVL name, or None for unqualified access. Global
    declarations accumulate across calls; `locals` (edge/pulse trigger
    instances, which are per-instruction state) is reset per POU via
    begin_pou().
    """

    def __init__(self, prog: Program, target: Target,
                 naming: str = "legacy", timer_base_ms: int = 100,
                 qualify: Optional[Callable[[str], Optional[str]]] = None):
        if naming not in ("legacy", "symbolic"):
            raise ValueError("naming must be 'legacy' or 'symbolic'")
        self.prog = prog
        self.t = target
        self.naming = naming
        self.base = int(timer_base_ms)
        self.qualify = qualify
        self.decls: dict[str, VarDecl] = {}
        self.locals: dict[str, VarDecl] = {}
        self.used: set[str] = set()
        self.fb_types: set[str] = set()
        self._pulse_count = Counter(
            i.operands[0].raw for i in prog.all_instructions()
            if i.op in (Op.PLS, Op.PLF) and i.operands)
        self.first_scan_ref()   # always declared, always driven

    # ---------------------------------------------------------- naming
    def begin_pou(self) -> None:
        self.locals = {}
        self.used = set()

    def _base_name(self, d: Device) -> str:
        c = d.dclass
        name = {DeviceClass.INPUT: f"xDI_{d.raw}",
                DeviceClass.OUTPUT: f"xDO_{d.raw}",
                DeviceClass.TIMER: f"t{d.raw}",
                DeviceClass.COUNTER: f"c{d.raw}"}.get(c, d.raw)
        if self.naming == "symbolic":
            sym = sanitize_ident(self.prog.symbols.get(d.raw, ""))
            if sym:
                name = f"{name}_{sym}"
        return name

    def _q(self, name: str, kind: str) -> str:
        self.used.add(name)
        gvl = self.qualify(kind) if self.qualify else None
        return f"{gvl}.{name}" if gvl else name

    def _declare(self, name: str, iec_type: str, kind: str, legacy: str = "",
                 init: Optional[str] = None, comment: str = "") -> None:
        if name not in self.decls:
            sym = self.prog.symbols.get(legacy, "") if legacy else ""
            self.decls[name] = VarDecl(
                name, iec_type, kind, legacy=legacy, init=init,
                comment=comment or f"{legacy} {sym}".strip())
        if iec_type not in ELEMENTARY_TYPES:
            self.fb_types.add(iec_type)

    def _ref(self, d: Device, kind: str, iec_type: str) -> str:
        name = self._base_name(d)
        self._declare(name, iec_type, kind, legacy=d.raw)
        return self._q(name, kind)

    def _local_fb(self, name: str, fb: str, comment: str) -> str:
        self.fb_types.add(fb)
        return self._local(name, fb, comment)

    # Rising edges use R_TRIG here; a target without it sets this to False.
    rising_fb = True

    def _edge(self, name: str, cond: str, rising: bool, comment: str
              ) -> tuple[list[str], str]:
        """(statements run every scan, expression that is TRUE for one scan).

        Falling edges never use F_TRIG. With the published body
        (Q := NOT CLK AND NOT M; M := NOT CLK, M initially FALSE,
        help.plc.abb.com/F_TRIG.html) it fires in the first scan while the
        input is OFF; other vendor pages describe the opposite. A stored
        bit has one meaning everywhere: no falling edge without an ON.
        """
        if rising and self.rising_fb:
            inst = self._local_fb(name, "R_TRIG", comment)
            return [f"{inst}(CLK := {cond});"], f"{inst}.Q"
        q = self._local(f"{name}_Q", "BOOL", comment)
        old = self._local(f"{name}_M", "BOOL", f"last scan, {comment}")
        now = f"({cond}) AND NOT {old}" if rising else \
            f"{old} AND NOT ({cond})"
        return [f"{q} := {now};", f"{old} := {cond};"], q

    def _local(self, name: str, iec_type: str, comment: str) -> str:
        if name not in self.locals:
            self.locals[name] = VarDecl(name, iec_type, "local",
                                        comment=comment)
        return name

    def first_scan_ref(self) -> str:
        self._declare(FIRST_SCAN, "BOOL", "mem", init="TRUE",
                      comment="first-scan flag for M9038/M9039; cleared at "
                              "end of scan")
        return self._q(FIRST_SCAN, "mem")

    @staticmethod
    def unmapped(d: Device, use: str = "") -> str:
        return f"(*UNMAPPED {d.raw}{' ' + use if use else ''}*)"

    def _acc(self, d: Device) -> str:
        name = f"iAcc{d.raw}"
        self._declare(name, "INT", "mem", comment=f"{d.raw} accumulator")
        return f"{self._q(name, 'mem')} (*TODO [H3] accumulator - collapse pair*)"

    def _fb(self, d: Device, fb: str) -> str:
        return self._ref(d, "fb", fb)

    # ---------------------------------------------------------- operands
    def bit(self, d: Device) -> str:
        c = d.dclass
        if d.indexed:
            return self.unmapped(d, "index-modified")
        if c == DeviceClass.INPUT:
            return self._ref(d, "input", "BOOL")
        if c == DeviceClass.OUTPUT:
            return self._ref(d, "output", "BOOL")
        if c == DeviceClass.SPECIAL:
            if d.special == "ALWAYS_ON":
                return "TRUE"
            if d.special == "ALWAYS_OFF":
                return "FALSE"
            if d.special not in ("FIRST_SCAN_ON", "RUN_AFTER_FIRST"):
                return self.unmapped(d, "system device")
            fs = self.first_scan_ref()
            return fs if d.special == "FIRST_SCAN_ON" else f"NOT {fs}"
        if c == DeviceClass.INTERNAL:
            return self._ref(d, "mem", "BOOL")
        if c == DeviceClass.LATCH:
            return self._ref(d, "retain", "BOOL")
        if c == DeviceClass.TIMER:
            return f"{self._fb(d, 'TON')}.Q"
        if c == DeviceClass.COUNTER:
            return self.counter_contact(d)
        return self.unmapped(d)

    def word(self, d: Device) -> str:
        c = d.dclass
        if d.indexed:
            return self.unmapped(d, "index-modified")
        if c == DeviceClass.CONST:
            return str(d.number)
        if c == DeviceClass.HCONST:
            # HFFFF is -1 in a 16-bit register; an INT literal cannot say so
            return f"16#{d.number:X}" if d.number <= 0x7FFF else \
                f"WORD_TO_INT(WORD#16#{d.number:X})"
        if c == DeviceClass.DATA:
            return self._ref(d, "mem", "INT")
        if c == DeviceClass.FILE:
            return self._ref(d, "retain", "INT")
        if c == DeviceClass.TIMER:
            # MELSEC timer current value, in timer-base units
            return (f"DINT_TO_INT(TIME_TO_DINT({self._fb(d, 'TON')}.ET) / "
                    f"{self.base})")
        if c == DeviceClass.COUNTER:
            return self.counter_value(d)
        if c == DeviceClass.ACCUM:
            return self._acc(d)
        return self.unmapped(d, "as word")

    # Counter access, overridden where the target counts without a CTU
    def counter_contact(self, d: Device) -> str:
        return f"{self._fb(d, 'CTU')}.Q"

    def counter_value(self, d: Device) -> str:
        cv = f"{self._fb(d, 'CTU')}.CV"
        return f"WORD_TO_INT({cv})" if self.t.ctu_pv_type == "WORD" else cv

    def counter_call(self, d: Device, cond: str, pv: str, step: int
                     ) -> list[str]:
        return [f"{self._fb(d, 'CTU')}(CU := {cond}, RESET := FALSE, "
                f"PV := {pv});"]

    def counter_reset(self, d: Device) -> str:
        return f"{self._fb(d, 'CTU')}(RESET := TRUE);"

    def _shift(self, fn: str, value: str) -> str:
        return f"{fn}({value}, 16)"

    def _dint(self, d: Device) -> str:
        """A 16-bit source widened to DINT."""
        if d.dclass is DeviceClass.CONST:
            return f"DINT#{d.number}"
        return f"INT_TO_DINT({self.word(d)})"

    def _dint_pair(self, d: Device) -> str:
        """A 32-bit source: constant, or Dn (lower) with Dn+1 (upper)."""
        if d.dclass is DeviceClass.CONST:
            return f"DINT#{d.number}"
        if d.dclass is DeviceClass.HCONST:
            return f"DWORD_TO_DINT(DWORD#16#{d.number:X})"
        hi = next_word(d)
        if hi is None:
            return self.unmapped(d, "as 32-bit pair")
        upper = self._shift("SHL", f"INT_TO_DWORD({self.word(hi)})")
        return (f"DWORD_TO_DINT({upper} OR "
                f"(INT_TO_DWORD({self.word(d)}) AND DWORD#16#FFFF))")

    def _store_pair(self, d: Device, value: str) -> Optional[str]:
        """Statements writing a DINT variable to Dn:Dn+1."""
        hi = next_word(d)
        if hi is None:
            return None
        upper = self._shift("SHR", f"DINT_TO_DWORD({value})")
        return (f"{self.word_target(d)} := "
                f"WORD_TO_INT(DWORD_TO_WORD(DINT_TO_DWORD({value}))); "
                f"{self.word_target(hi)} := "
                f"WORD_TO_INT(DWORD_TO_WORD({upper}));")

    def _temp(self, name: str, a: Instruction) -> str:
        return self._local(name, "DINT",
                           f"32-bit work value (step {a.step})")

    def word_target(self, d: Device) -> Optional[str]:
        if d.indexed:
            return None
        if d.dclass in (DeviceClass.DATA, DeviceClass.FILE):
            return self.word(d)
        if d.dclass == DeviceClass.ACCUM:
            return self._acc(d)
        return None

    def bit_target(self, d: Device) -> Optional[str]:
        if d.indexed:
            return None
        if d.dclass in (DeviceClass.INPUT, DeviceClass.OUTPUT,
                        DeviceClass.INTERNAL, DeviceClass.LATCH):
            return self.bit(d)
        return None

    def _timer_pt(self, preset: Device) -> str:
        if preset.dclass in (DeviceClass.CONST, DeviceClass.HCONST):
            return f"T#{preset.number * self.base}ms"
        if preset.dclass in (DeviceClass.DATA, DeviceClass.FILE) \
                and not preset.indexed:
            return (f"DINT_TO_TIME(INT_TO_DINT({self.word(preset)}) * "
                    f"{self.base})")
        return self.unmapped(preset, "timer preset")

    def _counter_pv(self, preset: Device) -> str:
        if preset.dclass is DeviceClass.CONST:
            return str(preset.number)
        if preset.dclass is DeviceClass.HCONST:
            return f"16#{preset.number:X}"
        if preset.dclass in (DeviceClass.DATA, DeviceClass.FILE) \
                and not preset.indexed:
            reg = self.word(preset)
            return f"INT_TO_WORD({reg})" if self.t.ctu_pv_type == "WORD" \
                else reg
        return self.unmapped(preset, "counter preset")

    # ---------------------------------------------------------- networks
    def translate_rung(self, rung: Rung) -> list[str]:
        stack: list[str] = []
        mps: list[str] = []
        lines: list[str] = []
        had_action = False

        # The gate has already refused networks without one condition, so an
        # empty stack here only belongs to END/MCR.
        def cur() -> str:
            return stack[-1] if stack else "TRUE"

        def untranslated(ins: Instruction, why: str) -> None:
            lines.append(f"(* UNTRANSLATED: step {ins.step} "
                         f"{neutralize_comment(ins.raw or ins.op.value)}"
                         f" - {why} *)")

        for ins in rung.instructions:
            op, ops = ins.op, ins.operands
            if op in _CONTACTS:
                if not ops:
                    untranslated(ins, "contact without operand")
                    continue
                d = ops[0]
                if op in _EDGE_RISE or op in _EDGE_FALL:
                    rise = op in _EDGE_RISE
                    run, e = self._edge(
                        f"{'rt' if rise else 'ft'}S{ins.step}", self.bit(d),
                        rise, f"{op.value} {d.raw} edge (step {ins.step})")
                    lines.extend(run)
                else:
                    e = self.bit(d)
                    if op in _NEGATED:
                        e = e[4:] if e.startswith("NOT ") else f"NOT {e}"
                if op in _LOADS:
                    stack.append(e)
                elif op in _ANDS:
                    stack.append(f"({stack.pop()} AND {e})" if stack else e)
                else:
                    stack.append(f"({stack.pop()} OR {e})" if stack else e)
            elif op in CMP_OPS:
                if len(ops) < 2:
                    untranslated(ins, "compare needs two operands")
                    continue
                val = self._dint_pair if is_wide_compare(ins) else self.word
                e = f"({val(ops[0])} {_CMP_SYM[op]} {val(ops[1])})"
                form = source_mnemonic(ins)
                if form.startswith("AND") and stack:
                    stack.append(f"({stack.pop()} AND {e})")
                elif form.startswith("OR") and stack:
                    stack.append(f"({stack.pop()} OR {e})")
                else:
                    stack.append(e)
            elif op in (Op.ANB, Op.ORB):
                if len(stack) < 2:
                    untranslated(ins, f"block stack depth {len(stack)}")
                    continue
                b, a = stack.pop(), stack.pop()
                stack.append(f"({a} {'AND' if op is Op.ANB else 'OR'} {b})")
            elif op is Op.MPS:
                mps.append(cur())
            elif op in (Op.MRD, Op.MPP):
                if not mps:
                    untranslated(ins, "no MPS branch point stored")
                    continue
                v = mps[-1] if op is Op.MRD else mps.pop()
                if stack:
                    stack[-1] = v
                else:
                    stack.append(v)
            elif op is Op.NOP:
                continue
            else:
                had_action = True
                lines.extend(self.action(ins, cur()))
                if op is Op.UNKNOWN and stack:
                    # It may have changed the logic result (INV, MEP ...).
                    # Leave a hole the compiler rejects, never a guess.
                    stack[-1] = (f"(*UNMAPPED condition after step "
                                 f"{ins.step}*)")
        if not had_action:
            lines.append(f"(* condition-only network: "
                         f"{neutralize_comment(cur())} *)")
        return lines

    def action(self, a: Instruction, cond: str) -> list[str]:
        ops = a.operands
        sym = self.prog.symbols.get(ops[0].raw, "") if ops else ""
        symc = f"  (* {neutralize_comment(sym)} *)" if sym else ""
        before: list[str] = []
        if is_pulse_form(a) and a.op not in (Op.BMOV, Op.FMOV, Op.TO,
                                             Op.FROM):
            before, cond = self._edge(
                f"rtS{a.step}", cond, True,
                f"{source_mnemonic(a)} pulse execution (step {a.step})")

        def guarded(stmt: str) -> str:
            if cond == "TRUE":
                return f"{stmt}{symc}"
            return f"IF {cond} THEN {stmt} END_IF;{symc}"

        def untranslated(why: str) -> list[str]:
            return [f"(* UNTRANSLATED: step {a.step} "
                    f"{neutralize_comment(a.raw or a.op.value)} - {why} *)"]

        d0 = ops[0] if ops else None
        if a.op is Op.OUT and d0 is not None:
            if d0.dclass == DeviceClass.COUNTER:
                pv = self._counter_pv(ops[1]) if len(ops) > 1 else "0"
                *first, last = self.counter_call(d0, cond, pv, a.step)
                return [*first, f"{last}{symc}"]
            if d0.dclass == DeviceClass.TIMER:
                pt = self._timer_pt(ops[1]) if len(ops) > 1 else "T#0ms"
                return [f"{self._fb(d0, 'TON')}(IN := {cond}, PT := {pt});"
                        f"{symc}"]
            tgt = self.bit_target(d0)
            return [f"{tgt} := {cond};{symc}"] if tgt else \
                untranslated("not a writable bit device")
        if a.op in (Op.SET, Op.RST) and d0 is not None:
            if a.op is Op.RST and d0.dclass == DeviceClass.TIMER:
                return [guarded(f"{self._fb(d0, 'TON')}(IN := FALSE);")]
            if a.op is Op.RST and d0.dclass == DeviceClass.COUNTER:
                return [guarded(self.counter_reset(d0))]
            if a.op is Op.RST:
                w = self.word_target(d0)
                if w:
                    return [guarded(f"{w} := 0;")]
            tgt = self.bit_target(d0)
            if not tgt:
                return untranslated(f"{a.op.value} on this device type")
            val = "TRUE" if a.op is Op.SET else "FALSE"
            return [guarded(f"{tgt} := {val};")]
        if a.op in (Op.PLS, Op.PLF) and d0 is not None:
            tgt = self.bit_target(d0)
            if not tgt:
                return untranslated("pulse to a non-bit device")
            name = f"trig{d0.raw}" if self._pulse_count[d0.raw] <= 1 \
                else f"trig{d0.raw}_S{a.step}"
            run, pulse = self._edge(name, cond, a.op is Op.PLS,
                                    f"{a.op.value} {d0.raw} (step {a.step})")
            return run + [f"{tgt} := {pulse};{symc}"]
        if a.op in _PAIR_OPS:
            stmt = self._pair_statement(a)
            if stmt is None:
                return untranslated("32-bit register pair is not a plain "
                                    "D/R address")
            return before + [guarded(stmt)]
        if a.op is Op.MOV:
            dst = self.word_target(ops[1])
            rhs = self.word(ops[0])
        elif a.op in _ADD_SUB:
            # + S D means D := D + S; + S1 S2 D means D := S1 + S2
            s1, s2 = (ops[0], ops[1]) if len(ops) > 2 else (ops[1], ops[0])
            dst = self.word_target(ops[-1])
            right = self.word(s2)
            if right.startswith("-"):
                right = f"({right})"
            rhs = f"{self.word(s1)} {a.op.value} {right}"
        elif a.op in _INCDEC:
            dst = self.word_target(ops[0])
            sgn = "+" if a.op in (Op.INC, Op.INCP) else "-"
            rhs = f"{self.word(ops[0])} {sgn} 1"
        else:
            dst = rhs = None
        if rhs is not None:
            if not dst:
                return untranslated("destination has no direct ST target")
            return before + [guarded(f"{dst} := {rhs};")]
        if a.op in (Op.BMOV, Op.FMOV):
            args = " ".join(o.raw for o in ops)
            return [f"(* TODO block op {a.op.value} {args} - rewrite as array "
                    f"copy/fill under IF {neutralize_comment(cond)} *)"]
        if a.op in (Op.TO, Op.FROM):
            args = " ".join(o.raw for o in ops)
            return [f"(* TODO [H6] {a.op.value} {args} - legacy module "
                    f"buffer, redesign on new fieldbus *)"]
        if a.op is Op.MC:
            ctl = ops[1].raw if len(ops) > 1 else "?"
            return [f"(* TODO [H4] MC zone start, control {ctl}: wrap "
                    f"following networks in IF {ctl} THEN ... ELSE explicit "
                    f"output resets END_IF *)"]
        if a.op is Op.MCR:
            return ["(* TODO [H4] MCR - zone end *)"]
        if a.op is Op.CJ:
            return [f"(* TODO [H7] CJ {ops[0].raw if ops else ''} - "
                    f"restructure as conditional POU call *)"]
        if a.op is Op.END:
            return ["(* END of source program *)"]
        return untranslated("no translation rule")

    def _pair_statement(self, a: Instruction) -> Optional[str]:
        """32-bit results. Operands are read into a DINT first, because the
        destination pair may overlap a source."""
        op, ops = a.op, a.operands
        name = f"diS{a.step}"
        wide = op not in (Op.MUL, Op.DIV)
        words = [d for d in (ops if wide else ops[-1:])
                 if d.dclass not in (DeviceClass.CONST, DeviceClass.HCONST)]
        if any(next_word(d) is None for d in words):
            return None
        val = self._dint_pair if wide else self._dint
        if op is Op.DMOV:
            v = self._temp(name, a)
            return f"{v} := {val(ops[0])}; {self._store_pair(ops[1], v)}"
        if op in (Op.DADD, Op.DSUB):
            s1, s2 = (ops[0], ops[1]) if len(ops) > 2 else (ops[1], ops[0])
            v = self._temp(name, a)
            return (f"{v} := {val(s1)} {op.value[1:]} {val(s2)}; "
                    f"{self._store_pair(ops[-1], v)}")
        if op is Op.MUL:
            v = self._temp(name, a)
            return (f"{v} := {val(ops[0])} * {val(ops[1])}; "
                    f"{self._store_pair(ops[2], v)}")
        q, r = self._temp(f"{name}Q", a), self._temp(f"{name}R", a)
        calc = (f"{q} := {val(ops[0])} / {val(ops[1])}; "
                f"{r} := {val(ops[0])} MOD {val(ops[1])}; ")
        if op is Op.DIV:
            return (calc + f"{self.word_target(ops[2])} := DINT_TO_INT({q}); "
                    f"{self.word_target(next_word(ops[2]))} := "
                    f"DINT_TO_INT({r});")
        rem = next_word(ops[2], 2)
        if rem is None:
            return None
        return calc + f"{self._store_pair(ops[2], q)} " \
            f"{self._store_pair(rem, r)}"


# ---------------------------------------------------------------- headers

PROGRAM_CODES = ("H11-COVERAGE-UNKNOWN", "H9-SYMBOL-CONFLICT")


def flags_by_step(flags: dict | None) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for f in (flags or {}).get("flags", []):
        if f["code"] in PROGRAM_CODES:
            continue              # not about the instruction at step 0
        out.setdefault(f["step"], []).append(f)
    return out


def network_header(rung: Rung, by_step: dict[int, list[dict]]) -> list[str]:
    hdr = [f"(* ---- step {rung.start_step}"
           + (f" - {neutralize_comment(rung.comment)}" if rung.comment else "")
           + " ---- *)"]
    for i in rung.instructions:
        for f in by_step.get(i.step, []):
            hdr.append(f"(* TODO [{f['code']}|{f['severity']}] "
                       f"{neutralize_comment(f['required_action'])} *)")
    return hdr


def draft_header(title: str, prog: Program, target: Target,
                 timer_base_ms: int, flags: dict) -> str:
    general = Counter(f["code"] for f in flags["flags"]
                      if f["code"] in PROGRAM_CODES)
    notes = "".join(f"   - {n}x {code}: see plc_flag_semantics\n"
                    for code, n in sorted(general.items()))
    if target.code_format == "scl":
        language = "Siemens SCL"
        counters = ("counters are edge-and-count logic on INT, not CTU; "
                    "check that the first-scan flag re-arms on STOP->RUN")
    else:
        language = "IEC 61131-3 ST"
        counters = (f"CTU preset/value type {target.ctu_pv_type}; "
                    "first-scan flag re-arms on reset/power-up, not on "
                    "STOP->RUN")
    return (
        "(* =============================================================\n"
        f"   {title} - DRAFT auto-conversion, {prog.source_dialect} -> "
        f"{language}\n"
        f"   Target profile: {target.id} ({target.ide})\n"
        f"   Generated by {GENERATOR}. NOT commissioning-ready:\n"
        "   every TODO [Hx] marker requires an engineering decision.\n"
        f"   {DISCLAIMER}\n"
        "   ASSUMPTIONS - verify against the MELSEC PLC parameters:\n"
        f"   - timer base {timer_base_ms} ms for every T device (high-speed"
        " timer ranges not modelled)\n"
        "   - retentive devices are L and R only (latch ranges configured"
        " for M/D/T/C are not modelled)\n"
        f"   - {counters}\n"
        "   - rising edges and pulse instructions fire in the first scan if"
        " their condition is already TRUE; falling edges do not\n"
        + notes +
        "   ============================================================= *)\n")


def decl_line(v: VarDecl, address: Optional[str] = None,
              fb_namespace: str = "") -> str:
    """fb_namespace: "Standard." where library access must be qualified."""
    at = f" AT {address}" if address else ""
    init = f" := {v.init}" if v.init is not None else ""
    com = f"  (* {neutralize_comment(v.comment)} *)" if v.comment else ""
    kind = f"{fb_namespace if v.is_fb else ''}{v.iec_type}"
    return f"    {v.name}{at} : {kind}{init};{com}"


def var_block(keyword: str, decls, address_of=None,
              fb_namespace: str = "") -> str:
    decls = list(decls)
    if not decls:
        return ""
    lines = "\n".join(decl_line(v, address_of(v) if address_of else None,
                                fb_namespace) for v in decls)
    return f"{keyword}\n{lines}\nEND_VAR\n"


# ---------------------------------------------------------------- single POU

def emit_st(prog: Program, flags: dict | None = None,
            pou_name: str = "PRG_Converted", target: str | None = None,
            naming: str = "legacy", timer_base_ms: int = 100) -> str:
    """Single-POU draft (all variables local to one PROGRAM). For real
    projects use emitters/project.py, which splits I/O and memory into
    GVLs and large programs into several POUs.

    `flags` is accepted for compatibility and ignored: the findings are
    recomputed so a caller cannot emit past the gate (EmissionRefused)."""
    validate_iec_identifier(pou_name, "pou_name")
    flags = require_emittable(prog, pou_name)
    tgt = get_target(target, for_emit=("plcopen", "codesys4"))
    tr = Translator(prog, tgt, naming=naming, timer_base_ms=timer_base_ms)
    by_step = flags_by_step(flags)
    body: list[str] = []
    for rung in prog.rungs:
        body.extend(network_header(rung, by_step))
        body.extend(tr.translate_rung(rung))
        body.append("")
    body.append(f"{FIRST_SCAN} := FALSE;  (* end of scan: first-scan flag "
                "is TRUE only during the first cycle *)")

    def of(*kinds):
        return sorted_decls(v for v in tr.decls.values() if v.kind in kinds)

    plain = of("mem", "fb") + sorted_decls(tr.locals.values())
    plain.sort(key=lambda v: (v.is_fb, v.iec_type if v.is_fb else "",
                              v.iec_type != "BOOL"))
    decl_txt = (
        f"PROGRAM {pou_name}\n"
        + var_block("VAR_INPUT", of("input"))
        + var_block("VAR_OUTPUT", of("output"))
        + var_block("VAR", plain, fb_namespace=tgt.fb_namespace)
        + var_block(f"VAR {tgt.retain_keyword}", of("retain"))
    )
    return (draft_header(pou_name, prog, tgt, timer_base_ms, flags)
            + decl_txt + "\n" + "\n".join(body) + "\nEND_PROGRAM\n")
