"""Draws the typed sample: annotated functions of packages that are installed on this machine, next to the frozen
sample of the standard library (sample.json), which is mostly without annotations.

    typed.py            write typed-sample.json, unless it is there (drawn once, before any work on it)
    typed.py --check    the same draw again: is the file what this script gives for these packages?

The packages are read as text from one site-packages folder ($TYPED_ROOT, or the default below) and never imported or
run; nothing is downloaded and nothing of them is copied here: the file holds names, lines, versions and hashes only.
A function is eligible if it has a site with an obligation (sample.sites) and is annotated: every parameter but
`self` or `cls` has an annotation, and there is at least one annotation (a parameter's or the result's).

CONTEXT names packages that are read together with these, for what they declare (the sampled packages name their
types), and that are never sampled: the draw is the same with and without them.
"""
import ast
import hashlib
import json
import os
import random
import sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from sample import sites
from survey import Module, own_text, units

ROOT = os.environ.get("TYPED_ROOT", "/opt/homebrew/lib/python3.14/site-packages")
SEED, SIZE = "rattle-types milestone C typed corpus", 300        # the first half is for development, the second the test
# Pure-Python packages of which at least 90% of the functions are annotated (measured before the draw).
PACKAGES = ("anyio", "blinker", "charset_normalizer", "click", "docstring_parser", "flask", "fpdf", "h11", "httpcore", "httpx",
            "idna", "itsdangerous", "jinja2", "markdown_it", "markupsafe", "mdurl", "multidict", "packaging", "pathvalidate",
            "platformdirs", "pydantic", "pypdf", "referencing", "rich", "starlette", "traitlets", "typer", "urllib3", "uvicorn",
            "websockets", "werkzeug", "yarl")
CONTEXT = ("pydantic_core", "annotated_types")                  # read with the project, for what they declare; never sampled
DIST = {"fpdf": "fpdf2", "markdown_it": "markdown_it_py"}       # where the distribution has another name than the package
SKIP = {"__pycache__", "tests", "test", "testing", "_vendor"}


class Corpus:
    """The modules of the packages, named as an import names them. As survey.Library, for another root."""

    def __init__(self, root=ROOT, packages=PACKAGES, context=CONTEXT):
        self.mods, self.failed, self.versions, self.sampled = {}, [], {}, set(packages)
        for p in (*packages, *context):
            top = os.path.join(root, p)
            for d, dirs, files in os.walk(top):
                dirs[:] = sorted(x for x in dirs if x not in SKIP)
                for f in sorted(files):
                    if not f.endswith(".py"):
                        continue
                    path = os.path.join(d, f)
                    parts = os.path.relpath(path, root)[:-3].split(os.sep)
                    package = parts[-1] == "__init__"
                    name = ".".join(parts[:-1] if package else parts)
                    try:
                        with open(path, "rb") as h:
                            src = h.read()
                        self.mods[name] = Module(name, path, ast.parse(src), package)
                        self.mods[name].lines = src.decode("utf-8", "replace").split("\n")
                    except (SyntaxError, ValueError):
                        self.failed.append(name)
        for d in sorted(os.listdir(root)) if os.path.isdir(root) else ():
            if d.endswith(".dist-info"):
                name, _, version = d[:-10].rpartition("-")
                self.versions[name.lower().replace("-", "_")] = version


def annotated(n):
    a = n.args
    ps = a.posonlyargs + a.args + a.kwonlyargs
    ps = [p for i, p in enumerate(ps) if not (i == 0 and p.arg in ("self", "cls"))]
    return all(p.annotation for p in ps) and (bool(ps) or n.returns is not None) and all(x is None or x.annotation for x in (a.vararg, a.kwarg))


def eligible(corpus):
    """{"module:name": (module, node, is a method)} in a fixed order."""
    out = {}
    for m in sorted((m for m in corpus.mods.values() if m.name.split(".")[0] in corpus.sampled), key=lambda m: m.name):
        for name, n, meth in units(m):
            key = f"{m.name}:{name}"
            if key in out:
                key += f"@{n.lineno}"
            if annotated(n) and sites(n):
                out[key] = (m, n, meth)
    return out


def draw(corpus):
    all_ = eligible(corpus)
    names = sorted(all_)
    random.Random(SEED).shuffle(names)
    entry = lambda k: {"name": k, "line": all_[k][1].lineno, "method": all_[k][2],
                       "sites": len(sites(all_[k][1])), "sha256": hashlib.sha256(own_text(*all_[k][:2]).encode()).hexdigest()}
    used = sorted({k.split(".")[0].split(":")[0] for k in names})
    return {"seed": SEED, "python": sys.version.split()[0], "eligible": len(names),
            "packages": {p: corpus.versions.get(DIST.get(p, p), "") for p in used},
            "development": [entry(k) for k in names[:SIZE // 2]], "test": [entry(k) for k in names[SIZE // 2:SIZE]]}


if __name__ == "__main__":
    path, got = os.path.join(HERE, "typed-sample.json"), draw(Corpus())
    if "--check" in sys.argv:
        with open(path, encoding="utf-8") as f:
            same = json.load(f) == got
        print("the same draw" if same else "ANOTHER draw")
        sys.exit(not same)
    if os.path.exists(path):
        sys.exit("typed-sample.json is there already; a sample is drawn once")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(got, f, indent=1)
        f.write("\n")
    print(f"{got['eligible']} functions are eligible; {SIZE} drawn: {SIZE // 2} for development, {SIZE // 2} for the test")
