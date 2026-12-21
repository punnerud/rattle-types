"""Files, bytes and git: everything that touches the operating system on the way in.

The rules, which cli/README.md repeats for the reader:

- **Bytes.** A file is read as bytes and hashed in git's blob form. A working-tree file without CR LF is taken as
  it is. One with CR LF is turned to LF only if git confirms that it stores the file with LF (`git hash-object`
  on the file gives the blob hash of the LF form). If git stores CR LF, or does not know the file, or is not
  there, the bytes are kept as they are and the file's record says so (`eol`). The core-tree hash does not depend
  on line ends or on a byte order mark; the anchor and the blob hash are over the bytes and do.
- **Paths.** Every path that is printed uses forward slashes. No hash covers a path.
- **No symlinks are made or followed** (a folder walk does not enter a linked folder).
"""
import hashlib
import os
import re
import subprocess
import sys
import tokenize

SKIP_DIRS = {".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv", ".tox", ".mypy_cache"}


class UsageError(Exception):
    """The request cannot be met as it was given: exit status 2."""


def longpath(path):
    """A path that Windows opens even when it is longer than 260 characters. Elsewhere: the path."""
    if sys.platform != "win32":
        return path
    p = os.path.abspath(path)
    if len(p) < 248 or p.startswith("\\\\?\\"):
        return path
    return "\\\\?\\UNC\\" + p[2:] if p.startswith("\\\\") else "\\\\?\\" + p


def read_bytes(path):
    with open(longpath(path), "rb") as f:
        return f.read()


def shown(path, base=None):
    """A path as it is printed: relative to the current folder if it is below it, forward slashes always."""
    p = os.path.abspath(path)
    base = os.path.abspath(base or os.getcwd())
    try:
        rel = os.path.relpath(p, base)                 # ValueError on Windows: another drive
    except ValueError:
        rel = p
    if rel.startswith(".." + os.sep) or rel == "..":
        rel = p
    return rel.replace(os.sep, "/") if os.sep != "/" else rel


def below(path, root):
    """A path relative to a folder, with forward slashes, or None if it is not below it. Links are resolved on both
    sides first: git names a repository by its real path, and the current folder may be reached through a link."""
    try:
        rel = os.path.relpath(os.path.realpath(path), os.path.realpath(root))      # ValueError on Windows: another drive
    except ValueError:
        return None
    if rel == os.pardir or rel.startswith(os.pardir + os.sep):
        return None
    return "" if rel == os.curdir else rel.replace(os.sep, "/")


def same_file_key(path):
    """Two spellings of one file are one file: also on a file system that ignores case (the file's own number is
    asked for; where the system gives none, the path with its case folded)."""
    try:
        st = os.stat(longpath(path))
        if st.st_ino:
            return st.st_dev, st.st_ino
    except OSError:
        pass
    return os.path.normcase(os.path.abspath(path))


def blob_hash(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


# ---------------------------------------------------------------- git

class Git:
    """git, asked by argument list (no shell). Every answer is bytes. `have` is false if git cannot be run."""

    def __init__(self, cwd=None):
        self.cwd, self.have, self.calls = cwd or os.getcwd(), True, 0

    def run(self, *args, cwd=None, stdin=None):
        """(return code, stdout bytes, stderr text). (None, b"", why) if git is not there."""
        if not self.have:
            return None, b"", "git is not installed"
        self.calls += 1
        try:
            p = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=cwd or self.cwd, input=stdin,
                               capture_output=True, timeout=60)
        except FileNotFoundError:
            self.have = False
            return None, b"", "git is not installed"
        except (OSError, subprocess.TimeoutExpired) as e:
            return None, b"", f"git could not be run: {e}"
        return p.returncode, p.stdout, p.stderr.decode("utf-8", "replace").strip()

    def top(self):
        code, out, err = self.run("rev-parse", "--show-toplevel")
        if code != 0:
            raise UsageError(f"--diff and --staged need a git repository: {err or 'git gave no answer'}")
        return out.decode("utf-8", "surrogateescape").rstrip("\r\n")

    def blob(self, spec):
        """The bytes of REV:PATH (or :PATH for the staged version), or None if there is none."""
        code, out, _ = self.run("cat-file", "blob", spec)
        return out if code == 0 else None

    def stored_hash(self, path):
        """The blob hash that git would store for this working-tree file, its own conversions applied. None if git
        does not answer."""
        code, out, _ = self.run("hash-object", "--", os.path.basename(path), cwd=os.path.dirname(os.path.abspath(path)) or ".")
        return out.decode("ascii", "replace").strip() if code == 0 else None


class Loaded:
    """One source file in the form that is hashed: `data` (bytes), and how it got there."""

    def __init__(self, path, data, eol, note=""):
        self.path, self.data, self.eol, self.note = path, data, eol, note
        self.bom = data.startswith(b"\xef\xbb\xbf")
        self.blob = blob_hash(data)


def blob_form(raw, path=None, git=None, normalise=True):
    """(bytes to hash, eol, note). eol: `lf`, `crlf-normalised` (git stores LF, so CR LF became LF),
    `crlf-kept` (git stores CR LF, or says nothing): see the module's text. normalise=False is the planted fault
    of the tests: it keeps CR LF always."""
    if b"\r\n" not in raw:
        return raw, "lf", ""
    lf = raw.replace(b"\r\n", b"\n")
    if not normalise:
        return raw, "crlf-kept", "CR LF kept"
    stored = git.stored_hash(path) if git is not None and path is not None else None
    if stored == blob_hash(lf):
        return lf, "crlf-normalised", "the file has CR LF line ends and git stores it with LF: hashed with LF"
    if stored == blob_hash(raw):
        return raw, "crlf-kept", "the file has CR LF line ends and git stores it so: hashed as it is"
    why = "git does not know this file or is not installed" if stored is None else "git stores another form of this file"
    return raw, "crlf-kept", f"the file has CR LF line ends and {why}: hashed as it is, so its anchors differ from an LF copy's (the core-tree hashes do not)"


def load(path, git=None, normalise=True):
    raw = read_bytes(path)
    data, eol, note = blob_form(raw, path, git, normalise)
    return Loaded(path, data, eol, note)


# ---------------------------------------------------------------- text of a source, for showing a site

_LINE = re.compile(r"\r\n|\r|\n")


def text_lines(data):
    """(encoding, the lines as text) of Python source bytes, read as Python reads them (PEP 263 cookie, byte order
    mark). (None, None) if the bytes cannot be decoded: then sites are shown without text."""
    import io
    try:
        enc, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
        text = data.decode(enc)
    except (SyntaxError, LookupError, UnicodeError):
        return None, None
    return enc, _LINE.split(text)                      # as Python counts lines: a form feed ends none


def segment(lines, line, col, end_line, end_col, limit=80):
    """The text of a place (columns are UTF-8 byte offsets, as `ast` gives them), on one line, at most `limit`
    characters."""
    if lines is None or not (0 < line <= end_line <= len(lines)):
        return ""
    try:
        if line == end_line:
            s = lines[line - 1].encode("utf-8", "surrogatepass")[col:end_col].decode("utf-8", "replace")
        else:
            first = lines[line - 1].encode("utf-8", "surrogatepass")[col:].decode("utf-8", "replace")
            last = lines[end_line - 1].encode("utf-8", "surrogatepass")[:end_col].decode("utf-8", "replace")
            s = "\n".join([first, *lines[line:end_line - 1], last])
    except IndexError:
        return ""
    s = " ".join(s.split())
    return s if len(s) <= limit else s[:limit - 3] + "..."


# ---------------------------------------------------------------- which files

def walk(root, extensions):
    """The files below a folder with one of the extensions, sorted, without the folders nobody means."""
    out = []
    for d, ds, fs in os.walk(longpath(root), followlinks=False):
        ds[:] = sorted(x for x in ds if x not in SKIP_DIRS and not os.path.islink(os.path.join(d, x)))
        out += [os.path.join(d, f) for f in sorted(fs) if f.lower().endswith(extensions)]
    return out


def cache_root(env=None):
    """The folder for caches on this platform: $XDG_CACHE_HOME if it is set to an absolute path (on every
    platform), else %LOCALAPPDATA% on Windows, ~/Library/Caches on macOS, ~/.cache elsewhere."""
    env = os.environ if env is None else env
    xdg = env.get("XDG_CACHE_HOME")
    if xdg and os.path.isabs(xdg):
        return xdg
    home = os.path.expanduser("~")
    if sys.platform == "win32":
        return env.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
    if sys.platform == "darwin":
        return os.path.join(home, "Library", "Caches")
    return os.path.join(home, ".cache")
