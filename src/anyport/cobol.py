"""COBOL, fixed format. A program is a function: `PROCEDURE DIVISION USING A B RESULT` takes A and B, and what it sets RESULT to is its
result, as its rattle line says. tree-sitter's tree is used to cut the file into programs; the sentences are read here, word by word.

What the language does without a word of warning is a problem here:
  a number too large for its PICTURE loses its first digits, and one below 0 its sign in a PICTURE without S
  CALL gives the address: an argument whose PICTURE differs from the one in the called program is read as something else
  WORKING-STORAGE keeps its values from the last call, so VALUE does not count as setting it
`/` keeps its decimals until the result is stored, and is then cut towards 0. So it is only read where a store or FUNCTION INTEGER follows at once.
"""
import re

from .syntax import Refused, text
from .words import Span, Words

USAGE = {"COMP": "BINARY", "COMP-4": "BINARY", "BINARY": "BINARY", "COMP-5": "COMP-5", "COMP-3": "PACKED-DECIMAL", "PACKED-DECIMAL": "PACKED-DECIMAL", "DISPLAY": "DISPLAY",
         "COMPUTATIONAL": "BINARY", "COMPUTATIONAL-3": "PACKED-DECIMAL", "COMPUTATIONAL-4": "BINARY", "COMPUTATIONAL-5": "COMP-5"}
NEVER = ("REDEFINES", "RENAMES", "EXTERNAL", "GLOBAL", "COPY", "REPLACE", "EXEC", "SPECIAL-NAMES", "DECLARATIVES", "ENTRY", "ALTER", "INITIAL", "RECURSIVE")
STATEMENTS = "COMPUTE MOVE ADD SUBTRACT MULTIPLY DIVIDE IF ELSE END-IF EVALUATE WHEN END-EVALUATE PERFORM END-PERFORM CALL END-CALL GOBACK EXIT CONTINUE STOP END-COMPUTE END-ADD END-SUBTRACT END-MULTIPLY END-DIVIDE .".split()
KNOWN = {"mod": "floormod", "rem": "truncmod", "min": "min", "max": "max", "abs": "abs", "integer": "floor", "integer-part": "trunc"}


def fold(s):
    return s.lower().replace("-", "_")


class Word:
    children, parent, type, is_named = (), None, "word", True

    def __init__(self, s, line, col, byte):
        self.text = s.encode()
        self.start_point, self.end_point, self.start_byte, self.end_byte = (line, col), (line, col + len(s)), byte, byte + len(s)


def words(n):
    """The words of a program. Columns 1 to 6 and from 73 on say nothing, and a * in column 7 makes a comment."""
    out, line, byte = [], n.start_point[0], n.start_byte - n.start_point[1]
    source = " " * n.start_point[1] + text(n)
    for i, l in enumerate(source.split("\n")):
        at = Word(" ", line + i, 0, byte)
        if "\t" in l:
            raise Refused(at, "a tab: which column does it end in?")
        mark = l[6:7]
        if mark not in ("*", "/"):
            if mark.strip():
                raise Refused(at, f"`{mark}` in column 7")
            rest = l[7:72]
            for m in re.finditer(r"\*>.*|\"[^\"]*\"|'[^']*'|\d+\.\d+|[A-Za-z0-9](?:[A-Za-z0-9_-]*[A-Za-z0-9])?|<=|>=|<>|\*\*|\.(?=\s|$)|\S", rest):
                if not m[0].startswith("*>"):
                    out.append(Word(m[0], line + i, 7 + m.start(), byte + 7 + m.start()))
        byte += len(l.encode()) + 1
    return out


class Item:
    """One number of the DATA DIVISION: how many digits, with a sign or not, and how it is stored."""

    def __init__(self, digits, signed, usage):
        self.digits, self.signed, self.usage = digits, signed, usage
        self.high = 10 ** digits - 1
        self.low = -self.high if signed else 0
        self.bits = self.high.bit_length() + 1
        self.shown = f"PIC {'S' if signed else ''}9({digits}) {usage}"


def item(entry):
    """(Item or None, OCCURS as text) of `05 PRICE PIC S9(7) COMP OCCURS 9 TIMES`."""
    w = [text(x).upper() for x in entry]
    s = " ".join(w)
    occurs = ""
    if m := re.search(r" OCCURS (?:\d+ TO )?(\d+)(?: TIMES)?(?: DEPENDING(?: ON)? ([A-Z0-9-]+))?", s):
        occurs, s = f"OCCURS {m[1]}", s[:m.start()] + s[m.end():]
    s = re.sub(r" VALUE(?: IS)? (?:[-+] )?\S+", "", s)
    m = re.fullmatch(r"\d+ [A-Z0-9-]+ PIC(?:TURE)?(?: IS)? ((?:S )?(?:S?9+|S?9|S) ?(?:\( \d+ \))?|S?9+)(?: (?:USAGE )?(?:IS )?([A-Z0-9-]+))?", s)
    if not m or m[2] and m[2] not in USAGE:
        return None, occurs
    p = re.fullmatch(r"(S?)(9+)(?:\((\d+)\))?", m[1].replace(" ", ""))
    if not p or p[3] and len(p[2]) != 1:
        return None, occurs
    digits = int(p[3]) if p[3] else len(p[2])
    return (Item(digits, bool(p[1]), USAGE[m[2] or "DISPLAY"]) if 1 <= digits <= 18 else None), occurs


class Program:
    def __init__(self, n):
        self.n, w = n, words(n)
        t = [text(x).upper() for x in w]
        for i, x in enumerate(t):
            if x in NEVER:
                raise Refused(w[i], f"{x} is not read")
        cut = next((i for i in range(len(t) - 1) if t[i:i + 2] == ["PROCEDURE", "DIVISION"]), None)
        if cut is None:
            raise Refused(n, "a program without a PROCEDURE DIVISION")
        self.items, self.lists, self.linkage, self.told = {}, {}, set(), {}
        data = next((i for i in range(cut) if t[i:i + 2] == ["DATA", "DIVISION"]), cut)
        self.data(w[data:cut])
        end = next(i for i in range(cut, len(t)) if t[i] == ".")
        head = t[cut + 2:end]
        if head and head[0] != "USING" or any(x in ("BY", "VALUE", "RETURNING", "REFERENCE") for x in head):
            raise Refused(w[cut], "only PROCEDURE DIVISION USING with plain names is read")
        self.using = [fold(x) for x in head[1:] if x != ","]
        stop = next((i for i in range(end, len(t) - 1) if t[i:i + 2] == ["END", "PROGRAM"]), len(t))
        self.body = w[end + 1:stop]

    def data(self, w):
        entry, top, section, inside = [], None, "", {}        # inside: how many entries a group has
        for x in w:
            if text(x) != ".":
                entry.append(x)
                continue
            t, e, entry = [text(y).upper() for y in entry], entry, []
            if t and t[-1] in ("SECTION", "DIVISION"):
                section = t[0]
                if section not in ("DATA", "WORKING-STORAGE", "LOCAL-STORAGE", "LINKAGE"):
                    raise Refused(e[0], f"the {section} SECTION is not read")
                continue
            if len(t) < 2 or not t[0].isdigit():
                raise Refused(x, "this line of the DATA DIVISION")
            level, name = int(t[0]), fold(t[1])
            if level in (66, 88):
                raise Refused(e[0], f"level {level} is not read")
            got, occurs = item(e)
            if level in (1, 77):
                top = name
            inside[top] = inside.get(top, -1) + 1
            if name != "filler" and (name in self.items or name in self.lists):
                raise Refused(e[0], f"{t[1]} is there twice")
            if occurs and got and level not in (1, 77):
                self.lists[name] = top, got, occurs
                self.told[top] = f"{got.shown} {occurs}" if inside[top] == 1 else None
            elif got and not occurs:
                self.items[name] = got
                self.told[name if level in (1, 77) else top] = got.shown if level in (1, 77) else None
            else:
                self.told.setdefault(top, None)                # a group, or something that is no whole number
            if section == "LINKAGE" and level in (1, 77):
                self.linkage.add(name)


def header(f):
    """The rattle line of a program against its USING and its PICTUREs."""
    p, sig = Program(f.node), f.sig
    names = [q for q, _ in sig.params]
    want = p.using[:-1] if sig.result != ("none",) else p.using
    if [fold(q) for q in names] != want:
        raise Refused(f.node, f"its line has {', '.join(names) or 'no parameters'}, and USING has {', '.join(p.using) or 'nothing'}" + (", of which the last is the result" if sig.result != ("none",) else ""))
    sig.params = [(fold(q), t) for q, t in sig.params]
    sig.sizes = {fold(k): fold(v) if type(v) is str else v for k, v in sig.sizes.items()}
    for q, t in [*sig.params, *([(p.using[-1], sig.result)] if sig.result != ("none",) else [])]:
        inner = t[1] if t[0] == "list" else t
        if q not in p.linkage or t[0] == "opt" or inner[0] not in ("int", "must"):
            raise Refused(f.node, f"{q} has to be a whole number, or a table of them, in the LINKAGE SECTION")
        if t[0] == "list":
            own = [(x, i, o) for x, (top, i, o) in p.lists.items() if top == q]
            if len(own) != 1 or not p.told.get(q):
                raise Refused(f.node, f"{q} has to hold one item with OCCURS")
            if q not in sig.sizes:
                raise Refused(f.node, f"a table does not know how many items are in use: write {q}: [...; n]")
            most = int(own[0][2].split()[1])
            if type(sig.sizes[q]) is int and sig.sizes[q] > most:
                raise Refused(f.node, f"{q} has room for {most} items")
            sig.native(q, ("int", own[0][1].bits, True))
        elif q not in p.items or not p.told.get(q):
            raise Refused(f.node, f"{q} needs a PICTURE such as S9(9): whole numbers of at most 18 digits are read")
        elif q in names or q in dict(sig.params):
            sig.native(q, ("int", p.items[q].bits, True))
        else:
            sig.result = ("must", *t[1:3], "int", p.items[q].bits, True)[:3] + (p.items[q].bits, True) if t[0] == "must" else ("int", p.items[q].bits, True)
    sig.told = {**p.told}
    sig.shape = [p.told[q] for q in p.using]
    f.program, f.result, f.body = p, p.using[-1] if sig.result != ("none",) else None, f.node


class Reader(Words):
    binary = {"*": "*", "/": "/"}
    minus = 1

    def __init__(self, program, sig, name, resolve):
        super().__init__(program.body, program.n)
        self.p, self.sig, self.name, self.resolve = program, sig, name, resolve

    # ---- expressions and conditions
    def is_or(self):
        return self.take("or")

    def is_and(self):
        return self.take("and")

    def compares(self):
        start = self.i
        self.take("is")
        no = self.take("not")
        for ws, op in ((("greater", "than", "or", "equal", "to"), ">="), (("less", "than", "or", "equal", "to"), "<="), (("greater", "than"), ">"), (("less", "than"), "<"), (("equal", "to"), "=="),
                       (("greater",), ">"), (("less",), "<"), (("equal",), "=="), (("<>",), "!="), *(((k,), v) for k, v in self.comparisons.items())):
            if self.take(*ws):
                return {">": "<=", "<": ">=", ">=": "<", "<=": ">", "==": "!=", "!=": "=="}[op] if no else op
        self.i = start

    def one(self):
        start, t = self.i, self.peek()
        if t in ("-", "+"):
            self.next()
            e = self.one()
            return self.negative(e, start) if t == "-" else e
        if t[:1].isdigit() and re.fullmatch(r"[\d.]+", t):
            return self.number()
        if self.take("("):
            e = self.either()
            self.need(")")
            return e
        if self.take("zero") or self.take("zeros") or self.take("zeroes"):
            return "int", 0, self.w[start]
        if self.take("function"):
            f = self.peek()
            if f not in KNOWN:
                raise Refused(self.here(), f"FUNCTION {f.upper()}")
            self.next()
            self.need("(")
            args = [self.either()]
            while not self.take(")"):
                self.take(",")
                args.append(self.either())
            return "call", f, tuple(args), self.span(start)
        return self.data()

    def data(self):
        """A name, or an item of a table."""
        start = self.i
        n = self.next()
        x = fold(text(n))
        if x in self.p.lists:
            self.need("(")
            i = self.either()
            self.need(")")
            return "index", ("var", self.p.lists[x][0], n), i, self.span(start)
        if x not in self.p.items:
            raise Refused(n, f"`{text(n)[:30]}` is not read here: it is no whole number of the DATA DIVISION")
        if self.peek() == "(" or self.peek() in ("of", "in"):
            raise Refused(n, f"{text(n)} with something behind it")
        return "var", x, n

    # ---- statements
    def store(self, target, e, n):
        """Into its PICTURE: no digit and no sign may be lost."""
        if target[0] == "var":
            it = self.p.items[target[1]]
            if target[1] in self.p.linkage and target[1] != self.out():
                raise Refused(n, f"{target[1].upper()} is changed, and the program that called would see it")
        else:
            it = next(i for top, i, _ in self.p.lists.values() if top == target[1][1])
        return "set", target, ("store", it.shown, it.low, it.high, it.bits, e, n), None, n

    def out(self):
        return self.p.using[-1] if self.sig.result != ("none",) else None

    def targets(self, start, e):
        t = self.data()
        if self.peek() in ("rounded", "on", "size") or self.peek() not in map(str.lower, STATEMENTS) and self.i < len(self.w):
            raise Refused(self.here(), f"`{text(self.here())[:30]}`: one result, without ROUNDED and ON SIZE ERROR")
        return self.store(t, e, self.span(start))

    def block(self, *ends):
        """Statements until one of these words or the end of the sentence."""
        out = []
        while self.i < len(self.w) and self.peek() not in ends and self.peek() != ".":
            out += self.statement()
        return out

    def sentences(self):
        out = []
        while self.i < len(self.w):
            if self.take("."):
                continue
            # the name of a paragraph: nothing can jump to it (GO TO and PERFORM of one are refused), so control only runs on through it
            if self.peek(1) == "." and self.peek().upper() not in STATEMENTS and (self.i == 0 or self.peek(-1) == "."):
                self.i += 2
                continue
            out += self.statement()
        return out

    def statement(self):
        start, n = self.i, self.here()
        w = self.peek()
        self.next()
        at = lambda: self.span(start)
        if w == "compute":
            t = self.data()
            self.need("=")
            e = self.sum()
            self.after("compute")
            return [self.store(t, e, at())]
        if w == "move":
            e = self.one()
            if e[0] not in ("int", "var", "index", "call"):
                raise Refused(n, "MOVE of a calculation")
            self.need("to")
            return [self.targets(start, e)]
        if w in ("add", "subtract", "multiply", "divide"):
            a = self.one()
            word = {"add": "to", "subtract": "from", "multiply": "by"}.get(w) or ("by" if self.peek() == "by" else "into")
            self.need(word)
            at_b = self.i
            b = self.one()
            op = {"add": "+", "subtract": "-", "multiply": "*", "divide": "/"}[w]
            l, r = (a, b) if word == "by" else (b, a)
            e = "bin", op, l, r, at()
            if self.take("giving"):
                s = self.targets(start, e)
            else:
                if w == "divide" and word == "by":
                    raise Refused(n, "DIVIDE BY without GIVING")
                self.i = at_b
                s = self.targets(start, e)
            self.after(w)
            return [s]
        if w == "if":
            c = self.either()
            self.take("then")
            a = self.block("else", "end-if")
            b = self.block("else", "end-if") if self.take("else") else []
            if not self.take("end-if") and self.peek() != ".":
                raise Refused(self.here(), "an IF without its END-IF")
            return [("if", c, a, b, at())]
        if w == "evaluate":
            return self.evaluate(start)
        if w == "perform":
            return self.loop(start)
        if w == "call":
            return [self.call(start)]
        if w == "goback":
            return [("return", None, n)]
        if w == "exit":
            if self.take("program"):
                return [("return", None, n)]
            if self.take("perform", "cycle"):
                return [("continue", n)]
            if self.take("perform"):
                return [("break", n)]
            raise Refused(n, "EXIT of a paragraph")
        if w == "continue":
            return []
        if w == "stop":
            self.need("run")
            return [("stop", n)]
        raise Refused(n, f"`{text(n)[:30]}` is not read: a paragraph, or a statement that the checker does not know")

    def evaluate(self, start):
        """EVALUATE K or EVALUATE TRUE: the first WHEN that holds, and nothing if none does. WHENs above each other share what comes after."""
        e = None if self.take("true") else self.data()
        found, rest = [], None
        while self.take("when"):
            n, c = self.here(), None
            if rest is not None:
                raise Refused(n, "a WHEN after WHEN OTHER")
            if self.take("other"):
                rest = self.block("when", "end-evaluate")
                continue
            while True:
                if e is None:
                    one = self.either()
                else:
                    low = self.sum()
                    if self.take("thru") or self.take("through"):
                        one = "and", ("bin", ">=", e, low, n), ("bin", "<=", e, self.sum(), n), n
                    else:
                        one = "bin", "==", e, low, n
                c = one if c is None else ("or", c, one, n)
                if self.peek() != "when" or self.peek(1) == "other":
                    break
                self.next()
            found.append((c, self.block("when", "end-evaluate"), n))
        if not found or not self.take("end-evaluate") and self.peek() != ".":
            raise Refused(self.here(), "an EVALUATE that is not read: WHEN with a number, THRU, a condition after EVALUATE TRUE, or OTHER, and END-EVALUATE")
        out = rest or []
        for c, body, n in reversed(found):
            out = [("if", c, body, out, self.span(start))]
        return out

    def after(self, w):
        if self.peek() in ("on", "size", "not", "rounded", "remainder"):
            raise Refused(self.here(), f"{self.peek().upper()} is not read")
        self.take(f"end-{w}")

    def loop(self, start):
        first, step, n = [], [], self.w[start]
        if self.take("varying"):
            x = self.data()
            self.need("from")
            low = self.one()
            self.need("by")
            by = self.one()
            if x[0] != "var" or by[0] != "int":
                raise Refused(n, "PERFORM VARYING with an index or a step that is no number")
            first, step = [self.store(x, low, n)], [self.store(x, ("bin", "+", x, by, n), n)]
        self.take("with")
        if self.take("test"):
            self.need("before")
        if not self.take("until"):
            raise Refused(self.here(), f"PERFORM {text(self.here())[:30]} is not read: a paragraph, or a loop without UNTIL")
        c = self.either()
        inner = self.block("end-perform")
        self.need("end-perform")
        return [*first, ("while", ("un", "!", c, n), inner, step, self.span(start))]

    def call(self, start):
        n = self.next()
        t = text(n)
        if t[:1] not in "\"'":
            raise Refused(n, "a CALL of a name that is only known when it runs")
        args = []
        if self.take("using"):
            while self.i < len(self.w) and self.peek().upper() not in STATEMENTS:
                if self.take(","):
                    continue
                self.take("by", "reference") or self.take("reference")
                a = self.next()
                x = fold(text(a))
                if x not in self.p.items and not any(top == x for top, _, _ in self.p.lists.values()):
                    raise Refused(a, f"{text(a)[:30]} as an argument: give it a name with a PICTURE first")
                args.append(("var", x, a))
        self.take("end-call")
        name = fold(t[1:-1])
        if name == self.name:
            raise Refused(n, "a program that calls itself")
        if len({a[1] for a in args}) != len(args):
            raise Refused(n, "the same item twice in one CALL: the called program would change what it reads")
        at = self.span(start)
        shape, sig = self.resolve(name, n)[1].shape, self.resolve(name, n)[1]
        if len(shape) != len(args):
            raise Refused(n, f"{t[1:-1]} takes {len(shape)} items, and gets {len(args)}")
        for (_, x, a), want in zip(args, shape):
            if self.p.told.get(x) != want:
                raise Refused(a, f"{text(a)} is {self.p.told.get(x) or 'part of a group'}, and {t[1:-1]} reads it as {want}")
        if sig.result == ("none",):
            return "do", ("call", name, tuple(args), at), at
        *args, out = args
        if out[1] not in self.p.items or out[1] in self.p.linkage and out[1] != self.out():
            raise Refused(out[2], f"{text(out[2])} is changed, and the program that called would see it")
        return "set", out, ("call", name, tuple(args), at), None, at


def body(f, resolve):
    return Reader(f.program, f.sig, f.name, resolve).sentences()


def callee(s, n):
    """For CALLs in programs without a rattle line."""
    if n.type == "call_statement":
        m = re.match(r"(?is)CALL\s+[\"']([^\"']+)[\"'](.*)", text(n))
        return (None, fold(m[1]), [Span(n, n)] * 9) if m else (None, "?", [])
