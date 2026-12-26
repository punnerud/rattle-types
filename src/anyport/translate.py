"""rattle-types translate FILE --to LANGUAGE: the functions of a file, written in another language.

Only a function that is PROVED is written: no division by 0, no index outside a list, and no number that leaves its range (the source is
checked as if every overflow stopped it, so that nothing depends on how a language goes round). What is left to differ between
languages, how a quotient and a rest are rounded, is written out. The result is then checked again as the other language's own code.
Names and comments are kept. What cannot be written is said, with its line, and nothing of that function is written.
"""
import copy
import re
from types import SimpleNamespace

from . import check
from .syntax import Refused, place, text, walk

LISTS = {"list": "int", "bools": "bool"}                       # the kinds that are lists, and what an item is
TARGETS = ("python", "javascript", "typescript", "java", "c", "go")
END = {"python": ".py", "javascript": ".js", "typescript": ".ts", "java": ".java", "c": ".c", "go": ".go"}
KEPT = {"python": "and as assert async await break class continue def del elif else except finally for from global if import in is lambda None nonlocal not or pass raise return True False try while with yield abs min max len range int",
        "javascript": "arguments await break case catch class const continue debugger default delete do else enum eval export extends false finally for function if implements import in instanceof interface let new null package private protected public return static super switch this throw true try typeof var void while with yield Math",
        "java": "abstract assert boolean break byte case catch char class const continue default do double else enum extends final finally float for goto if implements import instanceof int interface long native new package private protected public return short static strictfp super switch synchronized this throw throws transient try void volatile while Math",
        "c": "auto break case char const continue default do double else enum extern float for goto if inline int long register restrict return short signed sizeof static struct switch typedef union unsigned void volatile while bool true false abs",
        "go": "break case chan const continue default defer else fallthrough for func go goto if import interface map package range return select struct switch type var len int min max bool true false"}
KEPT["typescript"] = KEPT["javascript"] + " any number boolean string type"
PRECEDENCE = {"or": 1, "and": 2, "==": 3, "!=": 3, "<": 4, "<=": 4, ">": 4, ">=": 4, "+": 5, "-": 5, "*": 6, "/": 6, "//": 6, "%": 6, "un": 7, "atom": 9}


class Cannot(Exception):
    def __init__(self, n, why):
        self.line, self.why = place(n)[0], why


class Out:
    """One function, written. `kinds` of its names: "int", "bool" or "list"."""

    def __init__(self, to, source, sig, functions, style=()):
        self.to, self.p, self.sig, self.functions, self.style = to, source, sig, functions, style
        self.helpers, self.kinds, self.low, self.high = set(), {}, {}, {}
        self.items = {}                                        # lists whose items are never negative
        self.up = set()                                        # locals that are never negative, whatever the loops do
        self.sized = {name: size for name, size in sig.sizes.items() if type(size) is str}
        for name, t in sig.params:
            self.kinds[name] = kind(t)
            if t[0] in ("int", "must") and t[0] == "must":
                self.low[name] = max((bound(c) for c in t[2] if bound(c) is not None), default=None)
                self.high[name] = min((above(c) for c in t[2] if above(c) is not None), default=None)

    def name(self, x, n):
        if x in KEPT[self.to].split():
            raise Cannot(n, f"`{x}` is a word of {self.to}: rename it first")
        return x

    # ---- what is known of a value, to see whether a plain division rounds as the source does
    def least(self, e):
        return self.ends(e)[0]

    def ends(self, e):
        """(the least, the greatest) that the value can be; None where nothing is known."""
        tag, no = e[0], (None, None)
        if tag == "int":
            return e[1], e[1]
        if tag == "var":
            low = self.low.get(e[1])
            return 0 if low is None and e[1] in self.up else low, self.high.get(e[1])
        if tag == "index":
            return (self.items.get(e[1][1]) if e[1][0] == "var" else None), None
        if tag == "store":
            lo, hi = self.ends(e[5])
            return max(e[2], lo) if lo is not None else e[2], min(e[3], hi) if hi is not None else e[3]
        if tag == "if":
            (a, b), (c, d) = self.ends(e[2]), self.ends(e[3])
            return least_of(a, c), None if None in (b, d) else max(b, d)
        if tag == "method":
            return (0, None) if self.p.methods.get(e[2]) == "len" else no
        if tag == "call":
            how = self.p.known.get(e[1])
            if how in ("min", "max") and len(e[2]) == 2:
                (a, b), (c, d) = self.ends(e[2][0]), self.ends(e[2][1])
                some = lambda f, x, y: f(z for z in (x, y) if z is not None) if (x, y) != no else None
                return (least_of(a, c), some(min, b, d)) if how == "min" else (some(max, a, c), None if None in (b, d) else max(b, d))
            if how in ("ceil", "floor", "trunc") and len(e[2]) == 1 and e[2][0][0] == "bin" and e[2][0][1] == "/":
                (a, b), (c, d) = self.ends(e[2][0][2]), self.ends(e[2][0][3])
                up = c - 1 if how == "ceil" and c is not None else 0
                return no if None in (a, c) or a < 0 or c < 1 else (0 if d is None else a // d, None if b is None else (b + up) // c)
            if how is None and (got := self.functions.get(self.p.fold(e[1].split(".")[-1].split("::")[-1]))):
                return got[2]
            return (0, None) if how in ("len", "abs") else no
        if tag != "bin" or e[1] not in ("+", "-", "*", "/", "//", "%"):
            return no
        (a, b), (c, d) = self.ends(e[2]), self.ends(e[3])
        if e[1] == "+":
            return None if None in (a, c) else a + c, None if None in (b, d) else b + d
        if e[1] == "-":
            return None if None in (a, d) else a - d, None if None in (b, c) else b - c
        if None in (a, c) or a < 0 or c < (e[1] != "*"):       # below: nothing is negative, so every language rounds the same way
            return no
        if e[1] == "*":
            return a * c, None if None in (b, d) else b * d
        if self.p.division.get(e[1]) in (None, "float"):
            return no
        if e[1] == "%":
            return 0, b if d is None else d - 1
        return 0 if d is None else a // d, None if b is None else b // c

    def never_negative(self, body):
        """Suppose it of every local, and strike those that some statement may set lower, until nothing more falls. What is left holds from
        the first statement on: each one keeps it, if it held before."""
        sets, given = {}, {q for q, _ in self.sig.params}
        items = {q: self.least_item(t) for q, t in self.sig.params if t[0] == "list"}
        def look(b):
            for s in b:
                if s[0] == "set" and s[1][0] == "var":
                    sets.setdefault(s[1][1], []).append(s[2])
                elif s[0] == "aug" and s[1][0] == "var":
                    sets.setdefault(s[1][1], []).append(("bin", s[2], s[1], s[3], s[-1]))
                elif s[0] == "range":
                    sets.setdefault(s[1], []).append(s[2])
                elif s[0] == "each":
                    sets.setdefault(s[1], []).append(("index", s[2], ("int", 0, s[-1]), s[-1]))
                for part in s[1:-1]:
                    if isinstance(part, list):
                        look(part)
        look(body)
        self.items = {q: 0 for q, low in items.items() if low is not None and low >= 0 and q not in sets}
        kept, self.low = self.low, {q: v for q, v in self.low.items() if q not in sets}
        self.up = set(sets) - given
        while fall := {x for x in self.up if any((self.least(e) if self.least(e) is not None else -1) < 0 for e in sets[x])}:
            self.up -= fall
        self.low = kept

    def least_item(self, t):
        return max((bound(c) for c in t[1][2] if bound(c) is not None), default=None) if t[1][0] == "must" else None

    def learn(self, name, ends):
        self.low[name], self.high[name] = ends

    def suppose(self, c, holds):
        """What a condition says of a name, where it holds or does not: x < 5, and what `and` or `or` joins."""
        if c[0] == "un" and c[1] == "!":
            return self.suppose(c[2], not holds)
        if c[0] == ("and" if holds else "or"):
            self.suppose(c[1], holds)
            return self.suppose(c[2], holds)
        if c[0] != "bin" or c[1] not in ("<", "<=", ">", ">=", "=="):
            return None
        op, l, r = c[1], c[2], c[3]
        if l[0] == "int" and r[0] == "var":
            op, l, r = {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "==": "=="}[op], r, l
        if l[0] != "var" or r[0] != "int" or op == "==" and not holds:
            return None
        if not holds:
            op = {"<": ">=", "<=": ">", ">": "<=", ">=": "<"}[op]
        low, high = self.ends(l)
        least = {">": r[1] + 1, ">=": r[1], "==": r[1]}.get(op)
        most = {"<": r[1] - 1, "<=": r[1], "==": r[1]}.get(op)
        self.learn(l[1], (low if least is None else least if low is None else max(low, least), high if most is None else most if high is None else min(high, most)))

    def forget(self, body):
        for x in assigned(body):
            self.learn(x, (None, None))

    # ---- expressions: (text, how tightly it holds together, its kind)
    def ex(self, e):
        tag = e[0]
        if tag == "int":
            return (str(e[1]), 9 if e[1] >= 0 else 7, "int")
        if tag == "bool":
            word = {"python": ("False", "True")}.get(self.to, ("false", "true"))
            return (word[bool(e[1])], 9, "bool")
        if tag == "var":
            if e[1] not in self.kinds:
                raise Cannot(e[-1], f"{e[1]} is not a parameter or a local that is set")
            return (self.name(e[1], e[-1]), 9, self.kinds[e[1]])
        if tag == "bin":
            return self.binary(e[1], e[2], e[3], e[-1])
        if tag in ("and", "or"):
            a, b = self.ex(e[1]), self.ex(e[2])
            if a[2] != "bool" or b[2] != "bool":
                raise Cannot(e[-1], f"`{tag}` of values that are not true or false")
            op = tag if self.to == "python" else {"and": "&&", "or": "||"}[tag]
            return (f"{wrap(a, PRECEDENCE[tag])} {op} {wrap(b, PRECEDENCE[tag] + 1)}", PRECEDENCE[tag], "bool")
        if tag == "un":
            a = self.ex(e[2])
            if e[1] == "!":
                if a[2] != "bool":
                    raise Cannot(e[-1], "`not` of a number")
                return (f"not {wrap(a, 3)}", 2.5, "bool") if self.to == "python" else (f"!{wrap(a, 8)}", 7, "bool")
            if e[1] == "-":
                return (f"-{wrap(a, 8)}", 7, "int")
            if e[1] == "+":
                return a
            raise Cannot(e[-1], f"the operator {e[1]}")
        if tag == "if":
            c, a, b = self.ex(e[1]), self.ex(e[2]), self.ex(e[3])
            if self.to == "go":
                raise Cannot(e[-1], "Go has no `a if c else b` in the middle of an expression")
            if self.to == "python":
                return (f"{wrap(a, 1)} if {wrap(c, 1)} else {wrap(b, 1)}", 0.5, a[2])
            return (f"{wrap(c, 1)} ? {wrap(a, 1)} : {wrap(b, 1)}", 0.5, a[2])
        if tag == "index":
            xs, i = self.ex(e[1]), self.ex(e[2])
            if xs[2] not in LISTS:
                raise Cannot(e[-1], "an item of something that is no list")
            if self.p.base:                                    # the languages written here count from 0
                i = (str(e[2][1] - self.p.base), 9, "int") if e[2][0] == "int" else (f"{wrap(i, 5)} - {self.p.base}", 5, "int")
            least = self.least(e[2])
            if self.p.index == "from_end" and (least is None or least < 0):
                raise Cannot(e[-1], "an index that may count from the end")
            return (f"{wrap(xs, 9)}[{i[0]}]", 9, LISTS[xs[2]])
        if tag == "method":
            _, recv, name, args, n = e
            how = self.p.methods.get(name)
            if how == "len" and not args:
                return self.length(recv, n)
            raise Cannot(n, f"the method .{name}()")
        if tag == "call":
            return self.call(e[1], e[2], e[-1])
        if tag == "store":                                     # into a PICTURE of COBOL: proved that no digit is lost
            e = e[5]
            if e[0] == "bin" and e[1] == "/" and self.p.division.get("/") == "float":
                return self.divide("trunc", False, e[2], e[3], e[-1])
            return self.ex(e)
        raise Cannot(e[-1], {"list": "a list that is made here", "text": "a text", "format": "a text", "none": "a value that is not there"}.get(tag, f"this: {tag}"))

    def length(self, xs, n):
        a = self.ex(xs)
        if a[2] not in LISTS:
            raise Cannot(n, "the length of something that is no list")
        if self.to == "python":
            return (f"len({a[0]})", 9, "int")
        if self.to == "go":
            return (f"len({a[0]})", 9, "int")
        if self.to == "c":
            if xs[0] != "var" or xs[1] not in self.sized:
                raise Cannot(n, "C does not know how long a list is: write [int; n] in the line")
            return (self.sized[xs[1]], 9, "int")
        return (f"{wrap(a, 9)}.length", 9, "int")

    def binary(self, op, l, r, n):
        a, b = self.ex(l), self.ex(r)
        if op in ("==", "!=", "<", "<=", ">", ">="):
            if self.to in ("javascript", "typescript") and op in ("==", "!="):
                op2 = op + "="
            else:
                op2 = op
            p = PRECEDENCE[op]
            return (f"{wrap(a, p + 1)} {op2} {wrap(b, p + 1)}", p, "bool")
        if a[2] != "int" or b[2] != "int":
            raise Cannot(n, f"`{op}` of something that is no whole number")
        if op in ("+", "-", "*"):
            p = PRECEDENCE[op]
            return (f"{wrap(a, p)} {op} {wrap(b, p + 1)}", p, "int")
        if op in ("/", "%", "//"):
            how = self.p.division.get(op)
            if how == "float" or how is None:
                raise Cannot(n, f"`{op}` does not give a whole number in {self.p.title}")
            return self.divide("floor" if how in ("floor", "floormod") else "trunc", how.endswith("mod"), l, r, n)
        raise Cannot(n, f"the operator {op}")

    def divide(self, rounding, rest, l, r, n):
        """A quotient or a rest, rounded as the source rounds it."""
        a, b = self.ex(l), self.ex(r)
        both = (self.least(l) or 0) >= 0 and self.least(l) is not None and (self.least(r) or 0) > 0
        native = {"python": "floor", "javascript": "trunc", "typescript": "trunc", "java": "trunc", "c": "trunc", "go": "trunc"}[self.to]
        if rest:
            if both or native == rounding:
                return (f"{wrap(a, 6)} % {wrap(b, 7)}", 6, "int")
            if self.to == "java" and rounding == "floor":
                return (f"Math.floorMod({a[0]}, {b[0]})", 9, "int")
            helper = f"{rounding}_mod"
        else:
            if both or native == rounding:
                if self.to == "python":
                    return (f"{wrap(a, 6)} // {wrap(b, 7)}", 6, "int")
                if self.to in ("javascript", "typescript"):
                    return (f"Math.trunc({wrap(a, 6)} / {wrap(b, 7)})", 9, "int")
                return (f"{wrap(a, 6)} / {wrap(b, 7)}", 6, "int")
            if self.to == "java" and rounding == "floor":
                return (f"Math.floorDiv({a[0]}, {b[0]})", 9, "int")
            if self.to in ("javascript", "typescript"):
                return (f"Math.floor({wrap(a, 6)} / {wrap(b, 7)})", 9, "int")
            helper = f"{rounding}_div"
        if r[0] == "int" and r[1] > 0:                         # a helper for this divisor: then its result has exact ends
            self.helpers.add((helper, r[1]))
            return (f"{helper}_{r[1]}({a[0]})", 9, "int")
        self.helpers.add((helper, None))
        return (f"{helper}({a[0]}, {b[0]})", 9, "int")

    def call(self, name, args, n):
        how = self.p.known.get(name)
        if how is None:
            last = self.p.fold(name.split(".")[-1].split("::")[-1])
            got = self.functions.get(last)
            if got is None and last in self.functions:
                raise Cannot(n, f"it calls {last}(), which is not translated")
            if got is None:
                raise Cannot(n, f"{name}() is not a function of this file with a rattle line")
            out = [self.ex(x) for x in args]
            made = ", ".join(x[0] for x in out)
            return (f"{self.name(got[0], n)}({made})", 9, got[1])
        if how == "len" and len(args) == 1:
            return self.length(args[0], n)
        if how in ("divtrunc", "divfloor", "truncmod", "floormod") and len(args) == 2:
            return self.divide("floor" if how in ("divfloor", "floormod") else "trunc", how.endswith("mod"), args[0], args[1], n)
        if how in ("trunc", "floor") and len(args) == 1 and args[0][0] == "bin" and args[0][1] == "/" and self.p.division.get("/") == "float":
            return self.divide(how, False, args[0][2], args[0][3], n)
        if how == "ceil" and len(args) == 1 and args[0][0] == "bin" and args[0][1] == "/" and args[0][3][0] == "int" and args[0][3][1] > 0 and self.p.division.get("/") == "float":
            up, top = args[0][3][1] - 1, args[0][2]            # a / b rounded up is (a + b - 1) / b rounded down
            if top[0] == "bin" and top[1] in ("+", "-") and top[3][0] == "int":
                up, top = up + (top[3][1] if top[1] == "+" else -top[3][1]), top[2]
            return self.divide("floor", False, ("bin", "+" if up > 0 else "-", top, ("int", abs(up), n), n) if up else top, args[0][3], n)
        if how in ("min", "max") and len(args) == 2:
            a, b = self.ex(args[0]), self.ex(args[1])
            if self.to in ("python", "go"):
                return (f"{how}({a[0]}, {b[0]})", 9, "int")
            if self.to in ("java", "javascript", "typescript"):
                return (f"Math.{how}({a[0]}, {b[0]})", 9, "int")
            if all(x[0] in ("var", "int") for x in args):
                return (f"{a[0]} {'<' if how == 'min' else '>'} {b[0]} ? {a[0]} : {b[0]}", 0.5, "int")
            for x, k in ((args[0], args[1]), (args[1], args[0])):      # by a number: then the helper says what comes out at most, or at least
                if how == "min" and k[0] == "int" and k[1] >= 0 and (self.least(x) or 0) >= 0 and self.least(x) is not None or how == "max" and k[0] == "int":
                    self.helpers.add((f"at_{'most' if how == 'min' else 'least'}", k[1]))
                    return (f"at_{'most' if how == 'min' else 'least'}_{str(k[1]).replace('-', 'minus_')}({self.ex(x)[0]})", 9, "int")
            self.helpers.add((f"int_{how}", None))
            return (f"int_{how}({a[0]}, {b[0]})", 9, "int")
        if how == "abs" and len(args) == 1:
            a = self.ex(args[0])
            if self.to == "python":
                return (f"abs({a[0]})", 9, "int")
            if self.to in ("java", "javascript", "typescript"):
                return (f"Math.abs({a[0]})", 9, "int")
            self.helpers.add(("int_abs", None))
            return (f"int_abs({a[0]})", 9, "int")
        raise Cannot(n, f"{name}()")


def wrap(x, need):
    return f"({x[0]})" if x[1] < need else x[0]


def bound(c):
    op, v = c[0], c[1]
    return v if op in ("ge", "eq") and type(v) is int else v + 1 if op == "gt" and type(v) is int else None


def above(c):
    op, v = c[0], c[1]
    return v if op in ("le", "eq") and type(v) is int else v - 1 if op == "lt" and type(v) is int else None


def least_of(a, b):
    return None if None in (a, b) else min(a, b)


def kind(t):
    if t[0] == "list":
        inner = kind(t[1])
        if inner not in ("int", "bool"):
            raise Cannot(None, "a list of something else than whole numbers and booleans")
        return "list" if inner == "int" else "bools"
    if t[0] == "bool":
        return "bool"
    if t[0] in ("int", "must"):
        return "int"
    raise Cannot(None, f"a value of the type {t[0]}")


# ---------------------------------------------------------------- statements

def declare(o, name, k, value):
    to = o.to
    if to == "python":
        return f"{name} = {value}"
    if to in ("javascript", "typescript"):
        return f"let {name} = {value};"
    if to == "go":
        return f"{name} := {value}"
    return f"{ {'int': 'int', 'bool': 'bool' if to == 'c' else 'boolean', 'list': 'int[]'}[k]} {name} = {value};"


def assigned(body, depth=0, out=None):
    """{name: the depth of the outermost block that sets it first}, for the languages that want a declaration."""
    out = {} if out is None else out
    for s in body:
        if s[0] == "set" and s[1][0] == "var":
            out.setdefault(s[1][1], depth)
            out[s[1][1]] = min(out[s[1][1]], depth)
        for part in s[1:-1]:
            if isinstance(part, list):
                assigned(part, depth + 1, out)
    return out


def at_home(body, name):
    """Is the name used in one block only, and set there before anything else? Then it is declared there."""
    using = [s for s in body if mentions(s[:-1], name) or name in assigned([s])]
    s = using[0]
    if s[0] == "set" and s[1][0] == "var" and s[1][1] == name:
        return not mentions(s[2], name)
    if len(using) > 1 or any(mentions(p, name) for p in s[1:-1] if not isinstance(p, list)):
        return False
    inner = [p for p in s[1:-1] if isinstance(p, list) and (mentions(p, name) or name in assigned(p))]
    return len(inner) == 1 and at_home(inner[0], name)


class Writer:
    def __init__(self, o, comments, hoisted):
        self.o, self.comments, self.done = o, comments, set()
        self.hoisted = hoisted                                 # names that are declared at the top of the function
        self.declared = set(hoisted)

    def lines(self, n):
        """The comments that stand before this statement."""
        first = place(n)[0]
        got = [c for line, c in sorted(self.comments.items()) if line < first and line not in self.done]
        self.done |= {line for line in self.comments if line < first}
        return got

    def trail(self, n):
        line = place(n)[0]
        if line in self.comments and line not in self.done:
            self.done.add(line)
            return [self.comments[line]]
        return []

    def block(self, body, indent):
        out = []
        for s in body:
            for c in self.lines(s[-1]):
                out.append(indent + c)
            made = self.stmt(s, indent)
            tail = self.trail(s[-1])
            if tail and made:
                made[0] += "  " + tail[0]
            out += made
        if not out and self.o.to == "python":
            out = [indent + "pass"]
        return out

    def braces(self, head, body, indent, tail="}"):
        if self.o.to == "python":
            return [f"{indent}{head}:", *self.block(body, indent + "    ")]
        head = head if self.o.to == "go" else head
        return [f"{indent}{head} {{", *self.block(body, indent + "    "), indent + tail]

    def paren(self, cond):
        return cond if self.o.to in ("python", "go") else f"({cond})"

    def stmt(self, s, indent):
        o, tag, n = self.o, s[0], s[-1]
        if tag in ("while", "range", "each"):                  # nobody counts the turns: what the loop sets is not known in it, nor after it
            o.forget([s])
            out = self.write(s, indent)
            o.forget([s])
            return out
        return self.write(s, indent)

    def write(self, s, indent):
        o, tag, n = self.o, s[0], s[-1]
        end = "" if o.to in ("python", "go") else ";"
        if tag == "return":
            if s[1] is None:
                raise Cannot(n, "a return without a value")
            e = s[1]
            if e[0] == "if" and o.to == "go":
                c = o.ex(e[1])
                return [*self.braces(f"if {c[0]}", [("return", e[2], e[-1])], indent), *self.stmt(("return", e[3], n), indent)]
            return [f"{indent}return {o.ex(e)[0]}{end}"]
        if tag == "set":
            target, e = s[1], s[2]
            if o.to == "go" and e[0] == "if" and target[0] == "var":       # Go has no `a if c else b`
                name, k = o.name(target[1], n), o.ex(e[2])[2]
                first = []
                if name not in self.declared and name not in o.kinds:
                    first = [indent + f"var {name} {type_name(o.to, k)}"]
                    self.declared.add(name)
                o.kinds.setdefault(target[1], k)
                return [*first, *self.stmt(("if", e[1], [("set", target, e[2], None, n)], [("set", target, e[3], None, n)], n), indent)]
            v = o.ex(e)
            if target[0] == "index":
                return [f"{indent}{o.ex(target)[0]} = {v[0]}{end}"]
            o.learn(target[1], o.ends(e))
            name = o.name(target[1], n)
            new = name not in self.declared and name not in o.kinds
            o.kinds.setdefault(target[1], v[2])
            self.declared.add(name)
            if new:
                return [indent + declare(o, name, v[2], v[0])]
            return [f"{indent}{name} = {v[0]}{end}"]
        if tag == "aug":
            whole = ("bin", s[2], s[1], s[3], n)
            if s[2] in ("/", "%", "//"):
                return self.stmt(("set", s[1], whole, None, n), indent)
            out = [f"{indent}{o.ex(s[1])[0]} {s[2]}= {o.ex(s[3])[0]}{end}"]
            if s[1][0] == "var":
                o.learn(s[1][1], o.ends(whole))
            return out
        if tag == "if":
            c, then, other = s[1], s[2], s[3]
            cond = o.ex(c)
            if cond[2] != "bool":
                raise Cannot(n, "a condition that is a number")
            before = dict(o.low), dict(o.high)
            o.suppose(c, True)
            out = self.braces(f"if {self.paren(cond[0])}", then, indent)
            after = o.low, o.high
            o.low, o.high = before
            o.suppose(c, False)
            if len(other) == 1 and other[0][0] == "if" and not any(line < place(other[0][-1])[0] and line not in self.done for line in self.comments):
                rest = self.write(other[0], indent)            # else if, on one line
                rest[0] = indent + ("el" if o.to == "python" else "else ") + rest[0].lstrip()
                if o.to != "python":
                    out[-1] += " " + rest[0].lstrip()
                    rest = rest[1:]
                out += rest
            elif other:
                rest = self.braces("else", other, indent)
                if o.to != "python":
                    out[-1] += " " + rest[0].lstrip()
                    rest = rest[1:]
                out += rest
            if ends_there(then):                               # only the other way goes on from here
                return out
            if other and ends_there(other):
                o.low, o.high = after
                return out
            for x in after[0].keys() | after[1].keys():         # either branch may have run
                a, b = after[1].get(x), o.high.get(x)
                o.learn(x, (least_of(after[0].get(x), o.low.get(x)), None if None in (a, b) else max(a, b)))
            for x in (o.low.keys() | o.high.keys()) - (after[0].keys() | after[1].keys()):
                o.learn(x, (None, None))
            return out
        if tag == "while":
            c, body, step = s[1], s[2], s[3]
            if step and has(body, "continue"):
                raise Cannot(n, "a loop with `continue` and a step")
            cond = o.ex(c)
            word = "for" if o.to == "go" else "while"
            return self.braces(f"{word} {self.paren(cond[0])}", [*body, *step], indent)
        if tag == "range":
            _, who, low, high, inside, body, n = s
            a, b = o.ex(low), o.ex(high)
            o.kinds[who] = "int"
            least = o.least(low)
            if least is not None:
                o.low[who] = least
            who = o.name(who, n)
            if o.to == "python":
                stop = (f"{wrap(b, 5)} + 1" if inside else b[0])
                return self.braces(f"for {who} in range({stop})" if a[0] == "0" else f"for {who} in range({a[0]}, {stop})", body, indent)
            cmp = "<=" if inside else "<"
            if o.to == "go":
                return self.braces(f"for {who} := {a[0]}; {who} {cmp} {b[0]}; {who}++", body, indent)
            kw = "let" if o.to in ("javascript", "typescript") else "int"
            return self.braces(f"for ({kw} {who} = {a[0]}; {who} {cmp} {b[0]}; {who}++)", body, indent)
        if tag == "each":
            _, who, seq, body, n = s
            xs = o.ex(seq)
            if xs[2] not in LISTS:
                raise Cannot(n, "a loop over something that is no list")
            item = o.kinds[who] = LISTS[xs[2]]
            word = type_name(o.to, item)
            who = o.name(who, n)
            if o.to == "python":
                return self.braces(f"for {who} in {xs[0]}", body, indent)
            if o.to == "go":
                return self.braces(f"for _, {who} := range {xs[0]}", body, indent)
            if o.to in ("javascript", "typescript"):
                return self.braces(f"for (const {who} of {xs[0]})", body, indent)
            if o.to == "java":
                return self.braces(f"for ({word} {who} : {xs[0]})", body, indent)
            size = o.length(seq, n)[0]
            i = f"{who}_i"
            return [f"{indent}for (int {i} = 0; {i} < {size}; {i}++) {{", f"{indent}    {word} {who} = {xs[0]}[{i}];", *self.block(body, indent + "    "), indent + "}"]
        if tag in ("break", "continue"):
            return [f"{indent}{tag}{end}"]
        if tag == "do" and s[1][0] == "call":
            return [f"{indent}{o.ex(s[1])[0]}{end}"]
        raise Cannot(n, {"stop": "an error that is thrown", "push": "a list that grows", "try": "an error that is caught"}.get(tag, f"this statement: {tag}"))


def returned(body):
    if body and body[-1][0] == "do":
        return [*body[:-1], ("return", body[-1][1], body[-1][-1])]
    if body and body[-1][0] == "if":
        s = body[-1]
        return [*body[:-1], (s[0], s[1], returned(s[2]), returned(s[3]), s[-1])]
    return body


def ends_there(body):
    """No run comes out at the end of these statements."""
    return bool(body) and (body[-1][0] in ("return", "break", "continue") or body[-1][0] == "if" and ends_there(body[-1][2]) and ends_there(body[-1][3]))


def given_back(body, out):
    def each(b):
        return [("return", out, s[-1]) if s[0] == "return" else tuple(each(p) if isinstance(p, list) else p for p in s) for s in b]
    body = each(body)
    return body if body and body[-1][0] == "return" else [*body, ("return", out, out[-1])]


def has(body, tag):
    return any(s[0] == tag or any(isinstance(p, list) and has(p, tag) for p in s[1:-1]) for s in body)


# ---------------------------------------------------------------- other ways to write the same, and what each costs

STYLES = ("one_value", "for_each")
COSTS = ("imports", "functions", "lines", "characters")


def cost(text_, order=COSTS):
    """What is cheaper is preferred: by default fewer imports, then fewer functions, fewer lines of code and fewer characters.
    `order` names what counts first; what it leaves out comes after, in the usual order."""
    code = [x.strip() for x in text_.splitlines() if x.strip() and not x.strip().startswith(("#", "//"))]
    counted = {"imports": sum(x.startswith(("import ", "from ", "#include")) for x in code),
               "functions": sum(bool(re.match(r"(def |func |function |(static )?(int|bool|boolean) \w+\()", x)) for x in code),
               "lines": len(code), "characters": sum(map(len, code))}
    return tuple(counted[k] for k in dict.fromkeys((*order, *COSTS)))


def parts_of(x):
    return [p for p in x if isinstance(p, (tuple, list))] if isinstance(x, (tuple, list)) else []


def mentions(x, name):
    if isinstance(x, tuple) and len(x) > 1 and x[0] == "var" and x[1] == name:
        return True
    return any(mentions(p, name) for p in parts_of(x))


def one_value(body, commented):
    """`if c: x = a else: x = b` as one value, and the same for two returns. Not where a comment would lose its place."""
    out = []
    for s in body:
        s = tuple(one_value(p, commented) if isinstance(p, list) else p for p in s)
        if s[0] == "if" and len(s[2]) == 1 and len(s[3]) == 1 and not commented(s[-1]):
            a, b, n = s[2][0], s[3][0], s[-1]
            if a[0] == b[0] == "set" and a[1][0] == b[1][0] == "var" and a[1][1] == b[1][1] and "if" not in (s[1][0], a[2][0], b[2][0]):
                s = ("set", a[1], ("if", s[1], a[2], b[2], n), None, n)
            elif a[0] == b[0] == "return" and a[1] is not None and b[1] is not None and "if" not in (s[1][0], a[1][0], b[1][0]):
                s = ("return", ("if", s[1], a[1], b[1], n), n)
        out.append(s)
    return out


def for_each(body, known, taken):
    """`for i in 0 ..< len(xs)` where i is used only as xs[i]: a loop over the items."""
    def item(x, i, xs, new):
        if isinstance(x, list):
            return [item(p, i, xs, new) for p in x]
        if not isinstance(x, tuple):
            return x
        if len(x) > 3 and x[0] == "index" and x[1][0] == "var" and x[1][1] == xs and x[2][0] == "var" and x[2][1] == i:
            return ("var", new, x[-1])
        return tuple(item(p, i, xs, new) for p in x)

    def stores(b, xs):
        return any((s[0] in ("set", "aug") and s[1][0] == "index" and mentions(s[1], xs)) or (s[0] in ("set", "aug") and s[1][0] == "var" and s[1][1] == xs)
                   or any(stores(p, xs) for p in s[1:-1] if isinstance(p, list)) for s in b)

    out = []
    for s in body:
        s = tuple(for_each(p, known, taken) if isinstance(p, list) else p for p in s)
        if s[0] == "range":
            _, i, low, high, inside, inner, n = s
            xs = length_of(high, known)
            new = next((x for x in ("x", "item", "value") if x not in taken and not mentions(inner, x)), None)
            if xs and new and not inside and low[0] == "int" and low[1] == 0 and not stores(inner, xs):
                changed = item(inner, i, xs, new)
                if not mentions(changed, i):
                    s = ("each", new, ("var", xs, n), changed, n)
        out.append(s)
    return out


def length_of(e, known):
    """xs, if e is the length of xs."""
    if e[0] == "call" and known.get(e[1]) == "len" and len(e[2]) == 1 and e[2][0][0] == "var":
        return e[2][0][1]
    if e[0] == "method" and known.get(e[2]) == "len" and not e[3] and e[1][0] == "var":
        return e[1][1]
    return None


# ---------------------------------------------------------------- a file

# A helper has a rattle line of its own, so that it is proved in the written file like everything else, and every caller has to show
# that its numbers lie where the helper is safe. It divides only numbers that are not negative, which the prover knows exactly
WIDE = "-1000000000 <= self <= 1000000000"
POS = "1 <= self <= 1000000000"
FLOOR_DIV = f"rattle: (a: {WIDE}, b: {POS}) -> int"
FLOOR_MOD = f"rattle: (a: {WIDE}, b: {POS}) -> int"
TRUNC = f"rattle: (a: {WIDE}, b: {WIDE} and self != 0) -> int"
TWO = "rattle: (a: int, b: int) -> int"
ONE = "rattle: (a: -2147483647 <= self <= 2147483647) -> int"
C_DIV = "static int {0}(int a, int b) {{\n{1}\n}}"
JS = "function {0}(a{2}, b{2}){3} {{\n{1}\n}}"
JS_MOD = "    const r = a % b;\n    if (r < 0) {\n        return r + b;\n    }\n    return r;"
HELPERS = {
    "python": {"trunc_div": (TRUNC, "def trunc_div(a, b):\n    q = abs(a) // abs(b)\n    if (a < 0) == (b < 0):\n        return q\n    return -q"),
               "trunc_mod": (TRUNC, "def trunc_mod(a, b):\n    r = abs(a) % abs(b)\n    if a >= 0:\n        return r\n    return -r")},
    "javascript": {"floor_mod": (FLOOR_MOD, JS.format("floor_mod", JS_MOD, "", ""))},
    "typescript": {"floor_mod": (FLOOR_MOD, JS.format("floor_mod", JS_MOD, ": number", ": number"))},
    "c": {"floor_div": (FLOOR_DIV, C_DIV.format("floor_div", "    if (a >= 0) {\n        return a / b;\n    }\n    int q = (-1 - a) / b;\n    return -1 - q;")),
          "floor_mod": (FLOOR_MOD, C_DIV.format("floor_mod", "    int r = a % b;\n    if (r < 0) {\n        return r + b;\n    }\n    return r;")),
          "int_min": (TWO, C_DIV.format("int_min", "    return a < b ? a : b;")), "int_max": (TWO, C_DIV.format("int_max", "    return a > b ? a : b;")),
          "int_abs": (ONE, "static int int_abs(int a) {\n    return a < 0 ? -a : a;\n}")},
    "go": {"floor_div": (FLOOR_DIV, "func floor_div(a int, b int) int {\n\tif a >= 0 {\n\t\treturn a / b\n\t}\n\tq := (-1 - a) / b\n\treturn -1 - q\n}"),
           "floor_mod": (FLOOR_MOD, "func floor_mod(a int, b int) int {\n\tr := a % b\n\tif r < 0 {\n\t\treturn r + b\n\t}\n\treturn r\n}"),
           "int_abs": (ONE, "func int_abs(a int) int {\n\tif a < 0 {\n\t\treturn -a\n\t}\n\treturn a\n}")},
}


# for a divisor that is a number: shorter, and the prover sees both ends of what comes out
BY_NUMBER = {"c": "static int floor_div(int a) {\n    if (a >= 0) {\n        return a / b;\n    }\n    return -((-a + b - 1) / b);\n}",
             "go": "func floor_div(a int) int {\n\tif a >= 0 {\n\t\treturn a / b\n\t}\n\treturn -((-a + b - 1) / b)\n}"}


def helper_name(name, by):
    return name if by is None else f"{name}_{str(by).replace('-', 'minus_')}"


def helper(to, name, by):
    """(its rattle line, its code). For a divisor that is a number, that number is written in, and the line says what comes out at most."""
    if name in ("at_most", "at_least"):
        most = name == "at_most"
        line = f"rattle: (a: 0 <= self <= 2147483647) -> 0 <= self <= {by}" if most else f"rattle: (a: int) -> {by} <= self"
        return line, f"static int {helper_name(name, by)}(int a) {{\n    return a {'<' if most else '>'} {by} ? a : {by};\n}}"
    line, code = HELPERS[to][name]
    if by is None:
        return line, code
    if name == "floor_div":
        code = BY_NUMBER[to].replace("+ b - 1", f"+ {by - 1}")
    far = 10 ** 9
    low, high = {"floor_div": (-((far + by - 1) // by), far // by), "floor_mod": (0, by - 1), "trunc_div": (-(far // by), far // by), "trunc_mod": (1 - by, by - 1)}[name]
    code = re.sub(r"(,\s*(int )?b( int|: number)?)(?=[,)])", "", code, count=1).replace(f"{name}(", f"{name}_{by}(", 1)
    code = code.replace("abs(b)", str(by)).replace("(a < 0) == (b < 0)", "a >= 0")
    return f"rattle: (a: {WIDE}) -> {low} <= self <= {high}", re.sub(r"\bb\b", str(by), code)


NAMED = re.compile(r"\s*--\s*name\s*:")                        # the line that names a SQLite query is no comment about it


def comment_text(c, to):
    """A comment of the source, written as one of the target."""
    body = re.sub(r"^\s*(//+|#+|--+|/\*+|\*)\s?|\s*\*+/\s*$", "", c.strip())
    body = re.sub(r"\n\s*\*?\s?", " ", body).strip()
    return f"{'#' if to == 'python' else '//'} {body}".rstrip()


def type_name(to, k):
    return {"python": {"int": "int", "bool": "bool", "list": "list[int]", "bools": "list[bool]"}, "typescript": {"int": "number", "bool": "boolean", "list": "number[]", "bools": "boolean[]"},
            "java": {"int": "int", "bool": "boolean", "list": "int[]", "bools": "boolean[]"}, "c": {"int": "int", "bool": "bool", "list": "const int *", "bools": "const bool *"},
            "go": {"int": "int", "bool": "bool", "list": "[]int", "bools": "[]bool"}}.get(to, {}).get(k)


def line_of(f, to, result):
    """The rattle line of a function, written again."""
    out = []
    for q, t in f.sig.params:
        s = said(t)
        if t[0] == "list" and f.sig.sizes.get(q) is not None:
            s = f"[{said(t[1])}; {f.sig.sizes[q]}]"
        out.append(f"{q}: {s}")
    return f"rattle: ({', '.join(out)}) -> {said(result)}"


def said(t):
    if t[0] == "list":
        return f"[{said(t[1])}]"
    if t[0] == "must":
        return t[1]
    return t[0]


# the largest whole number that the `int` written in each language holds exactly; Python's has no end
HOLDS = {"python": None, "javascript": 2 ** 53, "typescript": 2 ** 53, "java": 2 ** 31 - 1, "c": 2 ** 31 - 1, "go": 2 ** 63 - 1}


def too_wide(to, sig):
    """A range that the line promises and the new language's numbers do not hold: the function would take fewer numbers than before."""
    limit = HOLDS[to]
    for t in [*(t for _, t in sig.params), sig.result]:
        t = t[1] if t[0] == "list" else t
        if limit and t[0] == "must" and any(abs(c) > limit + (c < 0) for _, c in t[2] if type(c) is int):
            return True
    return False


def signature(to, name, o, sig, result):
    params = [(o.name(q, None) if False else q, o.kinds[q]) for q, _ in sig.params]
    if to == "python":
        return f"def {name}({', '.join(q for q, _ in params)}):"
    if to == "javascript":
        return f"function {name}({', '.join(q for q, _ in params)}) {{"
    if to == "typescript":
        return f"function {name}({', '.join(f'{q}: {type_name(to, k)}' for q, k in params)}): {type_name(to, result)} {{"
    if to == "java":
        return f"    static {type_name(to, result)} {name}({', '.join(f'{type_name(to, k)} {q}' for q, k in params)}) {{"
    if to == "c":
        return f"{type_name(to, result)} {name}({', '.join(f'{type_name(to, k)}{q}' if k in LISTS else f'{type_name(to, k)} {q}' for q, k in params)}) {{"
    return f"func {name}({', '.join(f'{q} {type_name(to, k)}' for q, k in params)}) {type_name(to, result)} {{"


def function(f, g, to, functions, style=()):
    """(lines, helpers) of one function; Cannot if it cannot be written."""
    p = f.p
    o = Out(to, p, g.sig, functions, style)
    try:
        body = check.Checked.body_of(SimpleNamespace(p=p, resolver=lambda *_: None), f, g)
        if p.name == "cobol":                                  # the result is a parameter there, and GOBACK gives it
            if g.result is None:
                raise Cannot(None, "a program that gives no whole number back")
            body = given_back(body, ("var", g.result, g.node))
    except Refused as e:
        raise Cannot(None, e.why) from None
    if p.last_value:                                           # the value of the last expression is what comes out
        body = returned(body)
    if g.sig.records:
        raise Cannot(None, "a record is not translated")
    result = kind(g.sig.result)
    if too_wide(to, g.sig):
        raise Cannot(None, f"its line allows numbers that an int of {to} does not hold")
    top = f.top(g.node)
    comments, above = {}, []
    for c in walk(f.tree):
        if "comment" in c.type and not c.children or c.type in ("comment", "line_comment", "block_comment"):
            comments[c.start_point[0] + 1] = text(c)
    if p.name == "cobol":
        rows = f.data.decode("utf-8", "replace").splitlines()
        start = next((i for i, l in enumerate(rows, 1) if re.search(r"(?i)procedure\s+division", l) and l[6:7] != "*"), 0)
        # the parser gives no words of a comment there: they are the lines with a * in column 7
        comments = {at: f"-- {l[7:].strip()}" for at, l in enumerate(rows, 1) if l[6:7] == "*" and l[7:].strip()}
        above = [comment_text(c, to) for at, c in comments.items() if at < start and "rattle" not in c]
        comments = {at: c for at, c in comments.items() if at > start}
    line = top.start_point[0]
    source = f.data.decode("utf-8", "replace").splitlines()
    while line > 0 and source[line - 1].strip().startswith((p.comment, "/*", "*", "@")):
        line -= 1
    for at in range(line + 1, top.start_point[0] + 1):
        if at in comments and "rattle" not in comments[at] and not NAMED.match(comments[at]):
            above.append(comment_text(comments[at], to))
    if p.name == "python" and g.body is not None:              # the text at its top says what it does: a comment above it elsewhere
        first = next((c for c in g.body.children if c.type != "comment"), None)
        first = first.children[0] if first is not None and first.type == "expression_statement" and len(first.children) == 1 else first
        if first is not None and first.type == "string":
            words = re.sub(r"^[rRuUbB]*(\"\"\"|'''|[\"'])|(\"\"\"|'''|[\"'])$", "", text(first))
            above += [f"{'#' if to == 'python' else '//'} {l.strip()}".rstrip() for l in words.strip().splitlines()]
    inside = {at: comment_text(c, to) for at, c in comments.items() if g.node.start_point[0] + 1 <= at <= g.node.end_point[0] + 1 and "rattle:" not in c and not NAMED.match(c)}
    if "one_value" in style and to != "go":
        body = one_value(body, lambda n: any(place(n)[0] <= at <= n.end_point[0] + 1 for at in inside))
    if "for_each" in style:
        body = for_each(body, {**p.known, **p.methods}, {name for name, _ in g.sig.params} | set(assigned(body)))
    o.never_negative(body)
    hoisted = [] if to == "python" else [name for name, depth in assigned(body).items() if depth > 0 and name not in o.kinds and not at_home(body, name)]
    w = Writer(o, inside, hoisted)
    for name in hoisted:
        o.kinds[name] = "int"
    indent = "        " if to == "java" else "    "
    made = w.block(body, indent)
    for name in reversed(hoisted):
        made.insert(0, indent + declare(o, name, o.kinds[name], "false" if o.kinds[name] == "bool" else "0"))
    made += [indent + c for at, c in sorted(inside.items()) if at not in w.done and at > g.node.start_point[0] + 1]
    name = o.name(g.name, g.node)
    mark = "#" if to == "python" else "//"
    head = ["    " * (to == "java") + x for x in [*above, f"{mark} {line_of(g, to, g.sig.result)}"]]
    out = [*head, signature(to, name, o, g.sig, result), *made]
    if to != "python":
        out.append("    }" if to == "java" else "}")
    return out, o.helpers


def write(f, to, proved, types_used, style=()):
    """(the text of the new file, [(line, function, why it is not there)], the names that are written)."""
    functions = {g.name: (g.name, kind_of_result(g), ends_of(g.sig.result)) if g.name in proved else None for g in f.functions if g.sig}
    parts, helpers, refused, done = [], {}, [], []
    for g in f.functions:
        if g.sig is None:
            refused.append((g.line, g.name, "; ".join(map(str, [g.why] if isinstance(g.why, str) else g.why or ())) or "it has no rattle line, so nothing is proved of it"))
            continue
        if g.name not in proved:
            refused.append((g.line, g.name, "it is not proved: check the file first"))      # translate() knows why, and says it
            continue
        try:
            lines, used = function(f, g, to, functions, style)
        except Cannot as e:
            refused.append((e.line or g.line, g.name, e.why))
            continue
        parts.append("\n".join(lines))
        for h in used:
            helpers.setdefault(h, set()).add(g.name)
        done.append(g.name)
    mark = "#" if to == "python" else "//"
    head = [f"{mark} Written by `rattle-types translate` from {f.path.rsplit('/', 1)[-1]}. Check it as any other code: rattle-types"]
    head += [f"{mark} rattle:type {name} = {cond}" for name, cond in types_used]
    extra = []
    for h, by in sorted(helpers, key=repr):
        line, code = helper(to, h, by)
        extra.append(f"{mark} {line}\n{code}")
    if to == "java":
        extra = []
    text_ = "\n\n".join([*extra, *parts])
    if to == "java":
        name = re.sub(r"\W", "", f.path.rsplit("/", 1)[-1].split(".")[0].title()) or "Translated"
        text_ = f"class {name} {{\n{text_}\n}}"
    if to == "go":
        head += ["", "package translated"]
        text_ = re.sub(r"(?m)^((?:    )+)", lambda m: "\t" * (len(m[1]) // 4), text_)       # as gofmt writes it
    if to == "c":
        protos = [p.split("{")[0].strip() + ";" for part in [*extra, *parts] for p in part.split("\n") if re.match(r"(static )?(int|bool) \w+\(.*\{$", p)]
        head += ["", *(["#include <stdbool.h>"] if "bool" in text_ else []), *protos]
    users = {helper_name(h, by): who for (h, by), who in helpers.items()}
    return "\n".join(head) + "\n\n" + text_ + "\n", refused, done, users


def ends_of(t):
    if t[0] != "must":
        return None, None
    return max((bound(c) for c in t[2] if bound(c) is not None), default=None), min((above(c) for c in t[2] if above(c) is not None), default=None)


def kind_of_result(g):
    try:
        return kind(g.sig.result)
    except Cannot:
        return "int"


def strict(p):
    """The profile as if every overflow stopped the program."""
    q = copy.copy(p)
    q.over = q.over_unsigned = "trap"
    return q


def proved(path, p, data, judge, at=None):
    """(the file as read, the names that are proved, the problems): proved means covered, with no problem and nothing taken on trust."""
    from . import cache, cli
    with judge as j:
        c = check.Checked(p, [(path, data)], check.Project(), cache.Off().around(p.name, cli.asked(j)(p)))
        problems, _ = c.run()
    f = next(x for x in c.files if x.path == path)
    spans = [(g.name, g.line, f.top(g.node).end_point[0] + 1) for g in f.functions]
    bad = {name for name, a, b in spans for x in problems if x[0] == path and a - 1 <= x[1] <= b}
    trees = {u.name for u in c.units if u.tree is not None and not u.trust}
    good = {g.name for g in f.functions if g.sig and not g.why and not g.trust and g.name not in bad and c.unit(f, g) in trees}
    why = {}
    for name, a, b in spans:
        for x in problems:
            if x[0] == path and a - 1 <= x[1] <= b:
                why.setdefault(name, x[3])
                if at is not None:
                    at.setdefault(name, x[1])
    return f, good, why


def network(path, judge):
    """The proved functions of a file as networks: (the text, [(line, function, why not)], the names written)."""
    from . import neural
    with open(path, "rb") as h:
        data = h.read()
    p = check.language_of(path, data)
    if p is None or p.name == "cobol":
        raise Refused(None, f"{p.title if p else path} is not translated {'into networks' if p else 'from: its language is not known'}")
    f, good, _ = proved(path, strict(p), data, judge)
    functions = {p.fold(g.name): g for g in f.functions if g.sig and g.name in good}

    def body_of(g):
        body = check.Checked.body_of(SimpleNamespace(p=p), f, g)
        return returned(body) if p.last_value else body

    made, refused = [], []
    for g in f.functions:
        if g.name not in good:
            refused.append((g.line, g.name, "it is not proved: check the file first" if g.sig else "it has no rattle line that is read, so nothing is proved of it"))
            continue
        if g.sig.records:
            refused.append((g.line, g.name, "a record is not made into a network"))
            continue
        try:
            made.append((g.name, *neural.compile_function(p, g, functions, body_of)))
        except neural.Cannot as e:
            refused.append((g.line, g.name, e.why))
    # the same functions in Python, for verify(): only where that translation is proved too
    python = translate(path, "python", judge)[0]
    return neural.write(path.rsplit("/", 1)[-1], made, python), refused, [m[0] for m in made]


def translate(path, to, judge, order=COSTS):
    """(the text, [(line, function, why not)], the names written). What is written has been proved twice: as it was, and as it is."""
    import os
    import tempfile

    from shared import refine
    with open(path, "rb") as h:
        data = h.read()
    p = check.language_of(path, data)
    if p is None:
        raise Refused(None, f"{path} is not translated: its language is not known from its name")
    f, good, before = proved(path, strict(p), data, judge)
    types = sorted({(t[1], refine.shown(t[2])) for g in f.functions if g.sig and g.name in good for t in [*(t for _, t in g.sig.params), g.sig.result]
                    for t in ([t] if t[0] != "list" else [t[1]]) if t[0] == "must" and not re.search(r"\bself\b", t[1])})
    def prove(text_):
        with tempfile.TemporaryDirectory() as d:
            made = os.path.join(d, ("Translated" if to == "java" else "translated") + END[to])
            with open(made, "w", encoding="utf-8") as h:
                h.write(text_)
            q = check.language_of(made, text_.encode())
            _, again, why = proved(made, strict(q), text_.encode(), judge, at := {})
        lines = text_.splitlines()
        return again, {k: v if at[k] > len(lines) else f"{v} (at `{lines[at[k] - 1].strip()}`)" for k, v in why.items()}

    refused_before = [(g.line, g.name, f"not proved for every language, where a number that grows too large stops the program: {before[g.name]}")
                      for g in f.functions if g.sig and g.name not in good and g.name in before]
    while True:
        text_, refused, done, users = write(f, to, good, types)
        lost = [r for r in refused if r[1] in good]
        if lost:                                               # those who call it are told that it is not there
            refused_before += lost
            good = good - {r[1] for r in lost}
            continue
        if not done:
            break
        again, reasons = prove(text_)
        for h in users.keys() - again:                         # a helper that is not proved takes with it the functions that use it
            for name in users[h]:
                again.discard(name)
                reasons[name] = f"it needs {h}(), and of that: {reasons.get(h, 'the reader gives no reason')}"
        wrong = [name for name in done if name not in again]
        if not wrong:
            break
        for name in wrong:                                     # not proved as the other language's code: it is not given out
            g = next(g for g in f.functions if g.name == name)
            why = reasons.get(name, "the reader gives no reason")
            refused_before.append((g.line, name, f"written in {to} it is not proved: {why}"))
        good = good - set(wrong)
    # a shorter way to write it is taken only if it is cheaper and every function is still proved
    style = ()
    for one in STYLES if done else ():
        other, _, names, users = write(f, to, good, types, (*style, one))
        if names == done and cost(other, order) < cost(text_, order) and {*done, *users} <= prove(other)[0]:
            style, text_ = (*style, one), other
    refused = sorted({*refused_before, *(r for r in refused if r[1] not in {x[1] for x in refused_before})})
    return text_, refused, done
