"""Rattle types in Kotlin: see shared/cover.py for the rule and typed.py for the command.

A type with a condition is `//rattle:type CONDITION` above `@JvmInline value class N(val v: Int)` (or Byte, Short, Long).
`N(x)` is the only thing in Kotlin that makes one, so that is the obligation, and `n.v` is where the condition is known.

javaport/kmodel.py has the declarations of all the files, javaport/kmust.py lowers one body. Here is what is said of the
files as a whole: the comments, what may not be written at all, when a property can be read before it is set, which bodies
are covered, and the list of the places that make a value, taken from the syntax tree and not from the lowering.
"""
import dataclasses
import re
import sys

from javaport.kmodel import UNDER, RANGE_OF, Cls, Fun, Project, Ty, after, dotted, identifier, mentions, modifiers, place, rattle, shown, simple
from shared import cover, refine
from shared import tree as T

from . import native
from .gobuild import Text
from .source import UsageError

WORDS = cover.Words(trust="//rattle:trust REASON", safe="//rattle:safe", stop="throw", column=1,
                    risk={"division": "the divisor may be 0 (ArithmeticException)", "shift": "a size may be negative, or two bounds in the wrong order",
                          "panic": "an exception may be thrown here (throw, !!, require, check, error)"})

HARMLESS_NOTES = {"JvmStatic", "Throws", "Deprecated"}
# Calls of the standard library that may stand where a property gets its first value: they run nothing of the project and throw nothing
QUIET = {"listOf", "mutableListOf", "arrayOf", "emptyList", "intArrayOf", "longArrayOf", "shortArrayOf", "byteArrayOf", "booleanArrayOf", "charArrayOf"}
DECLARATIONS = ("FUNCTION", "PROPERTY", "CLASS", "OBJECT_DECLARATION", "TYPEALIAS", "VALUE_PARAMETER", "DESTRUCTURING_DECLARATION_ENTRY")


def walk(n):
    todo = [n]
    while todo:
        x = todo.pop()
        yield x
        todo += reversed(x.get("c", []))


def comps(n):
    return [c for c in n.get("c", []) if "c" in c]


def first(n, t):
    return next((c for c in n.get("c", []) if c["t"] == t), None)


def parsed(files):
    """([(path, tree, comments)], [problems of files that were not read])."""
    try:
        ktdump = native.kotlin_tool()
    except native.ToolMissing as e:
        raise UsageError(str(e)) from None
    ktdump.LOW = []                           # as native.java_tool does: nobody else is waiting for this
    out, bad, paths, names = [], [], [], []
    for path, data in files:
        try:
            data.decode("utf-8-sig")
        except UnicodeDecodeError:
            bad.append((path, 1, 1, "not read: not UTF-8"))
            continue
        paths.append(str(native.on_disk(data, path)))
        names.append(path)
    for i in range(0, len(paths), 150):
        _, records = ktdump.dump(paths[i:i + 150])
        if len(records) != len(paths[i:i + 150]):
            raise native.NotRead("the Kotlin reader did not answer for every file")
        for path, r in zip(names[i:i + 150], records):
            if r.get("tree") is None or not r.get("ok"):
                bad.append((path, 1, 1, f"not parsed as Kotlin: {str((r.get('errors') or [r.get('error') or 'no answer'])[0])[:200]}"))
            else:
                out.append((path, r["tree"], r["comments"]))
    return out, bad


class Unit:
    """One body, before it is lowered. kind: function, getter, setter, initialiser, block, defaults, constructor."""

    def __init__(self, kind, name, short, file, node, owner, decl=None):
        self.kind, self.name, self.short, self.file, self.node, self.owner, self.decl = kind, name, short, file, node, owner, decl
        self.line = place(node)[0]


class World:
    """What kmust.Lowering asks of the project."""

    def __init__(self, project):
        from javaport.kmust import Lowering
        self.Lowering = Lowering
        self.project = project
        self.top_names = {d.name for d in project.all if d.owner is None or d.kind == "fun" and d.receiver is not None}
        self.unit_of, self.units = {}, []
        self.types, self.results, self.quietness = {}, {}, {}
        self.seen_names = set()
        self.discover()

    # ---- the bodies
    def add(self, key, kind, short, file, node, owner, decl=None):
        fqn = f"{file.pkg}.{short}" if file.pkg else short
        if fqn in self.seen_names:
            fqn = f"{fqn}@{file.path}:{place(node)[0]}:{place(node)[1]}"
        self.seen_names.add(fqn)
        self.units.append(Unit(kind, fqn, short, file, node, owner, decl))
        self.unit_of[key] = fqn

    def discover(self):
        for d in self.project.all:
            if d.kind == "fun":
                self.add(id(d.node), "function", d.path, d.file, d.node, d.owner, d)
            elif d.kind == "prop" and not d.ctor:
                if d.init is not None:
                    self.add((id(d.node), "init"), "initialiser", f"{d.path} (its first value)", d.file, d.init, d.owner, d)
                if d.delegate is not None:
                    self.add((id(d.node), "init"), "initialiser", f"{d.path} (its delegate)", d.file, d.delegate, d.owner, d)
                for kind, a in (("getter", d.getter), ("setter", d.setter)):
                    if a is not None and (first(a, "BLOCK") is not None or after(a, "EQ") is not None):
                        self.add(id(a), kind, f"{d.path} ({kind})", d.file, a, d.owner, d)
        for c in self.project.classes:
            for i, n in enumerate(c.inits):
                self.add(id(n), "block", f"{c.path} (init {i + 1})", c.file, n, c, c)
            for i, n in enumerate(c.seconds):
                self.add(id(n), "constructor", f"{c.path} (constructor {i + 1})", c.file, n, c, c)
            if any(default is not None for _, _, default, _, _ in c.ctor):
                pc = first(c.node, "PRIMARY_CONSTRUCTOR")
                self.add((id(c.node), "defaults"), "defaults", f"{c.path} (default values)", c.file, pc, c, c)

    # ---- types that are inferred
    def property_type(self, p):
        if id(p) in self.types:
            return self.types[id(p)]
        self.types[id(p)] = None                             # a property that rests on itself has none
        t = self.project.type_of(p.type, p.file, p.owner)
        if t is None and p.type is None:
            x = p.init
            if x is None and p.getter is not None:
                x = after(p.getter, "EQ")
            if x is not None:
                lw = self.Lowering(self, p.file, p.owner)
                lw.receiver = Ty("class", c=p.owner) if p.owner is not None else None
                for name, ref, _, _, _ in p.owner.ctor if p.owner is not None and p.init is not None else ():
                    lw.declare(name, self.project.type_of(ref, p.file, p.owner))
                t = lw.ex(x)[1]
        self.types[id(p)] = t
        return t

    def receiver_of(self, d):
        if d.receiver is not None:
            return self.project.type_of(d.receiver, d.file, d.owner)
        return Ty("class", c=d.owner) if d.owner is not None else None

    def result_type(self, d):
        if id(d) in self.results:
            return self.results[id(d)]
        self.results[id(d)] = None
        if d.ret is not None:
            t = self.project.type_of(d.ret, d.file, d.owner)
        elif d.expr is None:
            t = Ty("Unit")
        else:
            lw = self.Lowering(self, d.file, d.owner)
            lw.receiver = self.receiver_of(d)
            for name, ref, _, _ in d.params:
                lw.declare(name, self.project.type_of(ref, d.file, d.owner))
            t = lw.into(lw.temp(), d.expr, None)[1]
        self.results[id(d)] = t
        return t

    # ---- when can reading run code, and when can a property be read before it has its value?
    def quiet(self, holder):
        """None if setting up this file, object or class runs nothing of the project and throws nothing, else (line, why)."""
        if id(holder) not in self.quietness:
            self.quietness[id(holder)] = (place(holder.node)[0] if isinstance(holder, Cls) else 1, "it rests on itself")
            self.quietness[id(holder)] = self.quiet_(holder)
        return self.quietness[id(holder)]

    def quiet_(self, holder):
        if isinstance(holder, Cls):
            file, props = holder.file, [d for ds in holder.members.values() for d in ds if d.kind == "prop" and not d.ctor]
            if holder.inits:
                return place(holder.inits[0])[0], "an init block"
            if holder.supercall:
                return holder.line, "a constructor of a superclass runs"
            if holder.seconds:
                return place(holder.seconds[0])[0], "a second constructor"
            for name, entry in holder.entries:
                al = first(entry, "VALUE_ARGUMENT_LIST")
                if first(entry, "CLASS_BODY") is not None or any(not self.quiet_value(comps(v)[-1], holder, file, set()) for v in (comps(al) if al else ()) if v["t"] == "VALUE_ARGUMENT"):
                    return place(entry)[0], f"the entry {name}"
            earlier = {p[0] for p in holder.ctor}
        else:
            file, props, earlier = holder, [d for d in holder.decls if d.kind == "prop"], set()
        for p in sorted(props, key=lambda p: (p.line, p.col)):
            if p.delegate is not None:
                return p.line, f"`{p.name}` has a delegate"
            if p.init is not None and not self.quiet_value(p.init, holder, file, earlier):
                return p.line, f"the first value of `{p.name}` may run code or throw"
            earlier = earlier | {p.name}
        return None

    def quiet_value(self, x, holder, file, earlier):
        t = x["t"]
        again = lambda y: self.quiet_value(y, holder, file, earlier)
        constant = lambda y: self.project.value(y, file, holder if isinstance(holder, Cls) else None) is not None
        if t in ("INTEGER_CONSTANT", "BOOLEAN_CONSTANT", "CHARACTER_CONSTANT", "FLOAT_CONSTANT", "NULL"):
            return True
        if t == "STRING_TEMPLATE":
            return all(c["t"] in ("LITERAL_STRING_TEMPLATE_ENTRY", "ESCAPE_STRING_TEMPLATE_ENTRY") for c in comps(x))
        if t == "PARENTHESIZED":
            return again(comps(x)[0])
        if t in ("PREFIX_EXPRESSION", "BINARY_EXPRESSION"):
            return constant(x)
        if t == "REFERENCE_EXPRESSION":
            return simple(x) in earlier or constant(x)
        if t == "DOT_QUALIFIED_EXPRESSION":
            names = dotted(x)
            if not names or len(names) < 2:
                return False
            got = self.project.lookup(file, names[0])[0]
            return len(got) == 1 and isinstance(got[0], Cls) and len(names) == 2 and (
                got[0].ckind == "enum" and names[1] in {n for n, _ in got[0].entries} and got[0] is not holder and self.quiet(got[0]) is None
                or any(d.kind == "prop" and d.const for d in (got[0].companion or got[0]).members.get(names[1], ())))
        if t != "CALL_EXPRESSION" or first(x, "LAMBDA_ARGUMENT") is not None:
            return False
        f = simple(first(x, "REFERENCE_EXPRESSION"))
        al = first(x, "VALUE_ARGUMENT_LIST")
        args = [comps(v)[-1] for v in (comps(al) if al else ()) if v["t"] == "VALUE_ARGUMENT"]
        got = self.project.lookup(file, f)[0] if f else []
        if len(got) == 1 and isinstance(got[0], Cls) and got[0].conds is not None:
            companion = got[0].companion
            return (companion is None or companion is holder or self.quiet(companion) is None) and all(again(a) for a in args)
        if got or f in self.top_names or f in file.imports:
            return False
        if f in ("IntArray", "LongArray", "ShortArray", "ByteArray", "BooleanArray", "CharArray"):
            return len(args) == 1 and (self.project.value(args[0], file, None) or 0) >= 0 and self.project.value(args[0], file, None) is not None
        return f in QUIET and all(again(a) for a in args)

    def construction(self, c):
        """None if making an instance of class c runs nothing but the setting of its properties, else why not."""
        words = c.words & {"abstract", "inner", "sealed", "expect", "annotation", "value"}
        if c.ckind != "class" or words:
            return f"{c.name} is {'an ' + c.ckind if c.ckind != 'class' else ' '.join(sorted(words))}"
        if first(c.node, "TYPE_PARAMETER_LIST") is not None or c.seconds or first(c.node, "PRIMARY_CONSTRUCTOR") is not None and set(modifiers(first(c.node, "PRIMARY_CONSTRUCTOR"))[1]):
            return f"{c.name} is generic, has a second constructor or an annotation on its constructor"
        supers = first(c.node, "SUPER_TYPE_LIST")
        if supers is not None and any(s["t"] != "SUPER_TYPE_ENTRY" for s in comps(supers)):
            return f"{c.name} has a superclass or delegates an interface"
        why = self.quiet(c)
        return f"setting up {c.name} is not only setting properties (line {why[0]}: {why[1]})" if why else None


def constant_argument(node):
    """The number of `N(5)` or `N(-5)`: written out, so no name can stand for another one."""
    al = first(node, "VALUE_ARGUMENT_LIST")
    args = [v for v in (comps(al) if al else []) if v["t"] == "VALUE_ARGUMENT"]
    if len(args) != 1 or first(args[0], "VALUE_ARGUMENT_NAME") is not None or first(node, "LAMBDA_ARGUMENT") is not None:
        return None
    x, sign = comps(args[0])[-1], 1
    if x["t"] == "PREFIX_EXPRESSION" and first(x, "OPERATION_REFERENCE")["c"][0]["t"] == "MINUS":
        x, sign = comps(x)[-1], -1
    if x["t"] != "INTEGER_CONSTANT":
        return None
    from javaport.klower import int_literal
    got = int_literal(x["c"][0]["x"])
    return None if got is None else sign * got[0]


def comments_of(project, out):
    """Give each //rattle: comment to the declaration below it. [(file, condition, class)] of the types."""
    types = []
    by_place = {}
    for d in project.all:
        by_place[d.file.path, d.node["t"], d.line, d.col] = d
    for f in project.files:
        for c in f.comments:
            body = c["text"].lstrip("/* \t")
            if not re.match(r"rattle:(?!\s*\()", body):
                continue
            say = lambda what: out.append((f.path, c["line"], c["col"], what))
            m = re.fullmatch(r"//rattle:(type|trust|safe)(?:[ \t]+(.*?))?[ \t\r]*", c["text"])
            d = by_place.get((f.path, *c["decl"])) if c["decl"] else None
            if not m or not c["alone"] or c["apart"]:
                say(f"`{c['text'][:60]}` is not understood: //rattle:type CONDITION, //rattle:trust REASON or //rattle:safe on a line of its own, directly above the declaration")
                continue
            word, rest = m[1], (m[2] or "").strip()
            if word == "type":
                if isinstance(d, Cls) and rest:
                    types.append((f, rest, d, c))
                else:
                    say("a condition stands above `@JvmInline value class N(val v: Int)` (or Byte, Short, Long), and nothing else can have one")
            elif d is None or d.kind != "fun":
                say(f"//rattle:{word} stands above a function of a file, a class or an object")
            elif word == "trust":
                if not rest:
                    say("//rattle:trust needs a reason")
                else:
                    d.trust = rest
            elif rest:
                say("//rattle:safe takes nothing")
            else:
                d.safe = True
    return types


def make_types(project, world, found, out):
    """Set conds, under and prop on every class with a condition."""
    by_class = {}
    for f, text, c, comment in found:
        by_class.setdefault(id(c), (f, c, comment, []))[3].append(text)
    for f, c, comment, texts in by_class.values():
        say = lambda what: out.append((f.path, comment["line"], comment["col"], what))
        ctor = c.ctor
        under = project.type_of(ctor[0][1], f, c) if len(ctor) == 1 else None
        notes = set(c.notes)
        wrong = []
        if "value" not in c.words or c.ckind != "class" or c.owner is not None:
            wrong.append("it must be a value class at the top level of its file")
        if len(ctor) != 1 or under is None or under.n not in UNDER or under.opt or ctor[0][3] or not any(x["t"] == "val" for x in ctor[0][4]["c"]):
            wrong.append("it must hold one `val` of type Int, Byte, Short or Long")
        elif ctor[0][2] is not None:
            wrong.append("its value may have no default")
        if c.inits or c.seconds:
            wrong.append("it may have no init block and no second constructor")
        if notes - {"JvmInline"} or first(c.node, "TYPE_PARAMETER_LIST") is not None or first(c.node, "PRIMARY_CONSTRUCTOR") is not None and modifiers(first(c.node, "PRIMARY_CONSTRUCTOR"))[1]:
            wrong.append("it may have no type parameters and no annotation but @JvmInline")
        if c.companion is not None and "invoke" in c.companion.members:
            wrong.append(f"its companion may have no `invoke`: `{c.name}(x)` must be the constructor")
        if wrong:
            say(f"{c.name} cannot have a condition: {'; '.join(wrong)}")

        def constant(name):
            got = [d for d in f.decls if d.name == name and d.kind == "prop"]
            v = project.constant(got[0]) if len(got) == 1 else None
            return v
        conds = []
        for text in texts:
            try:
                conds += refine.parse(text, constant)
            except refine.NotUnderstood as e:
                say(f"the condition of {c.name} is not understood: {e}")
        # with no condition that is read it is no such type: the error above stops the command, and there is nothing to prove
        c.conds, c.under, c.prop = tuple(conds) or None, under.n if under is not None and under.n in UNDER else "Int", ctor[0][0] if ctor else "v"


def visible(project, f, types, out):
    """{a name: the type with a condition that it means in file f}."""
    got = {}
    for c in types:
        names = []
        if c.file.pkg == f.pkg and c.name not in f.imports:
            names.append(c.name)
        if c.file.pkg in f.stars and c.name not in f.imports:
            names.append(c.name)
        names += [local for local, full in f.imports.items() if ".".join(full) == c.fqn]
        for n in dict.fromkeys(names):
            if n in got and got[n] is not c:
                out.append((f.path, 1, 1, f"`{n}` can mean two types with a condition here"))
            got[n] = c
    return got


def forbidden(project, f, vis, types, out):
    """What may not be written at all, covered or not: ways to make or to name a value that the rest would not see."""
    for line, col, full, alias in f.aliases:
        if any(".".join(full) == c.fqn for c in types):
            out.append((f.path, line, col, f"a type with a condition is imported under another name ({alias}): use its own name"))
    for n in walk(f.tree):
        t = n["t"]
        if t in DECLARATIONS:
            name = identifier(n)
            if name in vis and n is not vis[name].node:
                out.append((f.path, *place(n), f"`{name}` has the name of a type with a condition: give it another name"))
        if t == "TYPEALIAS" and any(x["t"] == "REFERENCE_EXPRESSION" and simple(x) in vis for x in walk(n)):
            out.append((f.path, *place(n), "a typealias of a type with a condition is not read: write the type's own name"))
        elif t == "CALLABLE_REFERENCE_EXPRESSION":
            last = comps(n)[-1] if comps(n) else None
            if last is not None and simple(last) in vis:
                out.append((f.path, *place(n), f"`::{simple(last)}` makes values where nothing can check them: call `{simple(last)}(x)` where x is tested"))
        elif t == "ANNOTATION_ENTRY":
            name = next((identifier(x["c"][0]) if x["c"][0]["t"] == "IDENTIFIER" else x["c"][0]["x"] for x in walk(n) if x["t"] == "REFERENCE_EXPRESSION"), None)
            if name == "JvmExposeBoxed":
                out.append((f.path, *place(n), "@JvmExposeBoxed lets Java make values that nothing checks"))


def signature_types(project, world, u):
    """The static types in the signature of a unit."""
    if u.kind == "function":
        d = u.decl
        return [world.receiver_of(d) if d.receiver is not None or d.owner is not None else None, world.result_type(d),
                *(project.type_of(ref, d.file, d.owner) for _, ref, _, _ in d.params)]
    if u.kind in ("getter", "setter", "initialiser"):
        return [world.property_type(u.decl), Ty("class", c=u.owner) if u.owner is not None else None]
    return [Ty("class", c=u.owner)] if u.owner is not None else []


def lower(project, world, u):
    """(the Lowering, the tree or None): what one body does."""
    from javaport.kmust import SELF, Lowering, const, declared, name
    from javaport.proposed import number_sites
    from javaport.klower import mark, settle
    lw = Lowering(world, u.file, u.owner)
    params, claims, given, body = [], {}, [], []
    at = place(u.node)

    def take(pname, t, ranged=True):
        claim = declared(t, f"{pname}: {shown(t)}, as declared")
        kind = claim[0].kind if claim and not claim[0].opt else None
        params.append((pname, kind, "plain"))
        if claim:
            claims[pname] = claim
        k = t.c.under if rattle(t) else t.n if t is not None and t.c is None else None
        if ranged and kind == "int" and k in RANGE_OF:
            here = name(pname)
            why = ("declared", f"{pname}: a {k}")
            given.extend((("ge", here, const(RANGE_OF[k][0]), why), ("le", here, const(RANGE_OF[k][1]), why)))

    def declare(pname, t):
        if t is None:
            lw.gap(f"the type of the parameter `{pname}` is not known", n=u.node)
        if pname in lw.scopes[0]:
            lw.refuse("two parameters of one name", u.node)
        unique = lw.declare(pname, t)
        take(unique, t)
        return unique

    def defaults(rows):
        """rows: (name, type, default node). A default value is used or not: both ways are followed."""
        for pname, t, default in rows:
            if default is not None:
                pre, _ = lw.into(pname, default, t)
                body.append(T.Cases(const(None), (((), None, ()), ((), None, tuple(pre)))))

    if u.kind == "function":
        d = u.decl
        if d.receiver is not None or d.owner is not None:
            lw.receiver = world.receiver_of(d)
            if d.receiver is not None and lw.receiver is None:
                lw.gap("the type of the receiver is not known", n=u.node)
            take(SELF, lw.receiver)
        if d.generic:
            lw.gap("a generic function", n=u.node)
        if d.notes and set(d.notes) - HARMLESS_NOTES:
            lw.gap(f"the annotation @{sorted(set(d.notes) - HARMLESS_NOTES)[0]}, which may change what the function does", n=u.node)
        if {"suspend", "expect"} & d.words:
            lw.gap("a suspend or expect function", n=u.node)
        rows = []
        for pname, ref, default, vararg in d.params:
            t = None if vararg else project.type_of(ref, d.file, d.owner)
            rows.append((declare(pname, t), t, default))
            if vararg:
                lw.gap("a vararg parameter", n=u.node)
        defaults(rows)
        result = world.result_type(d)
        lw.seen(result)
        if d.ret is not None and result is None:
            lw.gap("the result type is not known", n=u.node)
        lw.result = result
        if d.body is not None:
            body += lw.block(d.body)
        elif d.expr is not None:
            temp = lw.temp()
            pre, got = lw.into(temp, d.expr, result)
            if got is None:
                lw.gap("the type of the result is not known", n=d.expr)
            body += [*pre, T.Return(name(temp))]
    elif u.kind in ("getter", "setter", "initialiser"):
        d = u.decl
        if u.owner is not None and u.kind != "initialiser":
            lw.receiver = Ty("class", c=u.owner)
            take(SELF, lw.receiver)
        t = world.property_type(d)
        if first(d.node, "TYPE_REFERENCE") is not None and any(c["t"] == "DOT" for c in d.node["c"]):
            lw.gap("an extension property", n=u.node)
        if u.kind == "initialiser":
            if u.owner is not None:                          # it sees the constructor's parameters
                lw.receiver = Ty("class", c=u.owner)
                take(SELF, lw.receiver)
                for pname, ref, _, _, _ in u.owner.ctor:
                    declare(pname, project.type_of(ref, u.file, u.owner))
            if d.delegate is not None:
                lw.skip(d.delegate, "a delegate (by)")
            else:
                temp = lw.temp()
                pre, got = lw.into(temp, d.init, t)
                if got is None:
                    lw.gap("the type of the first value is not known", n=d.init)
                body += pre
        else:
            a = u.node
            if u.kind == "setter":
                plist = first(a, "VALUE_PARAMETER_LIST")
                for p in comps(plist) if plist else ():
                    declare(identifier(p), t)
            if t is None:
                lw.gap("the type of the property is not known", n=u.node)
            declare_field = lw.declare("field", t)
            take(declare_field, t, ranged=False)
            lw.result = t if u.kind == "getter" else Ty("Unit")
            block, expr = first(a, "BLOCK"), after(a, "EQ")
            if block is not None:
                body += lw.block(block)
            else:
                temp = lw.temp()
                pre, _ = lw.into(temp, expr, lw.result)
                body += [*pre, T.Return(name(temp))]
    else:
        lw.receiver = Ty("class", c=u.owner)
        take(SELF, lw.receiver)
        if u.kind == "defaults":
            rows = []
            for pname, ref, default, _, _ in u.owner.ctor:
                t = project.type_of(ref, u.file, u.owner)
                rows.append((declare(pname, t), t, default))
            defaults(rows)
        elif u.kind == "block":
            for pname, ref, _, _, _ in u.owner.ctor:
                declare(pname, project.type_of(ref, u.file, u.owner))
            body += lw.block(first(u.node, "BLOCK"))
        else:
            lw.gap("a second constructor", n=u.node)
            plist = first(u.node, "VALUE_PARAMETER_LIST")
            for p in comps(plist) if plist else ():
                declare(identifier(p), project.type_of(first(p, "TYPE_REFERENCE"), u.file, u.owner))
            if first(u.node, "BLOCK") is not None:
                body += lw.block(first(u.node, "BLOCK"))
            dc = first(u.node, "CONSTRUCTOR_DELEGATION_CALL")
            if dc is not None:
                lw.odd_call(dc, "the call of another constructor")
    if lw.hard:
        return lw, None
    body = tuple(body)
    for x in body:
        mark(x, at)
    settle(body, at)

    class Claims:
        result = None

        def member(self, cls, attr):
            return None
    said = Claims()
    said.params = claims
    f = T.Function(u.name, tuple(params), body, False, frozenset(), {}, at=at, claims=said, given=tuple(given))
    return lw, number_sites(f)


def problems(files, antt=None, root=None):
    """[(file, line, column, what)] for all these Kotlin files, and what was covered. files: [(path, bytes)]."""
    from javaport import rules
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(limit, 20000))
    try:
        return checked(files, antt, rules.language("kotlin", "2.5"))
    finally:
        sys.setrecursionlimit(limit)


def checked(files, antt, language):
    # Kotlin's shifts are masked and never fail. A negative shift count is used here as the obligation that a size is not
    # negative and that two bounds are in order (kmust.not_negative), so the language says that it fails
    language = dataclasses.replace(language, errors={**language.errors, "shift": "java.lang.IllegalArgumentException"})
    trees, out = parsed(files)
    project = Project(trees)
    types_found = comments_of(project, out)
    world = World(project)
    make_types(project, world, types_found, out)
    types = [c for c in project.classes if c.conds is not None]
    vis = {f.path: visible(project, f, types, out) for f in project.files}
    for f in project.files:
        forbidden(project, f, vis[f.path], types, out)
    for d in project.all:
        sig_names = d.kind == "fun" and "JvmName" in d.notes
        if sig_names and any(mentions(t) for t in (world.receiver_of(d), world.result_type(d), *(project.type_of(r, d.file, d.owner) for _, r, _, _ in d.params))):
            out.append((d.file.path, d.line, d.col, f"@JvmName lets Java call {d.name} with a number that nothing has checked"))
    early(project, world, types, out)

    # names whose use, in a body that is not read through, is taken to mean that it has a value of such a type
    carriers = {c.name for c in types}
    for d in project.all:
        if d.kind == "fun" and any(mentions(t) for t in (world.receiver_of(d), world.result_type(d), *(project.type_of(r, d.file, d.owner) for _, r, _, _ in d.params))):
            carriers.add(d.name)
        elif d.kind == "prop" and mentions(world.property_type(d)):
            carriers.add(d.name)
    # a type that is not written is inferred: `val all = listOf<NonZero>()` holds them as much as a declared list does
    inferred = [d for d in project.all if d.kind == "prop" or d.kind == "fun" and d.expr is not None]
    words = {d.name: {simple(x) for x in walk(d.node) if x["t"] == "REFERENCE_EXPRESSION"} for d in inferred}
    while True:
        more = {d.name for d in inferred if d.name not in carriers and words[d.name] & carriers}
        if not more:
            break
        carriers |= more
    functions_named = {}
    for u in world.units:
        if u.kind == "function" and (u.decl.body is not None or u.decl.expr is not None):
            functions_named.setdefault(u.decl.name, []).append(u.name)

    # every place that makes a value, from the syntax alone, with the body that it is in
    roots = {}
    for u in world.units:
        roots[id(u.node)] = u
    sites = {}
    loose = []
    for f in project.files:
        todo = [(f.tree, None, False)]
        seen = vis[f.path]
        while todo:
            n, u, qualified = todo.pop()
            u = roots.get(id(n), u)
            if n["t"] == "CALL_EXPRESSION":
                called = simple(first(n, "REFERENCE_EXPRESSION"))
                cls = seen.get(called) if not qualified else next((c for c in types if c.name == called and ".".join(qualified) == c.file.pkg), seen.get(called))
                if cls is not None:
                    (sites.setdefault(u.name, []) if u is not None else loose).append((f, n, cls))
            kids = n.get("c", [])
            for i, c in enumerate(kids):
                q = dotted(kids[0]) if n["t"] == "DOT_QUALIFIED_EXPRESSION" and i == len(kids) - 1 else False
                todo.append((c, u, q))

    def unchecked(n, cls, where):
        """What to say of a construction that the checker does not see, or None if the number written there is fine."""
        v = constant_argument(n)
        if v is not None and refine.holds(cls.conds, v):
            return None
        if v is not None:
            return f"this value breaks its type: {cls.name} needs {refine.shown(cls.conds)}"
        return f"a {cls.name} is made here, {where}: only a number that is written out can be checked there"

    for f, n, cls in loose:
        what = unchecked(n, cls, "outside every function")
        if what:
            out.append((f.path, *place(n), what))

    units = []
    for u in world.units:
        lw, tree = lower(project, world, u)
        d = u.decl if u.kind == "function" else None
        trust = bool(d is not None and d.trust)
        body = not (d is not None and d.body is None and d.expr is None)
        clean = not lw.soft and not lw.hard
        asks = ""
        if any(mentions(t) for t in signature_types(project, world, u)):
            asks = "has a Rattle type in its signature"
        elif lw.touched or any(x["t"] == "REFERENCE_EXPRESSION" and simple(x) in vis[u.file.path] for x in walk(u.node)) \
                or not clean and any(x["t"] == "REFERENCE_EXPRESSION" and simple(x) in carriers for x in walk(u.node)):
            asks = "uses a value of a Rattle type"
        elif d is not None and d.safe:
            asks = "is marked //rattle:safe"
        if not body and not (d is not None and {"external"} & d.words):
            asks = ""                                        # abstract or of an interface: there is nothing to run
        calls = dict.fromkeys(lw.calls)
        if not clean:
            for x in walk(u.node):
                if x["t"] == "REFERENCE_EXPRESSION":
                    calls.update(dict.fromkeys(functions_named.get(simple(x), ())))
        here = [] if trust else sites.get(u.name, [])
        makes = []
        for f, n, cls in here:
            what = unchecked(n, cls, "in code that the checker does not read")
            if what:
                makes.append((*place(n), what))
        always = []
        if tree is not None:
            always = [m for m in makes if (m[0], m[1]) not in lw.made]
            seen = [x.at[:2] for x in T.walk(tree.body) if isinstance(x, refine.Meets)]
            always += [(l, c, "two values are made at one place, which is not read: give each a line") for l, c in set(seen) if seen.count((l, c)) > 1]
        units.append((u, lw, tree, cover.Unit(u.name, u.short, u.file.path, u.line, tree, (), asks, trust, body, calls, tuple(makes), tuple(always), ())))

    # which bodies are covered is known only now; in those, every gap is an error
    covered = cover.covered({x.name: x for _, _, _, x in units})
    final = []
    for u, lw, tree, x in units:
        inside = []
        if u.name in covered:
            if not x.body:
                x.tree, x.why = None, ("it has no body here",)
            elif lw.soft or lw.hard:
                x.tree, x.why = None, tuple(sorted(lw.soft | lw.hard, key=lambda s: (int(re.match(r"line (\d+)", s)[1]) if s.startswith("line ") else 0, s)))
            inside = [(u.line, 1, f"{u.short} {covered[u.name]}, so all of it has to be covered, and {what}") for what in holders(world, u, lw)]
        elif lw.hard:
            x.tree, x.why = None, tuple(sorted(lw.hard))
        if x.tree is None:
            x.always = ()
        x.inside = tuple(inside)
        final.append(x)

    module = Text(language)

    def findings(unit, tree):
        try:
            got = native.ADAPTERS[2].findings(module, {"qualname": unit.name, "line": unit.line, "tree": tree}, antt)
        except (T.Unsupported, TypeError, KeyError, AttributeError, RecursionError) as e:
            out.append((unit.file, unit.line, 1, f"{unit.short} was not checked: {type(e).__name__}: {e}"[:300]))
            return {"sites": [], "too_large": True}
        return got
    assert native.ADAPTERS[2].LANGUAGE == "kotlin"
    out += cover.problems(final, findings, WORDS)
    functions = [(u, x) for u, _, _, x in units if u.kind in ("function", "getter", "setter")]
    facts = {"covered": sum(x.name in covered for _, x in functions), "functions": len(functions),
             "trusted": sorted((u.file.path, u.decl.line, u.short, u.decl.trust) for u, x in functions if x.trust)}
    return sorted(set(out)), facts


def holders(world, u, lw):
    """What is wrong with the files, objects and classes that a covered body makes the JVM set up."""
    touched = dict(lw.holders)
    if u.kind != "initialiser" and u.kind != "block":
        touched.setdefault((u.owner or u.file, False), "is in it")
    out = []
    for (h, constructing), how in touched.items():
        if isinstance(h, Cls):
            if h.ckind in ("class", "interface") and constructing != "instance":
                h = h.companion
        if h is None:
            continue
        why = world.quiet(h)
        if why:
            what = f"{h.name} ({h.file.path})" if isinstance(h, Cls) else h.path
            out.append(f"it {how}: setting up {what} may run code or throw (line {why[0]}: {why[1]}). Move that, or give it a function of its own")
    return out


def early(project, world, types, out):
    """A property is 0 until it has its value. If a type forbids 0, nothing may run before that."""
    narrow = lambda t: rattle(t) and not t.opt and not refine.holds(t.c.conds, 0)
    for d in project.all:
        if d.kind != "prop" or d.delegate is not None or d.getter is not None and d.init is None:
            continue
        t = world.property_type(d)
        if not narrow(t):
            continue
        say = lambda why: out.append((d.file.path, d.line, d.col, f"`{d.name}` is a {t.c.name} that could be read before it has its value, when it is 0: {why}"))
        if d.ctor:
            if d.owner.supercall:
                say("a constructor of a superclass runs first")
            continue
        holder = d.owner or d.file
        if isinstance(holder, Cls) and holder.ckind == "interface":
            continue
        if {"abstract"} & d.words:
            continue
        why = world.quiet(holder)
        if why:
            say(f"what stands beside it must set up without running code (line {why[0]}: {why[1]}), or make it `val {d.name} get() = ...`")
