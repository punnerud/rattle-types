# rtcheck: a local check and an index lookup for agents that review code

`rtcheck` (a working name; it will change) reads Python files, a folder or a git diff. For every function it gives:

1. its **identity**: path, lines, the SHA-256 of its text (anchor) and the hash of its checking tree (core-tree hash);
2. what a **validated-code index** holds for exactly that hash: a checker's result and the grade of the assumptions it
   rests on, or `not found`;
3. what the **local helper** finds at every division, item access and shift: a proof plan, or the reason why it has
   none.

It answers in JSON (`--json`) or in a short text. It parses files only: nothing of the checked code is imported or
run. It is one file, needs Python 3.12 or later and nothing else, and is private to this repository for now.

> **State.** Built and tested on macOS: `cli/tests.py` ran under Python 3.15.3 and 3.12; the self-test and the
> build (the same bytes) also under 3.13 and 3.14. **Windows and Linux have not run it yet**: the workflow in
> `cli/ci/cli.yml` is written and not installed. Python is the only language in this build.

## Install

```sh
python3 -I cli/build.py                 # writes scratch/cli/dist/rtcheck.pyz and prints its SHA-256
python3 -I scratch/cli/dist/rtcheck.pyz self-test
```

Copy `rtcheck.pyz` anywhere. Run it as `python3 rtcheck.pyz …` (on Windows `py rtcheck.pyz …`); on macOS and Linux
the file is also executable. `-I` (isolated mode) is recommended: the tool needs nothing from the environment.

The build takes `shared/`, `pyport/` and `index/` from the working tree and refuses to build if the fixed sample's
hashes are not the pinned ones (`cli/NOTES.md`, section 1); `--source HEAD` takes those folders from the last commit.

## Commands

```
rtcheck check PATH... [--diff REV | --staged] [--index DIR_OR_URL] [--similar N] [--fail-on WHAT]...
                      [--jobs N] [--brief] [--antt PATH [--rattle DIR]] [--no-cache] [--timeout S] [--json]
rtcheck explain PATH::FUNCTION [--index DIR_OR_URL] [--antt PATH] [--json]
rtcheck lookup HASH [--index DIR_OR_URL] [--json]
rtcheck similar PATH::FUNCTION [--index DIR_OR_URL] [--top N] [--json]
rtcheck version [--json]
rtcheck self-test [--json]
```

- **`check`**: files and folders (a folder is walked for `.py` files; `.git`, `__pycache__`, `node_modules` and
  virtual environments are left out). With `--diff REV`, only the functions whose core-tree hash changed between REV
  and the working tree (untracked files included); with `--staged`, between `HEAD` and the staged version. PATHs then
  limit the diff.
- **`explain`**: one function, with every assumption that a plan would rest on, the size and hash of the plan, and
  one sentence per site in plain words. `FUNCTION` is the qualified name (`Class.method`) or its last part if that
  is unique in the file.
- **`lookup`**: what the index holds for a hash (64 hex digits, or at least the first 12): validations, and where
  code with that hash lives.
- **`similar`**: functions of the index that are like this one, by fingerprint. Never a validation.
- **`version`**: version, tool hash, rules hash, the commit it was built from and whether bundled files differed
  from that commit. **Results of two runs are comparable only under the same tool hash.**
- **`self-test`**: a fixed sample with known results. It prints `sample-hash: …`, which must be the same on every
  platform and Python version, and is compared with a constant that the build baked in.

The index is given by `--index` or the environment variable `RTCHECK_INDEX`: a folder (the build folder that holds
`static/`, or `static/` itself) or an `http(s)` URL of the same layout (`index/README.md`). There is no default.

### Exit status

| Status | When |
|---|---|
| 0 | the tool ran, whatever it found |
| 1 | only with `--fail-on`, when its condition holds |
| 2 | the request could not be met as given (no such file, no such function, not a repository, a bad option). With `--json` a JSON error object is printed on standard output as well |
| 3 | the tool itself failed, or its self-test did. With `--json`: `{"schema": 1, "command": "error", "error": {"kind": "internal", "message": …, "traceback": […]}}` |

`--fail-on` may be given more than once:

- `unknown`: a site is `unknown` or `not tried`;
- `unvalidated`: a site with an obligation is neither `validated` nor `proved (local)`, or a file could not be
  checked (syntax error, unreadable, another language);
- `guessed`: a site's result rests on a guessed assumption.

## What each status means, and what it does not

### Of a site (a division, an item access `a[i]`, a shift)

| Status | Means | Does not mean |
|---|---|---|
| `validated` | The index holds a row for **exactly this core-tree hash**, and that row says this obligation was proved (or moved to the caller) by the row's checker. `grade` says under which assumptions | That it holds in *your* program: the row was made in its own context (its callees, its stubs), which is shown and **not compared** with yours (`context_checked: false`). That the index is honest: it is not signed |
| `proved (local)` | Only with `--antt`: AnTT accepted the proof on this machine, for the function alone in its module | That the assumptions hold: they are listed with their grade |
| `planned` | The local helper wrote a proof plan (theorems that AnTT would have to accept). **No kernel has judged it** | Proved. A plan can be refused |
| `unknown` | The helper found no plan. `local.reason` says what is missing | That the code is wrong |
| `not tried` | The checker stopped within its budget | `unknown`: nothing was attempted |
| `no obligation` | Nothing has to be proved at this site (text formatting with `%`, a store by a text key, …) | |

Three more fields go with every status that says something holds:

- **`grade`**: `none` (no assumption), `declared` (only what somebody wrote or stated: annotations, stubs, the
  checker's stated assumptions) or `guessed` (at least one assumption that nobody wrote, such as the kind of an
  unannotated parameter guessed from its use). **`guessed: true` means the result is not unconditional.** The short
  text prints `under GUESSED assumptions`.
- **`moved_to_caller`**: `true` if the result is "this holds if every caller meets a precondition" (`b != 0`). The
  site is then not safe by itself; `local.preconditions` lists what callers must give.
- **`local`**: the helper's own word, kept beside the index's.

Without `--antt` the header says `"judged_locally": false` and the text form begins with
`NOTHING WAS JUDGED LOCALLY`.

### Of a function, from the index (`index.status`)

| Status | Means |
|---|---|
| `validated` | a row for exactly this hash says every obligation was proved; `grade` and `guessed` as above |
| `partly validated` | a row for exactly this hash proved or moved some obligations, not all |
| `recorded` | rows for this hash exist and prove nothing |
| `not found` | the index was read and holds no row for this hash. With `--similar N` (default 3) up to N entries follow, each marked `similar, not validated`: places to look, **never** a statement about this code. One of them may be this very tree (`the same checking tree: the index knows this code and holds no validation of it`) |
| `index unreachable` | the index could not be read (network, time-out, server error, no such folder). Says nothing about the code |
| `index error` | the index answered with something that is refused: a missing shard, a row for another hash, a row without its grade |
| `no index configured` | no `--index` and no `RTCHECK_INDEX` |

### Of a file

`ok`, `syntax error` (not Python that the running interpreter parses), `unreadable`, `deleted` (in a diff), and
`language not supported in this build` for Java, Kotlin, Go, C and SQL files and for any other file that is named
on the command line. Languages are plug-ins (`cli/app/languages.py`); this build holds Python.

## The JSON (schema 1)

Every document starts with `schema`, `tool` and `command`. Fields are added without a new number; the number is
raised when a field goes away or changes its meaning. `cli/golden/` holds one full example of every command, and
`cli/tests.py` compares against them.

```
{
 "schema": 1,
 "tool": {"name", "version", "tool_hash", "rules_hash", "commit", "dirty", "dirty_files", "source", "built",
          "pinned", "python", "platform"},
 "command": "check",
 "header": {
   "judged_locally": false,           # true only with --antt
   "judgement": "nothing was judged locally: …",
   "antt": null,                      # or {"path", "kernel_build"}
   "scope": "each function is read alone in its module, …",
   "index": {"configured", "where", "state", "detail"?, "rules_match"?, "requests"?, "from_cache"?},
   "diff": null,                      # or {"mode": "diff" | "staged", "rev", "files_git_lists", "rule"}
   "jobs": 1},
 "files": [{
   "path": "pkg/mod.py",              # forward slashes; relative to the current folder if below it
   "language": "python",
   "status": "ok",
   "blob": "…",                       # git blob hash of the bytes that were hashed
   "eol": "lf" | "crlf-normalised" | "crlf-kept",   "bom": false,   "encoding": "utf-8",   "note"?: "…",
   "diff"?: {"old", "functions", "reported", "unchanged", "removed": [names]},
   "functions": [{
     "name": "Class.method",          # qualified name; a second definition of one name gets a '
     "line": 12, "end_line": 20,      # first decorator line to last line
     "unit": true,                    # false: nested in another function, checked as part of it
     "anchor": "…",                   # SHA-256 of the bytes of those lines
     "hash": "…",                     # the core-tree hash: the key of the index
     "shape": "…",                    # the same with local names numbered
     "nodes": 23,
     "index": {"status", "grade"?, "guessed"?, "detail"?,
               "validations": [{"result", "grade", "guessed", "counts", "settled_by_grade", "says", "checker",
                                "checker_version", "context", "context_about", "context_checked": false, "note",
                                "obligations": [{"n", "kind", "line", "result", "grade", "classes"}],
                                "sites_matched"}],
               "similar"?: [{"marker": "similar, not validated", "name", "path", "line", "end_line", "score",
                             "relation", "hash", "language", "language_version"}]},
     "diff"?: {"change": "changed" | "added", "text_changed": true},
     "sites": [{
       "n": 0, "kind": "division" | "index" | "shift", "line": 19, "col": 11, "text": "total / n",
       "status": "validated" | "proved (local)" | "planned" | "unknown" | "not tried" | "no obligation",
       "grade": "none" | "declared" | "guessed" | null,   "guessed": false,   "moved_to_caller": false,
       "local": {"status", "grade", "assumptions": [{"class", "grade", "text", "means"}],
                 "moved_to_caller"?, "preconditions"?, "satisfiable_by"?, "reason"?, "trivial"?, "plan"?},
       "index"?: {"result": "proved" | "moved", "grade", "guessed", "classes", "checker", "context"}}],
     "note"?: "…"}]}],
 "summary": {"files", "files_by_status", "functions", "sites", "by_status", "guessed", "index_by_status", "seconds"},
 "exit": {"code": 0, "fail_on": [], "reasons": {}}
}
```

`explain` has `file` (without `functions`) and one `function` whose sites also carry `words` (one sentence) and
`local.plan` (`theorems`, `sha256`). `lookup` has `hash`, `index` and `records` (`name`, `path`, `line`, `end_line`,
`unit`, `blob`, `anchor`, `pointer`). `similar` has `file`, `function` and `index.similar`. `self-test` has `ok`,
`pinned`, `sample_sha256`, `expected_sha256` and `checks`. An error has `error: {"kind": "usage" | "internal",
"message", "traceback"?}`.

### An example: `statistics.py` of Python 3.15.3 against the standard-library index

`python3 -I rtcheck.pyz check "$LIB/statistics.py" --index scratch/index2/out --similar 0`, trimmed:

```
rtcheck 0.1.0  tool 375af2b70dd4  rules 41416954e5d5  schema 1
NOTHING WAS JUDGED LOCALLY: `planned` is a plan that no kernel has judged
index: ok (scratch/index2/out); built with OTHER lowering rules than this tool's
…/statistics.py: 81 function(s)
  harmonic_mean  L265-325  hash 82ec765605ac0c3e  index: partly validated under GUESSED assumptions
    index    L298   validated under GUESSED assumptions (index: proved)   `data[0]`
    division L318   unknown: an item or slice of a container   `w / x`
    division L325   validated under GUESSED assumptions (index: proved)   `sum_weights / total`
    index row: not proved: 2 proved, 1 unknown; of the proved or moved: 2 under GUESSED assumptions. GUESSED ASSUMPTIONS (fixed, guess, operators): nobody wrote them, so these results are not unconditional (context c14dbde66300, not compared with yours)
  median  L328-349  hash 399a520b6f3426ad  index: not found
    division L345   planned with no assumption   `n % 2`
    index    L346   planned with no assumption   `data[n // 2]`
    …
  pvariance  L567-607  hash 50c7f121414b6301  index: validated under GUESSED assumptions
    division L606   validated under GUESSED assumptions (index: proved)   `ss / n`
    index row: proved: 1 proved; of the proved or moved: 1 under GUESSED assumptions. GUESSED ASSUMPTIONS (guess): nobody wrote them, so these results are not unconditional (context 30a80f4b9c86, not compared with yours)
  …
summary: 1 file(s), 81 function(s), 144 site(s): 8 validated, 85 planned, 48 unknown, 3 no obligation; 43 under GUESSED assumptions
```

The same function's first site in JSON:

```json
{"n": 0, "kind": "index", "line": 298, "col": 12, "text": "data[0]",
 "status": "validated", "grade": "guessed", "guessed": true, "moved_to_caller": false,
 "local": {"status": "planned", "grade": "guessed", "assumptions": [
    {"class": "fixed", "grade": "guessed", "text": "data: a text, bytes or tuple, which no call can change",
     "means": "unknown code does not change a length"}, …]},
 "index": {"result": "proved", "grade": "guessed", "guessed": true, "classes": ["fixed", "guess", "operators"],
           "checker": "rattle-types checker with AnTT", "context": "c14dbde66300…"}}
```

## Bytes, paths and platforms

- **Hashes do not depend on the operating system.** The core-tree hash is over the checking tree; line ends, a byte
  order mark, the source encoding (PEP 263 cookie), comments and layout are not in it.
- **The anchor and the blob hash are over bytes in git's blob form.** A working-tree file without CR LF is taken as
  it is. One with CR LF is hashed with LF **only if git confirms that it stores the file with LF** (`git hash-object`
  on the file gives the hash of the LF form): `eol: "crlf-normalised"`. If git stores CR LF, does not know the file,
  or is not installed, the bytes are kept: `eol: "crlf-kept"` with a `note`, and the anchors then differ from an LF
  copy's while the core-tree hashes do not. A byte order mark stays in the bytes; it changes the anchor of a
  function that starts on line 1 and nothing else.
- **Paths** are printed with forward slashes, relative to the current folder if below it. No hash covers a path. A
  file named in two spellings (also on a file system that ignores case) is read once.
- **Output** is UTF-8 with LF on every platform, written as bytes, whatever the console's code page is.
- **Long paths on Windows** are opened with the `\\?\` prefix when they pass 248 characters.
- **Processes.** `--jobs N` starts workers with `spawn` on every platform. No `fork`, no signals, no symlinks, no
  shell. git is called by argument list, and only for `--diff`, `--staged` and files that have CR LF.
- **Cache.** Shards of an `http(s)` index are kept in `$XDG_CACHE_HOME/rtcheck` if that variable is set, else in
  `%LOCALAPPDATA%\rtcheck` (Windows), `~/Library/Caches/rtcheck` (macOS) or `~/.cache/rtcheck`;
  `RTCHECK_CACHE_DIR` overrides. A shard is used for one hour; the small meta file is fetched on every run, and if
  it changed the cached shards go. `--no-cache` neither reads nor writes. A folder index is not cached.

## Speed (measured on this Mac: Apple M-series, macOS, Python 3.15.3, one process)

| What | Time |
|---|---|
| `python3 -I -c pass` (the interpreter alone) | 0.013 s |
| `rtcheck version` (cold start of the tool) | 0.10 s |
| `rtcheck self-test` | 0.13 s |
| `rtcheck lookup HASH --index FOLDER` | 0.12 s |
| `rtcheck explain heapq.py::heappush --index FOLDER` | 0.15 s |
| `rtcheck check --diff HEAD` in a small repository (2 files, 3 functions reported) | 0.15 s |
| `rtcheck check heapq.py` (17 functions, 61 sites) | 0.60 s; with a folder index 0.62 s, with `--similar 3` 0.63 s |
| `rtcheck check json/` (6 files, 35 functions) | 0.95 s; `--jobs 2`: 0.71 s |
| `rtcheck check email/` (29 files, 538 functions, 599 sites) | 11.9 s; `--jobs 2`: 7.4 s |

Each is the best of 5 runs of the whole process (2 for `email/`). The start costs about 0.085 s more than the
interpreter's own, most of it compiling the bundled sources: a zipapp has no bytecode cache.

Per function, on every fifth file of the standard library (139 files, 2,909 functions, 1,344 sites, 34.7 s in one
process):

| | |
|---|---|
| parse, lower and hash | 0.44 ms per function |
| the local check, per function | median 0.17 ms, mean 11.8 ms, 95th percentile 29 ms, 99th 229 ms, most 3.1 s (`gettext.GNUTranslations._parse`) |
| all, per function | 11.9 ms mean |

The mean is carried by few functions: 4 of 2,818 took over 1 s. The checker bounds its own work (a function over the
budget is `not tried`); the tool sets no time limit of its own. With `--antt`, on the efficiency cores: 8.9 s for
19 functions of two small files, of which the first call that loads Rattle's libraries took most (12 s in a
separate trial with an empty cache, 0.5 s for a second call).

`--jobs N` splits by file, so one large file does not get faster.

## With AnTT

```sh
rtcheck check FILE --antt /path/to/antt --rattle /path/to/rattle
```

Every plan is sent to the kernel; only its yes makes `proved (local)`, and a plan that it refuses becomes `unknown`.
The theorems import Rattle's libraries, which the zipapp does not carry: `--rattle` (or `RTCHECK_RATTLE`) names a
checkout of Rattle; if neither is given it is looked for above the binary. The run needs a writable temporary folder
and removes it afterwards. `proved (local)` is about the function alone in its module, under the assumptions listed.

## Tests

```sh
python3 -I cli/tests.py                   # 18 checks and 12 planted faults; about 5 minutes on the efficiency cores
python3 -I cli/tests.py --update-golden   # after a change of the output that is meant: review cli/golden
```

`cli/tests.py`'s head lists what is checked. Every planted fault breaks one thing in the tool and must make its
check fail.

## Limits

- **Windows and Linux are untested** until `cli/ci/cli.yml` runs. The rules above are written for them; none was
  seen to work there.
- **Python only.** Other languages' files say `language not supported in this build`.
- **A function is read alone in its module**: no project, no typeshed stubs, no interfaces of callees. The survey
  that filled the index had all of these, so it proved obligations that the local helper leaves `unknown`.
- **Nothing local is a proof** without `--antt`, and `--antt` was run on macOS only.
- **The context of a validation is not compared with yours.** A row says what a checker found for this tree with
  the callees and declarations of *its* project.
- **The index is not signed.** Whoever can write it can write "proved" (`DESIGN.md`, section 7).
- **A row is put on the sites only if its lines match.** For the same tree laid out otherwise, or a row from a lock
  file (which has no lines), the function's `index` block shows the row and the sites keep their local words.
- **The cache can be up to one hour stale** if an index is updated in place without a change of its meta file.
- **`--diff` compares files with their own old version** (and with a renamed file's old name). A function moved to
  another file is reported as added.
- **A syntax that the running Python does not parse** is a `syntax error`: run the tool with a Python at least as
  new as the code.
- **No counterexamples**: `pyport/refute.py` is not called.
- **The name `rtcheck` will change**; in the code it is one constant (`cli/app/info.py`), in these documents and in
  the workflow file it is text.
