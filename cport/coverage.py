"""Coverage of the subset on real C that is already on this machine: what share of functions is lowered whole, and
why the others are refused. Nothing of a corpus is compiled to code or run: clang only parses it
(`-fsyntax-only`), and nothing is downloaded.

A function counts once, under the FIRST thing in it that the lowering refuses (it stops there), so a reason that
often comes second is under-counted. The ranking says what to add first, not how much each addition would gain.

Every lowered function also goes through the shared checker and the planner (the helper's opinion; AnTT is not
asked): a crash of either is counted, and so are the obligation sites by kind and by what the planner says.

A corpus written for another target is parsed for that target (`-target`), and the widths and the signedness of
char are then asked of clang for that target too (rules.platform).

    python3 -m cport.coverage [musl|zlib|zstd ...]      (default: all three)
"""
import collections
import json
import os
import sys
import time
from pathlib import Path

from shared import check as K, prove as P, tree as T
from .cdump import ParseError, TooBig, Unit
from .clower import lowered
from .proposed import Fits, Wrap
from .rules import SCRATCH, language, platform

ZIG = Path("/Volumes/StorSSD/rscode-build/zig/lib/libc")
CRATES = Path("/Volumes/StorSSD/rscode-build/cargo-home/registry/src/index.crates.io-1949cf8c6b5b557f")
MUSL = ZIG / "musl"
ZSTD = CRATES / "zstd-sys-2.2.0+zstd.1.6.0" / "zstd" / "lib"
ZLIB = CRATES / "freetype-sys-0.20.1" / "freetype2" / "src" / "gzip"

CORPORA = {
    "musl": {
        "what": "musl libc as bundled with Zig (src/, every directory but other architectures; Zig leaves out the files it has its own code for, such as most of string/), parsed for aarch64-linux-musl",
        "root": MUSL / "src",
        "skip": lambda p: any(part in ("x86_64", "i386", "arm", "mips", "mips64", "mipsn32", "powerpc", "powerpc64", "riscv32", "riscv64",
                                       "s390x", "x32", "m68k", "hexagon", "loongarch64", "sh", "or1k", "microblaze") for part in p.parts),
        "flags": ["-target", "aarch64-linux-musl", "-nostdinc", "-std=c99", "-D_XOPEN_SOURCE=700",
                  f"-I{MUSL / 'arch' / 'aarch64'}", f"-I{MUSL / 'arch' / 'generic'}", f"-I{MUSL / 'src' / 'include'}",
                  f"-I{MUSL / 'src' / 'internal'}", f"-I{ZIG / 'include' / 'aarch64-linux-musl'}", f"-I{ZIG / 'include' / 'generic-musl'}"],
    },
    "zlib": {
        "what": "zlib's inflate side as FreeType carries it (adler32, crc32, inffast, inflate, inftrees, zutil)",
        "root": ZLIB,
        "skip": lambda p: p.name == "ftgzip.c",
        "flags": [f"-I{ZLIB}", "-DZ_SOLO", "-DNO_GZIP"],
    },
    "zstd": {
        "what": "zstd 1.6.0 (lib/common, compress, decompress) from the zstd-sys crate's sources",
        "root": ZSTD,
        "skip": lambda p: p.parts[len(ZSTD.parts)] not in ("common", "compress", "decompress"),
        "flags": [f"-I{ZSTD}", f"-I{ZSTD / 'common'}"],
    },
}


def measure(name, limit=None):
    c = CORPORA[name]
    if not c["root"].is_dir():
        return {"corpus": name, "missing": str(c["root"])}
    files = sorted(p for p in c["root"].rglob("*.c") if not c["skip"](p))[:limit]
    work = SCRATCH / "coverage"
    work.mkdir(parents=True, exist_ok=True)
    stats, reasons, details, nodes = collections.Counter(), collections.Counter(), collections.defaultdict(collections.Counter), collections.Counter()
    examples, sites, lang = {}, collections.Counter(), language()
    t = time.time()
    for path in files:
        stats["files"] += 1
        try:
            unit = Unit(path, c["flags"], out=work / f"{name}-{os.getpid()}.json")
        except ParseError as e:
            stats["files clang does not parse with these flags"] += 1
            examples.setdefault("parse error", f"{path.name}: {str(e).splitlines()[0][:160]}")
            continue
        except TooBig:
            stats["files skipped: the AST is too large for the memory budget"] += 1
            continue
        for d in unit.functions:
            fname = d.get("name")
            stats["functions"] += 1
            try:
                f, why = lowered(unit, d)
            except Exception as e:                # never seen; counted, so that a crash cannot hide
                stats["lowering crashes"] += 1
                examples.setdefault("lowering crash", f"{path.relative_to(c['root'])}: {fname}: {type(e).__name__}: {e}"[:300])
                continue
            if f is None:
                reasons[why[0]] += 1
                if why[1]:
                    details[why[0]][why[1]] += 1
                examples.setdefault(why[0], f"{path.relative_to(c['root'])}: {fname}")
                continue
            stats["lowered"] += 1
            stats["lowered with structs as records (refused before)" if f.mode == "records" else "lowered the old way"] += 1
            n_sites = 0
            for n in T.walk(f.body):
                if isinstance(n, Fits):
                    nodes[f"Fits, {n.kind}"] += 1
                    n_sites += 1
                elif isinstance(n, Wrap):
                    nodes["Wrap"] += 1
                elif isinstance(n, T.Item):
                    nodes["index"] += 1
                    n_sites += 1
                elif isinstance(n, T.Op) and n.op in ("truncdiv", "truncmod"):
                    nodes["division"] += 1
                    n_sites += 1
                elif isinstance(n, T.NonNil):
                    nodes["NonNil"] += 1
                    n_sites += 1
                elif isinstance(n, (T.Record, T.Field, T.Ref)):
                    nodes[type(n).__name__] += 1
                elif isinstance(n, T.Call):
                    nodes["call"] += 1
            stats["lowered, with an obligation"] += bool(n_sites)
            try:
                run = K.check(f, lang)
                planner = P.Planner(run)
                stats["checked"] += 1
                stats["checked: too large for the checker's budget"] += bool(getattr(run, "too_large", False))
                for (kind, _), site in run.sites.items():
                    sites[f"{kind}: {planner.plan(site).status}"] += 1
            except Exception as e:
                stats["checker crashes"] += 1
                examples.setdefault("checker crash", f"{path.relative_to(c['root'])}: {fname}: {type(e).__name__}: {e}"[:300])
            arrays = [p for p in f.params if p[1] == "list"]
            stats["array parameters of lowered functions"] += len(arrays)
            stats["of those, with a declared length"] += sum(1 for g in f.given if isinstance(g[1], T.Prim))
    try:
        (work / f"{name}-{os.getpid()}.json").unlink()
    except OSError:
        pass
    n = stats["functions"]
    return {"corpus": name, "what": c["what"], "target": platform(tuple(x for i, f in enumerate(c["flags"]) if f == "-target" for x in c["flags"][i:i + 2]))["target"],
            "stats": dict(stats), "share lowered": round(stats["lowered"] / n, 4) if n else None,
            "refusals, by the first reason met": [(r, k, examples.get(r, "")) for r, k in reasons.most_common()],
            "details": {r: d.most_common(6) for r, d in details.items() if r in dict(reasons.most_common(12))},
            "nodes in lowered functions": dict(nodes), "obligation sites, by kind and the planner's opinion": dict(sorted(sites.items())),
            "first checker crash": examples.get("checker crash"), "first lowering crash": examples.get("lowering crash"), "first parse error": examples.get("parse error"),
            "seconds": round(time.time() - t, 1)}


def main():
    names = [a for a in sys.argv[1:] if not a.startswith("-")] or list(CORPORA)
    limit = next((int(a[8:]) for a in sys.argv[1:] if a.startswith("--limit=")), None)
    out = [measure(n, limit) for n in names]
    json.dump(out, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
