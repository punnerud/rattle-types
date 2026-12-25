"""Versions of a repository as states, read through git without touching the working tree.

A commit is read with `git ls-tree -r` and `git cat-file --batch`; the staged version with `git ls-files -s`; the
working tree is the staged list with the files that differ on disk read from disk. A merge is made in memory: a file
that only one side changed is that side's, and a file that both changed goes through `git merge-file -p` on three
temporary files below the cache folder. Nothing is checked out, no ref and no index entry is written.

git is called by argument list, never through a shell. Paths are git's: forward slashes, relative to the top.
"""
import os
import shutil

from . import languages, source
from .context import State
from .source import UsageError

CLAIMS = ".rtcheck/claims"


def text(b):
    return b.decode("utf-8", "surrogateescape")


class Repo:
    def __init__(self, cwd=None):
        self.git = source.Git(cwd)
        code, out, err = self.git.run("rev-parse", "--show-toplevel")
        if code != 0:
            raise UsageError(f"this command needs a git repository: {err or 'git gave no answer'}")
        self.top = text(out).rstrip("\r\n")
        self.git.cwd = self.top                              # every path below is relative to the top

    def ok(self, *args, stdin=None):
        code, out, err = self.git.run(*args, stdin=stdin)
        if code != 0:
            raise UsageError(f"git {' '.join(args[:3])} failed: {err or code}")
        return out

    def commit(self, rev):
        """The full hash of a commit, or a usage error that names the revision."""
        code, out, err = self.git.run("rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
        if code != 0:
            raise UsageError(f"{rev!r} is not a commit of this repository")
        return text(out).strip()

    def head(self):
        code, out, _ = self.git.run("rev-parse", "--verify", "--quiet", "HEAD^{commit}")
        return text(out).strip() if code == 0 else None

    def merge_base(self, a, b):
        code, out, _ = self.git.run("merge-base", a, b)
        if code != 0 or not out.strip():
            raise UsageError(f"{a[:12]} and {b[:12]} have no common ancestor")
        return text(out).split()[0]

    def is_ancestor(self, a, b):
        """True, False, or None if a is not a commit of this repository."""
        if self.git.run("cat-file", "-e", f"{a}^{{commit}}")[0] != 0:
            return None
        return self.git.run("merge-base", "--is-ancestor", a, b)[0] == 0

    def config(self, name):
        code, out, _ = self.git.run("config", "--get", name)
        return text(out).strip() if code == 0 and out.strip() else None

    # ---- lists of files
    def tree(self, rev, below=None):
        """{path: blob hash} of the files of a commit (all of them; `python` picks)."""
        out = self.ok("ls-tree", "-r", "-z", rev, *(["--", below] if below else []))
        got = {}
        for entry in text(out).split("\0"):
            if entry:
                meta, _, path = entry.partition("\t")
                mode, kind, sha = meta.split()
                if kind == "blob":
                    got[path] = sha
        return got

    def staged(self):
        out = self.ok("ls-files", "-s", "-z")
        got = {}
        for entry in text(out).split("\0"):
            if entry:
                meta, _, path = entry.partition("\t")
                mode, sha, stage = meta.split()
                if stage == "0":
                    got[path] = sha
        return got

    def blobs(self, shas):
        """{blob hash: bytes}, in one call of git."""
        shas = sorted(set(shas))
        if not shas:
            return {}
        out = self.ok("cat-file", "--batch", stdin=("\n".join(shas) + "\n").encode())
        got, i = {}, 0
        for sha in shas:
            j = out.index(b"\n", i)
            head = out[i:j].split()
            if len(head) != 3:
                raise UsageError(f"git has no object {sha}")
            size = int(head[2])
            got[sha] = out[j + 1:j + 1 + size]
            i = j + 1 + size + 1
        return got

    # ---- states
    def state_of(self, label, blobs, cache, disk=()):
        """A state from {path: blob hash}; `disk`: {path: bytes} for the files that are not in git's store."""
        disk = dict(disk)
        blobs = {p: s for p, s in blobs.items() if python(p)}

        def fetch(paths):
            got = self.blobs(blobs[p] for p in paths if p not in disk)
            return {p: disk[p] if p in disk else got[blobs[p]] for p in paths}
        return State(label, blobs, fetch, cache)

    def at(self, rev, cache):
        sha = self.commit(rev)
        return self.state_of(f"commit {sha[:12]}", self.tree(sha), cache)

    def index(self, cache):
        return self.state_of("the staged version", self.staged(), cache)

    def worktree(self, cache):
        """The working tree: what is staged, with the tracked files that differ on disk and the untracked files that
        git does not ignore read from disk (in blob form: source.blob_form's rule for CR LF)."""
        blobs, disk = self.staged(), {}
        changed = [e for e in text(self.ok("diff", "--name-status", "-z", "--no-renames")).split("\0")]
        i = 0
        while i + 1 < len(changed) and changed[i]:
            st, path = changed[i][0], changed[i + 1]
            i += 2
            if st == "D":
                blobs.pop(path, None)
            elif python(path):
                disk[path] = None
        for path in text(self.ok("ls-files", "--others", "--exclude-standard", "-z")).split("\0"):
            if path and python(path):
                disk[path] = None
        for path in list(disk):
            try:
                got = source.load(os.path.join(self.top, *path.split("/")), self.git)
            except OSError:
                disk.pop(path)
                blobs.pop(path, None)
                continue
            disk[path] = got.data
            blobs[path] = got.blob
        return self.state_of("the working tree", blobs, cache, disk)

    # ---- a merge in memory
    def merged_files(self, base, a, b, cache):
        """({path: blob hash}, {path: bytes} of what is merged and not in git's store, [paths that git's text merge
        cannot merge], [paths that both sides changed]) of three commits."""
        tb, ta, tc = self.tree(base), self.tree(a), self.tree(b)
        blobs, disk, conflicts, both = {}, {}, [], []
        for p in sorted(set(tb) | set(ta) | set(tc)):
            o, x, y = tb.get(p), ta.get(p), tc.get(p)
            if x == y:
                pick = x
            elif x == o:
                pick = y
            elif y == o:
                pick = x
            elif o is None or x is None or y is None:
                conflicts.append(p)                           # added by both in two forms, or changed here and deleted there
                continue
            else:
                both.append(p)
                continue
            if pick is not None:
                blobs[p] = pick
        if both:
            have = self.blobs(t[p] for t in (tb, ta, tc) for p in both)
            tmp = cache.temp()
            try:
                for p in both:
                    names = []
                    for i, t in enumerate((ta, tb, tc)):
                        name = os.path.join(tmp, f"{i}.txt")
                        with open(name, "wb") as f:
                            f.write(have[t[p]])
                        names.append(name)
                    code, out, _ = self.git.run("merge-file", "-p", "--", *names, cwd=tmp)
                    if code != 0:
                        conflicts.append(p)
                    else:
                        disk[p] = out
                        blobs[p] = source.blob_hash(out)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        return blobs, disk, sorted(conflicts), both

    def merged(self, base, a, b, cache, label="the merge result"):
        """(state or None, [paths that git's text merge cannot merge], [paths that both sides changed]) for three
        commits. Every file counts for the text merge, whatever its language; the state holds the Python files.
        None if a Python file has a text conflict: then there is no merge result to check."""
        blobs, disk, conflicts, both = self.merged_files(base, a, b, cache)
        if any(python(p) for p in conflicts):
            return None, conflicts, both
        return self.state_of(label, blobs, cache, {p: d for p, d in disk.items() if python(p)}), conflicts, both


def python(path):
    return languages.adapter_for(path) is languages.pyadapter       # the project's records are Python's only
