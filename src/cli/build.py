"""Build the tool as one file: a Python zipapp that needs Python 3.12 or later and nothing else.

    python3 -I cli/build.py [--out FILE] [--source worktree|REV] [--accept-hash-drift] [--repin] [--quiet]

    --out FILE            where the zipapp goes (default scratch/cli/dist/<name>.pyz; scratch/ is not in git)
    --source worktree     shared/, pyport/, index/ and antt/src as they are in the working tree (the default)
    --source REV          those four as they are in a commit (`git show REV:path`); cli/ always comes from the tree
    --accept-hash-drift   build although the fixed sample's hashes are not the pinned ones (see below)
    --repin               write cli/sample/expected.json from this source, and stop. Only after a change of the
                          hashing or the lowering that is meant, and then every index must be rebuilt too

What goes in is the explicit list of cli/app/info.py: the needed modules of shared/, pyport/ and index/, the
lemmas of antt/src as data, cli/app and the fixed sample.

**The same inputs give the same bytes.** Entries are sorted, stored without compression (deflate's bytes depend on
the zlib that a Python was built with), with the date 1980-01-01, fixed permissions and a fixed creator system;
texts are taken with LF line ends whatever the checkout has. `zipapp` adds the interpreter line. The build prints
the SHA-256 of the file.

**The pin.** cli/sample/expected.json holds the hashes of the fixed sample. Before the zipapp is written, the
sources that would go into it are run on the sample. If the hashes differ, the build stops: a tool whose hashes
moved finds nothing in an index built before, and nobody would see why. `--accept-hash-drift` builds anyway and
the tool then says `pinned: false` in `version` and in `self-test`.
"""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import zipapp
import zipfile

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from app import info                                           # noqa: E402  (the list of files, the hashes' definitions)

MAIN = b"import sys\n\nfrom app.main import main\n\nif __name__ == \"__main__\":\n    sys.exit(main())\n"
INTERPRETER = "/usr/bin/env python3"
SAMPLER = ("import json, sys\nsys.path.insert(0, sys.argv[1])\nfrom app import info, languages, selftest\n"
           "r = selftest.sample_result(info.data('sample/sample.py'), languages.ADAPTERS[0])\n"
           "sys.stdout.write(json.dumps({'functions': r, 'sample_sha256': selftest.digest(r)}))\n")


class BuildError(Exception):
    pass


def git(*args):
    p = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=REPO, capture_output=True)
    return p.returncode, p.stdout


def lf(data):
    return data.replace(b"\r\n", b"\n")


def readers(source):
    def tree(root):
        def read(path):
            with open(os.path.join(root, *path.split("/")), "rb") as f:
                return lf(f.read())
        return read

    def commit(path):
        code, out = git("show", f"{source}:./{path}")          # ./: from this folder, which is not the root of the repository
        if code != 0:
            raise BuildError(f"{source} has no file {path}")
        return lf(out)
    return (tree(REPO) if source == "worktree" else commit), tree(HERE)


def provenance(source):
    """(commit, the bundled files that are not as that commit has them)."""
    code, out = git("rev-parse", "HEAD" if source == "worktree" else source)
    commit = out.decode().strip() if code == 0 else None
    bundled = [f"{p}/{n}.py" for p, names in info.MANIFEST.items() for n in names] + [f"antt/src/{n}" for n in info.LEMMAS] + list(info.READERS.values())
    bundled = set() if source != "worktree" else set(bundled)
    bundled |= {f"cli/app/{n}.py" for n in info.APP} | {f"cli/sample/{n}" for n in info.SAMPLE}
    code, out = git("status", "--porcelain", "-z", "--untracked-files=all", "--", "shared", "pyport", "index", "antt", "goport", "javaport", "cport", "cli")
    _, inside = git("rev-parse", "--show-prefix")
    inside = inside.decode("utf-8", "replace").strip()
    changed = {e[3:].removeprefix(inside) for e in out.decode("utf-8", "replace").split("\0") if e} if code == 0 else set()
    return commit, (sorted(bundled & changed) if code == 0 else None)


def stage(entries, where):
    shutil.rmtree(where, ignore_errors=True)
    for name, data in entries:
        p = os.path.join(where, *name.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)


def sample_of(entries, scratch):
    """The fixed sample's result under exactly the sources that would be packed: run from a staging folder."""
    where = os.path.join(scratch, f"stage-{os.getpid()}")
    stage(entries + [("app/_built.py", b"INFO = {'staged': True}\n")], where)
    try:
        p = subprocess.run([sys.executable, "-I", "-c", SAMPLER, where], capture_output=True)
        if p.returncode != 0:
            raise BuildError("the sources do not run on the fixed sample:\n" + p.stderr.decode("utf-8", "replace")[-2000:])
        return json.loads(p.stdout)
    finally:
        shutil.rmtree(where, ignore_errors=True)


def archive(entries):
    """The bytes of the zip: sorted, stored, with nothing of this machine or this moment in them."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for name, data in sorted(entries):
            zi = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            zi.compress_type, zi.create_system, zi.external_attr = zipfile.ZIP_STORED, 3, 0o100644 << 16
            z.writestr(zi, data)
    return buf.getvalue()


def build(out=None, source="worktree", accept_drift=False, repin=False, fault=None, say=print):
    """Returns {"path", "sha256", "size", "info"}. fault="clock" is the tests' planted fault: the moment of the
    build goes into the record, as a careless build would do."""
    scratch = os.path.join(REPO, "scratch", "cli")
    out = out or os.path.join(scratch, "dist", info.NAME + ".pyz")
    read_repo, read_cli = readers(source)
    if repin and not os.path.exists(os.path.join(HERE, "sample", "expected.json")):
        with open(os.path.join(HERE, "sample", "expected.json"), "w", encoding="utf-8", newline="\n") as f:
            f.write("{}\n")
    entries = info.source_entries(read_repo, read_cli)
    by = dict(entries)
    os.makedirs(scratch, exist_ok=True)
    got = sample_of(entries, scratch)
    commit, dirty_files = provenance(source)
    if repin:
        pin = {"about": "The pinned result of cli/sample/sample.py: every platform and every build must compute it. Written by cli/build.py --repin.",
               "source": f"{source} at commit {commit}" + (f", with uncommitted changes in {len(dirty_files)} bundled file(s)" if dirty_files else ""),
               "tree_format": "trees-1", **got}
        with open(os.path.join(HERE, "sample", "expected.json"), "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(pin, indent=1, sort_keys=True, ensure_ascii=True) + "\n")
        say(f"pinned: {len(got['functions'])} functions, sample hash {got['sample_sha256']}")
        return {"pinned": got["sample_sha256"]}
    expected = json.loads(by["app/data/sample/expected.json"])
    pinned = got["functions"] == expected.get("functions") and got["sample_sha256"] == expected.get("sample_sha256")
    if not pinned:
        wrong = sorted(k for k in set(got["functions"]) | set(expected.get("functions", {})) if got["functions"].get(k) != expected.get("functions", {}).get(k))
        only_hashes = all({k: v for k, v in got["functions"].get(n, {}).items() if k == "sites"} == {k: v for k, v in expected.get("functions", {}).get(n, {}).items() if k == "sites"} for n in wrong)
        text = (f"the fixed sample does not give the pinned result under this source ({source}): {len(wrong)} of {len(got['functions'])} functions differ "
                f"({'their hashes only' if only_hashes else 'hashes or findings'}; first: {', '.join(wrong[:4])}). A tool built from it would not find its functions "
                f"in an index built before. Build from a commit (--source HEAD), or --accept-hash-drift, or --repin if the change is meant.")
        if not accept_drift:
            raise BuildError(text)
        say("WARNING: " + text)
    record = {"name": info.NAME, "version": info.VERSION, "schema": info.SCHEMA, "tool_hash": info.tool_hash(entries),
              "rules_hash": info.rules_hash(lambda p: by[p]), "commit": commit, "dirty": bool(dirty_files) if dirty_files is not None else None,
              "dirty_files": dirty_files or [],
              "source": ("the working tree" if source == "worktree" else f"commit {source} for shared/, pyport/, index/, antt/src") + "; cli/ from the working tree",
              "pinned": pinned, "sample_sha256": got["sample_sha256"]}
    if fault == "clock":
        import time
        record["built_at"] = time.time_ns()
    packed = entries + [("__main__.py", MAIN), ("app/_built.py", ("INFO = " + repr(record) + "\n").encode())]
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    zipapp.create_archive(io.BytesIO(archive(packed)), out, interpreter=INTERPRETER)
    with open(out, "rb") as f:
        data = f.read()
    result = {"path": out, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "info": record}
    p = subprocess.run([sys.executable, "-I", out, "self-test", "--json"], capture_output=True)
    if p.returncode != 0:
        os.remove(out)
        raise BuildError("the built tool fails its self-test, so it was removed:\n" + (p.stdout + p.stderr).decode("utf-8", "replace")[-3000:])
    say(f"{out}\n  size {len(data)} bytes, {len(packed)} files\n  sha256 {result['sha256']}\n  tool hash {record['tool_hash']}  rules hash {record['rules_hash']}"
        f"\n  commit {commit}  dirty: {record['dirty']} ({len(record['dirty_files'])} bundled file(s) differ from it)  pinned: {pinned}"
        f"\n  sample-hash: {got['sample_sha256']}\n  self-test: ok")
    return result


def main(argv):
    opt = lambda name: argv[argv.index(name) + 1] if name in argv else None
    try:
        build(opt("--out"), opt("--source") or "worktree", "--accept-hash-drift" in argv, "--repin" in argv,
              say=(lambda *a: None) if "--quiet" in argv else print)
    except BuildError as e:
        print(f"build failed: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    if "-h" in sys.argv or "--help" in sys.argv:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1:]))
