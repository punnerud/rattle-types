"""forward: Python source -> (core AST, residual), or Reject with a place. And putback, the checked inverse."""
import ast
import io
import keyword
import re
import tokenize
from . import core as C
from .check import FuncCheck, Sigs, check, check_name, typeof
from .core import NoFit, Reject
from .layout import Layout, bytes_style, inverse, number_style, number_text

INT_BIN = {ast.Sub: "sub", ast.FloorDiv: "floordiv", ast.Mod: "floormod", ast.Pow: "pow",
           ast.LShift: "shl", ast.RShift: "ashr", ast.BitAnd: "bitand", ast.BitOr: "bitor", ast.BitXor: "bitxor"}
CMP = {ast.Eq: "eq", ast.NotEq: "ne", ast.Lt: "lt", ast.LtE: "le", ast.Gt: "gt", ast.GtE: "ge"}
TRIVIA = re.compile(r"(?:[ \t\f]|\r?\n|\\\r?\n|;|#[^\r\n]*)*\Z")
WHY = {  # constructs that deserve more than their name
    ast.Div: "/ gives a float; write // for floor division", ast.Is: "`is` compares identities",
    ast.IsNot: "`is not` compares identities", ast.In: "`in` is outside the subset",
    ast.NotIn: "`not in` is outside the subset", ast.UAdd: "unary + is outside the subset",
    ast.MatMult: "@ is outside the subset", ast.Try: "try: errors cannot be caught in the subset",
    ast.Assert: "assert vanishes under python -O; write if .. : raise",
    ast.Tuple: "tuples are outside the subset", ast.Global: "global state is outside the subset",
    ast.Nonlocal: "nonlocal state is outside the subset",
    ast.Delete: "del is outside the subset", ast.Yield: "generators are outside the subset"}


class Tokens:
    """The tokens that matter, and by subtraction the gaps between them."""

    def __init__(self, text):
        self.lines = text.split("\n")
        starts = [0]
        for ln in self.lines:
            starts.append(starts[-1] + len(ln) + 1)
        skip = {tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER}
        self.toks, self.at, self.until = [], {}, {}
        for t in tokenize.generate_tokens(io.StringIO(text, newline="").readline):
            if t.type in skip or t.string == ";":
                continue
            a, b = starts[t.start[0] - 1] + t.start[1], starts[t.end[0] - 1] + t.end[1]
            self.at[t.start], self.until[t.end] = len(self.toks), len(self.toks)
            self.toks.append((text[a:b], a, b, t.start, t.type))
        self.match, stack = {}, []
        for i, t in enumerate(self.toks):
            if t[4] == tokenize.OP and t[0] in "([{":
                stack.append(i)
            elif t[4] == tokenize.OP and t[0] in ")]}":
                self.match[stack.pop()] = i

    def pos(self, line, col):
        """ast counts columns in UTF-8 bytes, tokenize in characters."""
        return line, len(self.lines[line - 1].encode()[:col].decode())

    def span(self, n):
        return self.at[self.pos(n.lineno, n.col_offset)], self.until[self.pos(n.end_lineno, n.end_col_offset)]

    def parens(self, n):
        """How many pairs of grouping parentheses stand around this node. A call's own pair is not one."""
        i, j = self.span(n)
        k = 0
        while i - k > 0 and self.match.get(i - k - 1) == j + k + 1 and self.toks[i - k - 1][0] == "(":
            if i - k > 1:
                before = self.toks[i - k - 2]
                if before[0] in (")", "]") or before[4] == tokenize.NAME and not keyword.iskeyword(before[0]):
                    break
            k += 1
        return k


class Translate:
    def __init__(self, text, tree):
        self.t, self.tree = Tokens(text), tree
        self.style, self.raw, self.loc = {}, {}, {}

    def no(self, n, msg=None):
        loc = self.t.pos(n.lineno, n.col_offset) if hasattr(n, "lineno") else None
        raise Reject(msg or WHY.get(type(n)) or f"{type(n).__name__} is outside the subset", loc=loc)

    def mark(self, p, **kw):
        self.style.setdefault(p, {}).update(kw)

    def here(self, p, n):
        self.loc[p] = self.t.pos(n.lineno, n.col_offset)

    # ---- the module and its functions
    def module(self):
        body = self.doc(self.tree.body, "")
        if not body:
            raise Reject("no function in this file", loc=(1, 0))
        for n in body:
            if isinstance(n, ast.AsyncFunctionDef):
                self.no(n, "async functions are outside the subset")
            if not isinstance(n, ast.FunctionDef):
                self.no(n, f"only function definitions may stand at the top level, not {type(n).__name__}")
        heads = [self.signature(n, str(i)) for i, n in enumerate(body)]
        self.sigs = Sigs([(name, [t for _, t in ps], ret) for name, ps, ret in heads])
        funcs = []
        for i, (n, (name, ps, ret)) in enumerate(zip(body, heads)):
            self.env, self.ret = dict(ps), ret
            funcs.append(C.Func(name, ps, ret, self.block(self.doc(n.body, str(i)), str(i))))
        return C.Module(tuple(funcs))

    def doc(self, body, p):
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                and isinstance(body[0].value.value, str):
            i, j = self.t.span(body[0].value)
            if i != j or self.t.parens(body[0].value):
                self.no(body[0], "a docstring must be one string literal")
            self.mark(p, doc=self.t.toks[i][0])
            if len(body) == 1:
                self.no(body[0], "nothing but a docstring")
            return body[1:]
        return body

    def signature(self, n, p):
        self.here(p, n)
        a = n.args
        if n.decorator_list:
            self.no(n.decorator_list[0], "decorators are outside the subset")
        if getattr(n, "type_params", None):
            self.no(n, "type parameters are outside the subset")
        if a.vararg or a.kwarg or a.kwonlyargs or a.posonlyargs or a.defaults:
            self.no(n, "only plain positional parameters without defaults are in the subset")
        ps = []
        for x in a.args:
            if x.annotation is None:
                self.no(x, f"parameter {x.arg!r} needs a type annotation")
            ps.append((x.arg, self.type(x.annotation)))
        if n.returns is None:
            self.no(n, f"function {n.name!r} needs a return type annotation")
        i, _ = self.t.span(n)
        close = self.t.match[i + 2] if i + 2 in self.t.match else self.no(n)
        if self.t.toks[close - 1][0] == ",":
            self.mark(p, tc=1)
        return n.name, tuple(ps), self.type(n.returns)

    def type(self, n):
        s = ast.unparse(n)
        if s not in C.TYPES:
            self.no(n, f"type {s} is outside the subset ({', '.join(C.TYPES)})")
        return s

    # ---- statements
    def block(self, body, p):
        return tuple(self.stmt(s, f"{p}.{i}") for i, s in enumerate(body))

    def bind(self, name, ty, n):
        try:
            check_name(name, None, self.sigs.by)
        except Reject as x:
            self.no(n, x.msg)
        if self.env.setdefault(name, ty) != ty:
            self.no(n, f"{name!r} is {self.env[name]} elsewhere and {ty} here; a variable has one type")

    def typ(self, e, p):
        return typeof(e, self.env, self.sigs, p)

    def stmt(self, n, p):
        self.here(p, n)
        match n:
            case ast.Assign(targets=[ast.Name(id=name) as t], value=v):
                if self.t.parens(t):
                    self.no(t, "a parenthesized assignment target is outside the subset")
                e = self.expr(v, p + ".v", self.env.get(name))
                self.bind(name, self.typ(e, p + ".v"), n)
                return C.Assign(name, e)
            case ast.AnnAssign(target=ast.Name(id=name), annotation=a, value=v, simple=1) if v:
                ty = self.type(a)
                e = self.expr(v, p + ".v", ty)
                got = self.typ(e, p + ".v")
                if got != ty:
                    self.no(n, f"annotated as {ty}, but the value is {got}")
                self.bind(name, ty, n)
                self.mark(p, ann=1)
                return C.Assign(name, e)
            case ast.AugAssign(target=ast.Name(id=name), op=op, value=v):
                old = C.Var(name)
                return C.Assign(name, self.aug(n, op, old, v, p))
            case ast.Assign(targets=[ast.Subscript(value=ast.Name(id=name) as t, slice=i) as sub], value=v) \
                    if not isinstance(i, ast.Slice):
                self.plain(sub, t)
                e = self.expr(v, p + ".v", self.item(name))
                return C.SetIndex(name, self.expr(i, p + ".i"), e)
            case ast.AugAssign(target=ast.Subscript(value=ast.Name(id=name) as t, slice=i) as sub, op=op, value=v) \
                    if not isinstance(i, ast.Slice):
                self.plain(sub, t)
                ix = self.expr(i, p + ".i")
                return C.SetIndex(name, ix, self.aug(n, op, C.Index(C.Var(name), ix), v, p))
            case ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Name(id=name) as t, attr="append"),
                                         args=[x], keywords=[]) as call):
                if self.t.parens(call) or self.t.parens(t):
                    self.no(n, "parentheses around this statement are outside the subset")
                self.comma(call, p)
                return C.Append(name, self.expr(x, p + ".v", self.item(name)))
            case ast.If(test=c, body=a, orelse=b):
                cond = self.cond(c, p + ".c")
                then = self.block(a, p + ".t")
                if len(b) == 1 and isinstance(b[0], ast.If) and self.t.toks[self.t.span(b[0])[0]][0] == "elif":
                    self.mark(p + ".f.0", elif_=1)
                    self.style[p + ".f.0"]["elif"] = self.style[p + ".f.0"].pop("elif_")
                return C.If(cond, then, self.block(b, p + ".f"))
            case ast.While(test=c, body=b, orelse=[]):
                return C.While(self.cond(c, p + ".c"), self.block(b, p + ".b"))
            case ast.For(target=ast.Name(id=var) as t, iter=it, body=b, orelse=[]):
                if self.t.parens(t):
                    self.no(t, "a parenthesized loop variable is outside the subset")
                if isinstance(it, ast.Call) and isinstance(it.func, ast.Name) and it.func.id == "range":
                    return self.range_loop(n, var, it, b, p)
                seq = self.expr(it, p + ".s")
                ty = self.typ(seq, p + ".s")
                if ty in ("int", "bool"):
                    self.no(it, f"cannot iterate over {ty}")
                self.bind(var, C.elem(ty), n)
                return C.ForEach(var, seq, self.block(b, p + ".b"))
            case ast.While() | ast.For():
                self.no(n, "else on a loop, or a loop target other than one name, is outside the subset")
            case ast.Return(value=v):
                if v is None:
                    self.no(n, "return without a value gives None, which is outside the subset")
                return C.Return(self.expr(v, p + ".v", self.ret))
            case ast.Raise(exc=x, cause=None) if x:
                return self.raise_(n, x, p)
            case ast.Break():
                return C.Break()
            case ast.Continue():
                return C.Continue()
            case ast.Pass():
                return C.Pass()
            case ast.Assign():
                self.no(n, "only `name = value` and `name[i] = value` are in the subset")
            case ast.Expr():
                self.no(n, "an expression statement is outside the subset (but for name.append(x))")
        self.no(n)

    def plain(self, sub, t):
        if self.t.parens(sub) or self.t.parens(t):
            self.no(sub, "a parenthesized assignment target is outside the subset")

    def item(self, name):
        t = self.env.get(name)
        return C.elem(t) if t and C.is_list(t) else None

    def aug(self, n, op, old, v, p):
        self.mark(p, aug=1)
        t = self.typ(old, p)
        r = self.expr(v, p + ".v.r", t if isinstance(op, ast.Add) else None)
        e = C.Bin(self.binop(n, op, t, self.typ(r, p + ".v.r")), old, r)
        self.typ(e, p + ".v")
        return e

    def range_loop(self, n, var, it, b, p):
        if self.t.parens(it):
            self.no(it, "parentheses around range(..) are outside the subset")
        if it.keywords or not 1 <= len(it.args) <= 3 or any(isinstance(x, ast.Starred) for x in it.args):
            self.no(it, "range takes one to three plain arguments")
        self.comma(it, p)
        k = len(it.args)
        xs = [self.expr(x, f"{p}.{w}") for x, w in zip(it.args, {1: ["x1"], 2: ["x0", "x1"], 3: ["x0", "x1", "x2"]}[k])]
        a, s, st = {1: lambda: (C.Int(0), xs[0], C.Int(1)), 2: lambda: (*xs, C.Int(1)), 3: lambda: tuple(xs)}[k]()
        if k != (1 if (a, st) == (C.Int(0), C.Int(1)) else 2 if st == C.Int(1) else 3):
            self.mark(p, rng=k)
        self.bind(var, "int", n)
        return C.ForRange(var, a, s, st, self.block(b, p + ".b"))

    def raise_(self, n, x, p):
        call = isinstance(x, ast.Call)
        f = x.func if call else x
        if not isinstance(f, ast.Name) or f.id not in C.ERRORS or self.t.parens(x):
            self.no(n, f"only raise of {', '.join(C.ERRORS)} is in the subset")
        if call:
            ok = not x.keywords and len(x.args) <= 1
            if ok and x.args:
                a = x.args[0]
                i, j = self.t.span(a)
                ok = isinstance(a, ast.Constant) and isinstance(a.value, str) and i == j and not self.t.parens(a) \
                    and self.t.toks[j + 1][0] == ")"
            if not ok:
                self.no(x, "an error message must be one plain string literal")
            self.mark(p, msg=[self.t.toks[i][0]] if x.args else [])
        return C.Raise(f.id)

    # ---- expressions
    def comma(self, n, p):
        """A comma before the closing bracket of a call or list."""
        _, j = self.t.span(n)
        if self.t.toks[j - 1][0] == ",":
            self.mark(p, tc=1)

    def cond(self, n, p):
        """Python takes the truth value here. The core says so, unless it is a bool already."""
        e = self.expr(n, p)
        if self.typ(e, p) == "bool":
            if isinstance(e, C.Prim) and e.op == "truth" and self.typ(e.args[0], p) != "bool":
                self.mark(p, w=1)                      # written bool(..), though Python needs no bool here
            return e
        # translate again one level deeper, so that the paths are those of truth's argument
        for d in (self.style, self.raw, self.loc):
            for q in [q for q in d if q == p or q.startswith(p + ".")]:
                del d[q]
        self.here(p, n)
        return C.Prim("truth", (self.expr(n, p + ".0"),))

    def binop(self, n, op, l, r):
        if isinstance(op, ast.Add):
            return "add" if l == "int" else "concat"
        if isinstance(op, ast.Mult):
            if l == "int" and r != "int":
                if r == "bool":
                    return "mul"
                self.no(n, "write sequence * count, not count * sequence")
            return "mul" if l == "int" else "repeat"
        if type(op) not in INT_BIN:
            self.no(n, WHY.get(type(op)))
        return INT_BIN[type(op)]

    def expr(self, n, p, expect=None):
        self.here(p, n)
        e = self.expr1(n, p, expect)
        self.raw[p] = self.t.parens(n)
        self.typ(e, p)
        return e

    def expr1(self, n, p, expect):
        match n:
            case ast.Constant(value=v):
                i, j = self.t.span(n)
                text = self.t.toks[i][0]
                if type(v) is bool:
                    return C.Bool(v)
                if type(v) is int:
                    return self.number(v, text, p, n)
                if type(v) is bytes:
                    st = bytes_style(text, v) if i == j else None
                    if st is None:
                        self.no(n, "only b'..' or b\"..\" in one piece is in the subset for bytes")
                    if st:
                        self.mark(p, b=st)
                    return C.Bytes(v)
                self.no(n, f"a {type(v).__name__} constant is outside the subset")
            case ast.Name(id=name):
                if name in C.RESERVED or name in self.sigs.by:
                    self.no(n, f"{name!r} is a function, and functions are not values in the subset")
                return C.Var(name)
            case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=v) as x) \
                    if type(v) is int and v > 0 and not self.t.parens(x):
                self.number(v, self.t.toks[self.t.span(x)[0]][0], p, x)
                return C.Int(-v)
            case ast.UnaryOp(op=ast.USub(), operand=x):
                return C.Neg(self.expr(x, p + ".e"))
            case ast.UnaryOp(op=ast.Invert(), operand=x):
                return C.Inv(self.expr(x, p + ".e"))
            case ast.UnaryOp(op=ast.Not(), operand=x):
                return C.Not(self.cond(x, p + ".e"))
            case ast.UnaryOp(op=op):
                self.no(n, WHY[type(op)])
            case ast.BinOp(left=a, op=op, right=b):
                l = self.expr(a, p + ".l", expect)
                lt = self.typ(l, p + ".l")
                r = self.expr(b, p + ".r", lt if isinstance(op, ast.Add) else None)
                return C.Bin(self.binop(n, op, lt, self.typ(r, p + ".r")), l, r)
            case ast.Compare(left=a, ops=ops, comparators=bs):
                for op in ops:
                    if type(op) not in CMP:
                        self.no(n, WHY[type(op)])
                first = self.expr(a, p + ".0")
                t = self.typ(first, p + ".0")
                return C.Cmp(first, tuple(CMP[type(op)] for op in ops),
                             tuple(self.expr(b, f"{p}.{k}", t) for k, b in enumerate(bs, 1)))
            case ast.BoolOp(op=op, values=xs):
                return C.BoolOp("and_value" if isinstance(op, ast.And) else "or_value",
                                tuple(self.expr(x, f"{p}.{k}", expect) for k, x in enumerate(xs)))
            case ast.IfExp(test=c, body=a, orelse=b):
                return C.Cond(self.cond(c, p + ".c"), self.expr(a, p + ".a", expect), self.expr(b, p + ".b", expect))
            case ast.List(elts=xs):
                if any(isinstance(x, ast.Starred) for x in xs):
                    self.no(n, "* in a list is outside the subset")
                want = C.elem(expect) if expect and C.is_list(expect) else None
                items = tuple(self.expr(x, f"{p}.{k}") for k, x in enumerate(xs))
                if not items and want is None:
                    self.no(n, "the item type of [] is unknown here; write name: list[int] = []")
                if items:
                    self.comma(n, p)
                return C.ListLit(want if not items else self.typ(items[0], f"{p}.0"), items)
            case ast.Subscript(value=s, slice=ast.Slice(lower=lo, upper=hi, step=st)):
                if st is not None:
                    self.no(n, "a slice with a step is outside the subset")
                return C.Slice(self.expr(s, p + ".s"), lo and self.expr(lo, p + ".lo"), hi and self.expr(hi, p + ".hi"))
            case ast.Subscript(value=s, slice=i):
                return C.Index(self.expr(s, p + ".s"), self.expr(i, p + ".i"))
            case ast.Call(func=ast.Name(id=fn) as f, args=xs, keywords=kw):
                if kw or any(isinstance(x, ast.Starred) for x in xs) or self.t.parens(f):
                    self.no(n, "only plain positional arguments are in the subset")
                if xs:
                    self.comma(n, p)
                if fn in self.sigs.by:
                    ps = self.sigs.by[fn][0]
                    return C.Call(fn, tuple(self.expr(x, f"{p}.{k}", ps[k] if k < len(ps) else None)
                                            for k, x in enumerate(xs)))
                args = tuple(self.expr(x, f"{p}.{k}", "list[int]" if fn == "bytes" else None) for k, x in enumerate(xs))
                ops = {"len": "len", "bool": "truth", "int": "int_of_bool", "bytes": "bytes_of_list",
                       "list": "list_of_bytes", "min": "min", "max": "max", "abs": "abs"}
                if fn not in ops:
                    self.no(n, f"call to {fn!r}, which is not a function of this module or the subset")
                return C.Prim(ops[fn], args)
            case ast.Call():
                self.no(n, "method calls are outside the subset (but for the statement name.append(x))")
        self.no(n)

    def number(self, v, text, p, n):
        st = number_style(text)
        if number_text(v, st) != text:
            self.no(n, f"the spelling {text} is outside the subset")
        if st:
            self.mark(p, n=st)
        return C.Int(v)


# ---- lists are values in the core, so no program may be able to see that two names share one
def aliases(e):
    """The variables whose own list object this expression may give."""
    match e:
        case C.Var(name):
            return {name}
        case C.Cond(_, a, b):
            return aliases(a) | aliases(b)
        case C.BoolOp(_, items):
            return set().union(*map(aliases, items))
    return set()


def statements(body, p):
    for i, s in enumerate(body):
        q = f"{p}.{i}"
        yield q, s
        for label, inner in (("t", "then"), ("f", "orelse"), ("b", "body")):
            if hasattr(s, inner):
                yield from statements(getattr(s, inner), f"{q}.{label}")


def check_aliases(f, p, style, sigs):
    env = FuncCheck(f, p, sigs).env
    lists = {v for v, t in env.items() if C.is_list(t)}
    params, changed, shared = {v for v, _ in f.params}, {}, set()
    every = list(statements(f.body, p))
    for q, s in every:
        if isinstance(s, (C.Append, C.SetIndex)) or \
                isinstance(s, C.Assign) and s.name in lists and "aug" in style.get(q, {}):
            changed.setdefault(s.name, q)
            if s.name in params:
                raise Reject(f"changes the list parameter {s.name!r}, which the caller would see; copy it: "
                             f"{s.name}[:]", q)
    for q, s in every:
        if isinstance(s, C.Assign) and s.name in lists and "aug" not in style.get(q, {}):
            a = aliases(s.e)
            if a:
                shared.add(s.name)
            if a and (s.name in changed or a & changed.keys()):
                raise Reject(f"{s.name!r} and {sorted(a)[0]!r} would share one list that is changed in place; "
                             f"copy it: {sorted(a)[0]}[:]", q)
        if isinstance(s, C.ForEach):
            hit = aliases(s.seq) & {t.name for r, t in statements(s.body, q + ".b")
                                    if getattr(t, "name", None) in changed and r in
                                    {x for x, y in every if isinstance(y, (C.Append, C.SetIndex))
                                     or "aug" in style.get(x, {})}}
            if hit:
                raise Reject(f"the list {sorted(hit)[0]!r} is changed while the loop runs over it", q)
    if C.is_list(f.ret):
        for q, s in every:
            if isinstance(s, C.Return):
                bad = aliases(s.e) & (params | shared)
                if bad:
                    raise Reject(f"returns the list {sorted(bad)[0]!r}, which the caller may share; copy it: "
                                 f"{sorted(bad)[0]}[:]", q)


# ---- the pair
def forward(source, file="<source>"):
    """Python source (bytes or str) -> (core, residual). Raises Reject for anything outside the subset."""
    tr = None
    try:
        text = decode(source)
        try:
            tree = ast.parse(text)
            tr = Translate(text, tree)
        except SyntaxError as x:
            raise Reject(f"not valid Python: {x.msg}", loc=(x.lineno or 1, max((x.offset or 1) - 1, 0))) from None
        except ValueError as x:
            raise Reject(f"not valid Python: {x}") from None
        module = tr.module()
        check(module)
        sigs = tr.sigs
        for i, f in enumerate(module.funcs):
            check_aliases(f, str(i), tr.style, sigs)
        return module, residual(text, module, tr)
    except Reject as x:
        x.file = file
        if x.loc is None and x.path is not None and tr is not None:
            q = x.path
            while q and q not in tr.loc:
                q = q.rpartition(".")[0]
            x.loc = tr.loc.get(q)
        raise


def decode(source):
    if isinstance(source, bytes):
        if source.startswith(b"\xef\xbb\xbf"):
            raise Reject("a byte order mark is outside the subset", loc=(1, 0))
        try:
            enc, _ = tokenize.detect_encoding(io.BytesIO(source).readline)
            source = source.decode("utf-8") if enc == "utf-8" else None
        except (SyntaxError, UnicodeDecodeError):
            source = None
        if source is None:
            raise Reject("the source must be UTF-8", loc=(1, 0))
    if re.search(r"\r(?!\n)|\0", source):
        raise Reject("a lone carriage return or a null character is outside the subset", loc=(1, 0))
    return source


def residual(text, module, tr):
    """What the core does not say: styles that tr collected, extra parentheses, and the unusual gaps."""
    style, toks = {p: dict(s) for p, s in tr.style.items() if s}, tr.t.toks
    res = {}
    first = text.find("\n")
    if first > 0 and text[first - 1] == "\r":
        res["nl"] = "\r\n"
    for q in ("0:doc", "0.0"):                        # the first line of the first body sets the indent
        m = tr.loc.get(q) or (q == "0:doc" and "doc" in style.get("0", {}) and doc_pos(tr)) or None
        if m:
            lead = tr.t.lines[m[0] - 1][:m[1]]
            if lead and not lead.strip(" \t") and lead != "    ":
                res["unit"] = lead
            break
    need = Layout(module, {**res, "style": style}).need
    for p, n in tr.raw.items():
        if n > need.get(p, 0):
            style.setdefault(p, {})["p"] = n
    if style:
        res["style"] = style
    lay = Layout(module, res)
    gaps, end = {}, 0
    if len(lay.tokens) != len(toks) + 1:
        raise Reject("this spelling cannot be represented (token count differs)", loc=(1, 0))
    for (key, want, default), (got, a, b, pos, _) in zip(lay.tokens, toks + [("", len(text), len(text), None, 0)]):
        if want != got:
            raise Reject(f"this spelling cannot be represented: {got!r} where the printer says {want!r}", loc=pos)
        gap, end = text[end:a], b
        if not TRIVIA.match(gap):
            raise Reject(f"unexpected text between tokens: {gap!r}", loc=pos)
        if gap != default:
            gaps[key] = gap
    if gaps:
        res["gaps"] = gaps
    if inverse(module, res) != text:
        raise Reject("internal error: the pair does not give this source back", loc=(1, 0))
    return res


def doc_pos(tr):
    f = next(n for n in tr.tree.body if isinstance(n, ast.FunctionDef))
    return tr.t.pos(f.body[0].lineno, f.body[0].col_offset)


def fwd(source):
    return forward(source)[0]


def rex(source):
    return forward(source)[1]


def putback(core, res):
    """The checked inverse: (source, exact). The source translates to exactly `core`, or NoFit is raised.
    `exact` says that the residual also comes back unchanged (both putback laws), else only some spelling
    was lost, such as the capitals of a hexadecimal literal that no longer has a letter."""
    try:
        check(core)
        text = inverse(core, res)
        core2, res2 = forward(text)
    except Reject as x:
        raise NoFit(f"the edited core is outside the subset: {x}") from None
    if core2 != core:
        raise NoFit("the edited core has no Python spelling with this residual")
    return text, res2 == res
