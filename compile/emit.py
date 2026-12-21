"""From the checking tree (shared/tree.py) to Rattle source. A pre-study: a small, stated subset, and a refusal
(`Refused`, with the reason) for everything else. Nothing is guessed: a node that has no rule here is never printed.

The subset
  values      integers of ONE width, booleans, and lists of integers that are parameters (a Rattle slice)
  expressions Const, Name, Op (add sub mul bitand bitor bitxor truncdiv truncmod floordiv floormod), Un (neg not),
              Cmp (eq ne lt le gt ge), Logic over booleans, Choose, Item, Prim (len min max truth), Wrap, Fits, Call
  statements  Assign (a name, or xs[i]), Aug, If, While, For (over range(..) or over a list parameter), Return, Do,
              Break, Continue
  refused     shifts, pow, true division, text, maps, sets, tuples, new lists, slices, attributes, methods, closures,
              exceptions, generators, Unknown, a loop's else, a function that may reach its end without a return

The rule for integers is one rule for every language (`Target`):
  Wrap(W, signed, op)   the wrapping method (`wrapping_add` ..): the value the tree says, at every input
  an Op that is bare    the operator itself. In the Rust dialect (`#![dialect(Rust)]`) it traps where the unbounded
                        result leaves the width; in plain Rattle it is a proof goal. So the emitted program is exact
                        or stops: it never goes on with another value than the tree's
  Fits(bits, signed, e) e, and a check that it lies in the range (left out where the range is the whole width)
W is 32 for Java, Kotlin and C, 64 for Go. For Python (unbounded integers) W is 64 and every Op is bare: the program
is Python's as long as no intermediate value leaves 64 bits, and traps where one does (`Target.note`).

An index is `xs[i as usize]`: a negative i becomes a huge index and fails the same bounds check. Python's index from
the end is the helper `py_index`.

Two modes. "run": the Rust dialect, where a failed obligation is a panic (SIGILL, with a message that names the
kind). "prove": plain Rattle, where every operator is a goal for rattle-prove, and `requires` clauses can be given.
"""
import dataclasses
from shared import tree as T


class Refused(Exception):
    """The function is outside the subset: the reason."""


@dataclasses.dataclass(frozen=True)
class Target:
    bits: int
    index: str                # from_start | from_end
    unbounded: bool           # the source language's integers are unbounded: every trap on overflow is ours
    note: str

    @property
    def ty(self):
        return f"i{self.bits}"

    @property
    def lo(self):
        return -(1 << (self.bits - 1))

    @property
    def hi(self):
        return (1 << (self.bits - 1)) - 1


WIDTHS = {"java": 32, "kotlin": 32, "c": 32, "go": 64}
KEYWORDS = set("as break const continue crate dyn else enum extern false fn for if impl in let loop match mod move mut pub "
               "ref return self static struct super trait true type unsafe use where while async await box final ghost "
               "macro override priv try typeof unsized virtual yield result requires ensures main".split())


def target(language):
    if language.ints == "unbounded":
        return Target(64, language.index, True, "unbounded integers as i64: exact while every value stays in 64 bits, a trap otherwise")
    if language.name not in WIDTHS:
        raise Refused(f"no width is known for the language {language.name}")
    return Target(WIDTHS[language.name], language.index, False, f"{WIDTHS[language.name]}-bit integers, as the adapter's Wrap and Fits nodes say")


def short(name):
    return name.split(".")[-1]


def ident(name):
    name = short(name)
    return name + "_" if name in KEYWORDS else name


def prelude(t, mode):
    """The helpers that emitted code may call. In prove mode none: a helper would need a contract of its own."""
    if mode != "run":
        return ""
    ty = t.ty
    return f"""
fn wfloordiv(a: {ty}, b: {ty}) -> {ty} {{
    let q = a.wrapping_div(b);
    let r = a.wrapping_rem(b);
    if r != 0 && ((r < 0) != (b < 0)) {{ q.wrapping_sub(1) }} else {{ q }}
}}
fn cfloordiv(a: {ty}, b: {ty}) -> {ty} {{
    let q = a / b;
    let r = a.wrapping_rem(b);
    if r != 0 && ((r < 0) != (b < 0)) {{ q - 1 }} else {{ q }}
}}
fn floormod(a: {ty}, b: {ty}) -> {ty} {{
    let r = a.wrapping_rem(b);
    if r != 0 && ((r < 0) != (b < 0)) {{ r + b }} else {{ r }}
}}
fn fits_index(v: {ty}, lo: {ty}, hi: {ty}) -> {ty} {{
    if v < lo || v > hi {{ panic!("obligation index: outside the range"); }}
    v
}}
fn fits_shift(v: {ty}, lo: {ty}, hi: {ty}) -> {ty} {{
    if v < lo || v > hi {{ panic!("obligation shift: outside the range"); }}
    v
}}
fn fits_overflow(v: {ty}, lo: {ty}, hi: {ty}) -> {ty} {{
    if v < lo || v > hi {{ panic!("obligation overflow: outside the range"); }}
    v
}}
fn py_index(i: {ty}, n: usize) -> usize {{
    if i < 0 {{ (i + (n as {ty})) as usize }} else {{ i as usize }}
}}
"""


class Emit:
    """One function. `units`: {short name: T.Function} of what a Call may name."""

    def __init__(self, f, language, units=None, mode="run", requires=()):
        self.f, self.lang, self.t, self.mode = f, language, target(language), mode
        self.units, self.requires = units or {}, tuple(requires)
        self.kinds, self.fresh, self.entry = {}, 0, []
        self.params = [p[0] for p in f.params]
        self.stored_lists, self.assigned = set(), set()
        if f.generator:
            raise Refused("a generator")
        for name, kind, how in f.params:
            if how != "plain":
                raise Refused("a star parameter")
        self.infer()

    # ---- kinds: int, bool, list. The tree has no types, so they are read from how a name is used
    def infer(self):
        f = self.f
        lists = set()
        for n in T.walk(f.body):
            if isinstance(n, T.Item) and isinstance(n.seq, T.Name):
                lists.add(n.seq.id)
            if isinstance(n, T.For) and isinstance(n.seq, T.Name):
                lists.add(n.seq.id)
            if isinstance(n, T.Prim) and n.op in ("len", "truth") and len(n.args) == 1 and isinstance(n.args[0], T.Name) and n.op == "len":
                lists.add(n.args[0].id)
            if isinstance(n, T.Assign):
                for tg in n.targets:
                    if isinstance(tg, T.Item) and isinstance(tg.seq, T.Name):
                        self.stored_lists.add(tg.seq.id)
                    elif isinstance(tg, T.Name):
                        self.assigned.add(tg.id)
                    elif not isinstance(tg, T.Item):
                        raise Refused(f"a store to a {type(tg).__name__}")
            if isinstance(n, T.Aug):
                if isinstance(n.target, T.Name):
                    self.assigned.add(n.target.id)
                elif isinstance(n.target, T.Item) and isinstance(n.target.seq, T.Name):
                    self.stored_lists.add(n.target.seq.id)
                else:
                    raise Refused(f"an augmented store to a {type(n.target).__name__}")
            if isinstance(n, T.For):
                if not isinstance(n.target, T.Name):
                    raise Refused("a loop target that is no name")
                self.assigned.add(n.target.id)
        for name, kind, how in f.params:
            if kind in ("int", "bool", "list"):
                self.kinds[name] = kind
            elif kind is None:
                self.kinds[name] = "list" if name in lists else "int"
            else:
                raise Refused(f"a parameter of kind {kind}")
        for name in lists:
            if self.kinds.get(name) != "list":
                raise Refused(f"{name} is used as a list and is no list parameter")
        self.locals = {}
        self.scan(f.body)
        self.ret = None
        for n in T.walk(f.body):
            if isinstance(n, T.Return):
                if n.e is None:
                    raise Refused("a return without a value")
                k = self.kind(n.e)
                if self.ret not in (None, k):
                    raise Refused("returns of two kinds")
                self.ret = k
        if self.ret is None:
            raise Refused("no return")
        if self.ret == "list":
            raise Refused("a list is returned")
        if not self.ends(f.body):
            raise Refused("the function may reach its end without a return")

    def scan(self, body):
        for s in body:
            if isinstance(s, T.Assign):
                for tg in s.targets:
                    if isinstance(tg, T.Name):
                        self.bind(tg.id, self.kind(s.e))
            elif isinstance(s, T.Aug) and isinstance(s.target, T.Name):
                self.bind(s.target.id, "int")
            elif isinstance(s, T.For):
                self.bind(s.target.id, "int")
                self.scan(s.body)
            elif isinstance(s, T.While):
                self.scan(s.body)
            elif isinstance(s, T.If):
                self.scan(s.then)
                self.scan(s.orelse)

    def bind(self, name, kind):
        if kind == "list":
            raise Refused(f"{name}: a list in a local variable")
        old = self.kinds.get(name)
        if old not in (None, kind):
            raise Refused(f"{name} is a {old} and a {kind}")
        self.kinds[name] = kind
        if name not in self.params:
            self.locals[name] = kind

    def kind(self, e):
        if isinstance(e, T.Const):
            if isinstance(e.v, bool):
                return "bool"
            if isinstance(e.v, int):
                return "int"
            raise Refused(f"a constant {type(e.v).__name__}")
        if isinstance(e, T.Name):
            if e.id not in self.kinds:
                raise Refused(f"{e.id} is read before any store, or is no local")
            return self.kinds[e.id]
        if isinstance(e, T.Cmp) or (isinstance(e, T.Un) and e.op == "not") or (isinstance(e, T.Prim) and e.op == "truth"):
            return "bool"
        if isinstance(e, T.Logic):
            ks = {self.kind(x) for x in e.items}
            if ks != {"bool"}:
                raise Refused("and/or whose value is an operand that is no boolean")
            return "bool"
        if isinstance(e, T.Choose):
            a, b = self.kind(e.a), self.kind(e.b)
            if a != b:
                raise Refused("a choice between two kinds")
            return a
        if isinstance(e, (T.Wrap, T.Fits)):
            return self.kind(e.e)
        if isinstance(e, T.Call):
            callee = self.units.get(short(e.fn))
            if callee is None:
                raise Refused(f"a call of {e.fn}, which is not among the units")
            return Emit(callee, self.lang, {}, self.mode).ret if not any(isinstance(n, T.Call) for n in T.walk(callee.body)) else "int"
        return "int"

    def ends(self, body):
        """Does every path through these statements end in a return? Syntactic, and so conservative."""
        if not body:
            return False
        s = body[-1]
        if isinstance(s, T.Return):
            return True
        if isinstance(s, T.If):
            return self.ends(s.then) and self.ends(s.orelse)
        return False

    # ---- expressions
    def lit(self, v):
        t = self.t
        if not t.lo <= v <= t.hi:
            raise Refused(f"the constant {v} is outside {t.bits} bits")
        if v == t.lo:
            return f"({v + 1}{t.ty} - 1)"           # the literal of the least value is its own case in a parser
        return f"{v}{t.ty}" if v >= 0 else f"({v}{t.ty})"

    def need(self, e, kind):
        k = self.kind(e)
        if k != kind:
            raise Refused(f"a {k} where a {kind} is needed")
        return self.ex(e)

    def ex(self, e):
        t = self.t
        if isinstance(e, T.Const):
            if isinstance(e.v, bool):
                return "true" if e.v else "false"
            if isinstance(e.v, int):
                return self.lit(e.v)
            raise Refused(f"a constant {type(e.v).__name__}")
        if isinstance(e, T.Name):
            if e.where != "local":
                raise Refused(f"the {e.where} name {e.id}")
            self.kind(e)
            return ident(e.id)
        if isinstance(e, T.Wrap):
            if (e.bits, e.signed) != (t.bits, True) or t.unbounded:
                raise Refused(f"a wrap to {e.bits} bits, {'signed' if e.signed else 'unsigned'}: the target has i{t.bits}")
            return self.wrapped(e.e)
        if isinstance(e, T.Fits):
            lo, hi = (-(1 << (e.bits - 1)), (1 << (e.bits - 1)) - 1) if e.signed else (0, (1 << e.bits) - 1)
            inner = self.need(e.e, "int")
            if lo <= t.lo and hi >= t.hi:
                return inner                       # the whole width: the bare operator is the check
            if self.mode != "run":
                raise Refused("a Fits narrower than the width, in prove mode")
            if e.kind not in ("index", "shift", "overflow"):
                raise Refused(f"a Fits of kind {e.kind}")
            return f"fits_{e.kind}({inner}, {self.lit(max(lo, t.lo))}, {self.lit(min(hi, t.hi))})"
        if isinstance(e, T.Op):
            return self.op(e)
        if isinstance(e, T.Un):
            if e.op == "not":
                if self.kind(e.e) == "int":
                    return f"({self.ex(e.e)} == {self.lit(0)})"
                return f"(!{self.need(e.e, 'bool')})"
            if e.op == "neg":
                if isinstance(e.e, T.Const) and isinstance(e.e.v, int) and not isinstance(e.e.v, bool):
                    return self.lit(-e.e.v)
                return f"(-{self.need(e.e, 'int')})"
            if e.op == "pos":
                return self.need(e.e, "int")
            raise Refused(f"the operator {e.op}")
        if isinstance(e, T.Cmp):
            ops = {"eq": "==", "ne": "!=", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}
            items = [e.first, *e.rest]
            if len(items) > 2 and not all(isinstance(x, (T.Name, T.Const)) for x in items[1:-1]):
                raise Refused("a comparison chain whose middle operand is evaluated once")
            links = []
            for op, l, r in zip(e.ops, items, items[1:]):
                if op not in ops:
                    raise Refused(f"the comparison {op}")
                kl, kr = self.kind(l), self.kind(r)
                if kl != kr or kl == "list" or (kl == "bool" and op not in ("eq", "ne")):
                    raise Refused(f"a comparison of a {kl} with a {kr}")
                links.append(f"({self.ex(l)} {ops[op]} {self.ex(r)})")
            return links[0] if len(links) == 1 else "(" + " && ".join(links) + ")"
        if isinstance(e, T.Logic):
            self.kind(e)
            return "(" + {"and_value": " && ", "or_value": " || "}[e.op].join(self.ex(x) for x in e.items) + ")"
        if isinstance(e, T.Choose):
            self.kind(e)
            return f"(if {self.cond(e.c)} {{ {self.ex(e.a)} }} else {{ {self.ex(e.b)} }})"
        if isinstance(e, T.Item):
            return f"{self.seq(e.seq)}[{self.index(e)}]"
        if isinstance(e, T.Prim):
            if e.op == "len" and len(e.args) == 1:
                return f"({self.seq(e.args[0])}.len() as {t.ty})"
            if e.op in ("min", "max") and len(e.args) == 2:
                return f"{self.atom(e.args[0])}.{e.op}({self.need(e.args[1], 'int')})"
            if e.op == "truth" and len(e.args) == 1:
                return self.cond(e.args[0])
            raise Refused(f"the primitive {e.op} with {len(e.args)} arguments")
        if isinstance(e, T.Call):
            callee = self.units.get(short(e.fn))
            if callee is None or len(callee.params) != len(e.reads):
                raise Refused(f"a call of {e.fn}, which is not among the units")
            sub = Emit(callee, self.lang, {}, self.mode) if not any(isinstance(n, T.Call) for n in T.walk(callee.body)) else None
            args = []
            for (name, _, _), a in zip(callee.params, e.reads):
                if self.kind(a) == "list":
                    if not isinstance(a, T.Name):
                        raise Refused("a list argument that is no name")
                    mut = sub is None or name in sub.stored_lists
                    if mut and a.id not in self.stored_lists:
                        self.stored_lists.add(a.id)
                    args.append(("&mut *" if mut else "&*") + ident(a.id))
                else:
                    args.append(self.ex(a))
            return f"{ident(e.fn)}({', '.join(args)})"
        raise Refused(f"the node {type(e).__name__}" + (f": {e.why}" if isinstance(e, T.Unknown) else ""))

    def atom(self, e):
        s = self.need(e, "int")
        return s if s.replace("_", "a").isalnum() or s.startswith("(") else f"({s})"

    def seq(self, e):
        if not isinstance(e, T.Name) or self.kinds.get(e.id) != "list":
            raise Refused("a sequence that is no list parameter")
        return ident(e.id)

    def index(self, e):
        i = self.need(e.i, "int")
        if self.t.index == "from_end":
            if self.mode != "run":
                raise Refused("an index from the end, in prove mode")
            return f"py_index({i}, {self.seq(e.seq)}.len())"
        return f"({i}) as usize"

    def cond(self, e):
        k = self.kind(e)
        if k == "bool":
            return self.ex(e)
        if k == "int":
            return f"({self.ex(e)} != {self.lit(0)})"
        return f"({self.seq(e)}.len() != 0)"

    def wrapped(self, e):
        """An operation inside a Wrap of the target's own width."""
        if isinstance(e, T.Op) and e.op in ("add", "sub", "mul", "truncdiv"):
            m = {"add": "wrapping_add", "sub": "wrapping_sub", "mul": "wrapping_mul", "truncdiv": "wrapping_div"}[e.op]
            return f"{self.atom(e.l)}.{m}({self.need(e.r, 'int')})"
        if isinstance(e, T.Op) and e.op == "floordiv":
            if self.mode != "run":
                raise Refused("floor division, in prove mode")
            return f"wfloordiv({self.need(e.l, 'int')}, {self.need(e.r, 'int')})"
        if isinstance(e, T.Un) and e.op == "neg":
            return f"{self.atom(e.e)}.wrapping_neg()"
        if isinstance(e, (T.Name, T.Const, T.Item, T.Call)) or (isinstance(e, T.Op) and e.op in ("bitand", "bitor", "bitxor", "truncmod", "floormod")):
            return self.ex(e)                      # already in the width
        raise Refused(f"a wrap around {type(e).__name__}" + (f" {e.op}" if hasattr(e, "op") else ""))

    def op(self, e):
        l, r = self.need(e.l, "int"), self.need(e.r, "int")
        if e.op in ("add", "sub", "mul", "bitand", "bitor", "bitxor"):
            sign = {"add": "+", "sub": "-", "mul": "*", "bitand": "&", "bitor": "|", "bitxor": "^"}[e.op]
            return f"({l} {sign} {r})"
        if e.op == "truncdiv":
            return f"({l} / {r})"
        if e.op == "truncmod":                     # the remainder of MIN by -1 is 0 and fits; Rattle's `%` asks for the quotient to fit
            return f"({l} % {r})" if self.mode != "run" else f"{self.atom(e.l)}.wrapping_rem({r})"
        if self.mode != "run":
            raise Refused(f"{e.op}, in prove mode")
        if e.op == "floordiv":
            return f"cfloordiv({l}, {r})"
        if e.op == "floormod":
            return f"floormod({l}, {r})"
        raise Refused(f"the operator {e.op}")

    # ---- statements
    def new(self, stem):
        self.fresh += 1
        return f"{stem}_{self.fresh}"

    def block(self, body, depth):
        out = []
        for s in body:
            out += self.stmt(s, depth)
        return out

    def stmt(self, s, depth):
        pad, t = "    " * depth, self.t
        if isinstance(s, T.Assign):
            if len(s.targets) != 1:
                raise Refused("a store to several targets")
            tg = s.targets[0]
            if isinstance(tg, T.Name):
                return [f"{pad}{ident(tg.id)} = {self.need(s.e, self.kinds[tg.id])};"]
            v = self.new("v")                       # the value first, then the index: the order of the JVM and of Python
            return [f"{pad}let {v}: {t.ty} = {self.need(s.e, 'int')};", f"{pad}{self.seq(tg.seq)}[{self.index(tg)}] = {v};"]
        if isinstance(s, T.Aug):
            if not isinstance(s.target, T.Name):
                raise Refused("an augmented store to an item")
            return [f"{pad}{ident(s.target.id)} = {self.op(T.Op(s.op, s.target, s.e))};"]
        if isinstance(s, T.If):
            out = [f"{pad}if {self.cond(s.c)} {{", *self.block(s.then, depth + 1)]
            if s.orelse:
                out += [f"{pad}}} else {{", *self.block(s.orelse, depth + 1)]
            return out + [f"{pad}}}"]
        if isinstance(s, T.While):
            if s.orelse:
                raise Refused("a loop with an else")
            return [f"{pad}while {self.cond(s.c)} {{", *self.block(s.body, depth + 1), f"{pad}}}"]
        if isinstance(s, T.For):
            if s.orelse:
                raise Refused("a loop with an else")
            x = ident(s.target.id)
            if isinstance(s.seq, T.Prim) and s.seq.op == "range" and len(s.seq.args) in (1, 2):
                lo = self.lit(0) if len(s.seq.args) == 1 else self.need(s.seq.args[0], "int")
                hi = self.need(s.seq.args[-1], "int")
                it, end = self.new("it"), self.new("end")
                # the bounds are evaluated once, the variable keeps its last value, and the step cannot overflow: it < end
                return [f"{pad}let mut {it}: {t.ty} = {lo};", f"{pad}let {end}: {t.ty} = {hi};", f"{pad}while {it} < {end} {{",
                        f"{pad}    {x} = {it};", f"{pad}    {it} = {it} + 1;", *self.block(s.body, depth + 1), f"{pad}}}"]
            if isinstance(s.seq, T.Name):
                xs, k = self.seq(s.seq), self.new("k")
                if s.seq.id in self.stored_lists:
                    raise Refused("a loop over a list that the function stores to")
                return [f"{pad}let mut {k}: usize = 0;", f"{pad}while {k} < {xs}.len() {{", f"{pad}    {x} = {xs}[{k}];",
                        f"{pad}    {k} = {k} + 1;", *self.block(s.body, depth + 1), f"{pad}}}"]
            raise Refused("a loop over something that is no range and no list parameter")
        if isinstance(s, T.Return):
            return [f"{pad}return {self.need(s.e, self.ret)};"]
        if isinstance(s, T.Do):
            if self.mode != "run" and isinstance(s.e, T.Fits):
                names = {n.id for n in T.walk(s.e) if isinstance(n, T.Name)}
                if depth != 1 or not names <= set(self.params) - self.assigned:
                    raise Refused("a Fits statement that is not about the arguments alone, in prove mode")
                self.entry.append(s.e)              # the caller of text() must give a `requires` that covers it
                return [f"{pad}// an obligation ({s.e.kind}) on the arguments alone: a `requires` of this function"]
            return [f"{pad}let _ = {self.ex(s.e)};"]
        if isinstance(s, T.Break):
            return [f"{pad}break;"]
        if isinstance(s, T.Continue):
            return [f"{pad}continue;"]
        raise Refused(f"the statement {type(s).__name__}")

    def signature(self):
        t = self.t
        ps = []
        for name in self.params:
            k = self.kinds[name]
            ps.append(f"{ident(name)}: " + ({"int": t.ty, "bool": "bool"}[k] if k != "list" else
                                            ("&mut " if name in self.stored_lists else "&") + f"[{t.ty}]"))
        return f"fn {ident(self.f.name)}({', '.join(ps)}) -> {t.ty if self.ret == 'int' else 'bool'}"

    def text(self):
        t = self.t
        body = self.block(self.f.body, 1)          # first: it may find that a list is stored to through a call
        head = [f"    let mut {ident(n)}: {t.ty if self.kinds[n] == 'int' else 'bool'} = {ident(n)};"
                for n in self.params if n in self.assigned and self.kinds[n] != "list"]
        head += [f"    let mut {ident(n)}: {t.ty if k == 'int' else 'bool'} = {self.lit(0) if k == 'int' else 'false'};"
                 for n, k in self.locals.items()]
        clauses = [f"    requires {{ {r} }}" for r in self.requires]
        return "\n".join([self.signature(), *clauses, "{", *head, *body, "}"]) + "\n"


def function(f, language, units=None, mode="run", requires=()):
    """The Rattle text of one function, or Refused."""
    return Emit(f, language, units, mode, requires).text()


def module(functions, language, mode="run", extra="", requires=None):
    """(text, {name: why}, {name: Emit}) of a crate root with these functions (a {short name: T.Function}), the
    helpers and `extra`. A function that calls a refused one is refused too."""
    t = target(language)
    functions = dict(functions)
    refused = {}
    while True:
        out, done = [], {}
        for name, f in functions.items():
            try:
                e = Emit(f, language, functions, mode, (requires or {}).get(name, ()))
                out.append(e.text())
                done[name] = e
            except Refused as r:
                refused[name] = str(r)
        if not set(refused) & set(functions):
            break
        functions = {n: f for n, f in functions.items() if n not in refused}
    head = "#![dialect(Rust)]\n" if mode == "run" else ""
    return head + f"// Emitted by compile/emit.py from the checking tree of {language.name} {language.version}. {t.note}.\n" \
        + prelude(t, mode) + "\n" + "\n".join(out) + "\n" + extra, refused, done
