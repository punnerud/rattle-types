"""The tool's name, its numbers, and what it was built from.

The command's name is in ONE place: NAME below. The environment variables, the cache folder and the name of the
zipapp are derived from it. (The documents and the workflow file spell the working name out; they are text.)
"""
import hashlib
import os
import sys

NAME = "rtcheck"                 # the working name of the command; it will change
VERSION = "0.3.0"
SCHEMA = 2                       # the number of the JSON schema. 2: the multi-agent commands, and `context` on every
                                 # function of `check`; every field of schema 1 is still there with its meaning
ENV = NAME.upper().replace("-", "_")
ENV_INDEX, ENV_CACHE, ENV_RATTLE, ENV_TYPESHED = ENV + "_INDEX", ENV + "_CACHE_DIR", ENV + "_RATTLE", ENV + "_TYPESHED"

EXIT_OK, EXIT_FAIL_ON, EXIT_USAGE, EXIT_INTERNAL = 0, 1, 2, 3

# The files of the repository that the zipapp holds, by their place in it. An explicit list: a file that is not
# here is not in the tool, and the build fails if the tool imports one that is missing (its self-test runs).
MANIFEST = {
    "shared": ("__init__", "assume", "borrow", "check", "demand", "formulas", "hashing", "linear", "project", "prove",
               "cover", "refine", "templates", "tree", "types"),
    "pyport": ("__init__", "check", "core", "declared", "evaluate", "front", "lang", "layout", "loose", "mapkeys", "project", "refute", "strict"),
    "index": ("__init__", "coretree", "features", "files", "query", "store", "validate"),
    "goport": ("__init__", "godump", "golower", "planted", "proposed", "rules"),
    "javaport": ("__init__", "jcover", "jlower", "jvm_run", "klower", "kmodel", "kmust", "ktdump", "planted", "proposed", "resolve", "rules"),
    "cport": ("__init__", "cdump", "clower", "planted", "proposed", "rules"),
}
READERS = {"gosrc/dump.go": "goport/gosrc/dump.go", "gosrc/types.go": "goport/gosrc/types.go",
           "gosrc/facts.go": "goport/gosrc/facts.go", "jvm/TreeDump.java": "javaport/jvm/TreeDump.java", "jvm/AttrDump.java": "javaport/jvm/AttrDump.java",       # sources that native.py
           "jvm/KtDump.java": "javaport/jvm/KtDump.java"}                                                     # has compiled on the user's machine
APP = ("__init__", "info", "source", "pyadapter", "languages", "indexio", "anttrun", "report", "selftest", "main", "native",
       "context", "gitio", "collide", "multi", "gobuild", "gomerge",
       "typed", "pytypes", "ktypes", "jtypes")
LEMMAS = ("Core.antt", "Eval.antt", "Floor.antt")          # antt/src: what a proof by AnTT is stated against
SAMPLE = ("sample.py", "expected.json")                    # cli/sample: the fixed sample of the self-test
RULES = ("index/coretree.py", "pyport/loose.py", "pyport/lang.py", "shared/tree.py", "shared/hashing.py")


def rules_hash(read):
    """The version of the lowering rules, as index/coretree.py's `rules()` computes it (the index's meta file
    carries the same number). read: a path inside the repository -> bytes."""
    h = hashlib.sha256(b"rattle-types/index/rules-1\0")
    for name in ("coretree.py", "../pyport/loose.py", "../pyport/lang.py", "../shared/tree.py", "../shared/hashing.py"):
        path = "index/" + name if not name.startswith("../") else name[3:]
        h.update(name.encode() + b"\0" + hashlib.sha256(read(path)).digest())
    return h.hexdigest()[:32]


def tool_hash(entries):
    """One hash of everything in the tool: [(name in the zipapp, bytes)]. Results of two runs are comparable only
    under the same tool hash."""
    h = hashlib.sha256(b"rattle-types/cli/tool-1\0")
    for name, data in sorted(entries):
        h.update(name.encode() + b"\0" + hashlib.sha256(data).digest())
    return h.hexdigest()[:32]


HERE = os.path.dirname(os.path.abspath(__file__))
_INFO = []


def source_entries(read_repo, read_cli):
    """[(name in the zipapp, bytes)] of everything but the build record. Used by the build and by a run from source."""
    out = []
    for package, names in MANIFEST.items():
        out += [(f"{package}/{n}.py", read_repo(f"{package}/{n}.py")) for n in names]
    out += [(f"app/{n}.py", read_cli(f"app/{n}.py")) for n in APP]
    out += [(f"app/data/antt/{n}", read_repo(f"antt/src/{n}")) for n in LEMMAS]
    out += [(f"app/data/readers/{n}", read_repo(p)) for n, p in READERS.items()]
    out += [(f"app/data/sample/{n}", read_cli(f"sample/{n}")) for n in SAMPLE]
    return out


def _disk(root):
    def read(path):
        with open(os.path.join(root, *path.split("/")), "rb") as f:
            return f.read().replace(b"\r\n", b"\n")        # a checkout with CRLF must give the same tool hash
    return read


def build_info():
    """What this tool is: version, tool hash, rules hash, the commit it was built from. From the record that the
    build wrote into the zipapp, or worked out from the files when run from a checkout (then `built` is false)."""
    if _INFO:
        return _INFO[0]
    try:
        from . import _built
        info = dict(_built.INFO, built=True)
    except ImportError:
        cli = os.path.dirname(HERE)
        repo = os.path.dirname(cli)
        entries = source_entries(_disk(repo), _disk(cli))
        by = dict(entries)
        info = {"name": NAME, "version": VERSION, "schema": SCHEMA, "tool_hash": tool_hash(entries),
                "rules_hash": rules_hash(lambda p: by[p]), "commit": None, "dirty": None, "dirty_files": [],
                "source": "run from a checkout, not built", "built": False, "pinned": True, "sample_sha256": None}
    info["python"] = ".".join(map(str, sys.version_info[:3]))
    info["platform"] = sys.platform
    _INFO.append(info)
    return info


def data(name):
    """The bytes of a data file of the tool: antt/NAME (the lemmas), readers/NAME or sample/NAME."""
    if build_info()["built"]:
        import importlib.resources
        return importlib.resources.files(__package__).joinpath("data", *name.split("/")).read_bytes()
    kind, _, rest = name.partition("/")
    cli = os.path.dirname(HERE)
    if kind == "readers":
        return _disk(os.path.dirname(cli))(READERS[rest])
    root = os.path.join(os.path.dirname(cli), "antt", "src") if kind == "antt" else os.path.join(cli, "sample")
    with open(os.path.join(root, rest), "rb") as f:
        return f.read().replace(b"\r\n", b"\n")


def seed_rules():
    """index/coretree.py's `rules()` opens its own source files beside `__file__`, which a zipapp does not have on
    disk. The build worked the number out from the same texts; it is put where `rules()` keeps it. (cli/NOTES.md
    proposes the patch that makes this unnecessary.)"""
    from index import coretree
    if build_info()["built"] and not coretree._RULES:
        coretree._RULES.append(build_info()["rules_hash"])
    return build_info()["rules_hash"]
