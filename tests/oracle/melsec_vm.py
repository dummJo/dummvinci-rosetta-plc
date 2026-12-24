"""Scan-based interpreter for MELSEC instruction-list TEXT.

Test oracle only. It deliberately does NOT import the project's parser, IR or
emitters: it reads the raw list, keeps no notion of "networks", and runs the
list as the plain stack machine it is. Anything it does not know raises
MelsecUnsupported; it never skips an instruction.

Semantics taken from Mitsubishi manuals. The wording was read through a web
search index, not from the PDFs, so page numbers are [VERIFY]:

  [DOC-C1] OUT C adds 1 when the operation result goes OFF->ON; after count-up
           neither value nor contact changes until RST C is executed.
           (QCPU programming manual, common instructions, OUT C)
  [DOC-C2] RST C clears value and contact and also turns the counter COIL off,
           so if the OUT C condition is still ON the next OUT C counts again.
           (QnUCPU user's manual, function explanation / program
           fundamentals, "Precautions for resetting the counter"; the iQ-R
           and FX5 manuals say the same. Not confirmed for A-series ACPU:
           RST_CLEARS_COIL below makes the choice explicit.)
  [DOC-T1] OUT T: coil ON accumulates in units of the time base, contact turns
           ON at the set value; coil OFF clears value and contact.
  [DOC-T2] AnS/AnU CPUs: T0-T199 100 ms, T200-T255 10 ms by default.
           (Q-series manual, AnSCPU comparison table)
  [DOC-P1] Pulse forms (MOVP, +P, INCP ...) execute only on the OFF->ON edge
           of their condition; the plain form executes every scan while ON.
  [DOC-P2] PLS turns its device ON for one scan on the rising edge, and also
           fires in the first scan after power-on if the condition is already
           ON (iQ-R programming manual; assumed identical for A/Q).
  [DOC-S1] M9036 always ON, M9037 always OFF, M9038 ON for one scan after RUN,
           M9039 OFF for one scan after RUN, M9030..M9034 0.1 s / 0.2 s / 1 s
           / 2 s / 1 min clocks. SM400..SM403 are the Q equivalents of
           M9036..M9039; SM409..SM413 are 0.01/0.1/0.2/1/2 s clocks.
  [DOC-M1] 16-bit * stores a 32-bit product in D:D+1; 16-bit / stores the
           quotient in D and the remainder in D+1; quotient truncates toward
           zero. D-forms use register pairs, low word first; D/ stores the
           quotient in D:D+1 and the remainder in D+2:D+3.
  [DOC-X1] Contacts read the device value at the moment they are executed;
           coils written earlier in the scan are visible to later contacts.
           Inputs are frozen for the scan (refresh I/O).

Assumptions of this oracle (NOT backed by a manual here):

  [ASM-1] Edge memory of LDP/LDF/PLS/PLF/xxxP starts as "was OFF": a rising
          edge fires in scan 1 if already ON, a falling edge never does.
  [ASM-2] 16-bit INC/DEC/+/- wrap modulo 2**16 without stopping the CPU.
  [ASM-3] Two-operand * and / ("D op S -> D") are accepted although the
          manuals list only the three-operand form.
  [ASM-4] M, L, Y, T, C, D and R all start at OFF/0 (no latch contents).
  [ASM-5] Clock relays start OFF at the first scan with 50 % duty.
  [ASM-6] An operation error (division by zero) is not modelled; it raises.

Timer modelling: see TIMER MODELS in MelsecVM.

QUIRKS deliberately make this VM wrong in one named way. They exist to
*attribute* a mismatch: if the ST trace equals the VM with quirk Q, the whole
difference is explained by Q and nothing else is hiding behind it.
"""
from __future__ import annotations

import re

RST_CLEARS_COIL = True          # [DOC-C2]

QUIRKS = {
    "pulse_level": "xxxP instructions execute every scan while ON",
    "late_condition": "contacts are read when the output executes, not when "
                      "the contact executes",
    "ctu_no_latch": "counter keeps counting past the preset; contact is a "
                    "live value >= preset compare",
    "ctu_rst_keeps_edge": "RST C does not clear the counter coil memory",
    "falling_first_scan": "falling-edge memory starts as 'was ON'",
}

SPECIAL_LEVEL = {               # [DOC-S1]
    "M9036": "on", "M9037": "off", "M9038": "first", "M9039": "after",
    "SM400": "on", "SM401": "off", "SM402": "first", "SM403": "after",
}
CLOCK_MS = {                    # [DOC-S1] full period in ms
    "M9030": 100, "M9031": 200, "M9032": 1000, "M9033": 2000,
    "M9034": 60000,
    "SM409": 10, "SM410": 100, "SM411": 200, "SM412": 1000, "SM413": 2000,
}

_LINE = re.compile(r"^\s*(\d+)\s+(\S+)((?:\s+\S+)*)\s*$")
_CMP = re.compile(r"^(LD|AND|OR)(D?)(=|<>|>=|<=|>|<)$")
_ARITH = re.compile(r"^(D?)([-+*/])(P?)$")
_DEV = re.compile(r"^(SM|[XYMLTCDRA])([0-9][0-9A-F]*|[A-F][0-9A-F]*)$")
CONTACTS = {"LD": ("LD", ""), "LDI": ("LD", "I"), "LDP": ("LD", "P"),
            "LDF": ("LD", "F"), "AND": ("AND", ""), "ANI": ("AND", "I"),
            "ANDP": ("AND", "P"), "ANDF": ("AND", "F"), "OR": ("OR", ""),
            "ORI": ("OR", "I"), "ORP": ("OR", "P"), "ORF": ("OR", "F")}
BIT_KINDS = {"X", "Y", "M", "L"}
WORD_KINDS = {"D", "R", "A"}


class MelsecUnsupported(Exception):
    """The oracle has no (documented) semantics for this construct."""


def s16(v: int) -> int:
    return ((v + 0x8000) & 0xFFFF) - 0x8000


def s32(v: int) -> int:
    return ((v + 0x80000000) & 0xFFFFFFFF) - 0x80000000


def canon(token: str):
    """('K', value) or (kind, number). X08 and X8 are the same device."""
    t = token.upper()
    m = re.match(r"^K(-?\d+)$", t)
    if m:
        return ("K", int(m.group(1)))
    m = re.match(r"^H([0-9A-F]+)$", t)
    if m:
        return ("K", int(m.group(1), 16))
    m = _DEV.match(t)
    if not m:
        raise MelsecUnsupported(f"operand {token!r}")
    kind, num = m.groups()
    try:
        return (kind, int(num, 16 if kind in "XY" else 10))
    except ValueError:
        raise MelsecUnsupported(f"operand {token!r}") from None


def read_list(text: str) -> list[tuple[int, str, list[str]]]:
    """Raw list -> [(step, mnemonic, operand tokens)]."""
    out, in_symbols = [], False
    for line in text.splitlines():
        s = line.strip()
        if s.upper().startswith("[SYMBOLS]"):
            in_symbols = True
            continue
        if s.upper().startswith("[PROGRAM]"):
            in_symbols = False
            continue
        s = re.split(r";|//", s, maxsplit=1)[0].strip()
        if not s or in_symbols:
            continue
        m = _LINE.match(s)
        if not m:
            raise MelsecUnsupported(f"unreadable line {line!r}")
        out.append((int(m.group(1)), m.group(2).upper(),
                    m.group(3).upper().split()))
    return out


class _Timer:
    __slots__ = ("coil", "value", "acc", "tick0", "contact", "preset")

    def __init__(self):
        self.coil = self.contact = False
        self.value = self.acc = self.tick0 = self.preset = 0


class _Counter:
    __slots__ = ("coil", "value", "contact")

    def __init__(self):
        self.coil = self.contact = False
        self.value = 0


class MelsecVM:
    """
    TIMER MODELS (timer_model=)
      "ideal"  elapsed time since the OUT T that switched the coil ON,
               quantised down to the time base, updated at OUT T. With a scan
               time equal to the time base this is the exact common ground of
               MELSEC timers and IEC TON, so traces must be IDENTICAL.
      "tick"   free-running base clock with a phase offset (tick_phase_ms):
               the value is the number of clock ticks seen while the coil is
               ON. This reproduces the documented accuracy of a base-clock
               timer (up to one base early).
    timer_update= "out"  value/contact change at OUT T (Q/QnU)
                  "end"  value/contact change at END, i.e. are visible from
                         the next scan on (A-series; from memory, [VERIFY])

    timer_base= "uniform"  every T has base_ms (what the emitter assumes)
                "ans"      T200..T255 use 10 ms [DOC-T2]
    """

    def __init__(self, text: str, base_ms: int = 100, quirks=(),
                 timer_model: str = "ideal", timer_update: str = "out",
                 tick_phase_ms: int = 0, timer_base: str = "uniform"):
        unknown = set(quirks) - set(QUIRKS)
        if unknown:
            raise ValueError(f"unknown quirks {unknown}")
        self.q = frozenset(quirks)
        self.late = "late_condition" in self.q
        self.base = base_ms
        self.timer_model, self.timer_update = timer_model, timer_update
        self.phase, self.timer_base = tick_phase_ms, timer_base
        self.bits: dict = {}
        self.words: dict = {}
        self.timers: dict = {}
        self.counters: dict = {}
        self.edge: dict[int, bool] = {}
        self.now = 0
        self.scans = 0
        self.inputs: dict = {}
        self.prog = [self._decode(i, *ins)
                     for i, ins in enumerate(read_list(text))]

    # ------------------------------------------------------------ operands
    def _bit_reader(self, tok: str):
        t = tok.upper()
        if t in SPECIAL_LEVEL:
            mode = SPECIAL_LEVEL[t]
            return {"on": lambda: True, "off": lambda: False,
                    "first": lambda: self.scans == 0,
                    "after": lambda: self.scans > 0}[mode]
        if t in CLOCK_MS:
            half = CLOCK_MS[t] // 2
            return lambda: (self.now // half) % 2 == 1
        kind, num = canon(t)
        if kind == "SM" or (kind == "M" and num >= 9000):
            raise MelsecUnsupported(f"special relay {tok}")
        key = (kind, num)
        if kind == "X":
            return lambda: self.inputs.get(num, False)
        if kind in BIT_KINDS:
            return lambda: self.bits.get(key, False)
        if kind == "T":
            tm = self.timers.setdefault(num, _Timer())
            return lambda: tm.contact
        if kind == "C":
            ct = self.counters.setdefault(num, _Counter())
            return lambda: ct.contact
        raise MelsecUnsupported(f"{tok} as contact")

    def _word_reader(self, tok: str, wide: bool = False):
        kind, num = canon(tok)
        if kind == "K":
            v = s32(num) if wide else s16(num)
            return lambda: v
        if kind in WORD_KINDS:
            lo, hi = (kind, num), (kind, num + 1)
            w = self.words
            if wide:
                return lambda: s32(((w.get(hi, 0) & 0xFFFF) << 16)
                                   | (w.get(lo, 0) & 0xFFFF))
            return lambda: w.get(lo, 0)
        if kind == "T" and not wide:
            tm = self.timers.setdefault(num, _Timer())
            return lambda: s16(tm.value)
        if kind == "C" and not wide:
            ct = self.counters.setdefault(num, _Counter())
            return lambda: s16(ct.value)
        raise MelsecUnsupported(f"{tok} as {'double ' * wide}word")

    def _word_writer(self, tok: str, words: int = 1):
        kind, num = canon(tok)
        if kind not in WORD_KINDS:
            raise MelsecUnsupported(f"{tok} as word destination")

        def store(v: int) -> None:
            for k in range(words):
                self.words[(kind, num + k)] = s16((v >> (16 * k)) & 0xFFFF)
        return store

    def _rises(self, i: int, now_on: bool) -> bool:
        was, self.edge[i] = self.edge.get(i, False), now_on
        return now_on and not was

    def _falls(self, i: int, now_on: bool) -> bool:
        first = "falling_first_scan" in self.q
        was, self.edge[i] = self.edge.get(i, first), now_on
        return was and not now_on

    # ------------------------------------------------------------- decode
    def _decode(self, i: int, step: int, mn: str, ops: list[str]):
        """-> function(stack, mps) executing one instruction. Stack entries
        are zero-argument callables; normally constants (evaluated at the
        contact), or live closures under the late_condition quirk."""
        def need(*n):
            if len(ops) not in n:
                raise MelsecUnsupported(f"step {step}: {mn} {ops}")

        def boxed(fn):
            if self.late:
                return lambda: fn
            const = (lambda: False, lambda: True)

            return lambda: const[bool(fn())]

        def contact(how, get):
            """get() -> stack entry for this contact"""
            if how == "LD":
                return lambda st, mps: st.append(get())
            if how == "AND":
                def run(st, mps):
                    a, b = st.pop(), get()
                    st.append((lambda: a() and b()) if self.late
                              else (b if a() else a))
                return run

            def run(st, mps):
                a, b = st.pop(), get()
                st.append((lambda: a() or b()) if self.late
                          else (a if a() else b))
            return run

        m = _CMP.match(mn)
        if m:
            need(2)
            how, wide, sym = m.groups()
            a = self._word_reader(ops[0], bool(wide))
            b = self._word_reader(ops[1], bool(wide))
            fn = {"=": lambda: a() == b(), "<>": lambda: a() != b(),
                  ">": lambda: a() > b(), "<": lambda: a() < b(),
                  ">=": lambda: a() >= b(), "<=": lambda: a() <= b()}[sym]
            return contact(how, boxed(fn))
        if mn in CONTACTS:
            need(1)
            how, mod = CONTACTS[mn]
            rd = self._bit_reader(ops[0])
            if mod in ("P", "F"):       # evaluated here even when late
                det = self._rises if mod == "P" else self._falls
                const = (lambda: False, lambda: True)
                return contact(how, lambda: const[det(i, rd())])
            fn = (lambda: not rd()) if mod == "I" else rd
            return contact(how, boxed(fn))
        if mn in ("ANB", "ORB"):
            need(0)

            def block(st, mps):
                b, a = st.pop(), st.pop()
                if self.late:
                    st.append((lambda: a() and b()) if mn == "ANB"
                              else (lambda: a() or b()))
                else:
                    r = (a() and b()) if mn == "ANB" else (a() or b())
                    st.append((lambda: True) if r else (lambda: False))
            return block
        if mn == "MPS":
            need(0)
            return lambda st, mps: mps.append(st[-1])
        if mn in ("MRD", "MPP"):
            need(0)

            def restore(st, mps):
                st[-1] = mps[-1] if mn == "MRD" else mps.pop()
            return restore
        if mn == "NOP":
            return lambda st, mps: None
        if mn == "END":
            return "END"
        return self._decode_output(i, step, mn, ops, need)

    def _decode_output(self, i, step, mn, ops, need):
        def dev(kinds):
            kind, num = canon(ops[0])
            if kind not in kinds or (kind == "M" and num >= 9000):
                raise MelsecUnsupported(f"step {step}: {mn} {ops[0]}")
            return kind, num

        if mn == "OUT":
            kind, num = dev("YMLTC")
            if kind == "T":
                need(2)
                return self._out_timer(num, self._word_reader(ops[1]))
            if kind == "C":
                need(2)
                return self._out_counter(num, self._word_reader(ops[1]))
            need(1)

            def out(st, mps):
                self.bits[(kind, num)] = st[-1]()
            return out
        if mn in ("SET", "RST"):
            need(1)
            kind, num = dev("YML" if mn == "SET" else "YMLTCDR")

            def setrst(st, mps):
                if not st[-1]():
                    return
                if kind == "T":
                    t = self.timers.setdefault(num, _Timer())
                    t.coil = t.contact = False
                    t.value = t.acc = 0
                elif kind == "C":
                    c = self.counters.setdefault(num, _Counter())
                    c.value, c.contact = 0, False
                    if RST_CLEARS_COIL and \
                            "ctu_rst_keeps_edge" not in self.q:
                        c.coil = False                       # [DOC-C2]
                elif kind in WORD_KINDS:
                    self.words[(kind, num)] = 0
                else:
                    self.bits[(kind, num)] = mn == "SET"
            return setrst
        if mn in ("PLS", "PLF"):
            need(1)
            key = dev("YML")
            det = self._rises if mn == "PLS" else self._falls

            def pulse(st, mps):
                self.bits[key] = det(i, st[-1]())
            return pulse
        return self._decode_applied(i, step, mn, ops, need)

    def _decode_applied(self, i, step, mn, ops, need):
        pulse, body = False, None
        m = _ARITH.match(mn)
        if mn in ("MOV", "MOVP", "DMOV", "DMOVP"):
            need(2)
            wide, pulse = mn[0] == "D", mn[-1] == "P"
            src = self._word_reader(ops[0], wide)
            dst = self._word_writer(ops[1], 2 if wide else 1)

            def body():
                dst(src())
        elif mn in ("INC", "DEC", "INCP", "DECP"):
            need(1)
            pulse = mn[-1] == "P"
            src, dst = self._word_reader(ops[0]), self._word_writer(ops[0])
            by = 1 if mn.startswith("INC") else -1

            def body():
                dst(src() + by)                               # [ASM-2]
        elif m:
            need(2, 3)
            wide, sym, pulse = bool(m.group(1)), m.group(2), bool(m.group(3))
            if len(ops) == 3:
                a, b, d = ops
            else:                                   # D op S -> D  [ASM-3]
                a, b, d = ops[1], ops[0], ops[1]
            if wide and sym == "*":
                raise MelsecUnsupported(f"step {step}: {mn}")
            ra, rb = self._word_reader(a, wide), self._word_reader(b, wide)
            if sym in "+-":
                dst = self._word_writer(d, 2 if wide else 1)
                sgn = 1 if sym == "+" else -1

                def body():
                    dst(ra() + sgn * rb())
            elif sym == "*":
                dst = self._word_writer(d, 2)                 # [DOC-M1]

                def body():
                    dst(ra() * rb())
            else:
                half = 32 if wide else 16
                dst = self._word_writer(d, half // 8)
                mask = (1 << half) - 1

                def body():
                    x, y = ra(), rb()
                    if y == 0:
                        raise MelsecUnsupported("division by zero")
                    q = abs(x) // abs(y) * (1 if (x < 0) == (y < 0) else -1)
                    dst((q & mask) | (((x - q * y) & mask) << half))
        else:
            raise MelsecUnsupported(f"step {step}: mnemonic {mn}")

        if pulse and "pulse_level" not in self.q:             # [DOC-P1]
            def run(st, mps):
                if self._rises(i, st[-1]()):
                    body()
        else:
            def run(st, mps):
                if st[-1]():
                    body()
        return run

    # ------------------------------------------------------ timer, counter
    def _base_of(self, num: int) -> int:
        if self.timer_base == "ans" and 200 <= num <= 255:
            return 10
        return self.base

    def _ticks(self, num: int, t_ms: int) -> int:
        return (t_ms + self.phase) // self._base_of(num)

    def _update_timer(self, num: int, t: _Timer) -> None:
        if self.timer_model == "ideal":
            n = (self.now - t.tick0) // self._base_of(num)
        else:
            n = self._ticks(num, self.now) - t.tick0
        if t.contact:
            return
        t.value = min(n, t.preset)
        t.contact = n >= t.preset

    def _out_timer(self, num, preset):
        t = self.timers.setdefault(num, _Timer())

        def run(st, mps):
            if not st[-1]():
                t.coil = t.contact = False
                t.value = 0
                return
            p = preset()
            if p <= 0:
                raise MelsecUnsupported(f"T{num} preset {p}")
            if t.coil and p != t.preset:
                raise MelsecUnsupported(f"T{num} preset changed while timing")
            if not t.coil:
                t.coil, t.preset = True, p
                t.tick0 = self.now if self.timer_model == "ideal" \
                    else self._ticks(num, self.now)
            if self.timer_update == "out":
                self._update_timer(num, t)
        return run

    def _out_counter(self, num, preset):
        c = self.counters.setdefault(num, _Counter())
        free = "ctu_no_latch" in self.q

        def run(st, mps):
            on, p = st[-1](), preset()
            if p <= 0:
                raise MelsecUnsupported(f"C{num} preset {p}")
            edge, c.coil = on and not c.coil, on
            if free:
                c.value += edge
                c.contact = c.value >= p
            elif edge and not c.contact:                      # [DOC-C1]
                c.value += 1
                c.contact = c.value >= p
        return run

    # ---------------------------------------------------------------- scan
    def scan(self, inputs: dict[int, bool], scan_ms: int) -> None:
        """One scan. `inputs` maps X numbers to bool. `scan_ms` is the time
        that passes AFTER this scan starts, i.e. before the next one."""
        self.inputs = inputs
        st: list = []
        mps: list = []
        for ins in self.prog:
            if ins == "END":
                break
            try:
                ins(st, mps)
            except IndexError:
                raise MelsecUnsupported("logic stack underflow") from None
        if mps:
            raise MelsecUnsupported("MPS without MPP")
        self.now += scan_ms
        if self.timer_update == "end":
            for num, t in self.timers.items():
                if t.coil:
                    self._update_timer(num, t)
        self.scans += 1

    # ------------------------------------------------------------- observe
    def read(self, token: str):
        """Observed value of a device: bool for bit devices and T/C contacts,
        int for word devices."""
        kind, num = canon(token)
        if kind == "T":
            return self.timers.setdefault(num, _Timer()).contact
        if kind == "C":
            return self.counters.setdefault(num, _Counter()).contact
        if kind in WORD_KINDS:
            return self.words.get((kind, num), 0)
        if kind == "X":
            return self.inputs.get(num, False)
        return self.bits.get((kind, num), False)


def written_words(mn: str) -> int:
    """How many words the destination of an applied instruction covers."""
    m = _ARITH.match(mn)
    if m:
        return {"*": 2, "/": 4 if m.group(1) else 2}.get(
            m.group(2), 2 if m.group(1) else 1)
    return 2 if mn.startswith("DMOV") else 1


def devices(text: str) -> list[str]:
    """Every device token the program names (constants and special relays
    excluded), as written, in first-use order, plus the upper words that
    32-bit results write without naming them."""
    seen: dict[str, None] = {}
    for _, mn, ops in read_list(text):
        for t in ops:
            if t in SPECIAL_LEVEL or t in CLOCK_MS:
                continue
            if canon(t)[0] != "K":
                seen.setdefault(t)
        if ops and canon(ops[-1])[0] in "DR":
            kind, num = canon(ops[-1])
            for k in range(1, written_words(mn)):
                seen.setdefault(f"{kind}{num + k}")
    return list(seen)
