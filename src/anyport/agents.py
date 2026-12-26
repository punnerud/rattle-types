"""Several people or agents on one repository at the same time: who is working on which function.

A claim is a line in a file inside .git that all worktrees of a clone share, so agents on one machine see each other at once. It is never
committed. Between machines the open pull requests say the same (`rattle-types prs`).
"""
import contextlib
import json
import os
import time

from . import check, merge

HOURS = 8


class Refuse(Exception):
    pass


@contextlib.contextmanager
def book(common):
    """The claims that still hold, under a lock; what is left in the list is written back."""
    d = os.path.join(common, "rattle-types")
    os.makedirs(d, exist_ok=True)
    lock, path = os.path.join(d, "lock"), os.path.join(d, "claims.json")
    for _ in range(200):
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
            break
        except FileExistsError:
            with contextlib.suppress(OSError):
                if time.time() - os.path.getmtime(lock) > 30:  # whoever held it is gone
                    os.remove(lock)
            time.sleep(0.05)
    else:
        raise Refuse(f"{lock} is held by another run")
    try:
        try:
            with open(path, encoding="utf-8") as f:
                claims = json.load(f)
        except FileNotFoundError:
            claims = []
        claims = [c for c in claims if c["until"] > time.time()]
        before = json.dumps(claims)
        yield claims
        if json.dumps(claims) != before or not claims:
            with open(path + ".new", "w", encoding="utf-8") as f:
                json.dump(claims, f, indent=1)
            os.replace(path + ".new", path)
    finally:
        os.remove(lock)


def split(target):
    path, _, name = target.replace(os.sep, "/").partition("::")
    return os.path.normpath(path).replace(os.sep, "/"), name


def print_of(path, name):
    """The fingerprint of a function's words: the same after a move, new spaces or a new comment."""
    if not name or not os.path.isfile(path):
        return ""
    with open(path, "rb") as f:
        data = f.read()
    p = check.language_of(path, data)
    if p is None:
        return ""
    u = merge.Units(p, path, data)
    return next((u.own[k][:16] for k in u.name if k == name or u.name[k] == name), "")


def neighbours(path, name):
    """The names that a function uses, and None if the file cannot be read as a language."""
    if not os.path.isfile(path):
        return set()
    with open(path, "rb") as f:
        data = f.read()
    p = check.language_of(path, data)
    if p is None:
        return set()
    u = merge.Units(p, path, data)
    return set().union(set(), *(u.uses[k] for k in u.name if not name or k == name or u.name[k] == name))


def claim(common, who, targets, note, hours=HOURS):
    """([the claims made], [warnings]). Refuse, if somebody else has one of the targets."""
    want = [split(t) for t in targets]
    with book(common) as claims:
        warn, bad = [], []
        for path, name in want:
            uses = neighbours(path, name)
            if name and not print_of(path, name):
                warn.append(f"there is no {name} in {path} yet: the name is held for whoever writes it")
            for c in claims:
                if c["who"] == who:
                    continue
                q, other = split(c["target"])
                if q == path and (not name or not other or name == other):
                    bad.append(f"{c['target']} is taken by {c['who']}" + (f" ({c['note']})" if c["note"] else ""))
                elif other and other in uses:
                    warn.append(f"{path}::{name or '*'} uses {c['target']}, which {c['who']} is working on: keep to its rattle line, or wait")
                elif name and name in neighbours(q, other):
                    warn.append(f"{c['target']}, which {c['who']} is working on, uses {path}::{name}: do not change its rattle line")
        if bad:
            raise Refuse("; ".join(bad))
        made = [{"who": who, "target": p + (f"::{n}" if n else ""), "note": note, "print": print_of(p, n), "since": int(time.time()), "until": int(time.time() + hours * 3600)} for p, n in want]
        claims[:] = [c for c in claims if (c["who"], c["target"]) not in {(m["who"], m["target"]) for m in made}] + made
        return made, warn


def release(common, who, targets):
    want = {p + (f"::{n}" if n else "") for p, n in map(split, targets)}
    with book(common) as claims:
        gone = [c for c in claims if c["who"] == who and (not want or c["target"] in want)]
        claims[:] = [c for c in claims if c not in gone]
        return gone


def held(common):
    with book(common) as claims:
        return list(claims)
