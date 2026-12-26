"""One table for each language: how it writes things, and what its numbers, divisions and indexes do. All of it is trusted, and
languages/tests/ runs every rule against the real language.

    int            (kind, bits, signed) of the ordinary integer; bits None: without a limit. 54: a double holds these exactly
    over           what a result outside of it is: wrap (well defined, and the checker follows it), or trap (an error, undefined, or a
                   number that is not exact any more): then it is an obligation that it fits
    division       what `/`, `%` and `//` are: trunc or floor (whole numbers), float (only read inside a rounding), truncmod, floormod
    base           the index of the first item. index: from_start, or from_end where -1 is the last
    shift          mask (the count is cut to the width), within (a count outside of 0 .. bits-1 is an error), count (only negative ones), refuse
"""
import re
from dataclasses import dataclass, field

from . import cobol, words
from .syntax import LEVEL, Refused, place, short, text, walk

I16, I32, I64, U8, U32, U64, DOUBLE, BIG = *(("int", b, True) for b in (16, 32, 64)), *(("int", b, False) for b in (8, 32, 64)), ("int", 54, True), ("int", None, True)
C_LIKE = {"=": "=", "+=": "+", "-=": "-", "*=": "*", "/=": "/", "%=": "%", "<<=": "<<", ">>=": ">>"}
TRUNC = {"/": "trunc", "%": "truncmod"}
C_WIDTHS = {"int": I32, "long": I64, "short": I16, "int64_t": I64, "int32_t": I32, "uint32_t": U32, "uint64_t": U64, "uint8_t": U8, "size_t": U64, "unsigned": U32,
            "NSInteger": I64, "NSUInteger": U64, "ptrdiff_t": I64}
FUNCTIONS = ("function_declaration function_definition method_declaration function_item method singleton_method subroutine_declaration_statement function_statement defProc function "
             "subroutine function_signature create_function subprogram_body program_definition constructor_declaration local_function_statement method_definition arrow_function function_expression").split()


@dataclass(eq=False)
class Profile:
    name: str
    title: str
    ext: tuple
    grammar: str
    comment: str                     # what starts a line of comment
    int: tuple = I32
    over: str = "wrap"
    over_unsigned: str = None        # None: as `over`
    division: dict = field(default_factory=lambda: dict(TRUNC))
    base: int = 0
    index: str = "from_start"
    shift: str = "refuse"
    promote: int = 0                 # narrower numbers are widened to this before they are used
    infers: bool = False             # `let x = 0` gets its width from what comes later
    len: tuple = None                # the type of a length; None: int
    native: dict = field(default_factory=dict)      # the language's words for numbers -> their type
    known: dict = field(default_factory=dict)       # its functions -> what they do (lower.py, built)
    methods: dict = field(default_factory=dict)     # the same for x.name and x.name()
    pushes: tuple = ()               # x.push(item)
    stops: tuple = ()                # calls that end the function with an error
    returns: tuple = ()              # calls that are a return
    words: dict = field(default_factory=dict)       # names that are values: {"NULL": ("none",)}
    ops: dict = field(default_factory=dict)
    prefix: dict = field(default_factory=lambda: {"-": "-", "!": "!", "+": "+", "not": "!"})
    assigns: dict = field(default_factory=lambda: dict(C_LIKE))
    roles: dict = field(default_factory=dict)
    integer: str = r"(-?(?:0[xX][0-9a-fA-F]+|0[bB][01]+|\d+))[uUlLnN]*"
    last_value: bool = False         # the last expression is the result
    calls_index: bool = False        # xs(i) is an item
    text_equal: bool = True          # == compares what two texts say
    ignores_case: bool = False
    least: int = None                # the lowest number, where it is not the one that the bits give
    level: dict = field(default_factory=lambda: dict(LEVEL))      # how tightly operators bind
    regroup: bool = False            # the parser groups operators wrongly, so only `level` counts
    edge: str = ""                   # "/" or "%": the least number by -1 is an error there, whatever `over` says
    hooks: dict = field(default_factory=dict)       # name -> function(syntax, node): what no table can say

    def __post_init__(self):
        self.over_unsigned = self.over_unsigned or self.over
        self.len = self.len or self.int

    def fold(self, s):
        return s.lower() if self.ignores_case else s

    def _hook(self, name, *a):
        f = self.hooks.get(name)
        return f(*a) if f else None

    def role_of(self, s, n):
        return self._hook("role", s, n)

    def expression(self, s, n):
        return self._hook("expression", s, n)

    def statement(self, s, n):
        return self._hook("statement", s, n)

    def callee(self, s, n):
        return self._hook("callee", s, n)

    def range_of(self, s, n):
        return self._hook("range", s, n)

    def keeps(self, n):
        return True

    def declared(self, s, n):
        """The number type that a declaration names, or None."""
        while n.parent is not None and s.what(n.parent) == "decl":
            n = n.parent
        words = re.findall(r"[A-Za-z_]\w*", text(n).split("=")[0])
        return self.width(words)

    def width(self, words):
        if "unsigned" in words and "unsigned" in self.native:
            t = next((self.native[w] for w in words if w in self.native and w != "unsigned"), I32)
            return "int", t[1], False
        got = [self.native[w] for w in map(self.fold, words) if w in self.native]
        return got[0] if got else None


FLAT = {**LEVEL, "!=": 7, "==": 7}                              # all comparisons bind alike


BITS = {"or": 1, "and": 2, **dict.fromkeys(("==", "!=", "<", "<=", ">", ">="), 3), "|": 4, "^": 5, "&": 6, "<<": 7, ">>": 7, "+": 8, "-": 8, "*": 9, "/": 9, "//": 9, "%": 9}
#                                                                 | ^ & bind tighter than a comparison, as they do not in C


def pair(op, *more):
    """range(...) of a node `low op high`."""
    def f(s, n):
        for _ in range(6):
            k = s.kids(n)
            if len(k) == 3 and text(k[1]).strip() in (op, *more):
                return s.expr(k[0]), s.expr(k[2]), text(k[1]).strip() == op
            if len(k) != 1:
                return None
            n = k[0]
    return f


# ---- languages whose trees need more than a table

def swift_expression(s, n):
    if n.type in ("navigation_expression", "call_expression") and s.operator(s.kids(n)[0]):
        return None                                            # the parser reads a / b.c as (a / b).c: Syntax.grouped
    if n.type == "call_expression":
        k = s.kids(n)
        if len(k) == 2 and text(k[1]).startswith("["):
            i = [c for c in walk(k[1]) if c.type == "value_argument"]
            if len(i) != 1:
                raise Refused(n, short(n))
            return "index", s.expr(k[0]), s.expr(i[0]), n
    if n.type == "equality_expression" and text(n).endswith("nil"):
        k = s.kids(n)
        return "bin", text(k[1]), s.expr(k[0]), ("none", n), n
    if n.type == "navigation_expression":
        k = s.kids(n)
        return "method", s.expr(k[0]), text(k[1]).lstrip("."), (), n


def swift_callee(s, n):
    k = s.kids(n)
    args = []
    for a in [c for c in walk(k[1]) if c.type == "value_argument" and c.parent.parent.parent == n]:
        args.append(s.named(a)[-1])                            # labels are part of the function's name in Swift, and the compiler checks them
    f = k[0]
    if f.type == "navigation_expression":
        p = s.kids(f)
        return p[0], text(p[1]).lstrip("."), args
    return None, text(f), args


def swift_statement(s, n):
    if n.type == "guard_statement":
        k = [c for c in s.kids(n) if c.is_named]
        other = next(i for i, c in enumerate(k) if s.what(c) == "else" or text(c) == "else")
        return [("if", s.expr(k[0]), [], s.body(k[other + 1:]), n)]


def scala_expression(s, n):
    if n.type == "call_expression":
        f, a = s.kids(n)[0], s.kids(n)[-1]
        if s.what(f) == "member" and text(f).endswith(".length"):
            return s.member(f)


def scala_range(s, n):
    k = s.kids(n)
    if len(k) == 3 and text(k[1]) in ("until", "to"):
        return s.expr(k[0]), s.expr(k[2]), text(k[1]) == "to"


def scala_statement(s, n):
    if n.type == "for_expression":
        e = next(c for c in walk(n) if c.type == "enumerator")
        k = [c for c in s.kids(e) if c.is_named]
        return [s.over(s.name(k[0]), k[-1], s.block(s.field(n, "body") or s.named(n)[-1]), n)]
    if n.type == "infix_expression" and text(s.kids(n)[1]) in C_LIKE:
        return s.assign(n)


def rust_statement(s, n):
    if n.type == "macro_invocation" and re.match(r"(panic|unreachable|unimplemented|todo)!", text(n)):
        return [("stop", n)]


def dart_parts(s, n):
    """x.y(z)[i] is flat in Dart's tree: [what it is of, the selectors after it]."""
    k = s.kids(n)
    return k[0], k[1:]


def dart_chain(s, n, first, rest):
    if not rest:
        return s.expr(first)
    *front, last = rest
    t = text(last)
    if t.startswith("["):
        i = next(c for c in walk(last) if c.type == "index_selector")
        return "index", dart_chain(s, n, first, front), s.expr(s.named(i)[0]), n
    if t.startswith("("):
        args = tuple(s.expr(a) for a in walk(last) if a.type == "argument" and a.parent.parent == last.child(0) or a.type == "argument" and a.parent.parent == last)
        if not front:
            return "call", text(first), args, n
        if text(front[-1]).startswith("."):
            return "method", dart_chain(s, n, first, front[:-1]), text(front[-1]).lstrip("."), args, n
    if t == "!":
        return "sure", dart_chain(s, n, first, front), n
    if re.fullmatch(r"\.\w+", t):
        return "method", dart_chain(s, n, first, front), t[1:], (), n
    raise Refused(n, short(n))


def dart_expression(s, n):
    k = s.kids(n)
    if any(c.type == "selector" for c in k):
        j = next(i for i, c in enumerate(k) if c.type == "selector")
        end = next((i for i in range(j, len(k)) if k[i].type != "selector"), len(k))
        whole = dart_chain(s, n, k[j - 1], k[j:end])
        if j == 1 and end == len(k):
            return whole
        if j == 1 and end == len(k) - 2 and text(k[end]) == "??":
            return "maybe", whole, s.expr(k[-1]), n
        if j == 1 and end == len(k) - 2:
            return s.binary(s.ops[text(k[end])], *[None] * 2, n) if False else ("bin", s.ops[text(k[end])], whole, s.expr(k[-1]), n) if s.ops[text(k[end])] not in ("and", "or") else (s.ops[text(k[end])], whole, s.expr(k[-1]), n)
        if j == 3 and end == len(k):
            op = s.ops[text(k[1])]
            return (op, s.expr(k[0]), whole, n) if op in ("and", "or") else ("bin", op, s.expr(k[0]), whole, n)
        raise Refused(n, f"{short(n)}: put parentheses around its parts")
    if len(k) > 3 and all(text(c) in s.ops for c in k[1::2]):  # a - b + c is flat too
        e = s.expr(k[0])
        for o, x in zip(k[1::2], k[2::2]):
            op = s.ops[text(o)]
            e = (op, e, s.expr(x), n) if op in ("and", "or") else ("bin", op, e, s.expr(x), n)
        return e


def dart_statement(s, n):
    if n.type == "if_statement":                               # the parts of `m.has(k)` stand loose between its parentheses
        inside = [c for c in n.children if c.type not in ("if", "(", ")", "else") and n.field_name_for_child(n.children.index(c)) not in ("consequence", "alternative")]
        if len(inside) > 1 and all(c.type == "selector" for c in inside[1:]):
            other = n.child_by_field_name("alternative")
            return [("if", dart_chain(s, n, inside[0], inside[1:]), s.block(n.child_by_field_name("consequence")), s.block(other) if other is not None else [], n)]
    if n.type == "expression_statement":
        k = s.kids(n)
        if any(c.type == "selector" for c in k):
            e = dart_expression(s, n)
            if e[0] == "method" and e[2] == "add" and len(e[3]) == 1:
                return [("push", e[1], e[3][0], n)]
            return [("do", e, n)]
        if len(k) == 1 and k[0].type == "throw_expression":
            return [("stop", n)]
    if n.type == "assignment_expression":
        k = s.kids(n)
        i = next(i for i, c in enumerate(k) if text(c) in C_LIKE)
        left = dart_expression(s, k[0]) or s.expr(k[0])
        right = dart_chain(s, n, k[i + 1], k[i + 2:]) if len(k) > i + 2 else s.expr(k[i + 1])
        op = C_LIKE[text(k[i])]
        return [("set", left, right, None, n) if op == "=" else ("aug", left, op, right, n)]
    if n.type == "local_variable_declaration" and len(s.kids(n)) == 1 and s.kids(n)[0].type == "initialized_variable_definition":
        return dart_statement(s, s.kids(n)[0])
    if n.type == "initialized_variable_definition":
        k = [c for c in s.kids(n)]
        i = next((i for i, c in enumerate(k) if text(c) == "="), None)
        if i is None:
            return []
        right = dart_chain(s, n, k[i + 1], k[i + 2:])
        return [("set", ("var", s.name(k[i - 1]), n), right, s.p.declared(s, n), n)]
    if n.type == "return_statement":
        k = s.kids(n)[1:]
        return [("return", dart_chain(s, n, k[0], k[1:]) if k else None, n)]


def perl_statement(s, n):
    if n.type == "for_statement" and s.field(n, "list") is not None:
        if not re.match(r"for(each)?\s+my\b", text(n)):
            raise Refused(n, "write: foreach my $x (...)")
        return [("each", s.name(s.field(n, "variable")), s.expr(s.field(n, "list")), s.block(s.field(n, "block")), n)]
    if n.type == "assignment_expression" and re.search(r"=\s*@_$", text(n)):
        return []                                              # the parameters: header() has read them
    if n.type == "assignment_expression" and re.fullmatch(r"my\s+\$\w+\s*=\s*shift(\s*@_)?", text(n)):
        raise Refused(n, "write my ($a, $b) = @_;")


def perl_expression(s, n):
    if n.type == "variable_declaration" and len(s.named(n)) == 1:
        return "var", s.name(s.named(n)[0]), n
    if n.type == "func1op_call_expression":
        k = s.kids(n)
        return "call", text(k[0]), tuple(s.expr(c) for c in k[1:]), n
    if n.type == "array":
        inner = next((c for c in walk(n) if c.type == "scalar"), None)
        return "var", s.name(inner if inner is not None else n), n
    if n.type == "array_element_expression":
        k = s.named(n)
        return "index", ("var", s.name(k[0]), n), s.expr(k[-1]), n


def r_role(s, n):
    if n.type == "call" and text(s.field(n, "function")) in ("return", "stop"):
        return "return" if text(s.field(n, "function")) == "return" else "stop"
    if n.type == "binary_operator" and text(s.kids(n)[1]) in ("<-", "="):
        return "assign"


def r_statement(s, n):
    if r_role(s, n) == "return":
        a = [c for c in walk(n) if c.type == "argument" and c.parent.parent == n]
        return [("return", s.expr(a[0]) if a else None, n)]


def r_range(s, n):
    if re.match(r"seq_len\(|seq_along\(", text(n)):
        a = next(c for c in walk(n) if c.type == "argument")
        e = s.expr(a)
        return ("int", 1, n), ("call", "length", (e,), n) if text(n).startswith("seq_along") else e, True
    if ":" in [c.type for c in n.children]:
        raise Refused(n, f"{short(n)}: in R, 1:0 counts down. Use seq_len(n) or seq_along(xs)")


def julia_expression(s, n):
    if n.type == "index_expression":
        k = s.named(n)
        i = s.named(k[1])
        if len(k) != 2 or k[1].type != "vector_expression" or len(i) != 1:
            raise Refused(n, short(n))
        return "index", s.expr(k[0]), s.expr(i[0]), n
    if n.type in ("broadcast_call_expression", "do_clause", "tuple_expression", "open_tuple", "juxtaposition_expression"):
        raise Refused(n, short(n))


def julia_statement(s, n):
    if n.type == "for_statement":
        k = s.named(n)
        if k[0].type != "for_binding" or len(k) > 2:
            raise Refused(n, "a loop over more than one thing")
        b = s.named(k[0])
        return [s.over(s.name(b[0]), b[-1], s.block(k[1]) if len(k) > 1 else [], n)]
    if n.type == "compound_assignment_expression":
        a, op, b = s.kids(n)
        if text(op) not in ("+=", "-=", "*=", "%="):
            raise Refused(n, short(n))
        x = s.expr(a)
        return [("aug", x, text(op)[:-1], s.expr(b), n)]
    if n.type in ("signature", "const_statement", "global_statement", "local_statement"):
        if n.type == "local_statement":
            return s.stmt(s.named(n)[0])
        raise Refused(n, short(n))


def julia_range(s, n):
    if n.type == "range_expression":
        k = s.named(n)
        if len(k) != 2:
            raise Refused(n, "a range with a step")
        return s.expr(k[0]), s.expr(k[1]), True
    if n.type == "call_expression" and (m := re.fullmatch(r"eachindex\((\w+)\)", text(n))):
        return ("int", 1, n), ("call", "length", (("var", m[1], n),), n), True


ZIG = {w: ("int", int(w[1:]), w[0] == "i") for w in ("i16", "i32", "i64", "u8", "u32", "u64")} | {"usize": U64, "isize": I64}
ZIG_CALLS = {"divTrunc": "divtrunc", "divFloor": "divfloor", "rem": "truncmod", "mod": "floormod", "min": "min", "max": "max"}


def zig_expression(s, n):
    if n.type == "IfExpr":
        k = [c for c in n.children if c.is_named]
        if len(k) != 3 or k[0].type != "IfPrefix":
            raise Refused(n, short(n))
        return "if", s.expr(s.named(k[0])[0]), s.expr(k[1]), s.expr(k[2]), n
    if n.type != "SuffixExpr":
        return None
    k = s.named(n)
    if not k:
        return {"true": ("bool", True, n), "false": ("bool", False, n), "null": ("none", n)}.get(text(n))
    if k[0].type == "BUILTINIDENTIFIER":
        name, args = text(k[0]).lstrip("@"), s.named(k[1]) if len(k) == 2 else ()
        if name == "as" and len(args) == 2:
            to, e = text(args[0]), args[1]
            m = re.match(r"@intCast\s*\(", text(e))
            inner = next((c for c in walk(e) if c.type == "FnCallArguments"), None) if m else None
            if to not in ZIG:
                raise Refused(n, short(n))
            return "call", to, (s.expr(s.named(inner)[0] if inner is not None else e),), n
        if name in ZIG_CALLS and len(args) == 2:
            return "call", ZIG_CALLS[name], tuple(s.expr(a) for a in args), n
        raise Refused(n, f"@{name}" + (": write @as(type, @intCast(...))" if name == "intCast" else ""))
    e = s.expr(k[0])
    for c in k[1:]:
        if c.type == "FnCallArguments" and e[0] == "var":
            e = "call", e[1], tuple(s.expr(a) for a in s.named(c)), n
        elif c.type == "SuffixOp" and text(c).startswith("[") and len(s.named(c)) == 1 and ".." not in text(c):
            e = "index", e, s.expr(s.named(c)[0]), n
        elif c.type == "FieldOrFnCall" and re.sub(r"\s", "", text(c)) == ".len":
            e = "call", "len", (e,), n
        elif c.type == "FieldOrFnCall" and re.fullmatch(r"\.\w+", re.sub(r"\s", "", text(c))):
            e = "method", e, re.sub(r"\W", "", text(c)), (), n           # a field: of a record, or refused
        else:
            raise Refused(n, short(n))
    return e


def zig_block(s, n):
    """What stands behind an if or a loop: a block, or one statement."""
    while n.type in ("BlockExpr", "Statement", "BlockExprStatement") and len(s.named(n)) == 1:
        n = s.named(n)[0]
    return [x for c in s.named(n) for x in zig_statement(s, c)] if n.type == "Block" else zig_statement(s, n)


def zig_statement(s, n):
    k = s.named(n)
    if n.type in ("Statement", "LabeledStatement", "LoopStatement", "BlockExpr", "ErrorUnionExpr", "BlockExprStatement"):
        if len(k) != 1 or any(text(c) in ("defer", "errdefer", "comptime", "nosuspend", "suspend", "inline") for c in n.children):
            raise Refused(n, short(n))
        return zig_statement(s, k[0])
    if n.type == "Block":
        return zig_block(s, n)
    if n.type == "IfStatement":
        if len(k) not in (2, 3) or len(s.named(k[0])) != 1:
            raise Refused(n, short(n))
        return [("if", s.expr(s.named(k[0])[0]), zig_block(s, k[1]), zig_block(s, k[2]) if len(k) == 3 else [], n)]
    if n.type == "WhileStatement":
        h = s.named(k[0])
        if len(k) != 2 or len(h) > 2 or len(h) == 2 and h[1].type != "WhileContinueExpr":
            raise Refused(n, short(n))
        return [("while", s.expr(h[0]), zig_block(s, k[1]), zig_statement(s, s.named(h[1])[0]) if len(h) == 2 else [], n)]
    if n.type == "ForStatement":
        h = s.named(k[0])
        over, who = s.named(h[0]), [c for c in s.named(h[-1])]
        if len(k) != 2 or len(over) != 1 or len(who) != 1 or "*" in text(h[-1]):
            raise Refused(n, "a loop over more than one thing")
        r = s.named(over[0])
        if len(r) == 2 and ".." in text(over[0]):
            return [("range", text(who[0]), ("call", "usize", (s.expr(r[0]),), n), ("call", "usize", (s.expr(r[1]),), n), False, zig_block(s, k[1]), n)]
        if len(r) != 1 or ".." in text(over[0]):
            raise Refused(n, short(n))
        return [("each", text(who[0]), s.expr(r[0]), zig_block(s, k[1]), n)]
    if n.type == "VarDecl":
        if len(k) < 2 or "=" not in [c.type for c in n.children]:
            raise Refused(n, short(n))
        i = next(c for c in n.children if c.type == "=")
        kind = ZIG.get(text(k[1])) if len(k) == 3 else None
        if len(k) > 3 or len(k) == 3 and kind is None and text(k[1]) != "bool" or n.children[0].type == "var" and len(k) != 3:
            raise Refused(n, short(n))
        return [("set", ("var", text(k[0]), k[0]), s.expr(k[-1]), kind, n)]
    if n.type == "AssignExpr":
        w = n.children[0].type
        if w == "return":
            return [("return", s.expr(k[0]) if k else None, n)]
        if w in ("break", "continue") and not k:
            return [(w, n)]
        if len(k) == 3 and k[1].type == "AssignOp" and text(k[1]) in ("=", "+=", "-=", "*="):
            a, e = s.expr(k[0]), s.expr(k[2])
            if a[0] not in ("var", "index"):
                raise Refused(n, short(n))
            return [("set", a, e, None, n) if text(k[1]) == "=" else ("aug", a, text(k[1])[0], e, n)]
        if len(k) == 1 and w not in ("break", "continue"):
            return zig_statement(s, k[0])
        raise Refused(n, short(n))
    if n.type == "SuffixExpr":
        if text(n).startswith("@panic"):
            return [("stop", n)]
        if text(n) == "unreachable":
            return [("stop", n)]
        return [("do", s.expr(n), n)]
    raise Refused(n, f"{n.type}: {short(n)}")


def matlab_statement(s, n):
    if n.type == "for_statement":
        it = next(c for c in n.children if c.type == "iterator")
        who, r = s.named(it)
        k = s.named(r)
        if r.type != "range" or len(k) != 2:
            raise Refused(n, f"the loop {short(it)}")
        return [("range", s.name(who), s.expr(k[0]), s.expr(k[1]), True, s.body([c for c in s.named(n) if c.start_byte >= it.end_byte]), n)]


def fortran_expression(s, n):
    if n.type == "call_expression":
        k = s.named(n)
        a = [c for c in s.named(k[1])] if len(k) > 1 else []
        return "call", text(k[0]).lower(), tuple(s.expr(c) for c in a), n


def fortran_statement(s, n):
    if n.type == "do_loop_statement":
        c = next((c for c in n.children if c.type == "loop_control_expression"), None)
        k = s.named(n)
        if c is None:
            w = next((c for c in n.children if c.type == "while_statement"), None)
            if w is None:
                raise Refused(n, "a do without an end")
            return [("while", s.expr(s.named(w)[0]), s.body([x for x in k if x.start_byte >= w.end_byte and not x.type.startswith("end_")]), [], n)]
        p = s.named(c)
        if len(p) != 3:
            raise Refused(n, "a do with a step")
        return [("range", s.name(p[0]), s.expr(p[1]), s.expr(p[2]), True, s.body([x for x in k if x.start_byte >= c.end_byte and not x.type.startswith("end_")]), n)]
    if n.type == "keyword_statement":
        w = text(n).lower().split()[0]
        if w in ("return", "exit", "cycle"):
            return [{"return": ("return", None, n), "exit": ("break", n), "cycle": ("continue", n)}[w]]
        if w in ("error", "stop"):
            return [("stop", n)]
    if n.type == "stop_statement":
        return [("stop", n)]
    if n.type in ("variable_declaration", "implicit_statement", "use_statement", "function_statement") or n.type.startswith("end_"):
        return []


def pascal_statement(s, n):
    if n.type == "for":
        a, b = s.field(n, "start"), s.field(n, "end")
        if any(c.type == "kDownto" for c in n.children):
            raise Refused(n, "a loop that counts down")
        k = s.kids(a)
        body = [c for c in s.named(n) if c.start_byte >= b.end_byte and c.type != "kDo"]
        return [("range", s.name(k[0]), s.expr(k[2]), s.expr(b), True, s.body(body), n)]
    if n.type == "statement" and text(n).lower().rstrip(";").strip() in ("exit", "break", "continue"):
        return [{"exit": ("return", None, n), "break": ("break", n), "continue": ("continue", n)}[text(n).lower().rstrip(";").strip()]]
    if n.type == "raise":
        return [("stop", n)]
    if n.type in ("if", "ifElse"):
        c = s.field(n, "condition")
        k = [x for x in s.kids(n) if x.start_byte >= c.end_byte]
        j = next((i for i, x in enumerate(k) if x.type == "kElse"), len(k))
        return [("if", s.expr(c), s.body([x for x in k[:j] if x.type != "kThen"]), s.body(k[j + 1:]), n)]
    if n.type == "while":
        c = s.field(n, "condition")
        return [("while", s.expr(c), s.body([x for x in s.named(n) if x.start_byte >= c.end_byte and x.type != "kDo"]), [], n)]
    if n.type.startswith("k"):
        return []


def powershell_statement(s, n):
    if n.type == "flow_control_statement":
        k = s.kids(n)
        w = text(k[0]).lower()
        if w == "return":
            return [("return", s.expr(k[1]) if len(k) > 1 else None, n)]
        return [{"break": ("break", n), "continue": ("continue", n), "throw": ("stop", n)}[w]]
    if n.type == "if_statement":
        k = s.kids(n)
        named = [c for c in k if c.is_named]
        other = []
        for x in reversed(named[2:]):
            if x.type == "else_clause":
                other = s.body(s.named(x))
            else:
                for y in reversed(s.named(x) if x.type == "elseif_clauses" else [x]):
                    p = s.named(y)
                    other = [("if", s.expr(p[0]), s.block(p[1]), other, y)]
        return [("if", s.expr(named[0]), s.block(named[1]), other, n)]
    if n.type == "foreach_statement":
        k = s.named(n)
        return [s.over(s.name(k[0]), k[1], s.block(k[-1]), n)]


def powershell_expression(s, n):
    k = s.kids(n)
    if n.type in ("member_access", "invokation_expression") and text(n).lower().startswith("[math]::"):
        m = re.match(r"(?i)\[math\]::(\w+)", text(n))
        args = next((c for c in walk(n) if c.type == "argument_expression_list"), None)
        return "call", f"math.{m[1].lower()}", tuple(s.expr(a) for a in s.named(args)) if args is not None else (), n
    if n.type == "cast_expression":
        t = text(k[0]).lower().strip("[]")
        if t not in ("int", "long", "int32", "int64"):
            raise Refused(n, short(n))
        return "call", f"[{t}]", (s.expr(k[1]),), n
    if n.type == "command":
        c = s.named(n)
        args = [x for x in s.named(c[1]) if x.type != "command_argument_sep"] if len(c) > 1 else []
        return "call", s.p.fold(text(c[0])), tuple(s.expr(a) for a in args), n
    if n.type == "member_access":
        return "method", s.expr(k[0]), text(k[-1]).lower().lstrip("."), (), n
    if n.type == "invokation_expression" and len(k) == 4 and text(k[1]) == ".":
        args = next((c for c in walk(k[3]) if c.type == "argument_expression_list"), None)
        return "method", s.expr(k[0]), text(k[2]).lower(), tuple(s.expr(a) for a in s.named(args)) if args is not None else (), n


def bash_arith(s, n):
    """What stands in $(( )) or (( ))."""
    k = s.named(n)
    if len(k) != 1:
        raise Refused(n, short(n))
    return s.expr(k[0])


def bash_expression(s, n):
    if n.type == "arithmetic_expansion":
        return bash_arith(s, n)
    if n.type == "word" and re.fullmatch(r"-?\d+", text(n)):
        return "int", int(text(n)), n
    if n.type == "expansion" and (m := re.fullmatch(r"\$\{#(\w+)\[@\]\}", text(n))):
        return "call", "#", (("var", m[1], n),), n
    if n.type == "expansion" and (m := re.fullmatch(r"\$\{(\w+)\[\$?(\w+)\]\}", text(n))):
        i = ("int", int(m[2]), n) if m[2].isdigit() else ("var", m[2], n)
        return "index", ("var", m[1], n), i, n
    if n.type == "command":
        c = s.named(n)
        a = next((x for x in walk(c[0]) if x.type == "arithmetic_expansion"), None)
        if a is not None and len(c) == 1:
            return bash_arith(s, a)
        if a is not None:
            raise Refused(n, short(n))
        if not re.fullmatch(r"[A-Za-z_]\w*", text(c[0])):
            raise Refused(n, short(n))
        return "call", text(c[0]), tuple(s.expr(x) for x in c[1:]), n
    if n.type == "expansion" and (m := re.fullmatch(r"\$\{(\w+)\[@\]\}", text(n))):
        return "var", m[1], n
    if n.type == "command_substitution":
        return s.expr(s.named(n)[0])
    if n.type == "string":
        k = s.named(n)
        if len(k) == 1 and k[0].type != "string_content":
            return s.expr(k[0])


def bash_statement(s, n):
    """`echo VALUE` as the last thing before a return, or at the end, is how a shell function gives a result."""
    if n.type == "command":
        c = s.named(n)
        w = text(c[0])
        a = s.named(c[0])
        if len(c) == 1 and w.startswith("((") and len(a) == 1 and len(s.named(a[0])) == 1:
            x = s.named(a[0])[0]
            if any(text(y) in C_LIKE or text(y) in ("++", "--") for y in x.children):
                return s.assign(x)
        if w == "echo" and len(c) == 2:
            after = next((x for x in iter_after(n)), None)
            if after is not None and not re.fullmatch(r"return(\s+0)?", text(after).strip()):
                raise Refused(n, "echo gives the result, so `return` has to follow it")
            if after is None and n.parent.parent is not None and n.parent.parent.type != "function_definition":
                raise Refused(n, "echo gives the result, so `return` has to follow it")
            return [("return", s.expr(c[1]), n)]
        if w == "return" and len(c) == 1 or w == ":":
            return [] if w == ":" else [("return", None, n)]
        if w == "exit":
            return [("stop", n)]
    if n.type in ("c_style_for_statement",):
        k = s.named(n)
        semis = [c for c in n.children if c.type == ";"]
        head = [c for c in k if c.start_byte < semis[1].end_byte + 200 and c.type not in ("do_group", "compound_statement")]
        if len(head) != 3:
            raise Refused(n, "a for without a start, a test or a step")
        return [*s.assign(head[0]), ("while", s.expr(head[1]), s.block(k[-1]), s.assign(head[2]), n)]
    if n.type == "declaration_command":
        out = []
        for c in s.named(n):
            if c.type == "variable_assignment" and not re.search(r"=\"?\$\{?\d", text(c)) and '=("$' not in text(c):
                out += s.assign(c)
        return out


def iter_after(n):
    x = n.next_sibling
    while x is not None:
        if x.is_named and x.type != "comment":
            yield x
        x = x.next_sibling


def sql_expression(s, n):
    if n.type == "case":
        k = s.named(n)
        whens, i = [], 0
        parts = [c for c in n.children if c.is_named and c.type != "comment"]
        words = [c.type for c in parts]
        e = None
        if "keyword_else" in words:
            e = s.expr(parts[words.index("keyword_else") + 1])
        for j, c in enumerate(parts):
            if c.type == "keyword_when":
                whens.append((s.expr(parts[j + 1]), s.expr(parts[j + 3])))
        if e is None:
            e = ("none", n)
        for c, v in reversed(whens):
            e = ("if", c, v, e, n)
        return e
    if n.type == "field":
        return "var", s.p.fold(text(n)), n
    if n.type == "invocation":
        k = s.named(n)
        return "call", s.p.fold(text(k[0])), tuple(s.expr(a) for a in k[1:]), n
    if n.type == "literal":
        t = text(n)
        if re.fullmatch(r"-?\s*\d+", t):
            return "int", int(re.sub(r"\s", "", t)), n
        if t.lower() in ("null", "true", "false"):
            return ("none", n) if t.lower() == "null" else ("bool", t.lower() == "true", n)
        return "text", t, n


def ruby_statement(s, n):
    if n.type == "call" and (b := s.field(n, "block")) is not None:
        recv, m = s.field(n, "receiver"), text(s.field(n, "method"))
        ps = s.field(b, "parameters")
        who = s.name(s.named(ps)[0]) if ps is not None and len(s.named(ps)) == 1 else None
        body = s.field(b, "body")
        inner = s.block(body) if body is not None else []
        if who and m == "each":
            return [s.over(who, recv, inner, n)]
        if who and m == "times":
            return [("range", who, ("int", 0, n), s.expr(recv), False, inner, n)]
        raise Refused(n, f"{m} with a block")
    if n.type in ("if_modifier", "unless_modifier"):
        a, c = s.field(n, "body"), s.field(n, "condition")
        e = s.expr(c)
        return [("if", e if n.type == "if_modifier" else ("un", "!", e, n), s.stmt(a), [], n)]


def python_expression(s, n):
    if n.type == "comparison_operator":
        k = s.kids(n)
        if len(k) == 3 and text(k[1]) in ("is", "is not"):
            return "bin", "==" if text(k[1]) == "is" else "!=", s.expr(k[0]), s.expr(k[2]), n
        if len(k) > 3:                                         # a < b < c
            e = None
            for a, o, b in zip(k[0::2], k[1::2], k[2::2]):
                x = ("bin", s.ops[text(o)], s.expr(a), s.expr(b), n)
                e = x if e is None else ("and", e, x, n)
            return e
    if n.type == "conditional_expression":
        a, c, b = s.named(n)
        return "if", s.expr(c), s.expr(a), s.expr(b), n


def python_statement(s, n):
    if n.type == "string" or n.type == "expression_statement" and [c.type for c in s.named(n)] == ["string"]:
        if any(c.type == "interpolation" for c in walk(n)):
            raise Refused(n, "a text that is worked out and not used")
        return []                                              # the text that says what the function does
    if n.type == "for_statement" and s.field(n, "alternative") is None:
        who, call = s.field(n, "left"), s.field(n, "right")
        if who.type == "pattern_list" and call.type == "call" and text(s.field(call, "function")) == "enumerate":
            names, args = s.named(who), s.named(s.field(call, "arguments"))
            if [c.type for c in names] != ["identifier"] * 2 or [c.type for c in args] != ["identifier"] or text(names[0]) == text(names[1]):
                raise Refused(n, "enumerate() is read as `for i, x in enumerate(xs)`")
            i, x, xs, body = text(names[0]), text(names[1]), s.expr(args[0]), s.block(s.field(n, "body"))
            if any(a[0] in ("push", "do") or a[0] in ("set", "aug") and a[1][1] == xs[1] for a in every(body)):
                raise Refused(n, "the list may change while the loop runs over it")
            return [("range", i, ("int", 0, n), ("call", "len", (xs,), n), False, [("set", ("var", x, names[1]), ("index", xs, ("var", i, names[0]), n), None, n), *body], n)]
    return None


def every(body):
    for s in body:
        yield s
        for part in s[1:-1]:
            if isinstance(part, list):
                yield from every(part)


def python_range(s, n):
    if n.type == "call" and text(s.field(n, "function")) == "range":
        a = s.named(s.field(n, "arguments"))
        if len(a) > 2:
            raise Refused(n, "range with a step")
        return ("int", 0, n) if len(a) == 1 else s.expr(a[0]), s.expr(a[-1]), False


def php_statement(s, n):
    if n.type == "foreach_statement":
        k = s.named(n)
        if "=>" in text(n).split(")")[0] or len(k) != 3:
            raise Refused(n, "a foreach over keys")
        return [("each", s.name(k[1]), s.expr(k[0]), s.block(k[2]), n)]


def lua_statement(s, n):
    if n.type == "for_statement":
        c = s.field(n, "clause")
        if c.type != "for_numeric_clause" or s.field(c, "step") is not None:
            if c.type == "for_generic_clause" and (m := re.fullmatch(r"\w+\s*,\s*(\w+)\s+in\s+ipairs\((\w+)\)", text(c))):
                return [("each", m[1], ("var", m[2], c), s.block(s.field(n, "body")), n)]
            raise Refused(n, f"the loop {short(c)}")
        return [("range", s.name(s.field(c, "name")), s.expr(s.field(c, "start")), s.expr(s.field(c, "end")), True, s.block(s.field(n, "body")), n)]
    if n.type == "assignment_statement":
        k = s.kids(n)
        a, b = s.named(k[0]), s.named(k[-1])
        if len(a) != 1 or len(b) != 1:
            raise Refused(n, "an assignment to several names")
        target = s.expr(a[0])
        if target[0] == "index" and target[2][:3] == ("bin", "+", ("un", "#", target[1], target[2][2][-1])):
            pass
        return [("set", target, s.expr(b[0]), None, n)]


def lua_expression(s, n):
    if n.type == "unary_expression" and text(n).startswith("#"):
        return "call", "#", (s.expr(s.named(n)[0]),), n


def cpp_expression(s, n):
    if n.type == "call_expression" and (f := s.field(n, "function")) is not None and f.type == "template_function" and text(f).startswith("static_cast<"):
        return "call", "cast " + text(f)[12:-1].strip(), (s.expr(s.named(s.field(n, "arguments"))[0]),), n
    return c_expression(s, n)


def c_expression(s, n):
    if n.type == "cast_expression":
        return "call", "cast " + text(s.field(n, "type")).strip(), (s.expr(s.field(n, "value")),), n


def cast(field_type="type", field_value="value"):
    def f(s, n):
        if n.type in ("cast_expression", "type_cast_expression", "as_expression"):
            k = s.named(n)
            t, v = (k[0], k[1]) if n.type == "cast_expression" else (k[1], k[0])
            return "call", "cast " + text(t).strip(), (s.expr(v),), n
    return f


def kotlin_statement(s, n):
    if n.type == "for_statement":
        k = s.named(n)
        return [s.over(s.name(k[0]), k[1], s.block(k[-1]), n)]
    if n.type == "if_expression":
        k = s.kids(n)
        c = s.field(n, "condition")
        a, b = s.field(n, "consequence"), s.field(n, "alternative")
        return [("if", s.expr(c), s.block(a) if a is not None else [], s.block(b) if b is not None else [], n)]


def go_statement(s, n):
    if n.type == "for_statement" and (r := next((c for c in n.children if c.type == "range_clause"), None)) is not None:
        left, seq = s.field(r, "left"), s.field(r, "right")
        names = s.named(left) if left is not None else []
        body = s.block(s.field(n, "body"))
        if len(names) == 2 and text(names[0]) == "_":
            return [("each", s.name(names[1]), s.expr(seq), body, n)]
        if len(names) == 1:
            e = s.expr(seq)
            return [("range", s.name(names[0]), ("int", 0, n), ("call", "len of", (e,), n), False, body, n)]
        raise Refused(n, f"the loop {short(r)}")
    if n.type == "for_statement" and not any(c.type == "for_clause" for c in n.children):
        k = s.named(n)
        return [("while", s.expr(k[0]) if len(k) > 1 else ("bool", True, n), s.block(k[-1]), [], n)]


def casts(table):
    return {f"cast {w}": f"{'i' if t[2] else 'u'}{t[1]}" for w, t in table.items()}


MATH = {f"Math.{n}": n for n in ("trunc", "floor", "min", "max", "abs")}
P = Profile
C_KNOWN = {**casts(C_WIDTHS), "abs": "abs", "labs": "abs"}
JS = dict(comment="//", int=DOUBLE, over="trap", division={"/": "float", "%": "truncmod"}, known={**MATH, "Math.ceil": "ceil"}, methods={"length": "len"}, pushes=("push",),
          ops={"===": "==", "!==": "!="}, words={"undefined": ("none",)})
C = dict(comment="//", int=I32, over="trap", over_unsigned="wrap", shift="within", promote=32, native=C_WIDTHS, words={"NULL": ("none",)}, text_equal=False, stops=("abort", "exit"))

ALL = [
    P("javascript", "JavaScript", (".js", ".mjs", ".cjs"), "javascript", **JS),
    P("python", "Python", (".py",), "python", "#", BIG, division={"/": "float", "//": "floor", "%": "floormod"}, index="from_end", ops={"//": "//"}, level=BITS,
      known={"len": "len", "min": "min", "max": "max", "abs": "abs", "int": "same"}, methods={}, pushes=("append",),
      assigns={**C_LIKE, "//=": "//"}, hooks={"statement": python_statement, "expression": python_expression, "range": python_range}),
    P("java", "Java", (".java",), "java", "//", I32, shift="mask", promote=32, known={**MATH, "Math.floorDiv": "divfloor", "Math.floorMod": "floormod", **casts({"int": I32, "long": I64})},
      native={"int": I32, "long": I64, "short": I16}, methods={"length": "len"}, text_equal=False, hooks={"expression": cast()}),
    P("php", "PHP", (".php",), "php", "//", I64, "trap", division={"/": "float", "%": "truncmod"}, known={"count": "len", "intdiv": "divtrunc", "min": "min", "max": "max", "abs": "abs"},
      ops={"===": "==", "!==": "!="}, words={"null": ("none",)}, native={"int": I64}, shift="count", hooks={"statement": php_statement}),
    P("csharp", "C#", (".cs",), "csharp", "//", I32, shift="mask", promote=32, known={"Math.Min": "min", "Math.Max": "max", "Math.Abs": "abs or stop", **casts({"int": I32, "long": I64})},
      native={"int": I32, "long": I64, "short": I16, "byte": U8, "uint": U32, "ulong": U64}, methods={"Length": "len", "Count": "len"}, pushes=("Add",), hooks={"expression": cast()}),
    P("typescript", "TypeScript", (".ts", ".mts", ".tsx"), "typescript", **JS),
    P("cpp", "C++", (".cpp", ".cc", ".cxx", ".hpp"), "cpp", known={**C_KNOWN, "std.min": "min", "std.max": "max", "std.abs": "abs"}, len=U64, methods={"size": "len"}, pushes=("push_back",),
      hooks={"expression": cpp_expression}, **C),
    P("ruby", "Ruby", (".rb",), "ruby", "#", BIG, division={"/": "floor", "%": "floormod"}, index="from_end", methods={"length": "len", "size": "len", "abs": "abs"}, pushes=("push", "append"),
      stops=("raise",), last_value=True, words={"nil": ("none",)}, hooks={"statement": ruby_statement, "range": pair("..", "...")}),
    P("c", "C", (".c", ".h"), "c", known=C_KNOWN, hooks={"expression": c_expression}, **C),
    P("swift", "Swift", (".swift",), "swift", "//", I64, "trap", infers=True, level={**FLAT, "|": 9, "^": 9, "&": 10, "<<": 11, ">>": 11}, regroup=True, known={"min": "min", "max": "max", "abs": "abs", "Int": "i64"}, native={"Int": I64, "Int32": I32, "Int64": I64},
      methods={"count": "len"}, pushes=("append",), stops=("fatalError", "preconditionFailure"), last_value=True, words={"nil": ("none",)},
      hooks={"expression": swift_expression, "callee": swift_callee, "statement": swift_statement, "range": pair("...", "..<")}),
    P("go", "Go", (".go",), "go", "//", I64, shift="count", level={**FLAT, "<<": 10, ">>": 10, "&": 10, "|": 9, "^": 9}, known={"len": "len", "len of": "len", "min": "min", "max": "max", **{t: w for t, w in (("int", "i64"), ("int64", "i64"), ("int32", "i32"))}},
      native={"int": I64, "int64": I64, "int32": I32, "int16": I16, "uint8": U8, "byte": U8, "uint32": U32, "uint64": U64, "uint": U64}, stops=("panic",),
      assigns={**C_LIKE, ":=": "="}, words={"nil": ("none",)}, hooks={"statement": go_statement}),
    P("r", "R", (".r",), "r", "#", I32, "trap", least=-2 ** 31 + 1, division={"//": "floor", "%": "floormod", "/": "float"}, base=1, ops={"%/%": "//", "%%": "%"}, level={**FLAT, "//": 11, "%": 11}, integer=r"(-?\d+)L?", last_value=True,
      known={"length": "len", "min": "min", "max": "max", "abs": "abs", "floor": "floor", "trunc": "trunc"}, assigns={"<-": "=", "=": "="}, words={"TRUE": ("bool", True), "FALSE": ("bool", False), "NULL": ("none",)},
      hooks={"role": r_role, "statement": r_statement, "range": r_range}),
    P("shell", "Shell", (".sh", ".bash"), "bash", "#", I64, shift="refuse", known={"#": "len"}, hooks={"expression": bash_expression, "statement": bash_statement},
      roles={"variable_assignment": "assign", "simple_expansion": "name", "command": "call"}),
    P("kotlin", "Kotlin", (".kt",), "kotlin", "//", I32, known={"minOf": "min", "maxOf": "max", "Math.floorDiv": "divfloor", "Math.floorMod": "floormod"}, native={"Int": I32, "Long": I64, "Short": I16, "IntArray": I32, "LongArray": I64},
      methods={"size": "len", "toInt": "i32", "toLong": "i64", "floorDiv": "divfloor", "mod": "floormod"}, pushes=("add",), stops=("error",),
      hooks={"statement": kotlin_statement, "range": pair("..", "until", "..<")}),
    P("scala", "Scala", (".scala", ".sc"), "scala", "//", I32, shift="mask", promote=32, known={**MATH, "math.min": "min", "math.max": "max", "math.abs": "abs", "Math.floorMod": "floormod"},
      native={"Int": I32, "Long": I64}, methods={"length": "len", "size": "len", "toInt": "i32", "toLong": "i64"}, last_value=True, calls_index=True, regroup=True, level={**LEVEL, "<<": 7, ">>": 7},
      hooks={"statement": scala_statement, "range": scala_range}),
    P("powershell", "PowerShell", (".ps1", ".psm1"), "powershell", "#", I32, "trap", division={"/": "float", "%": "truncmod"}, ignores_case=True,
      known={**{f"math.{n}": n for n in ("min", "max", "abs", "floor")}, "math.truncate": "trunc", "[int]": "i32", "[long]": "i64", "[int32]": "i32", "[int64]": "i64"}, native={"int": I32, "long": I64, "int32": I32, "int64": I64},
      methods={"length": "len", "count": "len"}, ops={"-eq": "==", "-ne": "!=", "-lt": "<", "-le": "<=", "-gt": ">", "-ge": ">=", "-and": "and", "-or": "or"}, level={**FLAT, "and": 1, "or": 1},
      prefix={"-": "-", "!": "!", "-not": "!"}, text_equal=False, hooks={"statement": powershell_statement, "expression": powershell_expression}),
    P("dart", "Dart", (".dart",), "dart", "//", I64, shift="refuse", division={"/": "float", "//": "trunc", "%": "euclid"}, ops={"~/": "//"}, level={**BITS, "==": 2.5, "!=": 2.5}, regroup=True, native={"int": I64},
      methods={"length": "len", "abs": "abs"}, pushes=("add",), known={"min": "min", "max": "max"},
      hooks={"expression": dart_expression, "statement": dart_statement}),
    P("objc", "Objective-C", (".m",), "objc", known=C_KNOWN, hooks={"expression": c_expression}, **C),
    P("rust", "Rust", (".rs",), "rust", "//", I32, "trap", shift="within", infers=True, len=U64, level=BITS, native={**{w: ("int", int(w[1:]), w[0] == "i") for w in ("i16", "i32", "i64", "u8", "u32", "u64")}, "usize": U64, "isize": I64},
      known=casts({**{w: ("int", int(w[1:]), w[0] == "i") for w in ("i32", "i64", "u32", "u64", "u8")}, "usize": U64}), methods={"len": "len", "abs": "abs", "min": "min", "max": "max",
      "rem_euclid": "floormod"}, pushes=("push",), last_value=True, words={"None": ("none",)}, hooks={"statement": rust_statement, "expression": cast(), "range": pair("..=", "..")}),
    P("sql", "SQL", (".sql",), "sql", "--", I32, "trap", base=1, ops={"=": "==", "<>": "!="}, level=FLAT, assigns={}, native={"integer": I32, "int": I32, "bigint": I64}, ignores_case=True,
      known={"abs": "abs", "cardinality": "len", "least": "min", "greatest": "max", "div": "divtrunc", "mod": "truncmod"}, hooks={"expression": sql_expression}, last_value=True),
    # one bit less than the numbers have: mod(a, b) goes by way of a product that may be b more than a
    P("matlab", "MATLAB", (".m",), "matlab", "%", ("int", 53, True), "trap", division={"/": "float"}, base=1, calls_index=True, ops={"~=": "!="}, level=FLAT, prefix={"-": "-", "~": "!"},
      known={"numel": "len", "length": "len", "floor": "floor", "fix": "trunc", "min": "min", "max": "max", "abs": "abs", "mod": "floormod", "rem": "truncmod"}, stops=("error",), text_equal=False,
      hooks={"statement": matlab_statement}),
    P("perl", "Perl", (".pl", ".pm"), "perl", "#", DOUBLE, "trap", division={"/": "float", "%": "floormod"}, index="from_end", known={"int": "trunc", "scalar": "len", "abs": "abs"}, stops=("die",),
      words={"undef": ("none",)}, last_value=True, text_equal=False, hooks={"statement": perl_statement, "expression": perl_expression},
      roles={"relational_expression": "none_", "return_expression": "return"}),
    P("fortran", "Fortran", (".f90", ".f95", ".f03", ".f08"), "fortran", "!", I32, "trap", base=1, calls_index=True, ignores_case=True, ops={"/=": "!=", ".and.": "and", ".or.": "or", ".eq.": "==", ".ne.": "!=",
      ".lt.": "<", ".le.": "<=", ".gt.": ">", ".ge.": ">="}, level=FLAT, prefix={"-": "-", ".not.": "!"}, assigns={"=": "="}, native={"integer": I32}, division={"/": "trunc", "%": None},
      known={"size": "len", "mod": "truncmod", "modulo": "floormod", "min": "min", "max": "max", "abs": "abs"}, hooks={"statement": fortran_statement, "expression": fortran_expression}),
    P("pascal", "Object Pascal", (".pas", ".pp", ".dpr"), "pascal", "//", I32, "trap", ignores_case=True, ops={"=": "==", "<>": "!=", "div": "//", "mod": "%"}, division={"/": "float", "//": "trunc", "%": "truncmod"}, level={**dict.fromkeys(("==", "!=", "<", "<=", ">", ">="), 1), "or": 9, "+": 9, "-": 9, "and": 10, "*": 10, "/": 10, "//": 10, "%": 10},
      assigns={":=": "="}, native={"integer": I32, "longint": I32, "int64": I64, "cardinal": U32}, known={"length": "len", "high": "last", "min": "min", "max": "max", "abs": "abs"},
      hooks={"statement": pascal_statement}),
    P("lua", "Lua", (".lua",), "lua", "--", I64, division={"/": "float", "//": "floor", "%": "floormod"}, base=1, ops={"//": "//", "~=": "!="}, level=BITS, known={"#": "len", "math.min": "min", "math.max": "max", "math.abs": "abs"}, stops=("error",), assigns={"=": "="}, hooks={"statement": lua_statement, "expression": lua_expression}),
    P("cobol", "COBOL", (".cbl", ".cob"), "cobol", "      *", ("int", 61, True), "trap", division={"/": "float"}, base=1, promote=61, ignores_case=True, known=cobol.KNOWN,
      roles={"call_statement": "call"}, hooks={"callee": cobol.callee}),
    P("julia", "Julia", (".jl",), "julia", "#", I64, division={"/": "float", "//": "trunc", "%": "truncmod"}, base=1, ops={"\u00f7": "//", "//": None, "&": None, "|": None, "<<": None, ">>": None},
      level={"or": 1, "and": 2, **dict.fromkeys(("==", "!=", "<", "<=", ">", ">="), 3), "+": 8, "-": 8, "*": 9, "/": 9, "//": 9, "%": 9}, native={"Int": I64, "Int64": I64}, last_value=True,
      known={"div": "divtrunc", "fld": "divfloor", "rem": "truncmod", "mod": "floormod", "min": "min", "max": "max", "abs": "abs", "length": "len", "lastindex": "len"},
      stops=("error", "throw"), assigns={"=": "="}, hooks={"statement": julia_statement, "expression": julia_expression, "range": julia_range}),
    P("zig", "Zig", (".zig",), "zig", "//", I32, "trap", infers=True, len=U64, level=BITS, native=ZIG,
      known={**{w: f"{'i' if t[2] else 'u'}{t[1]}" for w, t in ZIG.items()}, "len": "len", **{x: x for x in ZIG_CALLS.values()}}, roles={"INTEGER": "int", "IDENTIFIER": "name", "BuildinTypeExpr": "other"},
      hooks={"statement": zig_statement, "expression": zig_expression}),
    P("ada", "Ada", (".adb",), "ada", "--", I32, "trap", base=1, calls_index=True, ignores_case=True, ops={"mod": "%", "rem": "%"}, native={"integer": I32, "long_long_integer": I64},
      known={"abs": "abs", "min": "min", "max": "max", "mod": "floormod", "rem": "truncmod", "'length": "len"}, hooks={"statement": words.ada_statement, "expression": words.ada_expression}),
]
# Languages that join texts with an operator of their own, and how tightly it binds there; and Perl's comparisons of texts
for _name, _ops in (("php", {".": "join"}), ("lua", {"..": "join"}), ("perl", {".": "join", "eq": "same", "ne": "differs"})):
    _p = next(x for x in ALL if x.name == _name)
    _p.ops = {**_p.ops, **_ops}
    _p.level = {**_p.level, "join": _p.level["+"] - (0 if _name == "perl" else 0.5), "same": _p.level["=="], "differs": _p.level["!="]}
def also(name, hook):
    """One more reading of an expression in a language, asked before the one it has."""
    p = next(x for x in ALL if x.name == name)
    old = p.hooks.get("expression")
    p.hooks = {**p.hooks, "expression": lambda s, n: hook(s, n) or (old(s, n) if old else None)}


def rust_format(s, n):
    """format!("seat {}", name): a text with names put into it, and nothing else in the braces."""
    if n.type == "macro_invocation" and (m := re.fullmatch(r'format!\(\s*"(?:[^"{}\\]|\{\})*"((?:\s*,\s*[A-Za-z_]\w*)*)\s*\)', text(n))):
        names = re.findall(r"[A-Za-z_]\w*", m[1])
        if text(n).count("{}") == len(names):
            return ("format", tuple(("var", x, n) for x in names), n) if names else ("text", text(n), n)


def objc_text(s, n):
    if n.type == "message_expression" and (m := re.fullmatch(r'\[\s*(\w+|@"[^"\\]*")\s+(isEqualToString|stringByAppendingString):\s*(\w+|@"[^"\\]*")\s*\]', text(n))):
        a, b = (("text", x, n) if x.startswith("@") else ("var", x, n) for x in (m[1], m[3]))
        return "bin", "same" if m[2] == "isEqualToString" else "join", a, b, n


def cpp_text(s, n):
    """== of a std::string compares what it says; of a char pointer it does not, and stays unread."""
    if n.type != "binary_expression" or len(k := s.kids(n)) != 3 or text(k[1]) not in ("==", "!="):
        return None
    top = n
    while top.parent is not None and top.type != "function_definition":
        top = top.parent
    head = text(top).split("{")[0]
    if any(x.type == "identifier" and re.search(rf"std::w?string(_view)?\s*(const\s*)?&*\s*{re.escape(text(x))}\s*[,)]", head) for x in (k[0], k[2])):
        return "bin", "same" if text(k[1]) == "==" else "differs", s.expr(k[0]), s.expr(k[2]), n


def powershell_text(s, n):
    if n.type == "expandable_string_literal" and "$" not in text(n) and "`" not in text(n):
        return "text", text(n), n


def java_boxed(s, n):
    """An Integer is an object: == asks whether two of them are the same object."""
    if n.type == "local_variable_declaration" and (t := n.child_by_field_name("type")) is not None:
        if re.fullmatch(r"(java\.lang\.)?(Integer|Long|Short|Byte|Character|Boolean)", text(t)):
            raise Refused(n, f"{text(t)}: == compares such objects and not their values. Write int, long or boolean")
        if text(t) == "var" and re.search(r"\.\s*get(OrDefault)?\s*\(", text(n)):
            raise Refused(n, "var of what a map gives is an object, and == would compare objects. Write int, long or boolean")


def zig_text(s, n):
    if n.type == "SuffixExpr" and (m := re.fullmatch(r'std\.mem\.eql\(\s*u8\s*,\s*(\w+|"[^"\\]*")\s*,\s*(\w+|"[^"\\]*")\s*\)', text(n))):
        return "bin", "same", *(("text", x, n) if x.startswith('"') else ("var", x, n) for x in m.groups()), n


def bash_text(s, n):
    """[[ $a == "word" ]] (quoted, so that it is no pattern), and "seat $name": in double quotes a value stands as it is."""
    if n.type == "test_command" and (m := re.fullmatch(r'\[\[\s*\$(\w+)\s*(==|!=)\s*"([^"$`\\]*)"\s*\]\]', text(n))):
        return "bin", "same" if m[2] == "==" else "differs", ("var", m[1], n), ("text", m[3], n), n
    if n.type == "string" and (m := re.fullmatch(r'"((?:[^"$`\\]|\$[A-Za-z_]\w*)*)"', text(n))) and not re.fullmatch(r"\$\w+", m[1]):
        names = re.findall(r"\$([A-Za-z_]\w*)", m[1])
        return ("format", tuple(("var", x, n) for x in names), n) if names else ("text", text(n), n)


also("shell", bash_text)
also("zig", zig_text)
also("java", java_boxed)
_p = next(x for x in ALL if x.name == "java")
_p.hooks = {**_p.hooks, "statement": lambda s, n, old=_p.hooks.get("statement"): java_boxed(s, n) or (old(s, n) if old else None)}
also("rust", rust_format)
also("objc", objc_text)
also("cpp", cpp_text)
also("powershell", powershell_text)
for _name, _ops in (("powershell", {"-ceq": "same", "-cne": "differs"}), ("fortran", {"//": "join"}), ("sql", {"||": "join"})):
    _p = next(x for x in ALL if x.name == _name)
    _p.ops = {**_p.ops, **_ops}
    _p.level = {**_p.level, "join": _p.level["+"], "same": _p.level["=="], "differs": _p.level["!="]}
# functions of the library that compare two texts, or join them
for _name, _known in (("c", {"strcmp": "compare3"}), ("cpp", {"strcmp": "compare3"}), ("objc", {"strcmp": "compare3"}), ("matlab", {"strcmp": "sametext"}),
                      ("zig", {"std.mem.eql": "sametext"}), ("r", {"paste0": "jointext"})):
    _p = next(x for x in ALL if x.name == _name)
    _p.known = {**_p.known, **_known}
for _p in ALL:                                                  # by the language's rules, or by what an x86 processor does with it
    _p.edge = {"csharp": "/%", "julia": "/", **dict.fromkeys(("c", "cpp", "objc", "swift", "rust", "fortran", "pascal", "zig"), "%")}.get(_p.name, "")
BY = {p.name: p for p in ALL}
# The other SQLs: dialects of one language, not two more in the table of languages. Read by sqlw.py and not by tree-sitter
_SQL = dict(comment="--", over="trap", level=FLAT, assigns={}, ignores_case=True, text_equal=False, edge="/")
BY["mysql"] = P("mysql", "MySQL", (".sql",), "sql", int=I64, promote=64, known={"abs": "abs", "min": "min", "max": "max", "div": "divtrunc", "mod": "truncmod"},
                division={"/": "float", "%": "truncmod"}, **_SQL)
BY["sqlite"] = P("sqlite", "SQLite", (".sql",), "sql", int=I64, promote=64, known={"abs": "abs", "min": "min", "max": "max", "div": "divtrunc", "mod": "truncmod"},
                 division={"/": "trunc", "%": "truncmod"}, **_SQL)
BY["plpgsql"] = P("plpgsql", "PL/pgSQL", (".sql",), "sql", int=I32, known={"abs": "abs", "min": "min", "max": "max", "div": "divtrunc", "mod": "truncmod"},
                  division={"/": "trunc", "%": "truncmod"}, **_SQL)
DIALECTS = ("mysql", "sqlite", "plpgsql")
