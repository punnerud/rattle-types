"""Runs Go: builds gosrc/dump.go once, runs it, and builds the harness's binaries. Everything that Go writes goes
under scratch/goport or /Volumes/StorSSD/cache/go; nothing is fetched (GOPROXY=off, GOTOOLCHAIN=local).

Every Go process runs at low priority (taskpolicy -b on a Mac), with GOMAXPROCS=2 and one build job at a time.
"""
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCRATCH = ROOT / "scratch" / "goport"
GOROOT = Path(os.environ.get("GOPORT_GOROOT", "/Volumes/StorSSD/tools/go/go1.27.5"))
GO = GOROOT / "bin" / "go"
CACHE = Path(os.environ.get("GOPORT_GOCACHE", "/Volumes/StorSSD/cache/go"))
BIN = SCRATCH / "bin"
LOW = ["/usr/sbin/taskpolicy", "-b"] if os.path.exists("/usr/sbin/taskpolicy") else []


def env():
    tmp = SCRATCH / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    keep = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "LC_ALL")}
    return {**keep, "HOME": str(SCRATCH / "home"), "GOROOT": str(GOROOT), "GOCACHE": str(CACHE / "build"), "GOPATH": str(CACHE / "path"),
            "GOTOOLCHAIN": "local", "GOFLAGS": "-mod=mod", "GOPROXY": "off", "GOMAXPROCS": "2", "GOTMPDIR": str(tmp),
            "TMPDIR": str(tmp), "GO111MODULE": "off", "CGO_ENABLED": "0", "GOTELEMETRY": "off", "GOENV": "off"}


def build(sources, out):
    """go build of these files as one command, unless `out` was built from the same text before."""
    sources = [Path(s) for s in sources]
    digest = hashlib.sha256(b"\0".join(s.read_bytes() for s in sources)).hexdigest()
    stamp = out.with_suffix(".stamp")
    if out.exists() and stamp.exists() and stamp.read_text() == digest:
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    (SCRATCH / "home").mkdir(parents=True, exist_ok=True)
    p = subprocess.run([*LOW, str(GO), "build", "-p", "1", "-o", str(out), *map(str, sources)], capture_output=True, text=True,
                       env=env(), cwd=str(sources[0].parent))
    if p.returncode != 0:
        raise RuntimeError("go build: " + (p.stdout + p.stderr)[-4000:])
    stamp.write_text(digest)
    return out


def dumper():
    return build([HERE / "gosrc" / "dump.go", HERE / "gosrc" / "types.go", HERE / "gosrc" / "facts.go"], BIN / "dump")


def run_dump(args, lines=False):
    p = subprocess.run([*LOW, str(dumper()), "-goroot", str(GOROOT), *map(str, args)], capture_output=True, env=env())
    if p.returncode != 0:
        raise RuntimeError("dump: " + p.stderr.decode("utf-8", "replace")[-4000:])
    text = p.stdout.decode("utf-8")
    return [json.loads(l) for l in text.splitlines() if l] if lines else json.loads(text)


def dump_files(paths):
    """One package of these files: {"header", "path", "errors", "types", "funcs"}."""
    return run_dump(["files", *paths])


def dump_in(path, others):
    """dump_files for one file, with the other files of its package read around it."""
    return run_dump(["in", path, *others])


def facts(roots):
    """What each version of a code base declares and reads (gosrc/facts.go)."""
    return run_dump(["facts", *roots], lines=True)


def packs(root, paths):
    return run_dump(["packs", root, *paths], lines=True)


def dump_list():
    """(header, [{"pkg", "funcs": [[file, line, name, receiver, has a body]]}]) of the standard library."""
    got = run_dump(["list"], lines=True)
    return got[0]["header"], got[1:]


def dump_pick(picks, work):
    """(header, [package record]) of the picked declarations: {import path: ["file.go:line", ..]}."""
    work.mkdir(parents=True, exist_ok=True)
    f = work / "picks.json"
    f.write_text(json.dumps(picks))
    got = run_dump(["pick", f], lines=True)
    return got[0]["header"], got[1:]


def clean(folder):
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    return folder
