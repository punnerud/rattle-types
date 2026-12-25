"""Rattle types in Java: see shared/cover.py for the rule and typed.py for the command.

    //rattle:type self != 0
    record NonZero(int v) {}

javac attributes all the given files together (javaport/jvm/AttrDump.java), so every name, call and type is javac's own
and never a guess. A file that does not compile stops the check: nothing is said of code that javac did not understand.
RTCHECK_CLASSPATH names the libraries that the files need to compile; no code of theirs counts as covered.

javaport/jcover.py lowers one method. Here: the comments (the tree has none), the conditions, the units and why they
have to be covered, and the independent list of the places that make a value.
"""
import json
import os
import re
import subprocess
from pathlib import Path

from shared import cover, refine
from shared import tree as T

from . import native
from .source import UsageError

CLASSPATH = "RTCHECK_CLASSPATH"
EXPORTS = [x for p in ("api", "code", "tree", "util") for x in ("--add-exports", f"jdk.compiler/com.sun.tools.javac.{p}=ALL-UNNAMED")]
SOURCE_FORM = "//rattle:type CONDITION stands above a record, //rattle:trust REASON and //rattle:safe above a method or constructor"


# ---------------------------------------------------------------- javac

def dumper():
    """(the JDK, the folder with TreeDump and AttrDump compiled)."""
    try:
        jvm = native.java_tool()
    except native.ToolMissing as e:
        raise UsageError(str(e)) from None
    sources = [jvm.HERE / "jvm" / "TreeDump.java", native.unpack("jvm/AttrDump.java")]
    home = jvm.jdk21()
    out = jvm.CLASSES.parent / (jvm.CLASSES.name + "-attr")
    if not (out / ".stamp").exists() or (out / ".stamp").stat().st_mtime < max(s.stat().st_mtime for s in sources):
        out.mkdir(parents=True, exist_ok=True)
        p = subprocess.run([*jvm.LOW, f"{home}/bin/javac", f"-J-Djava.io.tmpdir={jvm.TMP}", "-encoding", "UTF-8", *EXPORTS, "-d", str(out),
                            *map(str, sources)], capture_output=True, text=True, env=jvm.env(home))
        if p.returncode:
            raise UsageError(f"javac could not compile the Java reader: {p.stderr[-800:]}")
        (out / ".stamp").touch()
    return home, out


def attributed(paths):
    """([record of each file], [errors that javac gave no file for])."""
    home, classes = dumper()
    from javaport import jvm_run
    path = os.pathsep.join(filter(None, [str(classes), os.environ.get(CLASSPATH)]))
    p = subprocess.run([*jvm_run.LOW, f"{home}/bin/java", *jvm_run.FLAGS, "-Xss64m", *EXPORTS, "-cp", path, "AttrDump"],
                       input="".join(f"{x}\n" for x in paths), capture_output=True, text=True, encoding="utf-8", env=jvm_run.env(home))
    lines = p.stdout.splitlines()
    if p.returncode or len(lines) != len(paths) + 1:
        raise UsageError(f"javac did not read the files: {p.stderr[-800:]}")
    return [json.loads(x) for x in lines[1:]], [x for x in p.stderr.splitlines() if x.startswith("errors with no file")]


# ---------------------------------------------------------------- comments

def escapes(text):
    """The line of a unicode escape that changes what is a comment and what is code, or None. javac reads it before
    everything else, and the comments here are read from the text as it is."""
    for m in re.finditer(r"(?<!\\)(?:\\\\)*\\u+([0-9a-fA-F]{4})", text):
        c = int(m[1], 16)
        if c in (10, 13) or 32 <= c < 127:
            return text.count("\n", 0, m.start()) + 1
    return None


def comments(text):
    """[(line, column, the comment, is it first on its line, (line, column) of the code that follows it or None)].
    Lines and columns are as javac counts them: from 1, a tab to the next multiple of 8."""
    out, waiting = [], []
    i, line, col, start = 0, 1, 1, True
    n = len(text)
    token = re.compile(r'//[^\r\n]*|/\*.*?\*/|"""(?:\\.|[^\\])*?"""|"(?:\\.|[^"\\\r\n])*"|\'(?:\\.|[^\'\\\r\n])*\'|\r\n|\r|\n|[ \t\f]+|.', re.S)
    while i < n:
        s = token.match(text, i)[0]
        if s.startswith(("//", "/*")):
            waiting.append([line, col, s, start, None])
            out.append(waiting[-1])
        elif s not in ("\r\n", "\r", "\n") and s.strip(" \t\f"):
            for c in waiting:
                c[4] = (line, col)
            waiting = []
            start = False
        for ch in s.replace("\r\n", "\n"):
            if ch in "\r\n":
                line, col, start = line + 1, 1, True
            elif ch == "\t":
                col = (col - 1) // 8 * 8 + 9
            else:
                col += 2 if ch > "\uffff" else 1
        i += len(s)
    return out


def marks(text):
    """([(kind, the text after it, line, column, the position of the declaration under it)], [(line, column, what)])."""
    found, bad = [], []
    for line, col, s, first, under in comments(text):
        bodies = [s[2:]] if s.startswith("//") else s[2:-2].split("\n")
        if not any(re.match(r"[\s/*]*rattle\s*:", b, re.I) for b in bodies):
            continue
        m = re.fullmatch(r"//rattle:(type|trust|safe)(?:[ \t]+(.*))?", s.rstrip())
        if not m:
            bad.append((line, col, f"`{s.splitlines()[0][:80]}` is not understood: {SOURCE_FORM}"))
        elif m[1] == "trust" and not (m[2] or "").strip():
            bad.append((line, col, "//rattle:trust needs a reason"))
        elif m[1] == "safe" and m[2]:
            bad.append((line, col, "//rattle:safe stands alone on its line"))
        elif m[1] == "type" and not (m[2] or "").strip():
            bad.append((line, col, "//rattle:type needs a condition"))
        elif not first or under is None:
            bad.append((line, col, f"`//rattle:{m[1]}` must be on a line of its own, directly above what it is for"))
        else:
            found.append((m[1], (m[2] or "").strip(), line, col, under))
    return found, bad


# ---------------------------------------------------------------- the classes and the conditions

def members(tree):
    """Every class of a file that is not inside a method: (node, is it in an interface or nested)."""
    todo = list(tree.get("typeDecls", []))
    while todo:
        c = todo.pop(0)
        if c.get("k") in ("CLASS", "INTERFACE", "ENUM", "RECORD"):
            yield c
            todo = c["members"] + todo


def constants(tree):
    """name and Class.name -> value of the `static final int` fields of a file that are set to a literal; None where
    two of them share a name."""
    out = {}
    for c in members(tree):
        for m in c["members"]:
            sym = m.get("sym") or {}
            if m["k"] != "VARIABLE" or not (sym.get("static") and sym.get("final")) or m.get("ty") not in ("int", "long", "short", "byte"):
                continue
            init, sign = m.get("initializer") or {}, 1
            if init.get("k") == "UNARY_MINUS":
                init, sign = init["expression"], -1
            if init.get("k") in ("INT_LITERAL", "LONG_LITERAL"):
                v = sign * int(init["value"]["v"])
                for name in (m["name"], f"{c['simpleName']}.{m['name']}"):
                    out[name] = v if out.get(name, v) == v else None
    return out


def possible(conds, lo, hi):
    """Is there a number from lo to hi that meets them?"""
    out = set()
    for op, c in conds:
        if op in ("ge", "eq"):
            lo = max(lo, c)
        if op == "gt":
            lo = max(lo, c + 1)
        if op in ("le", "eq"):
            hi = min(hi, c)
        if op == "lt":
            hi = min(hi, c - 1)
        if op == "ne":
            out.add(c)
    return hi - lo + 1 > sum(1 for c in out if lo <= c <= hi)


def condition(node, text, names):
    """The jcover.Must that a record with this comment is, or refine.NotUnderstood."""
    from javaport import jcover as J
    from javaport.jlower import span
    if node["k"] != "RECORD":
        raise refine.NotUnderstood("a condition stands above a record with one integer component, and above nothing else")
    parts = [m for m in node["members"] if m["k"] == "VARIABLE" and "RECORD" in m.get("javac", [])]
    if len(parts) != 1 or parts[0].get("ty") not in J.INTS:
        raise refine.NotUnderstood("the record must have exactly one component, of type byte, short, char, int or long")
    if node.get("typeParameters"):
        raise refine.NotUnderstood("the record must not be generic")
    for m in node["members"]:
        if m["k"] == "METHOD" and not m.get("gen"):
            if m["name"] == "<init>":
                raise refine.NotUnderstood("the record must not write a constructor: `new` has to store the number it is given")
            if m["name"] == parts[0]["name"] and not m["parameters"]:
                raise refine.NotUnderstood("the record must not write its accessor: it has to give the number that was stored")
    conds = refine.parse(text, names.get)
    if not possible(conds, *span(parts[0]["ty"])):
        raise refine.NotUnderstood(f"no {parts[0]['ty']} meets the condition")
    name = node["sym"]["name"].rsplit(".", 1)[-1].replace("$", ".")
    return J.Must(name, conds, parts[0]["name"], parts[0]["ty"])


def extended(tree):
    """The classes that a file extends, also by an anonymous one."""
    from javaport import jcover as J
    for x in J.walk(tree):
        if x.get("k") in ("CLASS", "INTERFACE") and x.get("extendsClause"):
            yield x["extendsClause"].get("ty")
        elif x.get("k") == "NEW_CLASS" and x.get("classBody"):
            yield x["identifier"].get("ty")


def world(records):
    """records: [(file as the person gave it, the tree, its marks)]. (World, problems, {(file, position): (kind, text)})."""
    from javaport import jcover as J
    w, out, above = J.World(), [], {}
    subclassed = {name for _, tree, _ in records for name in extended(tree)}
    everywhere = {}          # Class.name -> value, of all the files; None where two classes of one name disagree
    for _, tree, _ in records:
        for name, v in constants(tree).items():
            if "." in name:
                everywhere[name] = v if everywhere.get(name, v) == v else None
    for file, tree, found in records:
        decls = {}
        for c in members(tree):
            sym = c["sym"]
            clauses = [c.get("extendsClause"), *(c.get("implementsClause") or [])]
            supers = tuple(x["ty"] for x in clauses if x and x.get("ty")) + ((sym["super"],) if sym["super"] else ())
            record = c["k"] == "RECORD"
            w.classes[sym["name"]] = J.Class(
                c, sym["name"], file, sym["final"], record, bool(c.get("typeParameters")), supers,
                c["k"] in ("CLASS", "RECORD") and not any(clauses) and sym["name"] not in subclassed,
                tuple(m["name"] for m in c["members"] if m["k"] == "VARIABLE" and "RECORD" in m.get("javac", [])))
            decls[J.place(c)] = "record", c
            for m in c["members"]:
                if m["k"] == "METHOD" and not m.get("gen") and (m.get("body") is not None or "native" in m["sym"]["mods"]):
                    decls[J.place(m)] = "method", m
        names = {**everywhere, **constants(tree)}
        for kind, text, line, col, under in found:
            got = decls.get(under)
            want = "record" if kind == "type" else "method"
            if got is None or got[0] != want:
                out.append((file, line, col, f"`//rattle:{kind}` stands above nothing that it is for: {SOURCE_FORM}"))
            elif kind != "type":
                above.setdefault((file, under), []).append((kind, text))
            elif got[1]["sym"]["name"] in w.must:
                out.append((file, line, col, "a second condition on the same record: join them with && in one"))
            else:
                try:
                    w.must[got[1]["sym"]["name"]] = condition(got[1], text, names)
                except refine.NotUnderstood as e:
                    out.append((file, line, col, f"the condition of {got[1]['simpleName']} is not understood: {e}"))
    return w, out, above


# ---------------------------------------------------------------- units

def parts(cls):
    """(static, instance) members of a class that run code when the class is initialized and when an object is made."""
    static, instance = [], []
    for m in cls.node["members"]:
        if m["k"] == "VARIABLE" and m.get("initializer") is not None:
            sym = m.get("sym") or {}
            if not sym.get("static"):
                instance.append(m)
            elif "cv" not in m:                  # a constant is no code: javac puts its value where it is read
                static.append(m)
        elif m["k"] == "BLOCK":
            (static if m.get("isStatic") else instance).append(m)
    return static, instance


def makes_in(w, nodes):
    """[(line, column, what)] of every place that makes a value of a type with a condition, straight from the tree."""
    from javaport import jcover as J
    out = []
    for x in J.walk(list(nodes)):
        if x.get("k") == "NEW_CLASS":
            name = (x.get("cls") or {}).get("name") or (x.get("identifier", {}).get("sym") or {}).get("name")
            if name in w.must:
                out.append((*J.place(x), f"a {w.must[name].name} is made here"))
        elif x.get("k") == "MEMBER_REFERENCE" and x.get("name") == "<init>":
            q = x.get("qualifierExpression") or {}
            name = (q.get("sym") or {}).get("name") or q.get("ty")
            if (name or "").rstrip("[]") in w.must and not (name or "").endswith("[]"):
                out.append((*J.place(x), f"{w.must[name].name}::new makes values that nobody checks"))
    return out


def mentions(w, nodes):
    """Is a type with a condition anywhere in these: written, or as javac's type of anything, or in what is called?"""
    from javaport import jcover as J
    has = lambda t: isinstance(t, str) and t.rstrip("[]") in w.must
    for x in J.walk(list(nodes)):
        sym = x.get("sym") or {}
        if has(x.get("ty")) or sym.get("k") == "class" and has(sym.get("name")) or x.get("k") == "NEW_CLASS" and has((x.get("cls") or {}).get("name")):
            return True
        if sym.get("k") in ("method", "ctor") and (has(sym.get("ret")) or any(map(has, J.params_of(sym)))):
            return True
    return False


def missed(nodes, tree):
    """The places of the syntax that can throw and have nothing in the checking tree: a gap of the lowering."""
    from javaport import jcover as J
    at = {"division": set(), "index": set(), "throw": set()}
    for y in T.walk(tree.body):
        kind = "division" if isinstance(y, T.Op) and y.op in T.DIVISIONS else "index" if isinstance(y, T.Item) else \
            "throw" if isinstance(y, (T.Raise, refine.Never)) else None
        if kind:
            at[kind].add(y.at[:2])
    for x in J.walk(list(nodes)):
        k = x.get("k")
        whole = x.get("ty") in (*J.INTS, "java.lang.Integer", "java.lang.Long", "java.lang.Short", "java.lang.Byte", "java.lang.Character")
        kind = "division" if k in ("DIVIDE", "REMAINDER") and whole else "index" if k == "ARRAY_ACCESS" else "throw" if k == "THROW" else None
        if kind and J.place(x) not in at[kind]:
            yield *J.place(x), f"a {kind} that the checker did not read"


def units_of(w, above):
    """([cover.Unit], {names of the units that are methods of the source}, [(file, line, name, reason)])."""
    from javaport import jcover as J
    units, written, trusted = [], set(), []
    for c in w.classes.values():
        if parts(c)[0]:
            c.clinit = J.unit_name(c.name, "<clinit>", "")
            w.clinits[c.clinit] = c
        for m in c.node["members"]:
            if m["k"] != "METHOD" or c.name in w.must and m["name"] == "<init>" \
                    or m.get("body") is None and "native" not in m["sym"]["mods"]:       # an abstract one runs nothing
                continue
            sym = m["sym"]
            unit = J.unit_name(c.name, m["name"], sym["sig"])
            nonnull = m["name"] == "<init>" or "static" in sym["mods"] or "private" in sym["mods"] or c.plain
            w.methods[unit] = J.Method(m, c, unit, nonnull, J.gives_null(m))

    def make(unit, c, short, at, nodes, signature, marked, build):
        trust = next((text for kind, text in marked if kind == "trust"), None)
        line = at[0]
        if trust is not None:
            trusted.append((c.file, line, short, trust))
            return cover.Unit(unit, short, c.file, line, None, trust=True)
        asks = "has a Rattle type in its signature" if mentions(w, signature) else \
            "has a Rattle type in its body" if mentions(w, nodes) else \
            "is marked //rattle:safe" if any(kind == "safe" for kind, _ in marked) else ""
        low = J.Lowering(w, c, unit)
        tree, why = None, ()
        try:
            low.initializes(c.name)
            if c.generic:
                low.no(at, "a method of a generic class is not read: generic code may throw ClassCastException")
            tree = build(low)
        except RecursionError:
            why = ("it is nested too deeply",)
        except Exception as e:                   # a fault of the lowering itself: never a tree, and never hidden
            why = (f"the checker failed on it ({type(e).__name__}: {e})",)
        makes = makes_in(w, nodes)
        made = {y.at[:2] for y in T.walk(tree.body) if isinstance(y, refine.Meets)} if tree is not None else set()
        always = [(line_, col, what) if "::new" in what else (line_, col, f"{what}, in code that the checker does not read")
                  for line_, col, what in makes if tree is not None and ("::new" in what or (line_, col) not in made)]
        inside = low.inside or (list(missed(nodes, tree)) if tree is not None else [])
        return cover.Unit(unit, short, c.file, line, tree, why, asks, False, True, low.calls,
                          tuple(makes), tuple(sorted(set(always))), tuple(sorted(set(inside))))

    for unit, method in w.methods.items():
        m, c, sym = method.node, method.cls, method.node["sym"]
        ctor = m["name"] == "<init>"
        native = m.get("body") is None
        first = (m["body"]["statements"] or [None])[0] if ctor else None
        which = None
        if first and first["k"] == "EXPRESSION_STATEMENT" and first["expression"]["k"] == "METHOD_INVOCATION":
            sel = first["expression"]["methodSelect"]
            which = sel.get("name") if sel["k"] == "IDENTIFIER" else sel.get("identifier")
            which = which if which in ("this", "super") else None
        instance = parts(c)[1] if ctor and which != "this" else []

        def build(low, m=m, method=method, sym=sym, ctor=ctor, which=which, instance=instance, native=native):
            low.ret = sym["ret"]
            low.must_return = sym["ret"] in w.must and not method.nullable
            if m.get("typeParameters"):
                low.no(m, "a generic method is not read: generic code may throw ClassCastException")

            def body():
                if native:
                    low.no(m, "a native method has no code to read")
                    return ()
                stmts = m["body"]["statements"]
                if not ctor:
                    return low.block(stmts)
                out = []
                if which:
                    out += low.stmt(stmts[0])
                    stmts = stmts[1:]
                for d in instance:
                    out += initializer(low, d)
                return (*out, *low.block(stmts))
            return low.function(m["parameters"], body, J.place(m), "static" not in sym["mods"])
        short = f"{J.pretty(c.name).rsplit('.', 1)[-1]}.{m['name']}" if not ctor else f"the constructor of {J.pretty(c.name)}"
        if not m.get("gen"):
            written.add(unit)
        marked = () if m.get("gen") else above.get((c.file, J.place(m)), ())
        nodes = [m, *instance]
        instance_method = c.name in w.must and "static" not in sym["mods"]
        units.append(make(unit, c, short, J.place(m) if not m.get("gen") else J.place(c.node), nodes,
                          [{"ty": c.name}] if instance_method else [m["parameters"], m.get("returnType")],
                          marked, build))

    for unit, c in w.clinits.items():
        static = parts(c)[0]

        def build(low, static=static, c=c):
            at = J.place(c.node)
            return low.function([], lambda: tuple(s for d in static for s in initializer(low, d)), at, False)
        units.append(make(unit, c, f"the static initialization of {J.pretty(c.name)}", J.place(static[0]), static, [], (), build))
    return units, written, trusted


def initializer(low, d):
    """The statements of a field's initializer or of an initializer block."""
    if d["k"] == "BLOCK":
        return low.block(d["statements"])
    init, t = d["initializer"], d.get("ty")
    node = low.new_array(init, t)[0] if init["k"] == "NEW_ARRAY" and init.get("type") is None else low.node(init, t)
    return (T.Do(node, at=node.at),)


# ---------------------------------------------------------------- the check

def language():
    """Java's rules as the tree needs them here. Arithmetic wraps (Wrap), so `overflow` is free for the one place where
    Java checks a number's range itself: the size of a new array."""
    import dataclasses
    from javaport import rules
    errors = {**rules.JAVA_ERRORS, "nil": "java.lang.NullPointerException", "overflow": "java.lang.NegativeArraySizeException",
              "shift": "java.lang.ArithmeticException"}    # no Java shift throws: its count is masked, which is shown
    return dataclasses.replace(rules.language("java", "21"), errors=errors)


WORDS = cover.Words(trust="//rattle:trust REASON", safe="//rattle:safe", stop="throw", column=1, risk={
    "division": "the divisor may be 0 (ArithmeticException)", "nil": "the reference may be null (NullPointerException)",
    "overflow": "the array size may be negative (NegativeArraySizeException)", "panic": "an exception may be thrown here"})


# "it is one only if if <guard>: <condition>": what only says that a number is within its Java type is left out
RANGES = re.compile(r"only if if ([^:]*): ")
RANGE = re.compile(r"0 <= \S+ \+ (128|32768|2147483648|9223372036854775808)|\S+ <= (127|32767|2147483647|65535|9223372036854775807)|0 <= \S+")


def narrowed(m):
    guard = [g for g in m[1].split(" and ") if not RANGE.fullmatch(g)]
    return f"only if if {' and '.join(guard)}: " if guard else "only if "


class Text:
    """What Adapter.findings asks of a module."""

    def __init__(self):
        self.language = language()

    def text(self):
        return "utf-8", []


def problems(files, antt=None):
    out, texts, any_mark = [], [], False
    for path, data in files:
        text = data.removeprefix(b"\xef\xbb\xbf").decode("utf-8", "replace")
        line = escapes(text)
        if line:
            out.append((path, line, 1, "a unicode escape that stands for an ordinary character or a line end: write the character itself"))
        found, bad = marks(text)
        out += [(path, *b) for b in bad]
        any_mark = any_mark or bool(found)
        texts.append((path, data, found))
    facts = {"covered": 0, "functions": 0, "trusted": []}
    if not any_mark:                             # no type and nothing marked: there is nothing that has to be covered
        return sorted(set(out)), facts
    todo = [(path, data, found) for path, data, found in texts if os.path.basename(path) != "module-info.java"]
    records, loose = attributed([copy(data, path) for path, data, _ in todo])
    for (path, _, _), r in zip(todo, records):
        for e in r["errors"]:
            m = re.match(r"(-?\d+): (.*)", e, re.S)
            out.append((path, max(int(m[1]), 1) if m else 1, 1, f"javac: {(m[2] if m else e).splitlines()[0]}"))
    out += [(todo[0][0], 1, 1, f"javac: {e}") for e in loose]
    if loose or any(r["errors"] or r["tree"] is None for r in records):
        out.append((todo[0][0], 1, 1, f"nothing was checked: every file must compile together with the others (libraries: set {CLASSPATH})"))
        return sorted(set(out)), facts
    w, bad, above = world([(path, r["tree"], found) for (path, _, found), r in zip(todo, records)])
    out += bad
    units, written, trusted = units_of(w, above)
    seen = {}
    for u in units:
        seen.setdefault(u.file, set()).update((line, col) for line, col, _ in u.makes)
    for u in units:
        if u.trust:                              # its places are its own: they are not looked at
            method = w.methods.get(u.name)
            if method:
                seen.setdefault(u.file, set()).update((line, col) for line, col, _ in makes_in(w, [method.node]))
    for (path, _, _), r in zip(todo, records):
        out += [(path, line, col, f"{what}, in code outside every method that the checker does not read")
                for line, col, what in makes_in(w, [r["tree"]]) if (line, col) not in seen.get(path, ())]
    module = Text()
    found = cover.problems(units, lambda u, tree: native.GO.findings(module, {"qualname": u.name, "line": u.line, "tree": tree}, antt), WORDS)
    out += [(file, line, col, RANGES.sub(narrowed, what)) for file, line, col, what in found]
    covered = cover.covered({u.name: u for u in units})
    facts = {"covered": len(written & set(covered)), "functions": len(written), "trusted": sorted(trusted)}
    return sorted(set(out)), facts


def copy(data, path):
    """The text that was read, as a file for javac: under its own name, without a byte order mark."""
    return native.on_disk(data, os.path.abspath(path))
