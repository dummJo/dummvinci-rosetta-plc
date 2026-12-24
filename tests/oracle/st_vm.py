"""Evaluator for the Structured Text subset the emitters produce.

Test oracle only; imports nothing from plc_mcp. Any construct outside the
subset raises StError. It never skips a statement it does not understand.

Accepted: one PROGRAM (emit_st), a dict of files with GVLs, VAR_EXTERNAL and
PROGRAMs calling each other (emit_project), or one Siemens SCL
FUNCTION_BLOCK (emit_tia_scl, detected by its first keyword). Statements:
assignment, IF/ELSIF/ELSE, FB call, PROGRAM call, empty. Types: BOOL INT WORD
DINT DWORD TIME; FBs: TON CTU R_TRIG F_TRIG, in SCL only TON_TIME.
Functions: SHL, SHR and the conversions in _CONV. With fb_namespace="Standard"
(CODESYS 4) every FB type must be written Standard.<FB>, otherwise none may.

Semantics and their sources:
  * Function blocks follow the bodies in IEC 61131-3 (tables for edge
    detection, counters, timers). CTU counts to the type limit, not to PV.
  * F_TRIG has two published first-cycle behaviours, so it is a parameter:
    ftrig_first_cycle=True  -> `Q := NOT CLK AND NOT M; M := NOT CLK;` with M
      initially FALSE: Q is TRUE in the first cycle when CLK is FALSE.
      IEC 61131-3 Ed. 2; the body printed in ABB's F_TRIG help page
      (https://help.plc.abb.com/F_TRIG.html) and, without initialiser, in
      Beckhoff's TcPlcLibStandard page.
    ftrig_first_cycle=False -> no edge in the first cycle. That is what the
      CODESYS Safety help page for SF_F_TRIG says about CODESYS Standard.
  * INT -> DWORD sign-extends in CODESYS; for SCL this VM zero-fills instead,
    so a draft that depends on the choice fails in one of the two.
  * SCL: every local name needs '#', and nothing else may carry one.
  * TON: timing starts at the call that sees IN rise; Q/ET change only at a
    call; all calls in one scan see the same clock value (assumption).
  * TON_TIME (S7-1200/1500) differs twice. Reading Q or ET of the instance
    updates them ("At an access to Q or ET", STEP 7 V20 help, "TON: Generate
    on-delay"), and PT is taken over when IN changes, not while the timer
    runs (same page; S7-1200 System Manual, A5E02486680-05, table 7-19).
  * VAR of a PROGRAM is static; FB inputs not named in a call keep their
    previous value.
  * Typing is strict: an implicit narrowing or signed/unsigned assignment, or
    a constant that does not fit, raises StCompileError (the IDE would refuse
    or warn). Mixed-type comparisons compare numerically (promotion to a type
    that holds both).

A program whose comments contain TODO, UNTRANSLATED or UNMAPPED raises
NotComparable: an open engineering decision is never counted as a pass. A
caller may name `advisory` finding codes whose markers do not stop execution;
that only allows the comparison, the decision stays open.
"""
from __future__ import annotations

import re


class StError(Exception):
    """Construct outside the known subset, or malformed text."""


class StCompileError(StError):
    """A CODESYS-family compiler is expected to reject this."""


class NotComparable(Exception):
    """The draft carries an open engineering decision."""


# fixed sentence of the draft header, not a marker on a network
_HEADER_NOTE = "every TODO [Hx] marker requires an engineering decision"
_MARKER = re.compile(r"TODO|UNTRANSLATED|UNMAPPED")
_FINDING = re.compile(r"^TODO \[([\w-]+)\|")
_RANGE = {"INT": (-32768, 32767), "WORD": (0, 65535),
          "DINT": (-2**31, 2**31 - 1), "DWORD": (0, 2**32 - 1)}
_NUM = tuple(_RANGE)
_BITS = {"WORD": 16, "DWORD": 32}
_CONV = {}
for _a in _NUM:
    for _b in _NUM:
        if _a != _b:
            _CONV[f"{_a}_TO_{_b}"] = (_a, _b)
_CONV["DINT_TO_TIME"] = ("DINT", "TIME")
_CONV["TIME_TO_DINT"] = ("TIME", "DINT")
_KEYWORDS = {"IF", "THEN", "ELSIF", "ELSE", "END_IF", "AND", "OR", "XOR",
             "NOT", "MOD", "TRUE", "FALSE", "PROGRAM", "END_PROGRAM", "VAR",
             "VAR_INPUT", "VAR_OUTPUT", "VAR_GLOBAL", "VAR_EXTERNAL",
             "END_VAR", "RETAIN", "PERSISTENT", "CONSTANT", "AT",
             "FUNCTION_BLOCK", "END_FUNCTION_BLOCK", "VERSION", "BEGIN"}
_TOK = re.compile(r"""
    (?P<ws>\s+)
  | (?P<time>(?:T|TIME)\#-?\d+ms\b)
  | (?P<typed>(?:INT|DINT|WORD|DWORD)\#(?:16\#[0-9A-Fa-f]+|-?\d+)\b)
  | (?P<hex>16\#[0-9A-Fa-f_]+)
  | (?P<ver>0\.1\b)
  | (?P<num>\d+(?![\w.\#]))
  | (?P<addr>%[IQM][*\w.]*)
  | (?P<hash>\#(?=[A-Za-z_]))
  | (?P<str>"[^"]*")
  | (?P<id>[A-Za-z_]\w*)
  | (?P<op>:=|=>|<>|<=|>=|[-+*/=<>();,.:])
""", re.VERBOSE)


def wrap(v: int, t: str) -> int:
    lo, hi = _RANGE[t]
    return (v - lo) % (hi - lo + 1) + lo


_PRAGMA = re.compile(r"\{attribute 'qualified_only'\}|"
                     r"\{ S7_Optimized_Access := 'TRUE' \}")


def is_scl(text: str) -> bool:
    return text.lstrip("\ufeff").startswith("FUNCTION_BLOCK ")


def _strip(text: str) -> tuple[str, list[str]]:
    """Remove (* *) comments, SCL // comments and {pragmas}. Nesting is an
    error."""
    out, comments, i = [], [], 0
    scl = is_scl(text)
    while i < len(text):
        if text.startswith("(*", i):
            j = text.find("*)", i + 2)
            if j < 0:
                raise StError("unterminated comment")
            body = text[i + 2:j]
            if "(*" in body:
                raise StError("nested comment")
            comments.append(body)
            out.append(" ")
            i = j + 2
        elif scl and text.startswith("//", i):
            j = text.find("\n", i)
            comments.append(text[i + 2:j])
            i = j
        elif text[i] == "{":
            j = text.find("}", i)
            if j < 0:
                raise StError("unterminated pragma")
            if not _PRAGMA.fullmatch(text[i:j + 1]):
                raise StError(f"unknown pragma {text[i:j + 1]}")
            i = j + 1
        else:
            out.append(text[i])
            i += 1
    return "".join(out), comments


def markers(text: str, advisory=()) -> list[str]:
    """Comments that carry an open decision or an untranslated remainder,
    except findings whose code is listed in `advisory`."""
    out = []
    for c in _strip(text)[1]:
        c = c.strip()
        m = _FINDING.match(c)
        if _MARKER.search(c.replace(_HEADER_NOTE, "")) and not (
                m and m.group(1) in advisory):
            out.append(c)
    return out


def _tokens(text: str) -> list[tuple[str, str]]:
    toks, i, text = [], 0, text.lstrip("\ufeff")
    while i < len(text):
        m = _TOK.match(text, i)
        if not m:
            raise StError(f"cannot read {text[i:i + 30]!r}")
        i = m.end()
        kind = m.lastgroup
        if kind == "ws":
            continue
        v = m.group()
        if kind == "id" and v.upper() in _KEYWORDS:
            kind, v = "kw", v.upper()
        toks.append((kind, v))
    toks.append(("eof", ""))
    return toks


# ------------------------------------------------------------ function blocks
class Cell:
    __slots__ = ("v", "type")

    def __init__(self, type_: str, v):
        self.type, self.v = type_, v


class FB:
    INPUTS: dict[str, str] = {}
    OUTPUTS: dict[str, str] = {}

    def __init__(self, vm: "StVM"):
        self.vm = vm
        self.io = {n: Cell(t, False if t == "BOOL" else 0)
                   for n, t in {**self.INPUTS, **self.OUTPUTS}.items()}


class TON(FB):
    INPUTS = {"IN": "BOOL", "PT": "TIME"}
    OUTPUTS = {"Q": "BOOL", "ET": "TIME"}

    def __init__(self, vm):
        super().__init__(vm)
        self.start = None

    def call(self):
        io = self.io
        if not io["IN"].v:
            self.start, io["Q"].v, io["ET"].v = None, False, 0
            return
        if self.start is None:
            self.start = self.vm.now
        if not io["Q"].v:
            et = self.vm.now - self.start
            io["Q"].v = et >= io["PT"].v
            io["ET"].v = min(et, io["PT"].v)


class S7Ton(TON):
    def call(self):
        io = self.io
        if self.start is not None and io["IN"].v:
            io["PT"].v = self.pt
        self.pt = io["PT"].v
        super().call()

    def access(self):
        if self.start is not None:
            super().call()


class CTU(FB):
    OUTPUTS = {"Q": "BOOL"}

    def __init__(self, vm):
        t = vm.ctu_type
        self.INPUTS = {"CU": "BOOL", "RESET": "BOOL", "PV": t}
        self.OUTPUTS = {"Q": "BOOL", "CV": t}
        super().__init__(vm)
        self.m = False

    def call(self):
        io = self.io
        edge, self.m = io["CU"].v and not self.m, io["CU"].v
        if io["RESET"].v:
            io["CV"].v = 0
        elif edge and io["CV"].v < _RANGE[io["CV"].type][1]:
            io["CV"].v += 1
        io["Q"].v = io["CV"].v >= io["PV"].v


class R_TRIG(FB):
    INPUTS = {"CLK": "BOOL"}
    OUTPUTS = {"Q": "BOOL"}

    def __init__(self, vm):
        super().__init__(vm)
        self.m = False

    def call(self):
        clk = self.io["CLK"].v
        self.io["Q"].v, self.m = clk and not self.m, clk


class F_TRIG(R_TRIG):
    def __init__(self, vm):
        super().__init__(vm)
        self.m = not vm.ftrig_first_cycle

    def call(self):
        clk = self.io["CLK"].v
        self.io["Q"].v, self.m = not clk and not self.m, not clk


_FBS = {"TON": TON, "TON_TIME": S7Ton, "CTU": CTU, "R_TRIG": R_TRIG,
        "F_TRIG": F_TRIG}


# --------------------------------------------------------------------- parser
class _Pou:
    def __init__(self, name):
        self.name = name
        self.vars: dict[str, object] = {}
        self.externals: dict[str, str] = {}
        self.body: list = []


class StVM:
    """StVM(source).scan(...). `source` is ST text or {filename: text}."""

    def __init__(self, source, main: str | None = None,
                 ctu_type: str = "WORD", ftrig_first_cycle: bool = True,
                 advisory=(), fb_namespace: str = ""):
        files = {"main.st": source} if isinstance(source, str) else source
        self.ctu_type, self.ftrig_first_cycle = ctu_type, ftrig_first_cycle
        self.fb_namespace = fb_namespace.upper()
        self.now = 0
        self.gvls: dict[str, dict] = {}     # NAME -> {VAR: Cell|FB}
        self.qualified: set[str] = set()
        self.pous: dict[str, _Pou] = {}
        self._fixups: list = []
        found = [c for t in files.values() for c in markers(t, advisory)]
        if found:
            raise NotComparable("; ".join(found))
        self.scl = any(is_scl(t) for t in files.values())
        pending = []
        for fname, text in files.items():
            toks = _tokens(_strip(text)[0])
            if toks[0] == ("kw", "VAR_GLOBAL"):
                name = fname.rsplit(".", 1)[0].upper()
                if "qualified_only" in text:
                    self.qualified.add(name)
                self.gvls[name] = {}
                p = _Parser(self, toks, None)
                while p.peek() != ("eof", ""):
                    p.var_block(self.gvls[name], None)
            elif toks[0][1] in ("PROGRAM", "FUNCTION_BLOCK"):
                p = _Parser(self, toks, None)
                pou = p.scl_head() if self.scl else p.program_head()
                if pou.name in self.pous:
                    raise StError(f"duplicate PROGRAM {pou.name}")
                self.pous[pou.name] = pou
                pending.append((p, pou))
            else:
                raise StError(f"{fname}: starts with {toks[0]}")
        for p, pou in pending:          # bodies after all declarations
            p.pou = pou
            end = "END_FUNCTION_BLOCK" if self.scl else "END_PROGRAM"
            pou.body = p.statements((end,))
            p.expect("kw", end)
            p.expect("eof", "")
        if main is None:
            if len(self.pous) != 1:
                raise StError("name the main PROGRAM")
            main = next(iter(self.pous))
        self.main = self.pous[main.upper()]

    def new_var(self, type_: str, namespace: str = ""):
        if type_ in _FBS:
            if self.scl != (type_ == "TON_TIME"):
                raise StCompileError(f"{type_} in this dialect")
            if namespace != self.fb_namespace:
                raise StCompileError(f"namespace {namespace!r} of {type_}")
            return _FBS[type_](self)
        if namespace:
            raise StCompileError(f"{namespace}.{type_}")
        if type_ == "BOOL":
            return Cell(type_, False)
        if type_ in _RANGE or type_ == "TIME":
            return Cell(type_, 0)
        raise StError(f"unknown type {type_}")

    def find(self, name: str, pou=None):
        """Variable by unqualified name; ambiguity is an error."""
        n = name.upper()
        hits = [d[n] for d in ([pou.vars] if pou else
                               [p.vars for p in self.pous.values()])
                if n in d]
        if not hits:
            hits = [g[n] for g in self.gvls.values() if n in g]
        if len(hits) != 1:
            raise StError(f"{name}: {len(hits)} declarations")
        return hits[0]

    def scan(self, inputs: dict[str, bool], scan_ms: int) -> None:
        """inputs: ST variable name -> BOOL. Clock advances after the scan."""
        for name, v in inputs.items():
            self.find(name).v = v
        for s in self.main.body:
            s()
        self.now += scan_ms


class _Parser:
    def __init__(self, vm: StVM, toks, pou):
        self.vm, self.t, self.i, self.pou = vm, toks, 0, pou

    def peek(self):
        return self.t[self.i]

    def next(self):
        tok = self.t[self.i]
        self.i += 1
        return tok

    def accept(self, kind, v):
        if self.t[self.i] == (kind, v):
            self.i += 1
            return True
        return False

    def expect(self, kind, v=None):
        tok = self.next()
        if tok[0] != kind or (v is not None and tok[1] != v):
            near = " ".join(x[1] for x in self.t[self.i - 6:self.i + 3])
            raise StError(f"expected {v or kind}, got {tok[1]!r} near {near}")
        return tok[1]

    # --------------------------------------------------------- declarations
    def program_head(self) -> _Pou:
        self.expect("kw", "PROGRAM")
        pou = _Pou(self.expect("id").upper())
        while self.peek()[1] in ("VAR", "VAR_INPUT", "VAR_OUTPUT",
                                 "VAR_EXTERNAL"):
            self.var_block(pou.vars, pou)
        return pou

    def scl_head(self) -> _Pou:
        self.expect("kw", "FUNCTION_BLOCK")
        pou = _Pou(self.expect("str").strip('"').upper())
        self.expect("kw", "VERSION")
        self.expect("op", ":")
        self.expect("ver")
        while not self.accept("kw", "BEGIN"):
            self.var_block(pou.vars, pou)
        return pou

    def var_block(self, scope: dict, pou) -> None:
        kw = self.next()[1]
        if kw not in ("VAR", "VAR_INPUT", "VAR_OUTPUT", "VAR_GLOBAL",
                      "VAR_EXTERNAL") or (kw == "VAR_GLOBAL") != (pou is None):
            raise StError(f"unexpected {kw}")
        while self.peek()[1] in ("RETAIN", "PERSISTENT"):
            self.next()
        while not self.accept("kw", "END_VAR"):
            name = self.expect("id").upper()
            if self.accept("kw", "AT"):
                self.expect("addr")
            self.expect("op", ":")
            type_, namespace = self.expect("id").upper(), ""
            if self.accept("op", "."):
                type_, namespace = self.expect("id").upper(), type_
            if name in scope or (pou and name in pou.externals):
                raise StCompileError(f"duplicate declaration {name}")
            if kw == "VAR_EXTERNAL":
                pou.externals[name] = type_
            else:
                scope[name] = self.vm.new_var(type_, namespace)
                if self.accept("op", ":="):
                    var = scope[name]
                    fn, t, const = self.expr()
                    if isinstance(var, FB) or not const:
                        raise StError(f"initialiser of {name}")
                    var.v = self.coerce(fn, t, const, var.type, name)()
            self.expect("op", ";")

    # ----------------------------------------------------------- statements
    def statements(self, stop) -> list:
        out = []
        while True:
            kind, v = self.peek()
            if kind == "kw" and v in stop:
                return out
            if kind == "op" and v == ";":
                self.next()
            elif kind == "kw" and v == "IF":
                out.append(self.if_stmt())
            elif kind == ("hash" if self.vm.scl else "id"):
                out.append(self.simple())
            else:
                raise StError(f"statement starts with {v!r}")

    def if_stmt(self):
        self.expect("kw", "IF")
        arms, other = [], []
        while True:
            c = self.bool_expr()
            self.expect("kw", "THEN")
            arms.append((c, self.statements(("ELSIF", "ELSE", "END_IF"))))
            if not self.accept("kw", "ELSIF"):
                break
        if self.accept("kw", "ELSE"):
            other = self.statements(("END_IF",))
        self.expect("kw", "END_IF")
        self.expect("op", ";")

        def run():
            for c, body in arms:
                if c():
                    for s in body:
                        s()
                    return
            for s in other:
                s()
        return run

    def simple(self):
        first = self.t[self.i][1].upper()
        if first in self.vm.pous and self.t[self.i + 1][1] == "(":
            self.next()
            self.expect("op", "(")
            self.expect("op", ")")
            self.expect("op", ";")
            callee = self.vm.pous[first]

            def call_pou():
                for s in callee.body:
                    s()
            return call_pou
        name, obj = self.path()
        if isinstance(obj, FB):
            return self.fb_call(name, obj)
        self.expect("op", ":=")
        if getattr(self, "_fb_output", False):
            raise StCompileError(f"assignment to FB member {name}")
        val = self.coerce(*self.expr(), obj.type, name)
        self.expect("op", ";")

        def assign():
            obj.v = val()
        return assign

    def fb_call(self, name, fb):
        self.expect("op", "(")
        args, outs = [], []
        while not self.accept("op", ")"):
            if args:
                self.expect("op", ",")
            pin = self.expect("id").upper()
            if self.vm.scl and pin in fb.OUTPUTS:
                self.expect("op", "=>")
                name_, cell = self.path()
                if isinstance(cell, FB) or cell.type != fb.OUTPUTS[pin]:
                    raise StCompileError(f"{name}.{pin} => {name_}")
                outs.append((cell, fb.io[pin]))
                args.append((pin, None))
                continue
            if pin not in fb.INPUTS or pin in [a[0] for a in args]:
                raise StCompileError(f"{name}: bad input {pin}")
            self.expect("op", ":=")
            args.append((pin, self.coerce(*self.expr(), fb.INPUTS[pin],
                                          f"{name}.{pin}")))
        self.expect("op", ";")
        sets = [(fb.io[p], fn) for p, fn in args if fn]

        def call():
            for c, v in [(c, fn()) for c, fn in sets]:
                c.v = v
            fb.call()
            for c, out in outs:
                c.v = out.v
        return call

    def path(self):
        """name[.name[.name]] -> (text, Cell | FB)"""
        self._fb_output = False
        if self.vm.scl:
            self.expect("hash")
        name = self.expect("id")
        n, vm, obj = name.upper(), self.vm, None
        if self.pou and n in self.pou.vars:
            obj = self.pou.vars[n]
        elif n in vm.gvls:
            self.expect("op", ".")
            m = self.expect("id")
            name, obj = f"{name}.{m}", vm.gvls[n].get(m.upper())
        elif self.pou and n in self.pou.externals:
            hits = [g[n] for g in vm.gvls.values() if n in g]
            obj = hits[0] if len(hits) == 1 else None
            if obj is not None:
                have = type(obj).__name__ if isinstance(obj, FB) else obj.type
                if have != self.pou.externals[n]:
                    raise StCompileError(f"VAR_EXTERNAL type of {name}")
        if obj is None:
            if name.upper().startswith(("UNMAPPED_", "UNTRANSLATED_")):
                raise NotComparable(f"{name} is an open decision")
            raise StCompileError(f"undeclared {name}")
        if isinstance(obj, FB) and self.accept("op", "."):
            m = self.expect("id").upper()
            if m not in obj.io:
                raise StCompileError(f"{name} has no member {m}")
            name, obj, self._fb_output = f"{name}.{m}", obj.io[m], True
        return name, obj

    # ---------------------------------------------------------- expressions
    # each level returns (fn, type, is_constant); integer literals have the
    # pseudo-type "LIT" until they meet a typed operand
    def coerce(self, fn, t, const, want, where):
        if t == want:
            return fn
        if t == "LIT" and want in _RANGE:
            lo, hi = _RANGE[want]
            if not lo <= fn() <= hi:
                raise StCompileError(f"constant {fn()} does not fit {want} "
                                     f"({where})")
            return fn
        if t == "INT" and want == "DINT":
            return fn
        raise StCompileError(f"{t} used as {want} ({where})")

    def bool_expr(self):
        return self.coerce(*self.expr(), "BOOL", "condition")

    def expr(self):
        return self._logic(("OR",), lambda: self._logic(
            ("XOR",), lambda: self._logic(("AND",), self.equality)))

    def _logic(self, ops, sub):
        fn, t, const = sub()
        while self.peek()[0] == "kw" and self.peek()[1] in ops:
            op = self.next()[1]
            g, u, c2 = sub()
            if t != u or t not in ("BOOL", "WORD", "DWORD"):
                raise StCompileError(f"{t} {op} {u}")
            if t != "BOOL":
                f = {"AND": int.__and__, "OR": int.__or__,
                     "XOR": int.__xor__}[op]
                fn = (lambda a=fn, b=g, f=f: f(a(), b()))
                const = const and c2
                continue

            def run(a=fn, b=g, op=op):
                x, y = a(), b()
                return (x and y) if op == "AND" else (x or y) if op == "OR" \
                    else x != y
            fn, const = run, const and c2
        return fn, t, const

    def equality(self):
        return self._compare(("=", "<>"), lambda: self._compare(
            ("<", ">", "<=", ">="), self.additive))

    def _compare(self, ops, sub):
        fn, t, const = sub()
        while self.peek()[0] == "op" and self.peek()[1] in ops:
            op = self.next()[1]
            g, u, _ = sub()
            nums = _NUM + ("LIT",)
            if not (t == u or (t in nums and u in nums)):
                raise StCompileError(f"{t} {op} {u}")
            f = {"=": lambda x, y: x == y, "<>": lambda x, y: x != y,
                 "<": lambda x, y: x < y, ">": lambda x, y: x > y,
                 "<=": lambda x, y: x <= y, ">=": lambda x, y: x >= y}[op]
            fn = (lambda a=fn, b=g, f=f: f(a(), b()))
            t, const = "BOOL", False
        return fn, t, const

    def additive(self):
        return self._arith(("+", "-"), lambda: self._arith(
            ("*", "/", "MOD"), self.unary))

    def _arith(self, ops, sub):
        fn, t, const = sub()
        while self.peek()[1] in ops:
            op = self.next()[1]
            g, u, c2 = sub()
            res = self._common(fn, t, g, u, op)
            if res in _BITS:
                raise StCompileError(f"{t} {op} {u}")

            def run(a=fn, b=g, op=op, res=res):
                x, y = a(), b()
                if op == "+":
                    r = x + y
                elif op == "-":
                    r = x - y
                elif op == "*":
                    r = x * y
                else:
                    if y == 0:
                        raise StError("division by zero")
                    q = abs(x) // abs(y) * (1 if (x < 0) == (y < 0) else -1)
                    r = q if op == "/" else x - q * y
                return r if res in ("LIT", "TIME") else wrap(r, res)
            fn, t, const = run, res, const and c2
        return fn, t, const

    @staticmethod
    def _common(a, t, b, u, op):
        if t == u and t in _NUM + ("LIT",):
            return t
        if (t, op) == ("TIME", "*") and u in _NUM:   # MUL_TIME, IEC 61131-3
            return "TIME"
        for lit, other in ((a if t == "LIT" else None, u),
                           (b if u == "LIT" else None, t)):
            if lit is not None and other in _RANGE:
                lo, hi = _RANGE[other]
                return other if lo <= lit() <= hi else "DINT"
        if {t, u} == {"INT", "DINT"}:
            return "DINT"
        raise StCompileError(f"{t} {op} {u}")

    def unary(self):
        if self.accept("kw", "NOT"):
            if self.peek() == ("kw", "NOT"):
                # unary_expression ::= [unary_operator] primary_expression
                raise StCompileError("NOT NOT is outside the IEC grammar")
            fn, t, const = self.primary()
            if t != "BOOL":
                raise StCompileError(f"NOT {t}")
            return (lambda: not fn()), "BOOL", const
        if self.accept("op", "-"):
            fn, t, const = self.primary()
            if t not in _NUM + ("LIT",):
                raise StCompileError(f"- {t}")
            return (lambda: -fn() if t == "LIT" else wrap(-fn(), t)), t, const
        return self.primary()

    def primary(self):
        kind, v = self.peek()
        if kind == "op" and v == "(":
            self.next()
            e = self.expr()
            self.expect("op", ")")
            return e
        if kind == "kw" and v in ("TRUE", "FALSE"):
            self.next()
            b = v == "TRUE"
            return (lambda: b), "BOOL", True
        if kind in ("num", "hex"):
            self.next()
            n = int(v[3:].replace("_", ""), 16) if kind == "hex" else int(v)
            return (lambda: n), "LIT", True
        if kind == "typed":
            self.next()
            type_, digits = v.split("#", 1)
            n = int(digits[3:], 16) if digits.startswith("16#") \
                else int(digits)
            self.coerce(lambda: n, "LIT", True, type_, v)
            return (lambda: n), type_, True
        if kind == "time":
            self.next()
            ms = int(v.split("#")[1][:-2])
            return (lambda: ms), "TIME", True
        if kind == "id" and v.upper() in ("SHL", "SHR"):
            return self.shift(self.next()[1].upper())
        if kind in ("id", "hash"):
            if v.upper() in _CONV:
                src, dst = _CONV[self.next()[1].upper()]
                self.expect("op", "(")
                fn = self.coerce(*self.expr(), src, v)
                self.expect("op", ")")
                if dst == "TIME":
                    return fn, dst, False
                if src == "INT" and dst == "DWORD" and self.vm.scl:
                    return (lambda: fn() & 0xFFFF), dst, False
                return (lambda: wrap(fn(), dst)), dst, False
            owner = self.pou and self.pou.vars.get(
                self.t[self.i + 1][1].upper())
            name, obj = self.path()
            if isinstance(owner, S7Ton) and obj is not owner:
                return (lambda: (owner.access(), obj.v)[1]), obj.type, False
            if isinstance(obj, FB):
                raise StCompileError(f"FB instance {name} used as a value")
            return (lambda: obj.v), obj.type, False
        raise StError(f"expression starts with {v!r}")

    def shift(self, op: str):
        """SHL(x, n) in ST, SHL(IN := x, N := n) in SCL."""
        self.expect("op", "(")

        def arg(name):
            if self.vm.scl:
                if self.expect("id").upper() != name:
                    raise StCompileError(f"{op} without {name}")
                self.expect("op", ":=")
            return self.expr()
        fn, t, _ = arg("IN")
        if t not in _BITS:
            raise StCompileError(f"{op} on {t}")
        self.expect("op", ",")
        count = self.coerce(*arg("N"), "INT", op)
        self.expect("op", ")")
        mask = (1 << _BITS[t]) - 1
        if op == "SHL":
            return (lambda: (fn() << count()) & mask), t, False
        return (lambda: fn() >> count()), t, False
