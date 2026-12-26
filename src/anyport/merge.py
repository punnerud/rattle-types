"""Merging by function, for every language of profiles.py.

Git merges lines, so two people who each add a function at the same place collide, and two who change a function and its caller do not.
Here it is the other way round:

  the same function changed on both sides                          stop
  a function's rattle line or its head changed on one side, and
  a function that uses it changed or added on the other            stop, unless the user of it has a rattle line and the merge is clean
  anything else                                                    goes through, also when git's own merge gives up

Which declarations are "as on one side" is decided by the rule of cli/app/gomerge.py, whose Rattle form in mergekernel/ is proved.
"""
import difflib
import hashlib
import os
import re
import subprocess
import tempfile

from . import check
from .syntax import COMMENTS, text, walk

REST = "(the rest)"


class Units:
    """One version of a file, cut into functions and what stands between them."""

    def __init__(self, p, path, data):
        self.p, self.path, self.data = p, path, data
        lines = data.splitlines(keepends=True)
        self.file = f = check.File(p, path, data, {})
        self.broken = f.tree.has_error
        if p.name in ("mysql", "sqlite"):
            self.broken = any(getattr(g, "unit", None) and g.unit.why for g in f.functions)
        if p.name == "sql":                                    # its grammar trips over words that every database adds
            self.broken = len(re.findall(rb"(?im)^\s*create\s+(?:or\s+replace\s+)?(?:function|procedure)\b", data)) != len(f.functions)
        found, end = [], 0
        for g in sorted(f.functions, key=lambda g: (g.line, -g.node.end_byte)):
            top = f.top(g.node)
            last = top.end_point[0] + (1 if top.end_point[1] else 0)
            if g.node.type == "function_signature" and g.node.next_named_sibling is not None:      # Dart
                last = g.node.next_named_sibling.end_point[0] + 1
            first = g.line - 1
            while first > end and self.above(lines[first - 1]):
                first -= 1
            if last <= end:
                continue                                       # inside the one before
            if first < end:
                first = end
            found.append((g, first, last))
            end = last
        self.order, self.text, self.own, self.face, self.uses, self.name, self.covered = [], {}, {}, {}, {}, {}, {}
        self.line = {}
        self.add((REST, None), b"".join(lines[:found[0][1] if found else len(lines)]))
        seen = {}
        for i, (g, first, last) in enumerate(found):
            whole = ".".join([*self.around(g.node), g.name])
            seen[whole] = seen.get(whole, 0) + 1
            key = whole if seen[whole] == 1 else f"{whole}#{seen[whole]}"
            self.add(key, b"".join(lines[first:last]))
            self.name[key], self.covered[key], self.line[key] = g.name, bool(g.said or g.trust), g.line
            self.digest(key, g, first, last)
            self.add((REST, key), b"".join(lines[last:found[i + 1][1] if i + 1 < len(found) else len(lines)]))
        self.loose = b"".join(self.text[k] for k in self.order if k[0] == REST and not isinstance(k, str)).decode("utf-8", "replace").splitlines()

    def add(self, key, data):
        self.order.append(key)
        self.text[key] = data

    def above(self, line):
        s = line.decode("utf-8", "replace").strip()
        return bool(s) and (s.startswith((self.p.comment, "/*", "*", "@", "#[", "[[")) and not re.match(r"@(interface|implementation)|#(include|import|!|define)", s))

    def around(self, n):
        out = []
        while (n := n.parent) is not None:
            c = n.child_by_field_name("name")
            if c is not None and "function" not in n.type and "method" not in n.type:
                out.append(text(c))
        return out[::-1]

    def digest(self, key, g, first, last):
        """What it says, without the places of its words and without comments: its own hash, the hash of its head, the names it uses."""
        root = self.file.tree
        body = g.node.child_by_field_name("body") or getattr(g, "body", None)
        cut = body.start_byte if body is not None and body.start_byte > g.node.start_byte else None
        if g.node.type == "function_signature":
            cut = g.node.end_byte
        words, head, names = [], [], set()
        start, stop = len(b"".join(self.data.splitlines(keepends=True)[:first])), len(b"".join(self.data.splitlines(keepends=True)[:last]))
        if cut is None:                                        # Fortran and MATLAB: the first line is the head
            cut = stop if self.data.find(b"\n", g.node.start_byte) < 0 else self.data.find(b"\n", g.node.start_byte)
        if self.p.name == "cobol":                             # its head goes down to PROCEDURE DIVISION USING ..., and the parser does not give the words of comments
            m = re.search(rb"(?i)procedure\s+division[^.]*\.", self.data[start:stop])
            cut = start + m.end() if m else stop
            if g.said:
                head.append(" ".join(g.text.split()))
                words.append(head[-1])
                names |= set(re.findall(r"[A-Za-z_]\w*", g.text))
        for c in walk(root):
            if c.children or c.end_byte <= start or c.start_byte >= stop:
                continue
            t = text(c)
            if c.type in COMMENTS or "comment" in c.type or "comment" in (c.parent.type if c.parent else ""):
                if "rattle" not in t:
                    continue
                t = " ".join(t.split())
                names |= set(re.findall(r"[A-Za-z_]\w*", t))
                head.append(t)
            elif c.start_byte < cut:
                head.append(t)
            words.append(t)
            if re.fullmatch(r"[$@%]?[A-Za-z_]\w*[?!]?", t):
                names.add(self.p.fold(t.lstrip("$@%")))
            elif self.p.name == "cobol" and (m := re.fullmatch(r"[\"']?([A-Za-z0-9][\w-]*)[\"']?", t)):
                names.add(m[1].lower().replace("-", "_"))
        h = lambda xs: hashlib.sha256("\0".join(xs).encode("utf-8", "surrogatepass")).hexdigest()
        self.own[key], self.face[key], self.uses[key] = h(words), h(head), names


class Overlap(Exception):
    def __init__(self, what):
        self.what = what


def lines3(o, a, b):
    """Git's merge of three texts; None if it cannot."""
    if a == b or b == o:
        return a
    if a == o:
        return b
    with tempfile.TemporaryDirectory() as d:
        names = []
        for n, x in (("a", a), ("o", o), ("b", b)):
            names.append(os.path.join(d, n))
            with open(names[-1], "wb") as f:
                f.write(x)
        r = subprocess.run(["git", "merge-file", "-p", *names], capture_output=True)
        return r.stdout if r.returncode == 0 else None


def declared(p, o, a, b, new_a, new_b):
    """Where git gives up between two functions: both only put lines in, and every one declares a function that its side adds (a line of
    Pascal's interface, a prototype in C). Then both belong there; None if anything else was done."""
    if p.name not in ("pascal", "c", "cpp", "objc"):
        return None
    base, put = o.splitlines(keepends=True), {}
    for side, new in ((a, new_a), (b, new_b)):
        lines = side.splitlines(keepends=True)
        for op, i, _, j, k in difflib.SequenceMatcher(None, base, lines, autojunk=False).get_opcodes():
            if op == "equal":
                continue
            if op != "insert" or not all(declaration(p, x, new) for x in lines[j:k] if x.strip()):
                return None
            put.setdefault(i, []).extend(lines[j:k])
    return b"".join(x for i in range(len(base) + 1) for x in [*put.get(i, []), *base[i:i + 1]])


def declaration(p, line, names):
    """One line that only says that a function of these names exists: a type or `function`, the name, what it takes, `;`."""
    s = line.decode("utf-8", "replace").strip()
    m = re.fullmatch(r"(?:[A-Za-z_][\w:<>,]*[\s*&]+)+([A-Za-z_]\w*)\s*(\([^()={}]*\))?(\s*:\s*\w+)?\s*;(\s*(//|\{).*)?", s)
    return bool(m) and p.fold(m[1]) in names and s.split()[0] not in ("return", "goto", "delete", "throw")


def file3(p, path, o, a, b):
    """The merge of three versions of a file. Overlap, if two people changed the same."""
    if a == b or b == o:
        return a
    if a == o:
        return b
    x, y, z = (Units(p, path, d) for d in (o, a, b))
    if x.broken or y.broken or z.broken:
        got = lines3(o, a, b)
        if got is None:
            raise Overlap([f"{path}: the parser does not understand one of the versions, and git cannot merge the lines"])
        return got
    text, stop = {}, []
    new = [set(s.name.values()) - set(x.name.values()) for s in (y, z)]
    for k in dict.fromkeys([*x.order, *y.order, *z.order]):
        u, v, w = x.text.get(k), y.text.get(k), z.text.get(k)
        gap = not isinstance(k, str)
        if v == w or w == u:
            got = v
        elif v == u:
            got = w
        elif gap and u is None and v is not None and w is not None and not (v.strip() and w.strip()):
            got = v if v.strip() else w
        elif gap and None not in (v, w):
            got = lines3(u or b"", v, w)
            if got is None:
                got = declared(p, u or b"", v, w, *new)
            if got is None:
                stop.append(f"{path}: both changed the same lines" + (f" after {k[1]}" if k[1] else " at the top"))
        elif gap:
            got = v if v is not None else w
            if (u or b"").strip() and got is not None and got != u:
                stop.append(f"{path}: one side changed lines that the other took away" + (f", after {k[1]}" if k[1] else ""))
        else:
            got = None
            stop.append(f"{path}: {k} " + ("was changed on both sides" if None not in (u, v, w) else "was added on both sides, in two ways" if u is None else "was changed on one side and taken away on the other"))
        if got is not None:
            text[k] = got
    if stop:
        raise Overlap(stop)
    pick = lambda s: [k for k in s.order if isinstance(k, str) and k in x.text]
    both = [k for k in pick(x) if k in y.text and k in z.text]
    same = lambda s: [k for k in pick(s) if k in both] == both
    first, second = (y, z) if same(z) else (z, y)
    if not same(z) and not same(y):
        raise Overlap([f"{path}: both sides moved functions about"])
    order = [k for k in first.order if isinstance(k, str)]
    for i, k in enumerate(ks := [k for k in second.order if isinstance(k, str)]):
        if k not in order:
            before = next((q for q in reversed(ks[:i]) if q in order), None)
            j = order.index(before) + 1 if before is not None else 0
            while before is not None and j < len(order) and order[j] not in x.text and order[j] not in second.text:      # after what the other side added there
                j += 1
            order.insert(j, k)
    out, one = [text.get((REST, None), b"")], None
    for k in order:
        if k not in text:
            out.append(text.get((REST, k), b"") if (text.get((REST, k)) or b"").strip() else b"")
            continue
        if one is not None and not out[-1]:
            out.append(b"\n")
        one = text[k]
        out += [one if one.endswith(b"\n") else one + b"\n" if k != order[-1] or text.get((REST, k)) else one, text.get((REST, k), b"")]
    whole = b"".join(out)
    now = Units(p, path, whole)
    if now.broken or {k: now.own[k] for k in now.own} != {k: v for s in (y, z) for k, v in s.own.items() if text.get(k) == s.text[k]}:
        got = lines3(o, a, b)                                  # what was put together is not what was meant: do as git does
        if got is None:
            raise Overlap([f"{path}: the two versions cannot be put together"])
        return got
    return whole


def items(p, files, types):
    """{name: {"own", "face", "reads"}} of all files of one language, as gomerge.tables asks for it. A name that stands outside the
    functions is an item too: its face is the lines there that speak of it."""
    units = {path: Units(p, path, d) for path, d in files.items()}
    by, out, info = {}, {}, {}
    for path, u in units.items():
        for k, n in u.name.items():
            by.setdefault(n, []).append(f"{path}::{k}")
    word = re.compile(r"[A-Za-z_]\w*")
    h = lambda s: hashlib.sha256("\n".join(s).encode("utf-8", "surrogatepass")).hexdigest()
    shared = {}
    for line in types.decode("utf-8", "replace").splitlines():
        for w in word.findall(line.split("#")[0]):
            shared.setdefault(w, []).append(" ".join(line.split()))
    for path, u in units.items():
        loose = {}
        for line in u.loose:
            for w in set(word.findall(line)):
                loose.setdefault(p.fold(w), []).append(" ".join(line.split()))
        for k in u.name:
            me, reads = f"{path}::{k}", []
            for n in sorted(u.uses[k]):
                if n in by:
                    here = [x for x in by[n] if x.startswith(f"{path}::")]
                    reads += [x for x in here or by[n] if x != me]
                if n in loose:
                    q = f"{path}::{REST}.{n}"
                    out[q] = {"own": h(loose[n]), "face": h(loose[n]), "reads": []}
                    reads.append(q)
                if n in shared:
                    q = f"rattle.types::{n}"
                    out[q] = {"own": h(shared[n]), "face": h(shared[n]), "reads": []}
                    reads.append(q)
            out[me] = {"own": u.own[k], "face": u.face[k], "reads": reads}
            info[me] = path, u.line[k], u.name[k], u.covered[k]
    return out, info


def languages(files):
    out = {}
    for path, d in files.items():
        p = check.language_of(path, d)
        if p is not None:
            out.setdefault(p, {})[path] = d
    return out


def three(o, a, b, problems):
    """{path: bytes} of the base and of both sides -> {"stop": [text], "through": [text], "files": {path: bytes} of the merge}.
    problems(files) -> [(path, line, column, what)]: the check of a whole tree."""
    from app import gomerge
    stop, through, files = [], [], {}
    for path in sorted(set(o) | set(a) | set(b)):
        x, y, z = o.get(path), a.get(path), b.get(path)
        if y == z or z == x:
            got = y
        elif y == x:
            got = z
        elif None in (y, z):
            stop.append(f"{path}: changed on one side and taken away on the other")
            continue
        else:
            p = check.language_of(path, y)
            try:
                if p is not None:
                    got = file3(p, path, x or b"", y, z)
                    if lines3(x or b"", y, z) is None:
                        through.append(f"{path}: git cannot merge the lines, but no function was changed by both")
                elif (got := lines3(x or b"", y, z)) is None:
                    raise Overlap([f"{path}: both changed the same lines"])
            except Overlap as e:
                stop += e.what
                continue
        if got is not None:
            files[path] = got
    if stop:
        return {"stop": stop, "through": through, "files": files, "broken": []}
    again = []
    T = "rattle.types"
    many = [languages(s) for s in (a, b, files)]
    for p, mine in many[2].items():
        if all(mine == m.get(p) for m in many[:1]) or mine == many[1].get(p):
            continue
        (x, _), (y, _), (m, info) = (items(p, s.get(p, {}), d.get(T, b"")) for s, d in zip(many, (a, b, files)))
        names, t = gomerge.tables(x, y, m)
        said, _ = gomerge.decide(t)
        for n, v in zip(names, said):
            if v == gomerge.NEITHER and n in info:
                path, line, name, covered = info[n]
                read = next((r for r in m[n]["reads"] if (x.get(r) or {}).get("face") != (y.get(r) or {}).get("face")), None)
                what = read.split("::")[1].replace(REST + ".", "") if read else "something"
                again.append((path, line, name, what, covered))
    was = {(q, w) for s in (a, b) for q, _, _, w in problems(s)}
    now = problems(files)
    new = [x for x in now if (x[0], x[3]) not in was]
    old = [x for x in now if (x[0], x[3]) in was]
    before = {(q, w) for q, _, _, w in problems(o)} if old else set()
    broken = [f"{q}:{l}: {w} (" + ("it was there before both" if (q, w) in before else "already so on one side, before the merge") + ")" for q, l, _, w in old]
    broken = [x for x, y in zip(broken, old) if (y[0], y[3]) not in before], [x for x, y in zip(broken, old) if (y[0], y[3]) in before]
    stop += [f"{q}:{l}: {w} (in the merge, and on neither side)" for q, l, _, w in new]
    for path, line, name, what, covered in again:
        if covered:
            if not new:
                through.append(f"{path}:{line}: {name} uses {what}, which the other side changed. Its rattle line was checked again in the merge, and it holds")
        else:
            stop.append(f"{path}:{line}: {name} uses {what}, which the other side changed, and {name} has no rattle line, so nothing shows that they still fit")
    return {"stop": stop, "through": [*through, *broken[1]], "files": files, "broken": broken[0]}
