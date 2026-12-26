"""The table of languages on the front page, from one list of what is asked of every language. `--check` fails if the page is not up to date.

The first ten are shown by tests for every language (cli/tests_languages.py, anyport/real.py). The rest is what ordinary code is made of
besides, and is counted only where a reader for it exists and is tested.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT)]
from anyport.profiles import ALL                                 # noqa: E402

SHOWN = {"own types with conditions": 6, "division and rest as the language does them": 6, "items of lists": 6, "overflow": 6, "loops": 6, "calls: all below is covered": 6,
         "strict files": 6, "merges by function": 6, "answers kept by fingerprint": 6, "run by the language's own compiler": 6}
MORE = {"text": 5, "decimals": 5, "records or structs": 5, "maps": 5, "methods of objects": 5, "caught errors": 5, "functions as values": 5, "in the language's own build": 5}
HAS = {"ada": ('text', 'records or structs'),
       "c": ('records or structs', 'text'),
       "cpp": ('records or structs', 'text', 'methods of objects', 'caught errors', 'maps'),
       "csharp": ('records or structs', 'text', 'methods of objects', 'caught errors', 'maps'),
       "dart": ('records or structs', 'text', 'caught errors', 'maps'),
       "fortran": ('text',),
       "go": ('records or structs', 'text', 'methods of objects', "in the language's own build", 'maps'),
       "java": ('records or structs', 'text', 'methods of objects', 'caught errors', 'maps'),
       "javascript": ('records or structs', 'text', 'methods of objects', 'caught errors', 'maps'),
       "julia": ('records or structs', 'text', 'maps'),
       "kotlin": ('records or structs', 'text', 'methods of objects', 'caught errors', 'maps'),
       "lua": ('text', 'records or structs'),
       "matlab": ('text',),
       "objc": ('text', 'records or structs'),
       "pascal": ('text', 'records or structs'),
       "perl": ('text',),
       "php": ('records or structs', 'text', 'methods of objects', 'caught errors', 'maps'),
       "powershell": ('text', 'maps'),
       "python": ('records or structs', 'text', 'maps', 'methods of objects', 'functions as values', 'caught errors'),
       "r": ('text',),
       "ruby": ('text', 'records or structs', 'caught errors', 'maps'),
       "rust": ('records or structs', 'text', 'methods of objects', 'maps'),
       "scala": ('records or structs', 'text', 'maps'),
       "shell": ('text',),
       "sql": ('text',),
       "swift": ('records or structs', 'text', 'methods of objects', 'maps'),
       "typescript": ('records or structs', 'text', 'methods of objects', 'caught errors', 'maps'),
       "zig": ('records or structs', 'text')}
ORDER = "javascript python java php csharp typescript cpp ruby c swift go r shell kotlin scala powershell dart objc rust sql matlab perl fortran pascal lua cobol julia zig ada".split()
START, END = "<!-- languages: written by src/anyport/progress.py -->", "<!-- end -->"


def percent(p):
    return sum(SHOWN.values()) + sum(MORE[x] for x in HAS.get(p.name, ()))


def table():
    by = {p.name: p for p in ALL}
    assert sorted(by) == sorted(ORDER) and sum(SHOWN.values()) + sum(MORE.values()) == 100
    # neural networks: a "language" that is written to and not read. Of the ten above, what holds for it
    neural = sum(SHOWN[x] for x in ("own types with conditions", "division and rest as the language does them", "overflow", "loops", "calls: all below is covered",
                                    "answers kept by fingerprint", "run by the language's own compiler"))
    lines = [f"{i}. [{by[n].title}](lang/{n}/README.md) {percent(by[n])}%" for i, n in enumerate(ORDER, 1)]
    return START + "\n" + "\n".join([*lines, f"{len(lines) + 1}. [Neural networks](lang/neural/README.md) {neural}%"]) + "\n" + END


def main(argv):
    page = ROOT.parent / "README.md"
    s = page.read_text(encoding="utf-8")
    new = s[:s.index(START)] + table() + s[s.index(END) + len(END):]
    missing = [n for n in ORDER if not (ROOT.parent / "lang" / n / "README.md").is_file()]
    if missing:
        print("no page for", ", ".join(missing))
        return 1
    if "--check" in argv:
        print("up to date" if s == new else "README.md is not what progress.py writes")
        return s != new
    page.write_text(new, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
