"""Answers kept by fingerprint: a function that is as before is not checked again, on this machine or on another.

The key is a hash of the tool itself, the language, and the function's lowered tree with its places counted from its own first line. The
tree holds all that the answer depends on: the types of its parameters, and of the results of what it calls. So a function that only moves
keeps its answer, and a new version of the tool starts afresh.

  local    RATTLE_TYPES_CACHE, or a folder of the user's own cache
  remote   RATTLE_TYPES_CACHE_URL (off unless it is set): GET URL/KEY, and PUT with RATTLE_TYPES_CACHE_TOKEN if that is set too. Only
           "all is well" is sent, with the hash: which kinds of operation stand on which lines of the function. No name, no text and no
           number of the code, and nothing at all about a function with a problem. But whoever can write there can say "checked": use a server that you trust.
"""
import hashlib
import json
import os
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import fields, is_dataclass

FORM = b"rattle-types/answers-1\0"
MOST = 4_000_000                                               # bytes of one remote answer


def user_folder():
    """Where this user's answers, and what --full fetches, are kept."""
    root = os.environ.get("XDG_CACHE_HOME") or (os.environ.get("LOCALAPPDATA") if os.name == "nt" else None) or os.path.join(os.path.expanduser("~"), ".cache")
    return os.environ.get("RATTLE_TYPES_CACHE") or os.path.join(root, "rattle-types")


def tool():
    """One hash of all the code that has a say in an answer."""
    h = hashlib.sha256(FORM)
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for folder in ("shared", "anyport", "app", os.path.join("cli", "app")):
        d = os.path.join(here, folder)
        for name in sorted(os.listdir(d)) if os.path.isdir(d) else ():
            if name.endswith(".py"):
                with open(os.path.join(d, name), "rb") as f:
                    h.update(name.encode() + b"\0" + hashlib.sha256(f.read()).digest())
    lemmas = os.path.join(here, "antt", "src")                  # and the rules that proofs may use, and which Rattle judges them
    for p in [*(os.path.join(lemmas, n) for n in (sorted(os.listdir(lemmas)) if os.path.isdir(lemmas) else ())), os.path.join(here, "tools", "rattle.json")]:
        if os.path.isfile(p):
            with open(p, "rb") as f:
                h.update(os.path.basename(p).encode() + b"\0" + hashlib.sha256(f.read()).digest())
    return h.digest()


def text(x, line, out):
    """Every field of a tree, written so that two trees have one text only if they are equal."""
    if is_dataclass(x) and not isinstance(x, type):
        out.append(type(x).__name__ + "(")
        for f in fields(x):
            v = getattr(x, f.name)
            if (type(x).__name__, f.name) in (("Function", "name"), ("Call", "fn")):
                v = str(v).split("@")[0]                       # without its file and line
            if f.name == "at":
                out.append(f"@{v[0] - line},{v[1]},{v[2] - line if len(v) > 2 and v[2] else 0},{v[3:]}" if v and v[0] else "@-")
            else:
                text(v, line, out)
            out.append(",")
        out.append(")")
    elif isinstance(x, (tuple, list)):
        out.append("[")
        for y in x:
            text(y, line, out)
            out.append(",")
        out.append("]")
    elif isinstance(x, (set, frozenset, dict)):
        out.append("{" + ",".join(sorted("".join(text(y, line, [])) for y in (x.items() if isinstance(x, dict) else x))) + "}")
    elif x is None or isinstance(x, (str, int, float, bytes, bool)):
        out.append(f"{type(x).__name__}:{x!r}")
    elif hasattr(x, "__dict__"):
        out.append(type(x).__name__)
        text(vars(x), line, out)
    else:
        raise TypeError(type(x).__name__)
    return out


class Cache:
    def __init__(self, folder=None, url=None, token=None, judge=""):
        self.folder, self.url, self.token = folder or user_folder(), (url or "").rstrip("/"), token
        self.base = hashlib.sha256(tool() + judge.encode()).digest()
        self.hits = self.remote = self.misses = 0
        self.down = None

    def key(self, language, tree):
        line = tree.at[0]
        return hashlib.sha256(self.base + language.encode() + b"\0" + "".join(text(tree, line, [])).encode("utf-8", "surrogatepass")).hexdigest()

    def path(self, key):
        return os.path.join(self.folder, key[:2], key[2:] + ".json")

    def get(self, key):
        try:
            with open(self.path(key), encoding="utf-8") as f:
                got = json.load(f)
            self.hits += 1
            return got
        except (OSError, ValueError):
            pass
        if self.url and self.down is None:
            try:
                with urllib.request.urlopen(f"{self.url}/{key}", timeout=5) as r:
                    data = r.read(MOST)
                got = json.loads(data)
                if type(got) is dict and got.get("key") == key and type(got.get("sites")) is list:
                    self.keep(key, got)
                    self.remote += 1
                    return got
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    self.down = f"HTTP {e.code}"
            except (OSError, ValueError) as e:
                self.down = str(e)
        self.misses += 1
        return None

    def keep(self, key, doc):
        p = self.path(key)
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p))
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(doc, f, separators=(",", ":"))
            os.replace(tmp, p)
        except OSError:
            pass                                               # a cache that cannot be written costs time, never an answer

    def put(self, key, doc):
        self.keep(key, doc)
        doc = bare(doc)
        if doc and self.url and self.token and self.down is None:
            q = urllib.request.Request(f"{self.url}/{key}", json.dumps(doc).encode(), {"Content-Type": "application/json", "Authorization": f"Bearer {self.token}"}, method="PUT")
            try:
                urllib.request.urlopen(q, timeout=5).close()
            except (OSError, ValueError) as e:
                self.down = str(e)

    def around(self, language, findings):
        """`findings`, asked only for what is not kept."""
        def ask(unit, tree):
            key, line = self.key(language, tree), tree.at[0]
            got = self.get(key)
            if got is None:
                now = findings(unit, tree)
                got = {"key": key, "too_large": now["too_large"], "sites": [{**{k: v for k, v in s.items() if k != "text"}, "line": s["line"] - line} for s in now["sites"]]}
                self.put(key, got)
            return {"too_large": got["too_large"], "sites": [{**s, "line": s["line"] + line} for s in got["sites"]]}
        return ask


def bare(doc):
    """What may leave the machine: an answer without a word of the code, or None where something is wrong in it, as that needs words."""
    if doc["too_large"] or any(s["status"] not in ("planned", "proved (local)", "no obligation") or s["moved_to_caller"] for s in doc["sites"]):
        return None
    return {"key": doc["key"], "too_large": False, "sites": [{**{k: s[k] for k in ("kind", "line", "col", "status", "moved_to_caller")}, "local": {}} for s in doc["sites"]]}


class Off:
    hits = remote = misses = 0
    down = None

    def around(self, language, findings):
        return findings


def warn(cache):
    if cache.down:
        sys.stderr.write(f"rattle-types: the remote cache did not answer ({cache.down}); everything was checked here\n")
