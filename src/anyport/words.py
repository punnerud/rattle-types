"""Languages whose parser gives a flat list of words where others give a tree: Ada's expressions, and all of COBOL.

The words are read here by the language's own rules, into the tuples of syntax.py. A word that is not known is Refused.
"""
import re

from .syntax import COMMENTS, Refused, text


class Span:
    """The words from a to b, as the node that a message points at."""
    children, parent, type, is_named = (), None, "words", True

    def __init__(self, a, b):
        self.start_point, self.end_point, self.start_byte, self.end_byte = a.start_point, b.end_point, a.start_byte, b.end_byte
        self.text = a.text if a is b else a.text + b" ... " + b.text


class Words:
    """One pass over words with precedence climbing. A subclass says what stands between operators."""
    level, binary, joins = {}, {}, ()
    comparisons = {"=": "==", "<": "<", "<=": "<=", ">": ">", ">=": ">="}
    minus = 0                                                  # how tightly a sign in front binds: 0 as + does, 1 tighter than all

    def __init__(self, words, whole):
        self.w, self.i, self.whole = words, 0, whole

    def peek(self, k=0):
        i = self.i + k
        return self.up(text(self.w[i])) if i < len(self.w) else ""

    up = staticmethod(str.lower)

    def here(self):
        return self.w[min(self.i, len(self.w) - 1)] if self.w else self.whole

    def next(self):
        if self.i >= len(self.w):
            raise Refused(self.whole, "something is missing at the end")
        self.i += 1
        return self.w[self.i - 1]

    def take(self, *ws):
        if [self.peek(k) for k in range(len(ws))] == list(ws):
            self.i += len(ws)
            return True
        return False

    def need(self, *ws):
        if not self.take(*ws):
            raise Refused(self.here(), f"`{text(self.here())[:30]}` where `{' '.join(ws)}` is needed")

    def span(self, start):
        return Span(self.w[start], self.w[max(start, self.i - 1)])

    def full(self):
        e = self.either()
        if self.i < len(self.w):
            raise Refused(self.here(), f"`{text(self.here())[:30]}` is not understood here")
        return e

    def either(self):
        start, e = self.i, self.both()
        while self.is_or():
            e = "or", e, self.both(), self.span(start)
        return e

    def both(self):
        start, e = self.i, self.no()
        while self.is_and():
            e = "and", e, self.no(), self.span(start)
        return e

    def no(self):
        start = self.i
        if self.take("not"):
            return "un", "!", self.no(), self.span(start)
        return self.compare()

    def compare(self):
        start, e = self.i, self.sum()
        op = self.compares()
        return ("bin", op, e, self.sum(), self.span(start)) if op else e

    def sum(self):
        start = self.i
        sign = self.minus == 0 and self.peek() in ("-", "+") and text(self.next())
        e = self.product()
        if sign == "-":
            e = self.negative(e, start)
        while self.peek() in ("+", "-") or self.peek() in self.joins:
            op = text(self.next())
            if op in self.joins:
                e = "bin", "join", e, self.product(), self.span(start)
                continue
            e = "bin", op, e, self.product(), self.span(start)
        return e

    def negative(self, e, start):
        return ("int", -e[1], self.span(start)) if e[0] == "int" else ("un", "-", e, self.span(start))

    def product(self):
        start, e = self.i, self.one()
        while self.peek() in self.binary:
            op = self.binary[self.up(text(self.next()))]
            r = self.one()
            e = ("call", op, (e, r), self.span(start)) if op.isalpha() else ("bin", op, e, r, self.span(start))
        return e

    def number(self):
        t = text(self.next())
        if not re.fullmatch(r"\d+(_\d+)*", t):
            raise Refused(self.w[self.i - 1], f"the number {t[:30]}: only whole numbers are read")
        return "int", int(t.replace("_", "")), self.w[self.i - 1]


# ---------------------------------------------------------------- Ada

class Ada(Words):
    joins = ("&",)
    binary = {"*": "*", "/": "/", "mod": "mod", "rem": "rem"}

    def is_or(self):
        if self.peek() == "or" and self.peek(1) != "else":
            raise Refused(self.here(), "`or` asks both sides, also when the first decides: write `or else`")
        return self.take("or", "else")

    def is_and(self):
        if self.peek() == "and" and self.peek(1) != "then":
            raise Refused(self.here(), "`and` asks both sides, also when the first decides: write `and then`")
        return self.take("and", "then")

    def compares(self):
        t = {**self.comparisons, "/=": "!="}.get(self.peek())
        self.i += bool(t)
        return t

    def one(self):
        start, t = self.i, self.peek()
        if t[:1].isdigit():
            return self.number()
        if t[:1] == '"' and len(t) > 1:
            return "text", t, self.next()
        if self.take("abs"):
            return "call", "abs", (self.one(),), self.span(start)
        if self.take("("):
            if self.take("if"):
                c = self.either()
                self.need("then")
                a = self.either()
                self.need("else")
                e = "if", c, a, self.either(), self.span(start)
            else:
                e = self.either()
            self.need(")")
            return e
        if t in ("true", "false"):
            return "bool", t == "true", self.next()
        if not re.fullmatch(r"[a-z]\w*", t) or t in ("not", "null", "new", "if", "case", "for"):
            raise Refused(self.here(), f"`{text(self.here())[:30]}` is not read in an expression")
        n = self.next()
        if self.take("."):                                     # a field of a record; what a package holds is not read here
            field = self.peek()
            self.next()
            if self.peek() in (".", "(", "'"):
                raise Refused(n, f"{text(n)}.{field}: a name with a package before it is not read")
            return "method", ("var", t, n), field, (), self.span(start)
        if self.take("'"):
            what = self.peek()
            self.next()
            if t in ("integer", "long_long_integer") and what in ("min", "max"):
                return "call", what, self.arguments(), self.span(start)
            if t == "integer" and what in ("first", "last"):
                return "int", -2 ** 31 if what == "first" else 2 ** 31 - 1, self.span(start)
            if what in ("length", "last"):
                return "call", "'length", (("var", t, n),), self.span(start)
            if what == "first":
                return "int", 1, self.span(start)              # a list starts at 1: lang/ada/README.md
            raise Refused(n, f"{text(n)}'{what}")
        if self.peek() == "(":
            return "call", t, self.arguments(), self.span(start)
        return ("call", t, (), n) if t in self.functions else ("var", t, n)

    functions = ()

    def arguments(self):
        out = []
        self.need("(")
        while True:
            if self.peek(1) == "=>":
                raise Refused(self.here(), "a named argument")
            out.append(self.either())
            if not self.take(","):
                break
        self.need(")")
        return tuple(out)


def leaves(n):
    if n.type in COMMENTS:
        return []
    return [x for c in n.children for x in leaves(c)] if n.children else [n] if n.text else []


def ada_expression(s, n):
    if n.type in ("expression", "term", "function_call", "relation", "name", "identifier", "numeric_literal", "attribute_reference"):
        return Ada(leaves(n), n).full()


def ada_statement(s, n):
    k = s.named(n)
    if n.type in ("function_specification", "identifier", "null_statement", "end"):
        return []
    if n.type in ("handled_sequence_of_statements", "non_empty_declarative_part"):
        if any(c.type.startswith("exception") for c in k):
            raise Refused(n, "an exception handler")
        return s.body(k)
    if n.type == "object_declaration":
        words = leaves(n)
        t = [text(w).lower() for w in words]
        if ":=" not in t:
            return []
        kind = s.p.width(t[t.index(":") + 1:t.index(":=")])
        if t[1] != ":" or kind is None:
            raise Refused(n, "a declaration of something else than one whole number")
        return [("set", ("var", t[0], words[0]), Ada(words[t.index(":=") + 1:-1], n).full(), kind, n)]
    if n.type == "assignment_statement":
        words = leaves(n)
        i = next(i for i, w in enumerate(words) if text(w) == ":=")
        a = Ada(words[:i], n).full()
        if a[0] == "call" and len(a[2]) == 1:
            a = "index", ("var", a[1], a[-1]), a[2][0], a[-1]
        if a[0] not in ("var", "index"):
            raise Refused(n, "a store into something else than a name or an item")
        return [("set", a, Ada(words[i + 1:-1], n).full(), None, n)]
    if n.type == "simple_return_statement":
        return [("return", Ada(leaves(n)[1:-1], n).full() if len(leaves(n)) > 2 else None, n)]
    if n.type == "if_statement":
        parts, c, part = [], None, []
        for x in n.children:
            if x.type in COMMENTS or not x.is_named and x.type != "else":
                continue
            if x.type == "elsif_statement_item":
                parts.append((c, part, n))
                y = s.named(x)
                parts.append((s.expr(y[0]), s.body(y[1:]), x))
                c, part = "done", []
            elif x.type == "else":
                if c != "done":
                    parts.append((c, part, n))
                c, part = None, []
            elif c is None and not parts:
                c = s.expr(x)
            else:
                part += s.stmt(x)
        if c is None:
            other = part
        else:
            other = []
            if c != "done":
                parts.append((c, part, n))
        for c, then, at in reversed(parts):
            other = [("if", c, then, other, at)]
        return other
    if n.type == "loop_statement":
        i = next((c for c in k if c.type == "iteration_scheme"), None)
        inside = [c for c in k if c is not i and c.type != "identifier"]
        if i is None:
            return [("while", ("bool", True, n), s.body(inside), [], n)]
        words = leaves(i)
        t = [text(w).lower() for w in words]
        if t[0] == "while":
            return [("while", Ada(words[1:], i).full(), s.body(inside), [], n)]
        if t[2] == "of":
            return [("each", t[1], Ada(words[3:], i).full(), s.body(inside), n)]
        if t[2] != "in" or t[3] == "reverse":
            raise Refused(i, "a loop that counts down")
        if t[4:] == ["'", "range"]:
            return [("range", t[1], ("int", 1, i), ("call", "'length", (("var", t[3], words[3]),), i), True, s.body(inside), n)]
        if ".." not in t:
            raise Refused(i, "a loop over something else than a range")
        j = t.index("..")
        return [("range", t[1], Ada(words[3:j], i).full(), Ada(words[j + 1:], i).full(), True, s.body(inside), n)]
    if n.type == "exit_statement":
        t = leaves(n)[1:-1]
        if t and text(t[0]).lower() != "when":
            raise Refused(n, "an exit out of a named loop")
        return [("if", Ada(t[1:], n).full(), [("break", n)], [], n)] if t else [("break", n)]
    if n.type == "raise_statement":
        return [("stop", n)]
    raise Refused(n, f"the statement {n.type}")
