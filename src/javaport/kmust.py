"""Kotlin to the checking tree for Rattle types (cli/app/ktypes.py), with the declarations of javaport/kmodel.py.

klower.py, which `check` uses, lowers every function and writes what it does not know as Unknown. Here a function is covered
whole or not at all, so what is read is a list: a construct that is not named in this file is a gap, and a gap has a name and
a line. There are two sorts:

  soft   the value is any value and the call may do anything (`Unknown`). Sound in a function that is not covered, so the
         obligations of the values that it makes are still checked there; an error in a covered one.
  hard   the tree cannot say what happens (a lambda that assigns a local, a jump that is not seen): no tree at all.

Every expression must have a static type from declarations. Kotlin's smart casts are not followed: an operator accepts an
operand of a type T?, because the compiler accepted it, and the checker then knows of the value only what a test of that
variable has said (`compare` with null narrows a local; anything else stays unknown and nothing follows).
"""
from collections import Counter

from shared import refine
from shared import tree as T
from shared.types import Ty as K

from .klower import BITS, SIGNED, COMPOUND, char_literal, comps, first, int_literal, kids, leaf, mark, settle, text, ESC
from .kmodel import (ARRAYS, LISTS, NUMBERS, PLAIN, RANGE_OF, UNDER, Cls, Fun, Prop, Ty, after, dotted, identifier, mentions,
                     modifiers, number, param, place, rattle, shown, simple)
from .proposed import Wrap, number_sites

UNIT, BOOL, INT, STRING, NOTHING, NONE = Ty("Unit"), Ty("Boolean"), Ty("Int"), Ty("String"), Ty("Nothing"), Ty("Nothing", True)
SELF = "this"
ARITH = {"PLUS": "add", "MINUS": "sub", "MUL": "mul", "DIV": "truncdiv", "PERC": "truncmod"}
INFIX = {"and": "bitand", "or": "bitor", "xor": "bitxor", "shl": "shl", "shr": "ashr", "ushr": "lshr"}
COMPARE = {"LT": "lt", "GT": "gt", "LTEQ": "le", "GTEQ": "ge", "EQEQ": "eq", "EXCLEQ": "ne", "EQEQEQ": "same", "EXCLEQEQEQ": "notsame"}
CONSTANTS = {(t, "MIN_VALUE"): (lo, t) for t, (lo, hi) in RANGE_OF.items()} | {(t, "MAX_VALUE"): (hi, t) for t, (lo, hi) in RANGE_OF.items()}
MAKERS = {"intArrayOf": "IntArray", "longArrayOf": "LongArray", "shortArrayOf": "ShortArray", "byteArrayOf": "ByteArray",
          "booleanArrayOf": "BooleanArray", "charArrayOf": "CharArray", "listOf": "List", "mutableListOf": "MutableList", "arrayOf": "Array"}
# What a member of a type of the language may be called: a call by one of these names on such a value is that member, whatever
# extension the files declare
MEMBERS = {"toString", "hashCode", "equals", "compareTo", "get", "set", "plus", "minus", "times", "div", "rem", "mod", "floorDiv",
           "inc", "dec", "unaryMinus", "unaryPlus", "rangeTo", "rangeUntil", "and", "or", "xor", "inv", "shl", "shr", "ushr", "not",
           "toByte", "toShort", "toInt", "toLong", "toChar", "toFloat", "toDouble", "size", "contains", "iterator", "isEmpty", "indexOf",
           "lastIndexOf", "subList", "subSequence", "listIterator", "containsAll", "add", "addAll", "remove", "removeAt", "removeAll",
           "retainAll", "clear"}
# Extensions of the standard library on numbers: inside a function on a number they stand before a function of the files
ON_NUMBERS = {"coerceIn", "coerceAtLeast", "coerceAtMost", "downTo", "until", "countOneBits", "takeHighestOneBit", "takeLowestOneBit",
              "countLeadingZeroBits", "countTrailingZeroBits", "rotateLeft", "rotateRight", "let", "run", "also", "apply", "takeIf", "takeUnless", "to"}
LOOPS = ("FOR", "WHILE", "DO_WHILE")


def claim_of(t):
    """What the checker is told that a value of this static type is."""
    if t is None:
        return K()
    opt = t.opt
    if rattle(t) or number(t) or t.n == "Char":
        return K("int", opt)
    if t.c is not None:
        return K()
    if t.n == "Boolean":
        return K("bool", opt)
    if t.n == "String":
        return K("text", opt)
    if t.n in ARRAYS:
        return K("list", opt, item=claim_of(Ty(ARRAYS[t.n])) if ARRAYS[t.n] != "Char" else None)
    if t.n in LISTS:
        item = claim_of(t.a)
        return K("list", opt, item=item if item.known() else None)
    return K()


def declared(t, why):
    claim = claim_of(t)
    return (claim, (("declared", why),)) if claim.known() else None


def const(v, at=(0, 0)):
    return T.Const(v, at=at)


def name(n):
    return T.Name(n, "local")


def is_null(e):
    return T.Cmp(e, ("same",), (const(None),))


def then(first_, value):
    """first_ and then value, as one expression."""
    return T.Item(T.Make("tuple", (first_, value)), const(1))


def not_negative(n, at=(0, 0)):
    """An obligation that n is not negative: that of a shift count, which is one of no real shift here (they are masked)."""
    return T.Do(T.Op("ashr", const(0), n, at=at))


def refused(at=(0, 0)):
    """An obligation that this place is not reached, in an expression."""
    return refine.Never(at=at)


class Lowering:
    """One body. world: ktypes' view of the project, for the types that a function or property is inferred to have."""

    def __init__(self, world, file, owner):
        self.world, self.p, self.file, self.owner = world, world.project, file, owner
        self.soft, self.hard = set(), set()
        self.calls, self.touched, self.made, self.holders = set(), False, set(), {}
        self.receiver = None                             # the static type of `this`
        self.scopes, self.count, self.temps, self.line = [{}], Counter(), 0, 0
        self.result = None

    # ---- names
    def declare(self, n, t):
        self.count[n] += 1
        unique = n if self.count[n] == 1 else f"{n}·{self.count[n]}"
        self.scopes[-1][n] = (unique, t)
        self.seen(t)
        return unique

    def local(self, n):
        for s in reversed(self.scopes):
            if n in s:
                return s[n]
        return None

    def locals(self):
        return {n for s in self.scopes for n in s}

    def temp(self):
        self.temps += 1
        return f"$t{self.temps}"

    def seen(self, t):
        if mentions(t):
            self.touched = True

    # ---- gaps
    def gap(self, why, reads=(), n=None):
        """A construct that is not read, but whose effects are those of an unknown call."""
        self.soft.add(f"line {place(n)[0] if n is not None else self.line}: {why}")
        return T.Unknown(tuple(reads), why, "a value")

    def refuse(self, why, n):
        self.hard.add(f"line {place(n)[0]}: {why}")

    def skip(self, n, why):
        """A subtree that is not lowered at all. Unless it can neither assign a local nor jump, the tree would be wrong."""
        todo, locals_, reads = [n], self.locals(), []
        while todo:
            x = todo.pop()
            t = x.get("t")
            if t in ("BREAK", "CONTINUE"):
                self.refuse(f"{why} with a break or continue in it", n)
            if t == "BINARY_EXPRESSION" and self.opname(x) in ("EQ", *COMPOUND) or t in ("PREFIX_EXPRESSION", "POSTFIX_EXPRESSION") and self.opname(x) in ("PLUSPLUS", "MINUSMINUS"):
                target = [c for c in comps(x) if c["t"] != "OPERATION_REFERENCE"]
                if target and simple(target[0]) in locals_:
                    self.refuse(f"{why} that assigns the local `{simple(target[0])}`", n)
            if t == "REFERENCE_EXPRESSION" and simple(x) in locals_:
                reads.append(name(self.local(simple(x))[0]))
            todo += comps(x)
        return self.gap(why, reads, n)

    def opname(self, x):
        ref = first(x, "OPERATION_REFERENCE")
        if ref is None or not kids(ref):
            return None
        k = kids(ref)[0]
        return k["x"] if k["t"] == "IDENTIFIER" else k["t"]

    # ---- values
    def fresh(self, t, reads=()):
        """A value of type t of which nothing more is known, read anew."""
        claim = declared(t, f"a value of type {shown(t)}, as declared")
        e = T.Apply(sig(), tuple(reads), "a value")
        return T.Typed(e, claim) if claim else e

    def typed(self, e, t):
        claim = declared(t, f"a value of type {shown(t)}, as declared")
        return T.Typed(e, claim) if claim else e

    def known(self, e, t):
        """The number in a value of a type with a condition."""
        cls = t.c
        return refine.Known(self.typed(e, t.sure()), cls.name, cls.conds, at=e.at), Ty(cls.under, t.opt)

    def meets(self, cls, e, n):
        at = place(n)
        self.holders.setdefault((cls, False), f"makes a {cls.name}")      # its class is set up first, with its companion
        self.made.add(at)
        self.touched = True
        return refine.Meets(e, cls.name, cls.conds, at=at), Ty("class", c=cls)

    def wrap(self, k, e):
        """e, unbounded arithmetic, in the width of the number type k."""
        return Wrap(BITS[k], SIGNED[k], e)

    # ---- blocks and statements
    def block(self, b):
        self.scopes.append({})
        out = []
        for s in comps(b):
            out += self.stmt(s)
        self.scopes.pop()
        return tuple(out)

    def body(self, n):
        """THEN, ELSE, BODY or the branch of a `when`: a block or one statement."""
        if n is not None and n["t"] not in ("BLOCK",) and n["t"] in ("THEN", "ELSE", "BODY"):
            inner = comps(n)
            n = inner[0] if inner else None
        if n is None:
            return ()
        if n["t"] == "BLOCK":
            return self.block(n)
        self.scopes.append({})
        out = tuple(self.stmt(n))
        self.scopes.pop()
        return out

    def stmt(self, s):
        self.line = place(s)[0]
        out = self.stmt_(s)
        for x in out:
            mark(x, place(s))
        return out

    def stmt_(self, s):
        t = s["t"]
        if t == "PROPERTY":
            return self.property(s)
        if t == "BINARY_EXPRESSION" and self.opname(s) in ("EQ", *COMPOUND):
            return self.assign(s)
        if t in ("PREFIX_EXPRESSION", "POSTFIX_EXPRESSION") and self.opname(s) in ("PLUSPLUS", "MINUSMINUS"):
            return self.incdec(s)
        if t == "IF":
            c, then, other = first(s, "CONDITION"), first(s, "THEN"), first(s, "ELSE")
            test = self.test(comps(c)[0])
            return [T.If(test, self.body(then), self.body(other))]
        if t == "WHEN":
            return self.when(s, lambda n: self.body(n))[0]
        if t == "WHILE":
            test = self.test(comps(first(s, "CONDITION"))[0])
            return [T.While(test, self.body(first(s, "BODY")), ())]
        if t == "DO_WHILE":
            flag = self.temp()
            body = first(s, "BODY")
            inner = comps(body) if body is not None else []
            self.scopes.append({})
            lowered = []
            for x in comps(inner[0]) if inner and inner[0]["t"] == "BLOCK" else inner:    # the condition sees the body's names
                lowered += self.stmt(x)
            test = self.test(comps(first(s, "CONDITION"))[0])
            self.scopes.pop()
            check = T.If(name(flag), (T.Assign((name(flag),), const(False)),), (T.If(test, (), (T.Break(),)),))
            return [T.Assign((name(flag),), const(True)), T.While(const(True), (check, *lowered), ())]
        if t == "FOR":
            return self.for_(s)
        if t == "RETURN":
            if first(s, "LABEL_QUALIFIER") is not None:
                self.refuse("a return with a label", s)
                return []
            e = comps(s)
            if not e:
                return [T.Return(const(None))]
            temp = self.temp()
            pre, got = self.into(temp, e[0], self.result)
            self.seen(got)
            if len(pre) == 1 and isinstance(pre[0], T.Assign) and isinstance(pre[0].targets[0], T.Name) and pre[0].targets[0].id == temp:
                return [T.Return(pre[0].e)]
            return [*pre, T.Return(name(temp))]
        if t in ("BREAK", "CONTINUE"):
            if first(s, "LABEL_QUALIFIER") is not None:
                self.refuse(f"{t.lower()} with a label", s)
            return [T.Break() if t == "BREAK" else T.Continue()]
        if t == "THROW":
            return [T.Raise(tuple(self.arguments_of(comps(s)[0])))]
        if t == "BLOCK":
            return list(self.block(s))
        if t == "CALL_EXPRESSION" or t == "DOT_QUALIFIED_EXPRESSION" and comps(s)[-1]["t"] == "CALL_EXPRESSION":
            got = self.statement_call(s)
            if got is not None:
                return got
        if t == "BINARY_EXPRESSION" and self.opname(s) == "ELVIS":
            pre, _ = self.into(self.temp(), s, None)
            return pre
        if t in ("CLASS", "OBJECT_DECLARATION", "FUNCTION", "TYPEALIAS"):
            return [T.Do(self.skip(s, f"a local {t.lower().split('_')[0]}"))]
        return [T.Do(self.ex(s)[0])]

    def arguments_of(self, n):
        """What `throw X(a, b)` evaluates; what X is does not matter where the throw must not be reached."""
        if n["t"] == "CALL_EXPRESSION":
            al = first(n, "VALUE_ARGUMENT_LIST")
            return [self.ex(comps(v)[-1])[0] for v in (comps(al) if al is not None else ()) if v["t"] == "VALUE_ARGUMENT"]
        return [self.ex(n)[0]]

    def statement_call(self, s):
        """require, check, error, TODO and assert, which end in an exception, as statements. None: an ordinary call."""
        x = comps(s)[-1] if s["t"] == "DOT_QUALIFIED_EXPRESSION" else s
        if s["t"] == "DOT_QUALIFIED_EXPRESSION" and dotted(comps(s)[0]) != ("kotlin",):
            return None
        f = simple(first(x, "REFERENCE_EXPRESSION"))
        if f not in ("require", "check", "error", "TODO", "assert") or not self.builtin_name(f) or any(self.unqualified(f)[:2]):
            return None
        al = first(x, "VALUE_ARGUMENT_LIST")
        args = [v for v in (comps(al) if al is not None else ()) if v["t"] == "VALUE_ARGUMENT"]
        if any(first(v, "VALUE_ARGUMENT_NAME") is not None for v in args) or not self.message(first(x, "LAMBDA_ARGUMENT")):
            return None
        if f in ("error", "TODO"):
            return [T.Raise(tuple(self.ex(comps(v)[-1])[0] for v in args))]
        if len(args) not in (1, 2):
            return None
        test = self.test(comps(args[0])[-1])
        return [T.If(test, (), (T.Raise(tuple(self.ex(comps(v)[-1])[0] for v in args[1:])),))]

    def message(self, lam):
        """Is there no lambda, or one that is a text without parts, such as `{ "too small" }`?"""
        if lam is None:
            return True
        x = comps(lam)
        x = comps(x[0]) if len(x) == 1 and x[0]["t"] == "LAMBDA_EXPRESSION" else []
        body = first(x[0], "BLOCK") if len(x) == 1 and x[0]["t"] == "FUNCTION_LITERAL" else None
        inner = comps(body) if body is not None else []
        return len(inner) == 1 and inner[0]["t"] == "STRING_TEMPLATE" and all(c["t"] != "SHORT_STRING_TEMPLATE_ENTRY" and c["t"] != "LONG_STRING_TEMPLATE_ENTRY" for c in comps(inner[0]))

    def property(self, s):
        n = identifier(s)
        d = self.p.type_of(first(s, "TYPE_REFERENCE"), self.file, self.owner)
        ref = first(s, "TYPE_REFERENCE")
        words, notes = modifiers(s)
        if first(s, "PROPERTY_DELEGATE") is not None or notes or words - {"const"} or first(s, "PROPERTY_ACCESSOR") is not None \
                or any(c["t"] == "TYPE_REFERENCE" for c in kids(s)) and any(c["t"] == "DOT" for c in kids(s)):
            u = self.skip(s, "a local with a delegate, annotation or accessor")
            self.declare(n, None)
            return [T.Do(u)]
        if ref is not None and d is None:
            self.gap(f"the type of `{n}` is not known", n=s)
        init = after(s, "EQ")
        if init is None:
            self.declare(n, d)
            return []
        temp = self.temp()
        pre, got = self.into(temp, init, d)
        t = d or got
        if t is None:
            self.gap(f"the type of `{n}` is not known", n=s)
        unique = self.declare(n, t)
        if pre and isinstance(pre[-1], T.Assign) and len(pre) == 1 and pre[0].targets[0].id == temp:
            return [T.Assign((name(unique),), pre[0].e)]
        return [*pre, T.Assign((name(unique),), name(temp))]

    def into(self, target, x, want):
        """(statements that leave the value of x in the local `target`, its type). For what has statements inside: if, when,
        `?:`, and a jump."""
        t = x["t"]
        at = place(x)
        if t == "PARENTHESIZED":
            return self.into(target, comps(x)[0], want)
        if t == "IF":
            c, then, other = first(x, "CONDITION"), first(x, "THEN"), first(x, "ELSE")
            test = self.test(comps(c)[0])
            types = []

            def arm(n):
                inner = comps(n) if n is not None else []
                out, got = self.value_block(target, inner[0] if inner else None, want)
                types.append(got)
                return out
            a, b = arm(then), arm(other)
            return [T.If(test, a, b, at=at)], self.unify(types, x)
        if t == "WHEN":
            types = []

            def arm(n):
                out, got = self.value_block(target, n, want)
                types.append(got)
                return out
            out, whole = self.when(x, arm)
            if not whole:
                self.gap("a `when` as a value that has no `else` and is not seen to name every case", n=x)
            return out, self.unify(types, x)
        if t == "BINARY_EXPRESSION" and self.opname(x) == "ELVIS":
            left, right = comps(x)[0], comps(x)[-1]
            a = self.temp()
            pre, ta = self.into(a, left, want.maybe() if want else None)
            if ta is None:
                self.gap("`?:` on a value of unknown type", n=x)
            b_pre, tb = self.value_block(target, right, want)
            keep = (T.Assign((name(target),), name(a)),)
            got = self.unify([ta.sure() if ta else None, tb], x) if ta != NONE else tb
            return [*pre, T.If(is_null(name(a)), b_pre, keep, at=at)], got
        if t in ("RETURN", "THROW", "BREAK", "CONTINUE"):
            return self.stmt(x), NOTHING
        if t == "CALL_EXPRESSION":
            f = simple(first(x, "REFERENCE_EXPRESSION"))
            if f in ("error", "TODO") and self.builtin_name(f):
                return self.stmt(x), NOTHING
            if f in ARRAYS and self.builtin_name(f) and not any(self.unqualified(f)[:2]):
                got = self.new_array(target, x, f)
                if got is not None:
                    return got, Ty(f)
        e, got = self.ex(x, want)
        return [T.Assign((name(target),), e, at=at)], got

    def new_array(self, target, x, f):
        """`IntArray(n)` as statements, so that the checker knows its length: n is not negative (an obligation), and no
        path goes on on which the length is not n."""
        args = self.values(x)
        if args is None or len(args) != 1 or args[0][0] is not None:
            return None
        n, nt = self.ex(args[0][1])
        if not number(nt):
            return None
        out = []
        if not isinstance(n, (T.Name, T.Const)):
            temp = self.temp()
            out.append(T.Assign((name(temp),), n))
            n = name(temp)
        made = T.Apply(sig("list"), (), f, at=place(x))
        wrong = T.Cmp(T.Prim("len", (name(target),)), ("ne",), (n,))
        return [*out, not_negative(n, place(x)), T.Assign((name(target),), made), T.If(wrong, (T.While(const(True), (), ()),), ())]

    def value_block(self, target, n, want):
        """A branch that is a value: its last expression."""
        if n is None:
            return (T.Assign((name(target),), const(None)),), UNIT
        if n["t"] != "BLOCK":
            out, got = self.into(target, n, want)
            return tuple(out), got
        stmts = comps(n)
        self.scopes.append({})
        out = []
        for s in stmts[:-1]:
            out += self.stmt(s)
        got = UNIT
        if stmts and stmts[-1]["t"] not in ("PROPERTY", "FOR", "WHILE", "DO_WHILE"):
            last, got = self.into(target, stmts[-1], want)
            out += last
        elif stmts:
            out += self.stmt(stmts[-1])
        self.scopes.pop()
        return tuple(out), got

    def unify(self, types, x):
        """The type of a value that is one of these."""
        rest = [t for t in types if t != NOTHING]
        if not rest:
            return NOTHING
        if any(t is None for t in rest):
            return None
        null = any(t.opt for t in rest)
        rest = [t for t in rest if t != NONE]
        if not rest:
            return NONE
        one = rest[0].sure()
        if all(t.sure() == one for t in rest):
            return one.maybe() if null else one
        self.gap("branches of different types", n=x)
        return None

    def assign(self, s):
        left, right = comps(s)[0], comps(s)[-1]
        op = self.opname(s)
        while left["t"] == "PARENTHESIZED":
            left = comps(left)[0]
        n = simple(left)
        if n is not None and self.local(n) is not None:
            unique, t = self.local(n)
            temp = self.temp()
            if op == "EQ":
                pre, got = self.into(temp, right, t)
                self.seen(got)
                if len(pre) == 1 and isinstance(pre[0], T.Assign) and pre[0].targets[0].id == temp:
                    return [T.Assign((name(unique),), pre[0].e)]
                return [*pre, T.Assign((name(unique),), name(temp))]
            e, et = self.ex(right)
            value, _ = self.arithmetic(COMPOUND[op], name(unique), t, e, et, s)
            return [T.Assign((name(unique),), value)]
        if left["t"] == "ARRAY_ACCESS_EXPRESSION":
            return self.store_item(left, op, right, s)
        # a property: what is read of one is not remembered, so only the obligations on the way are said
        old, t = self.ex(left)
        if not self.is_property(left):
            return [T.Do(self.gap("a store into something that is no local, array item or property", (old, self.ex(right)[0]), s))]
        e, et = self.ex(right, t)
        if op != "EQ":
            e, _ = self.arithmetic(COMPOUND[op], old, t, e, et, s)
            return [T.Do(e)]
        return [T.Do(T.Make("tuple", (old, e)))]

    def is_property(self, x):
        """Is x a stored property without a setter of its own?"""
        n = simple(x)
        if n is not None:
            got = self.member_or_top(n)
        elif x["t"] == "DOT_QUALIFIED_EXPRESSION" and simple(comps(x)[-1]):
            r = comps(x)[0]
            static = self.static(r)
            if static is not None:
                got = static.members.get(simple(comps(x)[-1]), [])
            else:
                _, t = self.ex(r)
                got = t.c.members.get(simple(comps(x)[-1]), []) if t is not None and t.c is not None else []
        else:
            return False
        if len(got) != 1 or got[0].kind != "prop":
            return False
        p = got[0]
        return p.setter is None and p.getter is None and p.delegate is None and not {"open", "abstract", "override", "lateinit"} & p.words

    def item(self, a, at, i, it, n):
        """(node, type) of a[i] for a list, array or text."""
        if at is not None and at.n in ARRAYS and number(it):
            el = Ty(ARRAYS[at.n])
        elif at is not None and at.n in LISTS and number(it):
            el = at.a
        elif at is not None and at.n == "String" and number(it):
            el = Ty("Char")
        else:
            return self.gap(f"`[]` on {shown(at)}: only arrays, lists and texts of the language are read", (a, i), n), None
        e = T.Item(a, i, at=place(n))
        if el is None:
            return self.gap("an item of a list whose item type is not known", (e,), n), None
        self.seen(el)
        if el.n == "Char":
            return T.Apply(sig("int"), (e,), "a character", at=place(n)), el
        return self.typed(e, el), el

    def store_item(self, left, op, right, s):
        arr = comps(left)[0]
        idx = comps(first(left, "INDICES"))
        a, at = self.ex(arr)
        if len(idx) != 1:
            return [T.Do(self.gap("a store with several indices", (a, self.ex(right)[0]), s))]
        i, it = self.ex(idx[0])
        if at is None or at.n not in {*ARRAYS, "MutableList", "Array"} or not number(it):
            return [T.Do(self.gap(f"a store into {shown(at)}", (a, i, self.ex(right)[0]), s))]
        pre = []
        if not isinstance(a, T.Name):
            temp = self.temp()
            pre.append(T.Assign((name(temp),), a))
            a = name(temp)
        if not isinstance(i, (T.Name, T.Const)):
            temp = self.temp()
            pre.append(T.Assign((name(temp),), i))
            i = name(temp)
        target = T.Item(a, i, at=place(left))
        el = Ty(ARRAYS[at.n]) if at.n in ARRAYS else at.a
        e, et = self.ex(right, el)
        if op != "EQ":
            read, _ = self.item(a, at, i, it, left)
            e, _ = self.arithmetic(COMPOUND[op], read, el, e, et, s)
        return [*pre, T.Assign((target,), e)]

    def incdec(self, s):
        target = [c for c in comps(s) if c["t"] != "OPERATION_REFERENCE"][0]
        op = "PLUS" if self.opname(s) == "PLUSPLUS" else "MINUS"
        n = simple(target)
        if n is not None and self.local(n) is not None:
            unique, t = self.local(n)
            if not number(t):
                return [T.Do(self.gap(f"++ or -- on {shown(t)}", (name(unique),), s))]
            e = self.wrap(t.n, T.Op(ARITH[op], name(unique), const(1)))
            return [T.Assign((name(unique),), e)]
        old, t = self.ex(target)
        if number(t) and (self.is_property(target) or target["t"] == "ARRAY_ACCESS_EXPRESSION"):
            return [T.Do(old)]
        return [T.Do(self.gap("++ or -- on something that is no local, array item or property", (old,), s))]

    # ---- when
    def when(self, s, arm):
        """(statements, is every case seen to be covered). arm(node) lowers the body of an entry."""
        entries = [c for c in comps(s) if c["t"] == "WHEN_ENTRY"]
        head = [c for c in comps(s) if c["t"] != "WHEN_ENTRY"]
        pre, subject, st = [], None, None
        self.scopes.append({})
        if head:
            x = head[0]
            temp = self.temp()
            if x["t"] == "PROPERTY":
                pre += self.property(x)
                unique, st = self.local(identifier(x))
                subject = name(unique)
            else:
                e, st = self.ex(x)
                pre.append(T.Assign((name(temp),), e))
                subject = name(temp)
        whole = False
        if subject is not None and st is not None:           # every entry of an enum, or true and false
            conds = [c for e in entries for c in comps(e) if c["t"] == "WHEN_CONDITION_WITH_EXPRESSION"]
            if st.n == "Boolean" and not st.opt:
                whole = {text(c) for c in conds} >= {"true", "false"}
            elif st.c is not None and st.c.ckind == "enum" and not st.opt:
                named = {(dotted(comps(c)[0]) or ("",))[-1] for c in conds}
                whole = named >= {n for n, _ in st.c.entries}
        lowered = []
        for k, entry in enumerate(entries):
            conds = [c for c in comps(entry) if c["t"].startswith("WHEN_CONDITION")]
            bodies = [c for c in comps(entry) if not c["t"].startswith("WHEN_CONDITION")]
            tests = [self.when_cond(c, subject, st) for c in conds]
            if len(bodies) != 1:
                self.refuse("a `when` entry with a guard", entry)
            body = arm(bodies[-1]) if bodies else ()
            if not conds:
                whole = True
            elif whole and k == len(entries) - 1 and subject is not None and st is not None and (st.n == "Boolean" or st.c is not None):
                tests = []                                   # all cases are named: the last one is what is left
            lowered.append((tests, body))
        chain = ()
        for tests, body in reversed(lowered):
            if not tests:
                chain = tuple(body)
                continue
            test = tests[0] if len(tests) == 1 else T.Logic("or_value", tuple(tests))
            chain = (T.If(test, tuple(body), chain),)
        self.scopes.pop()
        return pre + list(chain), whole

    def when_cond(self, c, subject, st):
        t = c["t"]
        if t == "WHEN_CONDITION_WITH_EXPRESSION":
            x = comps(c)[0]
            if subject is None:
                return self.test(x)
            e, et = self.ex(x, st)
            return self.equality(subject, st, e, et, "eq", c)
        if t == "WHEN_CONDITION_IN_RANGE" and subject is not None:
            test = self.contains(subject, st, comps(c)[-1])
            return T.Un("not", test) if self.opname(c) != "in" else test
        u = self.gap("a `when` condition with `is` or a pattern", (), c)
        return T.Prim("truth", (u,))

    def equality(self, a, ta, b, tb, op, n):
        """a == b or a != b."""
        same = "same" if op == "eq" else "notsame"
        if isinstance(a, T.Const) and a.v is None or isinstance(b, T.Const) and b.v is None:
            return T.Cmp(a, (same,), (b,))
        if ta is not None and tb is not None and (number(ta) and number(tb) or ta.n == tb.n and ta.c is tb.c and (
                ta.n in ("Char", "Boolean", "String") or rattle(ta) or ta.c is not None and ta.c.ckind == "enum")):
            return T.Cmp(a, (op,), (b,))
        return T.Prim("truth", (self.gap(f"== between {shown(ta)} and {shown(tb)}: `equals` may be any code", (a, b), n),))

    def contains(self, x, xt, rng):
        """`x in rng`, for a range of integers or characters."""
        while rng["t"] == "PARENTHESIZED":
            rng = comps(rng)[0]
        op = self.opname(rng) if rng["t"] == "BINARY_EXPRESSION" else None
        kind = lambda t: t is not None and (number(t) or t.n == "Char")
        if op in ("RANGE", "RANGE_UNTIL", "until", "downTo") and kind(xt) and (op in ("RANGE", "RANGE_UNTIL") or self.builtin_name(op)):
            a, ta = self.ex(comps(rng)[0])
            b, tb = self.ex(comps(rng)[-1])
            if kind(ta) and kind(tb):
                lo, hi = (b, a) if op == "downTo" else (a, b)
                return T.Logic("and_value", (T.Cmp(lo, ("le",), (x,)), T.Cmp(x, ("lt" if op in ("RANGE_UNTIL", "until") else "le",), (hi,))))
        if rng["t"] == "DOT_QUALIFIED_EXPRESSION" and simple(comps(rng)[-1]) == "indices" and number(xt):
            o, ot = self.ex(comps(rng)[0])
            if ot is not None and (ot.n in ARRAYS or ot.n in LISTS or ot.n == "String") and self.builtin_name("indices"):
                return T.Logic("and_value", (T.Cmp(const(0), ("le",), (x,)), T.Cmp(x, ("lt",), (T.Prim("len", (o,)),))))
        return T.Prim("truth", (self.gap("`in` something that is no range of integers", (x, self.ex(rng)[0]), rng),))

    # ---- for
    def for_(self, s):
        p = first(s, "VALUE_PARAMETER")
        rng = comps(first(s, "LOOP_RANGE"))[0]
        body = first(s, "BODY")
        if p is None or first(p, "IDENTIFIER") is None:
            u = self.skip(s, "a `for` with a destructuring variable")
            return [T.Do(u)]
        seq, el = self.sequence(rng)
        self.scopes.append({})
        unique = self.declare(identifier(p), el)
        inner = self.body(body)
        if el is not None and claim_of(el).known() and el.n != "Char":
            inner = (T.Assign((name(unique),), self.typed(name(unique), el)), *inner)
        self.scopes.pop()
        return [T.For(name(unique), seq, inner, ())]

    def sequence(self, x):
        """(node, item type) of what a `for` goes over."""
        while x["t"] == "PARENTHESIZED":
            x = comps(x)[0]
        op = self.opname(x) if x["t"] == "BINARY_EXPRESSION" else None
        if op == "step":
            inner, k = comps(x)[0], comps(x)[-1]
            seq, el = self.sequence(inner)
            kv, _ = self.ex(k)
            # a second `step` does not multiply the first: it is refused
            if isinstance(seq, T.Prim) and seq.op == "range" and (len(seq.args) < 3 or abs(seq.args[2].v) == 1) and isinstance(kv, T.Const) and type(kv.v) is int and kv.v > 0 and self.builtin_name("step"):
                a = seq.args
                lo, hi = a[:2] if len(a) > 1 else (const(0), a[0])
                st = a[2].v if len(a) == 3 else 1
                return T.Prim("range", (lo, hi, const(st * kv.v))), el
            return self.gap("`step` with anything but a positive number written out, which throws if it is not positive", (seq, kv), x), el
        if op in ("until", "RANGE_UNTIL", "RANGE", "downTo") and (op.startswith("RANGE") or self.builtin_name(op)):
            a, ta = self.ex(comps(x)[0])
            b, tb = self.ex(comps(x)[-1])
            if not all(t is not None and (number(t) or t.n == "Char") for t in (ta, tb)):
                return self.gap(f"a range from {shown(ta)} to {shown(tb)}", (a, b), x), None
            el = Ty("Char") if ta.n == "Char" else Ty("Long") if "Long" in (ta.n, tb.n) else INT
            if op == "RANGE":
                return T.Prim("range", (a, T.Op("add", b, const(1)))), el
            if op == "downTo":
                return T.Prim("range", (a, T.Op("sub", b, const(1)), const(-1))), el
            if isinstance(a, T.Const) and a.v == 0:
                return T.Prim("range", (b,)), el
            return T.Prim("range", (a, b)), el
        if x["t"] == "DOT_QUALIFIED_EXPRESSION" and simple(comps(x)[-1]) == "indices":
            o, ot = self.ex(comps(x)[0])
            if ot is not None and (ot.n in ARRAYS or ot.n in LISTS or ot.n == "String") and self.builtin_name("indices"):
                return T.Prim("range", (T.Prim("len", (o,)),)), INT
            return self.gap(f"`.indices` of {shown(ot)}", (o,), x), None
        e, t = self.ex(x)
        if t is not None and t.n in ARRAYS:
            return e, Ty(ARRAYS[t.n])
        if t is not None and t.n in LISTS and t.a is not None:
            self.seen(t.a)
            return e, t.a
        if t is not None and t.n == "String":
            return T.Prim("range", (T.Prim("len", (e,)),)), Ty("Char")
        return self.gap(f"`for` over {shown(t)}", (e,), x), None

    # ---- expressions
    def test(self, x):
        e, t = self.ex(x)
        if t is None or t.n not in ("Boolean",):
            e = self.gap(f"a condition of {shown(t)}", (e,), x)
        if isinstance(e, (T.Cmp, T.Logic)) or isinstance(e, T.Un) and e.op == "not" or isinstance(e, T.Const) and isinstance(e.v, bool):
            return e
        return T.Prim("truth", (e,))

    def ex(self, x, want=None):
        """(node, static type or None). want: the declared type where the value goes, which types an integer literal."""
        self.line = place(x)[0] or self.line
        e, t = self.ex_(x, want)
        mark(e, place(x))
        self.seen(t)
        return e, t

    def ex_(self, x, want):
        t = x["t"]
        if t == "PARENTHESIZED":
            return self.ex(comps(x)[0], want)
        if t == "INTEGER_CONSTANT":
            got = int_literal(leaf(kids(x)[0]))
            if got is None:
                return self.gap("an unsigned number", n=x), None
            v, lt = got
            if want is not None and want.n in NUMBERS and RANGE_OF[want.n][0] <= v <= RANGE_OF[want.n][1]:
                lt = want.n
            return const(v), Ty(lt)
        if t == "CHARACTER_CONSTANT":
            v = char_literal(leaf(kids(x)[0]))
            return (const(v), Ty("Char")) if v is not None else (self.gap("a character literal", n=x), None)
        if t == "BOOLEAN_CONSTANT":
            return const(leaf(kids(x)[0]) == "true"), BOOL
        if t == "NULL":
            return const(None), NONE
        if t == "FLOAT_CONSTANT":
            return self.gap("floating point", n=x), None
        if t == "STRING_TEMPLATE":
            return self.string(x)
        if t == "REFERENCE_EXPRESSION":
            return self.reference(x)
        if t == "THIS_EXPRESSION":
            if first(x, "LABEL_QUALIFIER") is not None or self.receiver is None:
                return self.gap("`this` with a label, or where there is no receiver", n=x), None
            return name(SELF), self.receiver
        if t == "BINARY_EXPRESSION":
            return self.binary_expr(x, want)
        if t == "PREFIX_EXPRESSION":
            op = self.opname(x)
            inner = [c for c in comps(x) if c["t"] != "OPERATION_REFERENCE"]
            if op in ("PLUSPLUS", "MINUSMINUS") or len(inner) != 1:
                return self.skip(x, "++ or -- inside an expression, or an annotated expression"), None
            e, et = self.ex(inner[0], want)
            if op == "EXCL" and et == BOOL:
                return T.Un("not", e if isinstance(e, (T.Cmp, T.Logic, T.Un)) else T.Prim("truth", (e,))), BOOL
            if op in ("MINUS", "PLUS") and number(et) and not et.opt or op == "MINUS" and number(et):
                k = "Long" if et.n == "Long" else "Int"
                if isinstance(e, T.Const):
                    v = -e.v if op == "MINUS" else e.v
                    if want is not None and want.n in NUMBERS and RANGE_OF[want.n][0] <= v <= RANGE_OF[want.n][1]:
                        k = want.n
                    elif RANGE_OF["Int"][0] <= v <= RANGE_OF["Int"][1]:
                        k = "Int"
                    return const(v), Ty(k)
                return (e, Ty(k)) if op == "PLUS" else (self.wrap(k, T.Un("neg", e)), Ty(k))
            return self.gap(f"`{text(first(x, 'OPERATION_REFERENCE'))}` on {shown(et)}: operators of your own are not read", (e,), x), None
        if t == "POSTFIX_EXPRESSION":
            op = self.opname(x)
            inner = [c for c in comps(x) if c["t"] != "OPERATION_REFERENCE"][0]
            if op != "EXCLEXCL":
                return self.skip(x, "++ or -- inside an expression"), None
            e, et = self.ex(inner)
            if et is None:
                return self.gap("!! on a value of unknown type", (e,), x), None
            if not et.opt:
                return e, et
            return self.not_null(e, et), et.sure()
        if t == "SAFE_ACCESS_EXPRESSION":
            r, sel = comps(x)[0], comps(x)[-1]
            o, ot = self.ex(r)
            if not isinstance(o, T.Name):
                temp = self.temp()
                o = T.Walrus(temp, o)
                test, o = is_null(o), name(temp)
            else:
                test = is_null(o)
            if ot is None or sel["t"] not in ("REFERENCE_EXPRESSION", "CALL_EXPRESSION"):
                return self.skip(x, "`?.` on a value of unknown type"), None
            if sel["t"] == "REFERENCE_EXPRESSION":
                got, gt = self.select(o, ot.sure(), sel, x)
            else:
                got, gt = self.call(sel, (o, ot.sure()), None)
            return T.Choose(test, const(None), got), gt.maybe() if gt else None
        if t == "DOT_QUALIFIED_EXPRESSION":
            return self.dot(x, want)
        if t == "CALL_EXPRESSION":
            return self.call(x, None, want)
        if t == "ARRAY_ACCESS_EXPRESSION":
            a, at = self.ex(comps(x)[0])
            idx = comps(first(x, "INDICES"))
            if len(idx) != 1:
                return self.gap("several indices", [a] + [self.ex(i)[0] for i in idx], x), None
            i, it = self.ex(idx[0])
            return self.item(a, at, i, it, x)
        if t == "IF":
            c, then, other = first(x, "CONDITION"), first(x, "THEN"), first(x, "ELSE")
            test = self.test(comps(c)[0])

            def one(n):
                inner = comps(n) if n is not None else []
                if len(inner) == 1 and inner[0]["t"] == "BLOCK" and len(comps(inner[0])) == 1:
                    inner = comps(inner[0])
                if len(inner) != 1 or inner[0]["t"] in ("BLOCK", "PROPERTY", "WHEN", "FOR", "WHILE", "DO_WHILE", "RETURN", "THROW", "BREAK", "CONTINUE"):
                    return None
                return self.ex(inner[0], want)
            a, b = one(then), one(other)
            if a is None or b is None:
                return self.skip(x, "an `if` with statements inside another expression: give it a `val` of its own"), None
            got = self.unify([a[1], b[1]], x)
            return T.Choose(test, a[0], b[0]), got
        kinds = {"LAMBDA_EXPRESSION": "a lambda", "CALLABLE_REFERENCE_EXPRESSION": "a reference with ::", "OBJECT_LITERAL": "an object expression",
                 "TRY": "try and catch", "WHEN": "a `when` inside another expression: give it a `val` of its own", "BINARY_WITH_TYPE": "a cast with `as`",
                 "IS_EXPRESSION": "a test with `is`", "LABELED_EXPRESSION": "a label", "ANNOTATED_EXPRESSION": "an annotated expression",
                 "DESTRUCTURING_DECLARATION": "a destructuring declaration", "CLASS_LITERAL_EXPRESSION": "::class",
                 "RETURN": "a return inside an expression", "THROW": "a throw inside an expression", "BREAK": "a break inside an expression",
                 "CONTINUE": "a continue inside an expression"}
        why = kinds.get(t, f"a construct that is not read ({t})")
        if t == "BINARY_WITH_TYPE":
            e, _ = self.ex(comps(x)[0])
            return self.gap(f"{why}, which may throw", (e,), x), self.p.type_of(comps(x)[-1], self.file, self.owner)
        return self.skip(x, why), None

    def not_null(self, e, t):
        """e!!: an obligation that e is not null."""
        if not isinstance(e, T.Name):
            temp = self.temp()
            test, e = is_null(T.Walrus(temp, e)), name(temp)
        else:
            test = is_null(e)
        return T.Choose(test, then(refused(), self.fresh(t.sure())), e)

    def string(self, x):
        reads = []
        parts = []
        for c in comps(x):
            if c["t"] == "LITERAL_STRING_TEMPLATE_ENTRY":
                parts.append(text(c))
            elif c["t"] == "ESCAPE_STRING_TEMPLATE_ENTRY":
                s = text(c)
                parts.append(chr(int(s[2:6], 16)) if s.startswith("\\u") else chr(ESC.get(s[1:2], 63)))
            elif c["t"] in ("SHORT_STRING_TEMPLATE_ENTRY", "LONG_STRING_TEMPLATE_ENTRY"):
                for i in comps(c):
                    e, t = self.ex(i)
                    reads.append(e if self.printable(t) else self.gap(f"{shown(t)} in a text: its toString may be any code", (e,), i))
            else:
                reads.append(self.gap(f"a part of a text that is not read ({c['t']})", (), c))
        if reads:
            return T.Make("text", tuple(reads)), STRING
        s = "".join(parts)
        if any(ord(ch) > 0xFFFF for ch in s):
            return self.fresh(STRING), STRING
        return const(s), STRING

    def printable(self, t):
        """Does toString of this type run no code of the project, and throw nothing?"""
        if t is None:
            return False
        if t.c is None:
            return t.n in PLAIN - {"Any"}
        return (t.c.conds is not None or t.c.ckind == "enum") and "toString" not in t.c.members and not t.c.supers \
            and all(first(entry, "CLASS_BODY") is None for _, entry in t.c.entries)

    def binary_expr(self, x, want):
        op = self.opname(x)
        left, right = comps(x)[0], comps(x)[-1]
        if op in ("EQ", *COMPOUND):
            return self.skip(x, "an assignment inside an expression"), None
        if op == "ELVIS":
            if right["t"] in ("RETURN", "THROW", "BREAK", "CONTINUE"):
                return self.skip(x, "`?: return` or `?: throw` inside another expression: give it a `val` of its own"), None
            a, ta = self.ex(left, want)
            temp = self.temp()
            b, tb = self.ex(right, want)
            if ta is None:
                return self.gap("`?:` on a value of unknown type", (a, b), x), None
            got = self.unify([ta.sure(), tb], x) if ta != NONE else tb
            return T.Choose(is_null(T.Walrus(temp, a)), b, name(temp)), got
        if op in ("ANDAND", "OROR"):
            return T.Logic("and_value" if op == "ANDAND" else "or_value", (self.test(left), self.test(right))), BOOL
        if op in ("in", "NOT_IN", "!in"):
            e, et = self.ex(left)
            if not isinstance(e, (T.Name, T.Const)):
                temp = self.temp()
                whole = self.contains(name(temp), et, right)
                test = T.Logic("and_value", (T.Logic("or_value", (is_null(T.Walrus(temp, e)), const(True))), whole))
            else:
                test = self.contains(e, et, right)
            return (test if op == "in" else T.Un("not", test)), BOOL
        a, ta = self.ex(left, want if op in ARITH else None)
        b, tb = self.ex(right, ta if op in COMPARE else want if op in ARITH else None)
        if op in COMPARE:
            c = COMPARE[op]
            if c in ("same", "notsame"):
                if isinstance(a, T.Const) and a.v is None or isinstance(b, T.Const) and b.v is None:
                    return T.Cmp(a, (c,), (b,)), BOOL
                return self.gap("=== between two values", (a, b), x), BOOL
            if c in ("eq", "ne"):
                return self.equality(a, ta, b, tb, c, x), BOOL
            if number(ta) and number(tb) or ta is not None and tb is not None and ta.n == tb.n == "Char":
                return T.Cmp(a, (c,), (b,)), BOOL
            return self.gap(f"a comparison of {shown(ta)} and {shown(tb)}: compareTo may be any code", (a, b), x), BOOL
        if op in ARITH or op in INFIX:
            return self.arithmetic(op, a, ta, b, tb, x)
        return self.infix(op, a, ta, b, tb, x, want)

    def infix(self, op, a, ta, b, tb, x, want):
        """`a op b` for a function of these files."""
        got = self.functions_named(op)
        if len(got) == 1 and got[0].receiver is not None and "infix" in got[0].words and ta is not None:
            return self.invoke(got[0], (a, ta), [(None, b, tb)], x)
        return self.gap(f"the infix function `{op}`, which is not one of these files", (a, b), x), None

    def arithmetic(self, op, a, ta, b, tb, x):
        """op is a PSI token or the name of an infix function on numbers."""
        what = {"PLUS": "+", "MINUS": "-", "MUL": "*", "DIV": "/", "PERC": "%"}.get(op, op)
        A, B = ta.n if ta else None, tb.n if tb else None
        if op == "PLUS" and A == "String" and self.printable(tb):
            return T.Make("text", (a, b)), STRING
        if A == "Char" or B == "Char":
            if op == "MINUS" and A == B == "Char":
                return T.Op("sub", a, b), INT
            if op in ("PLUS", "MINUS") and A == "Char" and B in NUMBERS:
                return Wrap(16, False, T.Op(ARITH[op], a, b)), Ty("Char")
        elif op in INFIX and A in NUMBERS:
            f = INFIX[op]
            if f in ("bitand", "bitor", "bitxor") and A == B:
                return T.Op(f, a, b), Ty("Long" if A == "Long" else "Int" if A == "Int" else A)
            if f in ("shl", "ashr", "lshr") and B == "Int" and A in ("Int", "Long"):
                w = BITS[A]
                count = T.Op("bitand", b, const(w - 1))
                if f == "lshr":
                    return self.wrap(A, T.Op("ashr", T.Op("bitand", a, const(2**w - 1)), count)), Ty(A)
                if f == "ashr":
                    return T.Op("ashr", a, count), Ty(A)
                return self.wrap(A, T.Op("shl", a, count)), Ty(A)
        elif op in ARITH and A in NUMBERS and B in NUMBERS:
            k = "Long" if "Long" in (A, B) else "Int"
            f = ARITH[op]
            e = T.Op(f, a, b, at=place(x))
            return (e if f == "truncmod" else self.wrap(k, e)), Ty(k)
        return self.gap(f"`{what}` on {shown(ta)} and {shown(tb)}: operators of your own are not read", (a, b), x), None

    # ---- names that are not locals
    def builtin_name(self, n):
        """Does this name of the standard library mean that here: no local, nothing at the top level or as an extension in
        these files, no import and no star import of something else can stand for it? (Members of a class are looked for
        where the name is used.)"""
        if self.local(n) is not None or n in self.world.top_names:
            return False
        if n in self.file.imports:
            return self.file.imports[n][0] == "kotlin" and self.file.imports[n][-1] == n
        return not any(p not in self.p.packages and not (p + ".").startswith(("kotlin.", "java.util.")) for p in self.file.stars)

    def members_around(self, n):
        """(the members called n that an unqualified name finds in the classes around, is there a supertype that may have it)"""
        c = self.owner
        while c is not None:
            got = c.members.get(n, []) or (c.companion.members.get(n, []) if c.companion else [])
            if got:
                return got, False
            if any(self.inherits(c, s, n) for s in c.supers):
                return [], True
            c = c.owner
        return [], False

    def inherits(self, c, supername, n, seen=()):
        """May the supertype of this name give class c a member called n?"""
        if supername in ("Any",):
            return False
        if supername == "Comparable":
            return n == "compareTo"
        got = [d for d in self.p.lookup(c.file, supername)[0] if isinstance(d, Cls)] if supername else []
        if len(got) != 1 or got[0] in seen:
            return True
        companion = got[0].companion
        return n in got[0].members or companion is not None and n in companion.members or any(self.inherits(got[0], s, n, (*seen, got[0])) for s in got[0].supers)

    def member_or_top(self, n):
        got, inherited = self.members_around(n)
        if got or inherited:
            return got
        if self.receiver is not None and self.receiver.c is not None and self.receiver.c is not self.owner:
            got = self.receiver.c.members.get(n, [])
            if got:
                return got
        return [d for d in self.p.lookup(self.file, n)[0]]

    def reference(self, x):
        n = simple(x)
        if n is None:
            return self.gap("a name that is not read", n=x), None
        got = self.local(n)
        if got is not None:
            return name(got[0]), got[1]
        # members of the receiver, of the classes around, then the top level
        if self.receiver is not None and self.receiver.c is not None:
            c = self.receiver.c
            if n in c.members:
                return self.select(name(SELF), self.receiver.sure(), x, x)
            if any(self.inherits(c, s, n) for s in c.supers):
                return self.gap(f"`{n}` may be a member of a supertype of {c.name}", n=x), None
        elif self.receiver is not None and n in ("size", "length", "indices", "lastIndex", "code"):
            return self.select(name(SELF), self.receiver.sure(), x, x)
        members, inherited = self.members_around(n)
        if inherited:
            return self.gap(f"`{n}` may be a member of a supertype", n=x), None
        if members:
            holder = members[0].owner
            if len(members) == 1 and members[0].kind == "prop" and holder.ckind == "object":
                return self.global_read(members[0], x)
            return self.gap(f"`{n}` without its object", n=x), None
        found, outsider = self.p.lookup(self.file, n)
        if len(found) == 1 and not outsider:
            d = found[0]
            if d.kind == "prop":
                return self.global_read(d, x)
            if isinstance(d, Cls) and (d.ckind == "object" or d.companion is not None):
                return self.gap(f"the object `{n}` used as a value", n=x), None
        return self.gap(outsider or f"`{n}` is not one name of these files", n=x), None

    def property_type(self, p):
        t = self.world.property_type(p)
        self.seen(t)
        return t

    def global_read(self, p, n):
        """A property of the file or of an object: there is one of it."""
        self.holders.setdefault((p.owner or p.file, False), f"reads {p.name}")
        t = self.property_type(p)
        if p.getter is not None:
            return self.getter(p, n)
        if p.delegate is not None or "lateinit" in p.words or {"open", "abstract", "override"} & p.words or first(p.node, "TYPE_REFERENCE") is not None and any(c["t"] == "DOT" for c in kids(p.node)):
            return self.gap(f"the property `{p.name}` is delegated, lateinit, open or an extension: reading it may run any code", n=n), None
        if t is None:
            return self.gap(f"the type of `{p.name}` is not declared and not seen from its value", n=n), None
        v = self.p.constant(p)
        if v is not None:
            return const(v), t
        if p.var:
            return self.fresh(t), t
        return self.typed(T.Name(p.fqn, "global"), t), t

    def getter(self, p, n, receiver=()):
        unit = self.world.unit_of.get(p.getter and id(p.getter))
        t = self.property_type(p)
        if unit is None or t is None or {"open", "abstract", "override"} & p.words or p.owner is not None and p.owner.ckind == "interface":
            return self.gap(f"the getter of `{p.name}` cannot be resolved, or its type is not declared", receiver, n), None
        self.calls.add(unit)
        return T.Call(unit, tuple(receiver), "a getter", f"the value of {p.name}", (), declared(t, f"{p.name}: {shown(t)}, as declared"), at=place(n)), t

    def static(self, x):
        """The object, companion holder or enum that a qualifier names without a value, or None."""
        names = dotted(x)
        if not names or self.local(names[0]) is not None:
            return None
        got, c = [], self.owner
        if self.members_around(names[0])[0] and self.members_around(names[0])[0][0].kind != "class":
            return None
        while c is not None and not got:
            got = [d for d in c.members.get(names[0], ()) if isinstance(d, Cls)]
            c = c.owner
        if not got:
            got = self.p.lookup(self.file, names[0])[0]
        for n in names[1:]:
            got = [m for d in got if isinstance(d, Cls) for m in d.members.get(n, ()) if isinstance(m, Cls)]
        if not got and len(names) > 1 and names[0] not in self.world.top_names:
            got = self.p.by_names(names)
        if len(got) == 1 and isinstance(got[0], Cls):
            return got[0]
        return None

    def dot(self, x, want):
        r, sel = comps(x)[0], comps(x)[-1]
        names = dotted(r)
        if names and self.local(names[0]) is None and names[0] != "this":
            if len(names) == 1 and sel["t"] == "REFERENCE_EXPRESSION" and (names[0], simple(sel)) in CONSTANTS and self.builtin_type(names[0]):
                v, ct = CONSTANTS[names[0], simple(sel)]
                return const(v), Ty(ct)
            c = self.static(r)
            if c is not None:
                return self.qualified(c, sel, x, want)
            pkg = ".".join(names)
            if pkg in self.p.packages and not self.members_around(names[0])[0] and not self.p.lookup(self.file, names[0])[0]:
                found = self.p.top.get((pkg, simple(sel) if sel["t"] == "REFERENCE_EXPRESSION" else simple(first(sel, "REFERENCE_EXPRESSION"))), [])
                if sel["t"] == "CALL_EXPRESSION":
                    return self.call(sel, None, want, found)
                if len(found) == 1 and found[0].kind == "prop":
                    return self.global_read(found[0], x)
            if names == ("Math",) and sel["t"] == "CALL_EXPRESSION" and self.builtin_type("Math"):
                got = self.plain_args(sel)
                f = simple(first(sel, "REFERENCE_EXPRESSION"))
                if got is not None and len(got) == 2 and f in ("floorDiv", "floorMod", "min", "max") and all(number(t) and not label for label, _, t in got):
                    nodes = tuple(a for _, a, _ in got)
                    k = self.wider([t for _, _, t in got])
                    if f in ("min", "max"):
                        return T.Prim(f, nodes), k
                    e = T.Op("floordiv" if f == "floorDiv" else "floormod", *nodes, at=place(x))
                    return (self.wrap(k.n, e) if f == "floorDiv" else e), k
                return self.gap(f"`Math.{f}()` is not a function that is read", [a for _, a, _ in got or ()], x), None
            if names in (("kotlin",), ("kotlin", "math")) and sel["t"] == "CALL_EXPRESSION":
                return self.builtin_call(sel, want)
        o, ot = self.ex(r)
        if sel["t"] == "CALL_EXPRESSION":
            return self.call(sel, (o, ot), want)
        if sel["t"] != "REFERENCE_EXPRESSION":
            return self.gap("a selector that is not read", (o,), x), None
        if ot is None:
            return self.gap(f"`.{text(sel)}` on a value of unknown type", (o,), x), None
        return self.select(o, ot, sel, x)

    def qualified(self, c, sel, x, want):
        """`Name.sel` where Name is an object, an enum, or a class with a companion."""
        member = simple(sel) if sel["t"] == "REFERENCE_EXPRESSION" else simple(first(sel, "REFERENCE_EXPRESSION"))
        if c.ckind == "enum" and sel["t"] == "REFERENCE_EXPRESSION" and member in {n for n, _ in c.entries}:
            self.holders.setdefault((c, False), f"reads {c.name}.{member}")
            return self.fresh(Ty("class", c=c)), Ty("class", c=c)
        holder = c if c.ckind == "object" else c.companion
        found = holder.members.get(member, []) if holder is not None else []
        if not found and sel["t"] == "CALL_EXPRESSION":
            found = [d for d in c.members.get(member, []) if isinstance(d, Cls)]
        if holder is not None and len(found) == 1 and found[0].kind == "prop" and sel["t"] == "REFERENCE_EXPRESSION":
            return self.global_read(found[0], x)
        if sel["t"] == "CALL_EXPRESSION" and found:
            if holder is not None:
                self.holders.setdefault((holder, False), f"calls {c.name}.{member}")
            return self.call(sel, None, want, found)
        if sel["t"] == "CALL_EXPRESSION":
            al = first(sel, "VALUE_ARGUMENT_LIST")
            args = [self.ex(comps(v)[-1])[0] for v in (comps(al) if al is not None else ()) if v["t"] == "VALUE_ARGUMENT"]
            return self.gap(f"`{c.name}.{member}()` is no function of {c.name}", args, x), None
        return self.gap(f"`{c.name}.{member}` is not read", n=x), None

    def builtin_type(self, n):
        got, outsider = self.p.lookup(self.file, n)
        return not got and not outsider and n not in self.world.top_names

    def select(self, o, ot, sel, x):
        """o.name, with o lowered. A nullable o is here only where the compiler has said that it is not null."""
        n = simple(sel)
        ot = ot.sure()
        if ot.c is not None:
            c = ot.c
            if c.conds is not None and n == c.prop:
                e, t = self.known(o, ot)
                return e, t
            found = c.members.get(n, [])
            if len(found) != 1 or found[0].kind != "prop":
                return self.gap(f"`{n}` is no property of {c.name} that is declared in it", (o,), x), None
            p = found[0]
            if p.getter is not None:
                return self.getter(p, x, (o,))
            if p.delegate is not None or "lateinit" in p.words or {"open", "abstract", "override"} & p.words or c.ckind == "interface":
                return self.gap(f"the property `{n}` of {c.name} is delegated, lateinit, open or of an interface: reading it may run any code", (o,), x), None
            t = self.property_type(p)
            if t is None:
                return self.gap(f"the type of `{n}` is not declared and not seen from its value", (o,), x), None
            if not p.ctor and not (number(t) or t.n in ("Boolean", "Char") or t.opt) or c.supercall:
                self.holders.setdefault((c, "instance"), f"reads {c.name}.{n}")      # null until it is set
            return self.fresh(t, (o,)), t
        seq = ot.n in ARRAYS or ot.n in LISTS
        if n == "size" and seq or n == "length" and ot.n == "String":
            return T.Prim("len", (o,)), INT
        if n == "lastIndex" and (seq or ot.n == "String") and self.builtin_name(n):
            return T.Op("sub", T.Prim("len", (o,)), const(1)), INT
        if n == "code" and ot.n == "Char" and self.builtin_name(n):
            return o, INT
        return self.gap(f"`.{n}` on {shown(ot)}", (o,), x), None

    # ---- calls
    def values(self, x):
        """[(name or None, node, type)] of the arguments of a call, or None if one is a spread or a lambda."""
        al = first(x, "VALUE_ARGUMENT_LIST")
        out, plain = [], first(x, "LAMBDA_ARGUMENT") is None and first(x, "TYPE_ARGUMENT_LIST") is None
        for v in comps(al) if al is not None else ():
            if v["t"] != "VALUE_ARGUMENT":
                continue
            label = first(v, "VALUE_ARGUMENT_NAME")
            inner = [c for c in comps(v) if c["t"] != "VALUE_ARGUMENT_NAME"]
            plain &= not any(c["t"] == "MUL" for c in kids(v))
            out.append((text(label) if label is not None else None, inner[-1]))
        return out if plain else None

    def plain_args(self, x, wants=()):
        """The arguments of a call, lowered, when the parameters' types are these (by position, or None)."""
        got = self.values(x)
        if got is None:
            return None
        return [(label, *self.ex(v, wants[i] if i < len(wants) else None)) for i, (label, v) in enumerate(got)]

    def odd_call(self, x, why, reads=()):
        """A call that is not read: its arguments are, and what is in a lambda is not."""
        out = list(reads)
        al = first(x, "VALUE_ARGUMENT_LIST")
        for v in comps(al) if al is not None else ():
            if v["t"] == "VALUE_ARGUMENT":
                out.append(self.ex(comps(v)[-1])[0])
        lam = first(x, "LAMBDA_ARGUMENT")
        if lam is not None:
            self.skip(lam, "a lambda")
        return self.gap(why, out, x), None

    def functions_named(self, n):
        """The top-level functions that n may mean here."""
        return [d for d in self.p.lookup(self.file, n)[0] if isinstance(d, Fun)]

    def call(self, x, receiver, want, found=None):
        """x is a CALL_EXPRESSION. receiver: (node, type) of `r.` before it. found: the declarations, if the qualifier said."""
        ref = first(x, "REFERENCE_EXPRESSION")
        f = simple(ref)
        if f is None:
            return self.odd_call(x, "a call of something that is not a name", [] if receiver is None else [receiver[0]])
        if found is None:
            if receiver is None:
                if self.local(f) is not None:
                    return self.odd_call(x, f"`{f}` is called, which is a local of a function type")
                found, outsider, implicit = self.unqualified(f)
                if outsider:
                    return self.odd_call(x, outsider)
                if implicit is not None:
                    receiver = (name(SELF), self.receiver)
            else:
                o, ot = receiver
                if ot is None:
                    return self.odd_call(x, f"`.{f}()` on a value of unknown type", [o])
                if ot.c is not None:
                    found = ot.c.members.get(f, [])
                    if not found and "data" in ot.c.words and (f == "copy" or f.startswith("component")):
                        return self.odd_call(x, f"`.{f}()` of a data class is generated: it is not read", [o])
                    if not found:
                        if any(self.inherits(ot.c, s, f) for s in ot.c.supers) or f in ("toString", "hashCode", "equals"):
                            return self.odd_call(x, f"`.{f}()` may come from a supertype of {ot.c.name}", [o])
                        found = self.extensions(f, ot)
                else:
                    found = [] if f in MEMBERS else self.extensions(f, ot)
                    if not found:
                        return self.method(x, o, ot.sure(), f, want)
        if not found:
            if receiver is not None:
                return self.odd_call(x, f"`.{f}()` is not a function of these files that is seen here", [receiver[0]])
            return self.builtin_call(x, want)
        if len(found) != 1:
            return self.odd_call(x, f"`{f}` can mean {len(found)} declarations: overloads and names that are used twice are not resolved", [] if receiver is None else [receiver[0]])
        d = found[0]
        if isinstance(d, Cls):
            return self.construct(d, x)
        if not isinstance(d, Fun):
            return self.odd_call(x, f"`{f}` is called and is no function: `invoke` is not read", [] if receiver is None else [receiver[0]])
        wants = [self.p.type_of(ref_, d.file, d.owner) for _, ref_, _, _ in d.params]
        args = self.plain_args(x, wants)
        if args is None:
            return self.odd_call(x, f"`{f}` is called with a lambda, a spread or type arguments", [] if receiver is None else [receiver[0]])
        return self.invoke(d, receiver, args, x)

    def extensions(self, f, ot):
        """The extension functions called f that are seen here. One whose receiver does not fit is no candidate."""
        return [d for d in self.functions_named(f) if d.receiver is not None]

    def unqualified(self, f):
        """(declarations, why an outsider may be meant, is the implicit receiver used) for `f(..)`."""
        r = self.receiver
        if r is not None and r.c is not None:
            if f in r.c.members:
                got = r.c.members[f]
                return got, None, None if all(isinstance(d, Cls) for d in got) else True
            if any(self.inherits(r.c, s, f) for s in r.c.supers) or f in ("toString", "hashCode", "equals", "copy"):
                return [], f"`{f}` may be a member of a supertype of {r.c.name}", None
        elif r is not None and (f in MEMBERS or f in ON_NUMBERS or not (number(r) or r.n == "Boolean" or r.c is not None)):
            found = self.p.lookup(self.file, f)[0]
            if not (len(found) == 1 and isinstance(found[0], Fun) and found[0].receiver is not None and f not in MEMBERS):
                return [], f"`{f}()` without a receiver in a function on {shown(r)} may be a function of the standard library on it: write `this.{f}()`, or call it from a function without a receiver", None
        members, inherited = self.members_around(f)
        if inherited:
            return [], f"`{f}` may be a member of a supertype", None
        if members and all(isinstance(d, Cls) for d in members):
            return members, None, None
        if members:
            holder = members[0].owner
            if holder.ckind == "object" or "companion" in holder.words:
                self.holders.setdefault((holder, False), f"calls {f}")
                return members, None, None
            return [], f"`{f}` is a member of a class around this one, whose object is not known", None
        found, outsider = self.p.lookup(self.file, f)
        if outsider and not found:
            return [], outsider, None
        ext = [d for d in found if isinstance(d, Fun) and d.receiver is not None]
        if ext and r is not None and len(found) == 1:
            return found, None, True
        return [d for d in found if not (isinstance(d, Fun) and d.receiver is not None)], None, None

    def fits(self, arg, p):
        """Can an argument of type arg go where p is declared? Only the same type: nothing about subtypes is known."""
        if arg is None or p is None:
            return False
        if arg == NONE:
            return p.opt
        if arg == NOTHING:
            return True
        return arg.n == p.n and arg.c is p.c and (p.a is None or arg.a is not None and self.fits(arg.a, p.a))

    def invoke(self, d, receiver, args, x):
        """A call of the function d of these files."""
        f = d.name
        reads = [a for _, a, _ in args]
        if receiver is not None:
            reads.insert(0, receiver[0])
        unit = self.world.unit_of.get(id(d.node))
        if unit is None:
            return self.gap(f"`{f}` has no body that is read", reads, x), None
        c = d.owner
        if {"open", "abstract", "override"} & d.words or c is not None and c.ckind == "interface":
            return self.gap(f"`{f}` is open, abstract, an override or of an interface: which function runs is not known", reads, x), None
        if d.generic or d.notes and set(d.notes) - {"JvmStatic", "Throws", "Deprecated"} or {"suspend", "expect"} & d.words:
            return self.gap(f"`{f}` is generic, suspend or has an annotation: what it does is not read", reads, x), None
        if d.receiver is not None:
            rt = self.p.type_of(d.receiver, d.file, d.owner)
            if receiver is None or not self.fits(receiver[1].sure() if not (rt and rt.opt) else receiver[1], rt):
                return self.gap(f"`{f}` is an extension of another type than {shown(receiver[1] if receiver else None)}", reads, x), None
        elif receiver is not None and (c is None or receiver[1] is None or receiver[1].c is not c):
            return self.gap(f"`{f}` is called on a value and is no member or extension of its type", reads, x), None
        rest = list(range(len(d.params)))
        for i, (label, _, t) in enumerate(args):
            at = i if label is None else next((k for k, p in enumerate(d.params) if p[0] == label), None)
            if at is None or at not in rest or d.params[at][3]:
                return self.gap(f"the arguments of `{f}` do not match its parameters (a vararg is not read)", reads, x), None
            rest.remove(at)
            pt = self.p.type_of(d.params[at][1], d.file, d.owner)
            if not self.fits(t, pt):
                return self.gap(f"argument {at + 1} of `{f}` is {shown(t)} and the parameter is {shown(pt)}: the types must be the same", reads, x), None
            self.seen(pt)
        if any(d.params[k][2] is None and not d.params[k][3] for k in rest) or any(d.params[k][3] for k in rest):
            return self.gap(f"the arguments of `{f}` do not match its parameters (a vararg is not read)", reads, x), None
        t = self.world.result_type(d)
        if t is None:
            return self.gap(f"the result type of `{f}` is not known: declare it", reads, x), None
        self.calls.add(unit)
        self.holders.setdefault((d.owner or d.file, False), f"calls {f}")
        self.seen(t)
        claim = declared(t, f"the result of {f}: {shown(t)}, as declared")
        e = T.Call(unit, tuple(reads), "a call", f"the result of {f}()", (), claim, at=place(x))
        return e, t

    def construct(self, c, x):
        args = self.values(x)
        if c.conds is not None:
            if args is None or len(args) != 1:
                return self.odd_call(x, f"`{c.name}` is made with something else than one value")
            e, t = self.ex(args[0][1], Ty(c.under))
            if t is None or t.n != c.under:
                return self.gap(f"`{c.name}({shown(t)})`: it takes a {c.under}", (e,), x), Ty("class", c=c)
            return self.meets(c, e, x)
        wants = [self.p.type_of(ref, c.file, c) for _, ref, _, _, _ in c.ctor]
        got = self.plain_args(x, wants)
        reads = [a for _, a, _ in got or ()]
        t = Ty("class", c=c)
        why = self.world.construction(c)
        if got is None or why:
            return self.gap(f"making a {c.name}: {why or 'a lambda, a spread or type arguments'}", reads, x), t
        rest = list(range(len(c.ctor)))
        for i, (label, _, at_) in enumerate(got):
            at = i if label is None else next((k for k, p in enumerate(c.ctor) if p[0] == label), None)
            if at is None or at not in rest or not self.fits(at_, wants[at]):
                return self.gap(f"making a {c.name}: the arguments do not match its constructor", reads, x), t
            rest.remove(at)
            self.seen(wants[at])
        if any(c.ctor[k][2] is None for k in rest):
            return self.gap(f"making a {c.name}: an argument is missing", reads, x), t
        unit = self.world.unit_of.get((id(c.node), "defaults"))
        if rest and unit is not None:                        # default values that are used
            self.calls.add(unit)
        self.holders.setdefault((c, True), f"makes a {c.name}")
        return T.Apply(sig("other"), tuple(reads), f"a {c.name}", at=place(x)), t

    def builtin_call(self, x, want):
        """A function of the standard library that is called by its name alone."""
        f = simple(first(x, "REFERENCE_EXPRESSION"))
        if not self.builtin_name(f):
            return self.odd_call(x, f"`{f}` is not one function of these files that is seen here, nor one of the standard library that is read")
        if f in ARRAYS or f == "List":
            lam = first(x, "LAMBDA_ARGUMENT")
            args = self.values(x) if lam is None else None
            if args is None or len(args) != 1 or f == "List":
                return self.odd_call(x, f"`{f}(n) {{ }}`: a lambda is not read")
            n, nt = self.ex(args[0][1])
            if not number(nt):
                return self.gap(f"`{f}()` of {shown(nt)}", (n,), x), None
            fill = const(False if f == "BooleanArray" else 0)
            count = n
            if not isinstance(n, (T.Name, T.Const)):
                temp = self.temp()
                count, n = T.Walrus(temp, n), name(temp)
            made = T.Op("mul", T.Make("list", (fill,)), n)
            return then(not_negative(count, place(x)).e, made), Ty(f)
        args = self.plain_args(x, [want] if want is not None else [])
        if f in ("print", "println") and args is not None and len(args) <= 1:
            reads = [a if self.printable(t) or t == NONE else self.gap(f"printing {shown(t)}: its toString may be any code", (a,), x) for _, a, t in args]
            return T.Apply(sig("none"), tuple(reads), f"{f}()"), UNIT
        if args is None or any(label for label, _, _ in args):
            return self.odd_call(x, f"`{f}` with a lambda, a spread, type arguments or names")
        nodes = [a for _, a, _ in args]
        types = [t for _, _, t in args]
        nums = all(number(t) for t in types)
        if f in MAKERS:
            to = MAKERS[f]
            if to in ARRAYS:
                if all(t is not None and t.n == ARRAYS[to] for t in types):
                    return T.Make("list", tuple(nodes)), Ty(to)
            else:
                el = self.unify(types, x) if types else want.a if want is not None else None
                if el is not None:
                    return T.Make("list", tuple(nodes)), Ty(to, a=el)
        if f == "emptyList" and not args and want is not None:
            return T.Make("list", ()), want
        if f in ("minOf", "maxOf") and len(nodes) == 2 and nums:
            return T.Prim("min" if f == "minOf" else "max", tuple(nodes)), self.wider(types)
        if f == "abs" and len(nodes) == 1 and nums:
            t = self.wider(types)
            return self.wrap(t.n, T.Prim("abs", tuple(nodes))), t
        if f in ("requireNotNull", "checkNotNull") and len(nodes) == 1 and types[0] is not None:
            return self.not_null(nodes[0], types[0]), types[0].sure()
        if f in ("readLine", "readlnOrNull") and not args:
            return self.fresh(STRING.maybe()), STRING.maybe()
        return self.gap(f"`{f}()` is not a function that is read: it may throw, or nobody has looked", nodes, x), None

    def wider(self, types):
        return Ty("Long") if any(t.n == "Long" for t in types) else INT

    def method(self, x, o, ot, f, want):
        """o.f(..) where o is of a type of the language."""
        args = self.plain_args(x, [ot] if number(ot) else [])
        if args is None or any(label for label, _, _ in args):
            return self.odd_call(x, f"`.{f}` with a lambda, a spread, type arguments or names", [o])
        nodes = [a for _, a, _ in args]
        types = [t for _, _, t in args]
        conv = {"toInt": "Int", "toLong": "Long", "toShort": "Short", "toByte": "Byte", "toChar": "Char"}
        seq = ot.n in ARRAYS or ot.n in LISTS
        if f in conv and not nodes and (number(ot) or ot.n == "Char"):
            to = conv[f]
            if to == ot.n or number(ot) and to != "Char" and BITS[to] >= BITS[ot.n]:
                return o, Ty(to)
            return Wrap(BITS[to], SIGNED[to], o), Ty(to)
        if f == "toString" and not nodes and self.printable(ot):
            return self.fresh(STRING, (o,)), STRING
        if f == "inv" and not nodes and ot.n in ("Int", "Long"):
            return T.Un("inv", o), ot
        if number(ot) and len(nodes) == 1 and number(types[0]):
            k = self.wider([ot, types[0]])
            if f in ("floorDiv", "mod", "rem", "div"):
                op = {"floorDiv": "floordiv", "mod": "floormod", "rem": "truncmod", "div": "truncdiv"}[f]
                e = T.Op(op, o, nodes[0], at=place(x))
                if f in ("mod", "rem"):
                    return e, types[0] if f == "mod" and (k.n == "Int" or types[0].n == "Long") else k
                return self.wrap(k.n, e), k
            if f in ("coerceAtLeast", "coerceAtMost") and self.builtin_name(f) and types[0].n == ot.n:
                return T.Prim("max" if f == "coerceAtLeast" else "min", (o, nodes[0])), ot
        if number(ot) and f == "coerceIn" and len(nodes) == 2 and all(t is not None and t.n == ot.n for t in types) and self.builtin_name(f):
            lo, hi = nodes
            if not all(isinstance(n, (T.Name, T.Const)) for n in nodes):
                return self.gap("coerceIn throws if the first bound is above the second: give the bounds names", (o, lo, hi), x), None
            got = T.Prim("min", (T.Prim("max", (o, lo)), hi))
            return then(not_negative(T.Op("sub", hi, lo), place(x)).e, got), ot
        if (seq or ot.n == "String") and not nodes and f in ("isEmpty", "isNotEmpty") and self.builtin_name(f):
            return T.Cmp(T.Prim("len", (o,)), ("eq" if f == "isEmpty" else "ne",), (const(0),)), BOOL
        if f == "get" and len(nodes) == 1 and (seq or ot.n == "String"):
            return self.item(o, ot, nodes[0], types[0], x)
        if seq and not nodes and f in ("first", "last") and self.builtin_name(f):
            i = const(0) if f == "first" else T.Op("sub", T.Prim("len", (o,)), const(1))
            return self.item(o, ot, i, INT, x)
        if seq and len(nodes) == 1 and number(types[0]) and f == "getOrNull" and self.builtin_name(f):
            i = nodes[0]
            el = Ty(ARRAYS[ot.n]) if ot.n in ARRAYS else ot.a
            if el is not None and isinstance(i, (T.Name, T.Const)):
                got = self.item(o, ot, i, types[0], x)[0]
                test = T.Logic("and_value", (T.Cmp(const(0), ("le",), (i,)), T.Cmp(i, ("lt",), (T.Prim("len", (o,)),))))
                return T.Choose(test, got, const(None)), el.maybe()
        if ot.n in ("IntArray", "LongArray") and not nodes and f == "sum" and self.builtin_name(f):
            return self.fresh(Ty(ARRAYS[ot.n]), (o,)), Ty(ARRAYS[ot.n])
        if ot.n == "String" and not nodes and f in ("toIntOrNull", "toLongOrNull") and self.builtin_name(f):
            t = Ty("Int" if f == "toIntOrNull" else "Long", True)
            return self.fresh(t, (o,)), t
        return self.gap(f"`.{f}()` on {shown(ot)} is not a function that is read: it may throw, or nobody has looked", (o, *nodes), x), None


def sig(result="any"):
    return T.Sig(result=result)
