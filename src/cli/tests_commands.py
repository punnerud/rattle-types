"""The command `rattle-types` from the outside, in a made-up repository: init, strict files, plain git merge, claims from two worktrees, pull
requests that overlap, and a cache that two machines share. Needs the parsers and git; GitHub and the shared cache are played by a server here.

    python3 cli/tests_commands.py
"""
import http.server
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
bad = 0
SHOP = '''# rattle: (total: Money, seats: Seats) -> int
def each(total, seats):
    return total // seats


# rattle: (total: Money) -> Money
def half(total):
    return total // 2
'''


def ok(what, yes, more=""):
    global bad
    bad += not yes
    print(f"{'ok  ' if yes else 'FAIL'}  {what}" + ("" if yes else f"\n      {str(more)[-900:]}"), flush=True)


class Repo:
    def __init__(self, folder, env=()):
        self.at = str(folder)
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith(("RATTLE_", "GITHUB_", "RTCHECK"))}, "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1",
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull, **dict(env)}

    def run(self, *a, env=()):
        r = subprocess.run(a, cwd=self.at, env={**self.env, **dict(env)}, capture_output=True, text=True, encoding="utf-8", timeout=300)
        return r.returncode, r.stdout + r.stderr

    def git(self, *a):
        code, out = self.run("git", *a)
        assert code == 0, (a, out)
        return out.strip()

    def tool(self, *a, env=()):
        return self.run(sys.executable, "-m", "rattle_types", *a, env=env)

    def write(self, path, text):
        p = Path(self.at, path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")

    def branch(self, name, text, path="shop.py"):
        self.git("checkout", "-q", "-b", name, "main")
        self.write(path, text)
        self.git("add", "-A")
        self.git("commit", "-qm", name)
        self.git("checkout", "-q", "main")


def new(name):
    return f"\n\n# rattle: (total: Money) -> Money\ndef {name}(total):\n    return total // 3\n"


class Server(http.server.ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.kept, self.pulls, self.asked = {}, [], []
        threading.Thread(target=self.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server_port}"


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def answer(self, code, data=b""):
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        s = self.server
        s.asked.append(self.path)
        if "/pulls?" in self.path:
            return self.answer(200, json.dumps(s.pulls).encode())
        self.answer(*((200, s.kept[self.path]) if self.path in s.kept else (404,)))

    def do_PUT(self):
        data = self.rfile.read(int(self.headers["Content-Length"]))
        if self.headers.get("Authorization") != "Bearer key":
            return self.answer(403)
        self.server.kept[self.path] = data
        self.answer(200)


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        d, server = Path(d), Server()
        (d / "a").mkdir()
        r = Repo(d / "a", {"RATTLE_TYPES_CACHE": str(d / "cache")})
        r.git("init", "-q", "-b", "main")
        r.write("shop.py", SHOP)
        r.git("add", "-A")
        r.git("commit", "-qm", "start")

        code, out = r.tool("init")
        ok("init writes the types, the workflow and the merge line", code == 0 and all(Path(r.at, x).is_file() for x in ("rattle.types", ".github/workflows/rattle-types.yml")) and "*.py merge=rattle" in Path(r.at, ".gitattributes").read_text(), out)

        say = (sys.executable, "-c", "import sys; print('built', sys.argv[1]); sys.exit(7)", "--json")
        code, out = r.tool("run", "--", *say)
        ok("run: when the check says nothing, the command runs, with its own options and status", code == 7 and "built --json" in out, out)
        r.write("broken.py", "# rattle: (a: int, b: int) -> int\ndef q(a, b):\n    return a // b\n")
        code, out = r.tool("run", "--", *say)
        ok("run: with a problem, the command does not run", code == 1 and "built --json" not in out and "not run" in out, out)
        Path(r.at, "broken.py").unlink()
        ok("run: without a command it is a mistake", r.tool("run")[0] == 2)
        kept = Path(r.at, "rattle.types").read_text()
        code, again = r.tool("init")
        ok("init a second time changes nothing", code == 0 and Path(r.at, "rattle.types").read_text() == kept and Path(r.at, ".gitattributes").read_text().count("*.py") == 1, again)
        code, out = r.tool()
        ok("the project is right as it stands", code == 0, out)
        r.git("add", "-A")
        r.git("commit", "-qm", "init")
        code, out = r.run(sys.executable, "-c", f"import sys; sys.path[:0] = [{str(ROOT)!r}]; import rattle_types; sys.argv = ['x', 'self-test']; sys.exit(rattle_types.main())")
        ok("the older commands are there too", code == 0, out)

        # strict
        r.write("more.py", "from shop import each\n\n\ndef page(n):\n    return each(100, n)\n")
        code, out = r.tool()
        ok("code without a line that calls one: a warning", code == 0 and "warning" in out, out)
        r.write("other.py", "def each(a, b):\n    return a\n\n\ndef f(n, book):\n    return each(1, n), book.half(n), book.each(1, n)\n")
        code, out = r.tool()
        ok("another function of the same name, and a method of an object, are not ours", code == 0 and "other.py" not in out, out)
        os.remove(Path(r.at, "other.py"))
        r.write("rattle.types", kept + "strict more.py\n")
        code, out = r.tool()
        ok("the same in a strict file: an error", code == 1 and "strict" in out, out)
        r.write("rattle.types", kept)
        os.remove(Path(r.at, "more.py"))

        # types written in the files themselves, with no rattle.types at all
        (d / "bare").mkdir()
        lone = Repo(d / "bare", {"RATTLE_TYPES_CACHE": str(d / "cache")})
        for name, c in (("a.py", "#"), ("a.js", "//"), ("a.go", "//")):
            body = {"a.py": "def f(total, seats):\n    return total // seats\n", "a.js": "function f(total, seats) {\n  return Math.trunc(total / seats);\n}\n",
                    "a.go": "package a\n\nfunc f(total, seats int) int {\n\treturn total / seats\n}\n"}[name]
            top, rest = ("package a\n\n", body.split("\n\n", 1)[1]) if name == "a.go" else ("", body)
            ints = "0 <= self <= 1000" if name == "a.js" else "int"
            said = {"in the line": f"{c} rattle: (total: {ints}, seats: 1 <= self <= 500) -> int\n", "in the file": f"{c} rattle:type Seats = 1 <= self <= 500\n\n{c} rattle: (total: {ints}, seats: Seats) -> int\n"}
            for how, line in said.items():
                lone.write(name, top + line + rest)
                code, out = lone.tool()
                ok(f"{name}: a type written {how}", code == 0, out)
            lone.write(name, top + f"{c} rattle: (total: {ints}, seats: 0 <= self <= 500) -> int\n" + rest)
            code, out = lone.tool()
            ok(f"{name}: and one that lets 0 through is stopped", code == 1 and "divisor" in out, out)
            os.remove(Path(lone.at, name))

        # `else if` chains: one of these crashed the check
        chains = {"a.py": "# rattle: (a: int) -> int\ndef f(a):\n    if a > 1:\n        return 1\n    elif a < 0:\n        return 2\n    else:\n        return 3\n",
                  "a.js": "// rattle: (a: int) -> int\nfunction f(a) {\n    if (a > 1) {\n        return 1;\n    } else if (a < 0) {\n        return 2;\n    }\n    return 3;\n}\n",
                  "a.rb": "# rattle: (a: int) -> int\ndef f(a)\n  if a > 1\n    1\n  elsif a < 0\n    2\n  else\n    3\n  end\nend\n",
                  "a.sh": "# rattle: (a: int) -> int\nf() {\n  if (( $1 > 1 )); then\n    echo 1\n  elif (( $1 < 0 )); then\n    echo 2\n  else\n    echo 3\n  fi\n}\n"}
        for name, code_ in chains.items():
            lone.write(name, code_)
            code, out = lone.tool()
            ok(f"{name}: an if with another if after else is read", "Traceback" not in out and code in (0, 1) and (code == 0 or name == "a.sh"), out)
            os.remove(Path(lone.at, name))

        # weak: what cannot be read is a warning, said aloud; what can be read is checked as ever
        (d / "soft").mkdir()
        soft = Repo(d / "soft", {"RATTLE_TYPES_CACHE": str(d / "cache")})
        hard = "def f(total: int, seats: int):\n    print(f'{total}')\n    return total // seats\n"
        line = "# rattle: (total: int, seats: 1 <= self <= 500) -> int\n"
        soft.write("a.py", line + hard)
        code, out = soft.tool()
        ok("weak: without the mark it stops", code == 1, out)
        soft.write("a.py", "# rattle:weak\n" + line + hard)
        code, out = soft.tool()
        ok("weak: with it there is a warning that says so", code == 0 and "NOT checked" in out and "0 of 1" in out, out)
        soft.write("a.py", "# rattle:weak\n# rattle: (total: int, seats: int) -> int\ndef f(total, seats):\n    return total // seats\n")
        code, out = soft.tool()
        ok("weak: what can be read is still checked", code == 1 and "divisor" in out, out)
        soft.write("a.py", "# rattle:weak\n" + line + hard + "\n# rattle: (seats: 1 <= self <= 500) -> int\ndef g(seats):\n    return f(1, seats)\n")
        code, out = soft.tool()
        ok("weak: a fully covered function may not call a weak one", code == 1 and "only another weak" in out, out)
        soft.write("a.py", "# rattle:weak\n" + line + hard)
        soft.write("rattle.types", "strict a.py\n")
        code, out = soft.tool()
        ok("weak: not in a strict file", code == 1, out)

        # everyday forms: values put into a text are still checked, short functions are read, and `self` needs no type
        (d / "every").mkdir()
        every = Repo(d / "every", {"RATTLE_TYPES_CACHE": str(d / "cache")})
        n = "0 <= self <= 9"
        for name, code in (
                ("a.py", '# rattle: (n: int, d: D) -> text\ndef f(n, d):\n    return f"x {n // d}"\n'),
                ("a.js", "// rattle: (n: N, d: D) -> text\nfunction f(n, d) {\n  return `x ${Math.trunc(n / d)}`;\n}\n"),
                ("b.js", "// rattle: (n: N, d: D) -> int\nconst f = (n, d) => Math.trunc(n / d);\n"),
                ("a.ts", '// rattle: (n: N, d: D) -> text\nfunction f(n: number, d: number): string {\n  return "x " + Math.trunc(n / d);\n}\n'),
                ("A.cs", 'class A {\n    // rattle: (n: N, d: D) -> text\n    static string F(int n, int d) {\n        return $"x {n / d}";\n    }\n}\n'),
                ("B.cs", "class A {\n    // rattle: (n: N, d: D) -> int\n    static int F(int n, int d) => n / d;\n}\n"),
                ("A.java", 'class A {\n    // rattle: (n: N, d: D) -> text\n    static String f(int n, int d) {\n        return "x " + n / d;\n    }\n}\n'),
                ("a.kt", '// rattle: (n: N, d: D) -> text\nfun f(n: Int, d: Int): String {\n    return "x ${n / d} $n"\n}\n'),
                ("a.scala", 'object A {\n  // rattle: (n: N, d: D) -> text\n  def f(n: Int, d: Int): String = s"x ${n / d}"\n}\n'),
                ("a.swift", '// rattle: (n: N, d: D) -> text\nfunc f(n: Int, d: Int) -> String {\n    return "x \\(n / d)"\n}\n'),
                ("a.dart", '// rattle: (n: N, d: D) -> text\nString f(int n, int d) {\n  return "x ${n ~/ d}";\n}\n'),
                ("a.rb", '# rattle: (n: int, d: D) -> text\ndef f(n, d)\n  "x #{n / d}"\nend\n'),
                ("a.jl", '# rattle: (n: N, d: D) -> text\nfunction f(n::Int, d::Int)\n    return "x $(n ÷ d)"\nend\n'),
                ("m.py", "class A:\n    # rattle: (self, n: int, d: D) -> int\n    def f(self, n, d):\n        return n // d\n")):
            seen = []
            for low in ("1", "0"):
                every.write(name, code.replace("D)", f"{low} <= self <= 9)").replace("n: N", f"n: {n}"))
                seen.append(every.tool())
            ok(f"{name}: the everyday form passes, and is stopped where 0 gets in", seen[0][0] == 0 and seen[1][0] == 1 and "divisor" in seen[1][1], seen)
            os.remove(Path(every.at, name))

        # MySQL and SQLite files merge by function, like any other
        for kind, one in (("mysql", "-- rattle: (a: int, b: 1 <= self <= 9) -> int\ncreate function {n}(a int, b int) returns int deterministic return a div b + {k};\n"),
                          ("sqlite", "-- rattle: (a: 0 <= self <= 9, b: 1 <= self <= 9) -> int\n-- name: {n}\nselect :a / :b + {k};\n")):
            (d / kind).mkdir()
            q = Repo(d / kind, {"RATTLE_TYPES_CACHE": str(d / "cache")})
            base = [one.format(n="f", k=1), one.format(n="g", k=2)]
            q.git("init", "-q", "-b", "main")
            q.write("q.sql", "\n".join(base))
            q.git("add", "-A"), q.git("commit", "-qm", "base")
            for branch, at, k in (("one", 0, 3), ("two", 1, 4), ("three", 0, 5)):
                q.git("checkout", "-qb", branch, "main")
                changed = list(base)
                changed[at] = one.format(n="fg"[at], k=k)
                q.write("q.sql", "\n".join(changed))
                q.git("commit", "-qam", branch)
            a_, b_ = q.tool("merge-check", "one", "two"), q.tool("merge-check", "one", "three")
            ok(f"{kind}: two functions merge, and one changed twice is stopped", a_[0] == 0 and b_[0] == 1, (a_, b_))

        # merges
        r.git("config", "merge.rattle.driver", f"{shlex.quote(Path(sys.executable).as_posix())} -m rattle_types merge-file %O %A %B %P")
        r.branch("one", SHOP + new("third"))
        r.branch("two", SHOP + new("part"))
        r.branch("same1", SHOP.replace("total // 2", "total // 4"))
        r.branch("same2", SHOP.replace("total // 2", "total // 5"))
        r.branch("narrow", SHOP.replace("(total: Money) -> Money\ndef half", "(total: Percent) -> Money\ndef half"))
        r.branch("user", SHOP + "\n\n# rattle: (total: Money) -> Money\ndef quarter(total):\n    return half(half(total))\n")
        for a, b, want in (("one", "two", 0), ("same1", "one", 0), ("same1", "same2", 1), ("narrow", "user", 1), ("narrow", "one", 0)):
            code, out = r.tool("merge-check", a, b)
            ok(f"merge-check {a} {b}: {'stops' if want else 'goes through'}", code == want, out)
        r.branch("broken", SHOP.replace("(total: Money) -> Money\ndef half", "(total: Money) -> Percent\ndef half"))
        code, out = r.tool("merge-check", "one", "broken")
        ok("merge-check: a branch that is broken by itself is not called ok", code == 1 and "broken by itself" in out and "ok:" not in out, out)
        r.git("checkout", "-q", "-b", "nowhere", "same1")
        kept_driver = r.run("git", "config", "merge.rattle.driver")[1].strip()
        r.tool("init")
        line = r.run("git", "config", "merge.rattle.driver")[1].strip().replace("rattle-types", "rattle-types-that-is-not-there")
        r.git("config", "merge.rattle.driver", line)
        code, out = r.run("git", "merge", "--no-edit", "same2")
        ok("where git does not find the command it marks the conflict itself", code != 0 and "<<<<<<<" in Path(r.at, "shop.py").read_text(), out)
        r.git("merge", "--abort")
        r.git("config", "merge.rattle.driver", kept_driver)
        r.git("checkout", "-q", "-b", "all", "one")
        code, out = r.run("git", "merge", "--no-edit", "two")
        text = Path(r.at, "shop.py").read_text()
        ok("plain git merge puts both new functions in", code == 0 and "def third" in text and "def part" in text and "<<<" not in text, out + text)
        r.git("checkout", "-q", "-b", "none", "same1")
        code, out = r.run("git", "merge", "--no-edit", "same2")
        ok("plain git merge stops where both changed one function", code != 0 and "<<<<<<<" in Path(r.at, "shop.py").read_text(), out)
        r.git("merge", "--abort")
        r.git("checkout", "-q", "main")

        # claims
        r.git("worktree", "add", "-q", str(d / "b"), "-b", "agent-2")
        w = Repo(d / "b", {"RATTLE_TYPES_CACHE": str(d / "cache")})
        code, out = r.tool("claim", "shop.py::each", "--as", "agent-1", "--note", "rounding")
        ok("a claim", code == 0, out)
        code, out = w.tool("claim", "shop.py::each", "--as", "agent-2")
        ok("nobody else gets it, from another worktree either", code == 1 and "agent-1" in out, out)
        code, out = w.tool("claim", "shop.py::half", "--as", "agent-2")
        ok("another function of the same file is free", code == 0, out)
        code, out = w.tool("claims", "--json")
        ok("claims lists both", code == 0 and [c["who"] for c in json.loads(out)] == ["agent-1", "agent-2"], out)
        if os.name != "nt":
            os.symlink(w.at, d / "link")
            code, out = w.tool("claim", str(d / "link" / "shop.py") + "::each", "--as", "agent-3")
            ok("the same function by another spelling of the folder", code == 1 and "agent-1" in out, out)
        code, out = w.tool("claim", str(Path(r.at, "shop.py")) + "::half", "--as", "agent-3")
        ok("a file of another worktree is not claimed under another name", code == 2 and "not in this worktree" in out, out)
        code, out = w.tool("claim", "shop.py::half:3-4", "--as", "agent-3")
        ok("a part of a function is not claimed", code == 2 and "part of a function" in out, out)
        code, out = w.tool("claim", "shop.py::coming", "--as", "agent-2")
        ok("a function that is not there yet is held, and it is said", code == 0 and "no coming in" in out, out)
        w.tool("release", "shop.py::coming", "--as", "agent-2")
        r.tool("release", "shop.py::each", "--as", "agent-1")
        code, out = w.tool("claim", "shop.py::each", "--as", "agent-2")
        ok("free again after release", code == 0, out)
        many = [subprocess.Popen([sys.executable, "-m", "rattle_types", "claim", "rattle.types", "--as", f"a{i}"], cwd=r.at, env=r.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for i in range(6)]
        ok("six at the same moment: one gets it", sorted(p.wait() for p in many) == [0, 1, 1, 1, 1, 1], [p.returncode for p in many])

        # pull requests
        r.git("init", "-q", "--bare", str(d / "hub"))
        r.git("remote", "add", "origin", str(d / "hub"))
        r.git("push", "-q", "origin", "main", *(f"{b}:refs/pull/{n}/head" for n, b in enumerate(("same1", "one", "same2", "two", "narrow", "user"), 1)))
        server.pulls = [{"number": n, "draft": False} for n in range(1, 7)]
        for n, want, word in ((1, 0, "main"), (2, 0, "#1"), (3, 1, "STOP: with #1"), (4, 0, "#2"), (5, 1, "STOP: with #1"), (6, 1, "STOP: with #5")):
            (d / "event.json").write_text(json.dumps({"pull_request": {"number": n, "base": {"ref": "main"}}}))
            code, out = r.tool("prs", env={"GITHUB_EVENT_PATH": str(d / "event.json"), "GITHUB_API_URL": server.url, "GITHUB_REPOSITORY": "a/b", "GITHUB_TOKEN": "x"})
            ok(f"pull request #{n} {'stops' if want else 'goes through'}", code == want and word in out, out)

        # the shared cache
        far = {"RATTLE_TYPES_CACHE_URL": server.url + "/c"}
        r.tool("check", ".", env={**far, "RATTLE_TYPES_CACHE_TOKEN": "key", "RATTLE_TYPES_CACHE": str(d / "m1")})
        ok("the first machine gives its answers", len(server.kept) == 2, server.kept)
        ok("nothing of the code is sent: no name of a function, a file or a type", not re.search(rb"each|half|shop|Money|Seats|seats", b"".join(server.kept.values())), server.kept)
        server.asked.clear()
        code, out = r.tool("check", ".", env={**far, "RATTLE_TYPES_CACHE": str(d / "m2")})
        ok("the second machine takes them", code == 0 and len(server.asked) == 2 and sum(len(x) for *_, x in os.walk(d / "m2")) == 2, (server.asked, out))
        code, out = r.tool("check", ".", env={"RATTLE_TYPES_CACHE_URL": "http://127.0.0.1:9/c", "RATTLE_TYPES_CACHE": str(d / "m3")})
        ok("a server that is down costs an answer nothing", code == 0, out)
        r.git("worktree", "remove", "--force", str(d / "b"))
    print(f"{bad} failure(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
