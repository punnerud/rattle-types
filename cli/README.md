# rtcheck: a local check, an index lookup, and collision control for agents that work on one code base

`rtcheck` (a working name; it will change) reads Python, Go, Java, Kotlin and C files, a folder or a git diff. What each
language has is in [languages/](../languages/README.md); the examples below are Python's. For every function it gives:

1. its **identity**: path, lines, the SHA-256 of its text (anchor) and the hash of its checking tree (core-tree hash);
2. what a **validated-code index** holds for exactly that hash: a checker's result and the grade of the assumptions it
   rests on, or `not found`;
3. what the **local helper** finds at every division, item access and shift: a proof plan, or the reason why it has
   none.

Since version 0.2.0 it also lets **several agents change one code base at the same time**: it records what every
function reads (the checker's dependency records), and from them it tells which functions a change wrote, which
interfaces it changed, whose code reads those, and what two changes do to each other before they are merged
(`deps`, `impact`, `claim`, `merge-check`, `guard`; the section "Several agents on one code base" below).

It answers in JSON (`--json`) or in a short text. It parses files only: nothing of the checked code is imported or
run. It is one file, needs Python 3.12 or later and nothing else, and is private to this repository for now.

> **State.** Built and tested on macOS: `cli/tests.py` ran under Python 3.15.3 and 3.12; the self-test and the
> build (the same bytes) also under 3.13 and 3.14. **Windows and Linux have not run it yet**: the workflow in
> `cli/ci/cli.yml` is written and not installed. Go, Java, Kotlin and C need their own tool on the machine; without it their files say `language tool missing`.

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

rtcheck check ... --project [ROOT] [--typeshed DIR]        # the same check with the project around each function
rtcheck deps PATH::FUNCTION [--project ROOT] [--json]
rtcheck impact [--diff REV | --staged | --worktree] [--fail-on worse|readers|cannot-tell]... [--json]
rtcheck claim TARGET... --agent LABEL [--interface stays|changes] [--intent TEXT] [--base REV] [--force] [--stage] [--json]
rtcheck release ID... | --all [--agent LABEL] [--delete] [--json]
rtcheck claims [--all] [--no-refs] [--json]
rtcheck merge-check BASE A B | --into TARGET [BRANCH]  [--fail-on conflict|cannot-tell]... [--json]
rtcheck guard [--agent LABEL] [--no-refs] [--json]
rtcheck types PATH... [--antt PATH --rattle DIR] [--json]           # Rattle types in Python, Java and Kotlin: languages/
rtcheck go [--antt PATH --rattle DIR] setup | build ... | test ... | run ...       # Rattle types in Go: languages/go
rtcheck hook install|show|uninstall [--agent LABEL] [--tool PATH] [--python NAME] [--force]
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
| 1 | only with `--fail-on`, when its condition holds; and from `claim` when the claim is refused, from `guard` when the commit is blocked |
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

## The JSON (schema 2)

Every document starts with `schema`, `tool` and `command`. Fields are added without a new number; the number is
raised when a field goes away or changes its meaning. **Schema 2 keeps every field of schema 1 with its meaning.**
It was raised because a reader of schema 1 could take a site's status for a statement about the function alone in
its module, and with `--project` it no longer always is: `header.context` and every function's `context.mode`
(`module` or `project`) now say which. The documents of the new commands are described in "Several agents on one
code base". `cli/golden/` holds one full example of every command, and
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
   "context": {"mode": "module"},     # or {"mode": "project", "root", "root_from", "files", "modules", "functions", "units", "typeshed", "declared"}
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
     "context": {"mode": "module", "why"?: "…"}     # or {"mode": "project", "unit", "interfaces_used": [{"unit", "hash", "status", "kind"}],
                                                    #     "call_sites": [{"callee", "line", "text", "precondition", "status", "why"}]}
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

## Several agents on one code base

Several agents (or people) each change a part of one repository at the same time and merge later. git compares
lines. This tool compares **functions, interfaces and the reads between them**, from the records that the checker
keeps about every function, and reports three kinds of conflict between two changes A and B of one base commit:

| Conflict | When | What git's text merge does with it |
|---|---|---|
| **write** | both changed the same function: its checking tree (or its code, where the checker does not read it) differs from the base's in both, and not to the same result. Layout, comments, a docstring and the function's place in its file do not count. Also: both rebound the same module-level name or class attribute | conflicts if the changed lines touch; merges in silence if they are in different hunks |
| **dependency** | one changed an **interface** and the other wrote or added a function that **reads** it. A change of a body that keeps the interface is no conflict for its callers | merges in silence: the two changes are in different places |
| **semantic** | in the merge result a checked obligation is worse than in the side whose text it is (a plan became `unknown`), or a call no longer meets a condition that its callee moved to its callers | merges in silence |

An **interface** is what other code can rely on: a def's parameters (names, order, kinds), defaults, decorators and
declared types as written, whether it is async or a generator, and the checked facts of what it returns (the
checker's interface hash); a class's bases, keywords and decorators; the statements that bind a module-level value
or a class attribute; what an import names; and a module's top-level code that only does something (its gateway).

A **read** is recorded per function with the hash of what was read. Reads have three strengths:

| Strength | What | In the reports |
|---|---|---|
| resolved | a name bound at module level, imports followed through the project; an attribute of a module or of a class named so; `self.x` found in the class or in a base that the project shows; `Class(...)` (its `__init__`); a call that the checker resolves; a module constant | a **conflict** when the interface changed |
| member | `.name` on something that is not resolved (an object of unknown class, a star import) | **`cannot tell`** for every changed item called `name` |
| dynamic | getattr with a computed name, `globals()`, `locals()`, `vars()`, `eval`, `exec`, `__import__`, `import_module`, `__dict__` in the function | **`cannot tell`** for every changed item of its own module and of the modules that module imports |

`cannot tell` is never folded into "no conflict", and never into "conflict". Also `cannot tell`: a module whose
top-level code changed, for the functions that read names of it; a function with no read record (defined twice,
or inside an `if` at module level). A Python file that does not parse is listed in `project.*.files_not_parsed`:
nothing in it was compared.

### What "does not collide" means, and what it does not

`rtcheck <command> --help` prints the same list for every command below.

The tool **sees**:

- each function's checking tree and code: which functions a change wrote, whatever the layout or their place in the file;
- interfaces, as listed above;
- the reads that the text settles, as listed above;
- obligations of the kinds the checker checks: item access `a[i]`, division, shift; and a condition that a function
  moved to its callers, at call sites whose arguments are constants.

It **does not see**:

- **behaviour that changes inside an unchanged interface**: a function that now returns other values of the same
  kind, raises something else, or does its work in another order. If A changes what `price()` returns from net to
  gross and keeps `-> int`, and B adds a caller, nothing is reported;
- calls through a receiver that is not resolved (`obj.method()`), getattr with a computed name, reflection,
  monkey-patching that the project does not show. Where one of these may touch a change, the edge is `cannot tell`;
  where the tool has no trace of the read at all (a callback passed around, a name built from text), nothing is said;
- files that are not Python (configuration, templates, data, C extensions), and **what tests expect**;
- a renamed or moved file or function: it is `removed` and `added`. Folders without `__init__.py` (namespace
  packages) are not followed;
- whether declared types are consistent. **This is not a type checker**: an annotation is a claim. Its text is
  compared between versions; it is not checked against what callers pass (`cli/NOTES.md`, section 8, says what a
  type-check mode would have to add).

**`no conflict found` means**: no function written by both, no changed interface read through a resolved edge by
code that the other side wrote, and no checked obligation worse in the merge result. It does **not** mean that the
merged program does what both authors intended. Run the tests.

### `check --project`: the project as context

```sh
rtcheck check pkg/core.py --project            # the nearest pyproject.toml / setup.py / setup.cfg above, else the git top
rtcheck check pkg/core.py --project ROOT --typeshed /path/to/typeshed
```

Without `--project` every function is read alone in its module, as the index hashes it: that stays the default,
and the index is always looked up by that hash. With `--project` a function that is a unit of the project (a
top-level function or a method of a top-level class, defined once) is checked with the project around it: the
checked interfaces of the functions it calls, the facts of its class's attributes, module-level maps that nothing
changes. `header.context` says what the project is; **every function says in `context.mode` whether its sites came
from `project` or from `module`**, with `why` when it fell back (nested, defined twice, bytes that are not the
working tree's). `context.interfaces_used` lists the callee interfaces with their hashes; `context.call_sites`
lists calls to functions whose result holds only under a condition on the arguments, with `met`, `violated`
(constants that break it) or `not shown` (an argument is not a constant: nothing checks it).

`--typeshed DIR` (or `RTCHECK_TYPESHED`) reads the stubs of a typeshed checkout and the project's richer
annotations as claims (`pyport/declared.py`); a result that rests on one lists the assumption (`declared`, `stub`).
typeshed is not bundled. The multi-agent commands below never use it.

```
context: project /repo (the top of the git repository): 16 functions in 3 modules; typeshed: none
pkg/core.py: 10 function(s)
  uses_helper  L42-43  hash 8894e2604829faf0  index: no index configured  [project context: 1 interface(s) used]
    index    L43    planned with no assumption   `helper(x)[1]`
```

Without `--project` the same site is `unknown: the result of a call`.

```
$ rtcheck check pkg/core.py
  uses_helper  L42-43  hash 8894e2604829faf0  index: no index configured
    index    L43    unknown: the result of a call   `helper(x)[1]`
```

### `deps`: what a function reads, and who reads it

```
$ rtcheck deps pkg/app.py::share
pkg/app.py::share  L9-10  (the working tree: 16 functions in 3 modules)
  hashes: core_tree 998df0c89042  own_tree 998df0c89042  code 2b9dd61b0ac4  signature d098deafe778  checked_interface 6e75d314bc22  key 4e57e9320188
  declared: (a: int, b: int)
  reads:
    call      pkg.core:ratio  checked interface 03c9f6faadba (known int)
    item      pkg.core:ratio  def, name  hash d098deafe778
    import    pkg.app:ratio  import, name  hash f9427a633278
    gateway   pkg.app  446cd43d55f1  top-level code 700e0adf3465
    gateway   pkg.core  3b83a77ac8fd  top-level code 700e0adf3465
  read by: 0 resolved, 1 cannot tell
    cannot tell: pkg/app.py::dyn: the function uses getattr with a computed name
```

`hashes.core_tree` is the index's key; `own_tree` the same without module constants (write conflicts compare it);
`code` a hash of Python's syntax of the def; `signature` the item's hash; `checked_interface` the checker's
interface hash; `key` the hash under which a checking result may be reused (the project tree with the checked
interfaces of everything it calls). JSON: `function`, `reads` (`calls`, `items`, `constants`, `imports`,
`gateways`, `not_resolved.members`, `not_resolved.dynamic`), `read_by` (`resolved`, `cannot_tell`), `context`.

### `impact`: what the current change does (run it before you commit)

`impact` compares the working tree with `HEAD` (`--worktree`, the default), the staged version with `HEAD`
(`--staged`), or the working tree with any revision (`--diff REV`).

```
$ rtcheck impact
impact of the working tree against 9750b6bc3395: 1 function(s) written, 1 interface(s) changed, 1 other function(s) invalidated; rechecked 2 of 16
  written  pkg/core.py::scale  [changed]  interface: parameter order
  interface pkg.core:scale (def): parameter order
    read by pkg/app.py::run L5 (name): NOT written in this change
    cannot tell: pkg/app.py::dyn: the function uses getattr with a computed name
  invalidated pkg/app.py::run: the checked interface of pkg.core:scale changed
  recheck: 2 of 16 function(s) (1 written, 1 invalidated); 0 worse, 0 better, 0 site(s) as before
```

- `written`: functions whose tree or code changed, were added or removed, each with what happened to its interface
  (`same`, or the kinds of change: `parameter order`, `parameters added: x`, `parameters removed: x`,
  `parameter kinds`, `default values`, `declared types`, `decorators`, `async or generator`, `checked result: …`,
  `value`, `removed`);
- `interfaces`: every changed interface with its `readers` (resolved; `written_in_this_change` says whether the
  change already updated that reader) and `cannot_tell`;
- `invalidated`: the functions elsewhere whose **key** changed although their own text did not, with the reason.
  These and the changed functions are exactly what is checked again (`rechecked.functions` of `rechecked.of`);
- `rechecked.worse` / `better` / `moved_to_caller` / `new_unknown`: sites compared between the old and the new
  version of each rechecked function (matched by kind, text and order);
- `call_sites`: calls where a callee's moved precondition is `violated` or `not shown` and was not so before.

`--fail-on worse`, `--fail-on readers` (a reader of a changed interface was not updated), `--fail-on cannot-tell`.

### `claim`, `release`, `claims`: say what you will change before you start

```
$ RTCHECK_AGENT=alice rtcheck claim pkg/core.py::scale --interface changes --intent "swap the parameters"
claim fb45950352f2d93d of alice: 1 function(s), interface changes  -> .rtcheck/claims/fb45950352f2d93d.json

$ RTCHECK_AGENT=bob rtcheck claim pkg/app.py::run --interface stays
claim 43d8d7a9112111e4 of bob: 1 function(s), interface stays  REFUSED, nothing written
  DEPENDENCY with claim fb45950352f2d93d of alice: 1: pkg/app.py::run reads pkg.core:scale (name)
    do: agree on the new interface first, or let one claim finish before the other starts
```

A target is `PATH::FUNCTION`, a file (every function in it and whatever is added to it) or a folder (every Python
file below it). The agent's label comes from `--agent`, `RTCHECK_AGENT` or `git config rtcheck.agent`.

A claim is one small JSON file, `.rtcheck/claims/<id>.json`, with a random id, sorted keys, LF line ends and
forward slashes: the same bytes on every platform. It is an ordinary file of the repository, so claims travel
through git with no server, two branches never write the same file (they merge without conflicts), and worktrees
and clones see each other's claims as soon as the commits that hold them are fetched. **The tool commits and pushes
nothing**; `--stage` runs `git add` on the file.

```json
{
 "agent": "alice",
 "base": "8a6366331ed3fc97d9e3a5135d2fd1fc8a2597fc",
 "created": "2026-12-21T10:53:44Z",
 "files": [],
 "format": 1,
 "given": ["pkg/core.py::scale"],
 "id": "fb45950352f2d93d",
 "intent": "swap the parameters",
 "interface": "changes",
 "targets": [{"function": "scale", "path": "pkg/core.py", "item": "pkg.core:scale",
              "hash": "9854af4c…", "own": "9854af4c…"}]
}
```

`base` is the commit the work starts from; `targets` hold each function's hashes at claim time (`hash`: core tree,
`own`: without module constants); `files` lists paths that are claimed whole; `interface` is `stays`, `changes` or
`unspecified`; a forced claim also has `overrides` (the ids it collides with), a released one `released` (a time).

A new claim is compared with the open claims of **other** agents, on the dependency records of the working tree:

| Collision | When | Effect |
|---|---|---|
| `write` | the same function, or a function in a file that the other claims whole | refused (exit 1) |
| `dependency` | one claim says `--interface changes`, and a function of the other reads that interface through a resolved read | refused (exit 1) |
| `possible` | the same, where the claim that owns the interface is `unspecified` | written, with a warning |
| `cannot tell` | the same through a read that is not resolved | written, with a warning |

`--force` writes a refused claim anyway and records what it overrides. `release ID` (a unique start of the id is
enough) or `release --all` marks claims as released; the file stays, so that an open copy on another branch is
overruled when the two meet, and `--delete` removes it. `claims` lists the claims of the working tree and of
every local and remote-tracking branch (`git ls-tree`: nothing is checked out or fetched; `--no-refs`: the working
tree only), the collisions between open claims of different agents, and for each claim why it is **stale**:

- its base commit is not an ancestor of `HEAD` (or is not in this repository);
- a target is not the code that was claimed: changed in `HEAD` since the claim (a hash does not say by whom), or
  differs in the working tree, or is gone.

Two agents in two clones can claim the same function at the same moment: without a server nothing can prevent
that. `claims` shows the pair as a collision as soon as both files are visible in one clone, and `guard` and
`merge-check` do not depend on claims being right.

### `merge-check`: two changes of one base, before they are merged

```
$ rtcheck merge-check main a-constant b-constant          # or: rtcheck merge-check --into main [BRANCH]
merge-check base 942b15e43e17  a 69ee3f237b18 (a-constant)  b 133474ad2ab7 (b-constant)
git's text merge: clean (1 file(s) changed by both)
write conflicts: 0
dependency conflicts: 2 (2 that git's text merge does not show)
  DEPENDENCY a changed pkg.core:LIMIT (value); b added pkg/app.py::cap2, which reads it (name); text merge: clean: git merges both files without complaint
  DEPENDENCY a changed pkg.core:LIMIT (value); b added pkg/core.py::wrap, which reads it (name); text merge: clean: git merges both files without complaint
semantic conflicts: 1; rechecked 1 of 18 function(s) (those whose key is new in the merge result)
  SEMANTIC pkg/core.py::wrap L58 division `n % LIMIT`: planned in b -> unknown in the merge result
cannot tell: 0
```

It reads the three commits with `git ls-tree` and `git cat-file`; **nothing is checked out, and no ref, index entry
or file of the working tree changes** (a test compares them before and after). How each part is computed:

1. **Write**: for every function, `own` and `code` of A and of B against the base's. Changed (or removed) in
   both, and not to the same result: a write conflict. The same for module-level names and class attributes that
   both rebound. `text_merge` says whether git would have stopped at that file.
2. **Dependency**: the interfaces that A changed or removed (items whose hash differs, units whose checked
   interface differs, modules whose top-level code differs) against the reads of every function that B changed or
   added, in B's version; and the other way round. An interface that both changed to the same result is left out.
   A resolved read is a `dependency_conflict`; a member or dynamic read is `cannot_tell`.
3. **Semantic**: the merge result is built in memory: a file that one side changed is that side's, a file that
   both changed goes through `git merge-file -p` on three temporary files below the cache folder. If a Python
   file cannot be merged as text there is no merge result, and `semantic.state` is `not checked` with the reason.
   Otherwise the functions whose **key** in the merge result is none of the base's, A's and B's are checked again
   (`semantic.recheck.functions` of `.of`), each against the side whose text it is. `semantic.worse`: a site that
   had a plan there and has none in the merge result. `semantic.call_sites`: a call in code that A or B wrote
   where a callee's moved precondition is `violated` or `not shown` in the merge result and was not in its own side.

Exit status 0 when it ran; 1 with `--fail-on conflict` (a write, dependency or semantic conflict, or a Python file
that git cannot merge) or `--fail-on cannot-tell`.

### `guard` and `hook`: one call before a commit

`guard` is `impact --staged` and the claims in one exit status. It ends with 1 and prints the reason and what to
do when the staged change

- writes a function that an open claim of **another** agent holds;
- changes an interface that a function claimed by another agent reads (through a resolved read);
- makes an obligation that had a plan `unknown` or `not tried`, or passes constants that break a callee's moved
  precondition, or loses a call site that was `met`.

`cannot tell` edges into claimed functions, calls whose precondition is `not shown`, functions written without a
claim, and a missing agent label are **warnings**: printed, exit 0.

```
$ RTCHECK_AGENT=bob rtcheck guard
guard (agent bob): BLOCKED, 1 reason(s)
  BLOCKED write: claimed by another agent: 1 function(s) of this commit are claimed by alice (swap the parameters)
    pkg/core.py::scale
    do: take these functions out of the commit, or agree with alice and let that claim be released first
```

`rtcheck hook install [--agent LABEL] [--tool PATH]` writes a git `pre-commit` hook that runs `guard`. Nothing is
installed unless this command is given; a hook that the tool did not write is left alone unless `--force` is
given; `hook show` prints the file without writing it; `hook uninstall` removes only the tool's own hook. The hook
is a small Python file with LF line ends (no shell syntax); its first line names the interpreter (`python3`;
`python` on Windows, where Git runs hooks through its own `sh`; `--python NAME` changes it). If the zipapp is no
longer where the hook expects it, the hook fails and says so. **The hook was run on macOS only.**

### The cache of dependency records

Below the cache folder (`RTCHECK_CACHE_DIR`, or the platform's, see "Bytes, paths and platforms"), in
`deps/<tool hash>-py<version>/`:

| What | Key | Size seen |
|---|---|---|
| `files/`: one record per file (its functions' hashes) | the file's blob hash | urllib3: 115 records, 1.3 MB |
| `states/`: one record per version of the code base (every function's reads and key, the items, the gateways) | the hash of its (path, blob) list | urllib3 (1,677 functions): 3.3 MB each; the newest 40 are kept |
| `faces.jsonl`: checked interfaces | the trees of a cycle of calls and the interfaces below it | urllib3, two releases: 0.8 MB |
| `results.jsonl`: checking results | a function's key and the hash of its text | urllib3, two releases: 0.3 MB |

Every key is a hash of content, so a record is never stale; a new build of the tool (another tool hash) starts an
empty cache. `--no-cache` neither reads nor writes. `check --project` does not use it.

### Measured on real history (this Mac, Python 3.15.3, one process)

`scratch/cli2/measure.py` (not in git) made a repository of three consecutive releases each of `urllib3`,
`requests` and `attrs` (the extracted sdists: parsed only, never run) and, for each pair of consecutive releases,
cut the real change into two halves as if two agents had each done one half from the same base: every changed
**file** to A or B; in every changed file every changed **function** to A or B; every **hunk** of the line diff to
A or B. 3 random cuts per way and pair, `merge-check` on each.

| Change | Cut by | Cuts | git merges the text | Cuts with a write conflict (conflicts; of them in text git merges) | with a dependency conflict (conflicts; of them where git says nothing) | with a semantic conflict (sites) | with `cannot tell` (edges) | Merge result checked | Recheck set: least / median / most |
|---|---|---|---|---|---|---|---|---|---|
| urllib3 2.6.2 -> 2.8.0 | file | 3 | 3 | 0 (0; 0) | 3 (18; 18) | 0 (0) | 3 (145) | 3 | 6 / 10 / 16 of 1636 |
| urllib3 2.6.2 -> 2.8.0 | function | 3 | 0 | 1 (1; 1) | 3 (27; 16) | 0 (0) | 3 (185) | 0 | - |
| urllib3 2.6.2 -> 2.8.0 | hunk | 3 | 3 | 3 (107; 107) | 3 (17; 17) | 0 (0) | 3 (275) | 3 | 75 / 117 / 125 of 1636 |
| urllib3 2.8.0 -> 2.8.1 | file | 3 | 3 | 0 (0; 0) | 0 (0; 0) | 0 (0) | 2 (6) | 3 | 7 / 7 / 8 of 1677 |
| urllib3 2.8.0 -> 2.8.1 | function | 3 | 0 | 0 (0; 0) | 0 (0; 0) | 0 (0) | 3 (14) | 0 | - |
| urllib3 2.8.0 -> 2.8.1 | hunk | 3 | 2 | 3 (147; 145) | 1 (1; 1) | 2 (2) | 3 (43) | 2 | 47 / 57 / 57 of 1677 |
| requests 2.32.3 -> 2.34.1 | file | 3 | 3 | 0 (0; 0) | 3 (181; 181) | 0 (0) | 3 (5511) | 3 | 13 / 13 / 16 of 635 |
| requests 2.32.3 -> 2.34.1 | function | 3 | 0 | 0 (0; 0) | 3 (398; 147) | 0 (0) | 3 (8023) | 0 | - |
| requests 2.32.3 -> 2.34.1 | hunk | 3 | 3 | 3 (206; 206) | 3 (262; 262) | 3 (6) | 3 (9403) | 3 | 40 / 41 / 62 of 635 |
| requests 2.34.1 -> 2.34.2 | file | 3 | 3 | 0 (0; 0) | 0 (0; 0) | 0 (0) | 0 (0) | 3 | 0 / 0 / 0 of 635 |
| requests 2.34.1 -> 2.34.2 | function | 3 | 3 | 0 (0; 0) | 0 (0; 0) | 0 (0) | 0 (0) | 3 | 0 / 0 / 0 of 635 |
| requests 2.34.1 -> 2.34.2 | hunk | 3 | 3 | 0 (0; 0) | 0 (0; 0) | 0 (0) | 0 (0) | 3 | 0 / 0 / 0 of 635 |
| attrs 25.3.0 -> 25.4.0 | file | 3 | 3 | 0 (0; 0) | 3 (46; 46) | 0 (0) | 3 (144) | 3 | 0 / 0 / 0 of 869 |
| attrs 25.3.0 -> 25.4.0 | function | 3 | 3 | 0 (0; 0) | 3 (32; 32) | 0 (0) | 3 (282) | 3 | 0 / 0 / 0 of 869 |
| attrs 25.3.0 -> 25.4.0 | hunk | 3 | 3 | 3 (33; 33) | 3 (67; 67) | 0 (0) | 3 (715) | 3 | 7 / 9 / 13 of 869 |
| attrs 25.4.0 -> 26.1.0 | file | 3 | 3 | 0 (0; 0) | 0 (0; 0) | 0 (0) | 3 (31) | 3 | 0 / 0 / 0 of 887 |
| attrs 25.4.0 -> 26.1.0 | function | 3 | 3 | 0 (0; 0) | 1 (1; 1) | 0 (0) | 3 (32) | 3 | 0 / 0 / 0 of 887 |
| attrs 25.4.0 -> 26.1.0 | hunk | 3 | 3 | 3 (11; 11) | 2 (2; 2) | 0 (0) | 3 (19) | 3 | 3 / 4 / 4 of 887 |

Cut by file, all 18 cuts: git's text merge was clean in 18; 0 had a write conflict (0 of them with one in text that git merges), 9 a dependency conflict (9 with one that git's merge does not show; 245 of 245 such conflicts in all), 0 a semantic conflict, 14 at least one `cannot tell`; in 9 cuts git merged the text cleanly and the tool reported a conflict.
Cut by function, all 18 cuts: git's text merge was clean in 9; 1 had a write conflict (1 of them with one in text that git merges), 10 a dependency conflict (10 with one that git's merge does not show; 196 of 458 such conflicts in all), 0 a semantic conflict, 15 at least one `cannot tell`; in 4 cuts git merged the text cleanly and the tool reported a conflict.
Cut by hunk, all 18 cuts: git's text merge was clean in 17; 15 had a write conflict (15 of them with one in text that git merges), 12 a dependency conflict (12 with one that git's merge does not show; 349 of 349 such conflicts in all), 5 a semantic conflict, 15 at least one `cannot tell`; in 14 cuts git merged the text cleanly and the tool reported a conflict.

These are halves of one real change, so they depend on each other far more than two independent tasks would: the numbers show what the tool reports, not how often real agents collide. Whether each reported conflict would have broken the program was **not** judged, except for the planted ones below.

**Planted on the newest release of each** (A edits one file, B appends a function `_rt_planted` to another file that already reads the target by name):

| Package | Planted | Cases | Reported as a dependency conflict | git's text merge clean | As expected |
|---|---|---|---|---|---|
| urllib3 | parameter order under a new reader (a conflict) | 4 | 4 | 4 | 4 of 4 |
| urllib3 | body edit under a new reader (no conflict) | 4 | 0 | 4 | 4 of 4 |
| urllib3 | constant under a new reader (a conflict) | 2 | 2 | 2 | 2 of 2 |
| requests | parameter order under a new reader (a conflict) | 4 | 4 | 4 | 4 of 4 |
| requests | body edit under a new reader (no conflict) | 4 | 0 | 4 | 4 of 4 |
| attrs | parameter order under a new reader (a conflict) | 4 | 4 | 4 | 4 of 4 |
| attrs | body edit under a new reader (no conflict) | 4 | 0 | 4 | 4 of 4 |


**Time** (one process, seconds of wall clock; cold = empty cache, warm = the best of three runs after it, no cache = `--no-cache`):

| Change | Command | Cold | Warm | No cache | Cache after it |
|---|---|---|---|---|---|
| urllib3 2.8.0 -> 2.8.1 | `impact --diff` | 15.83 | 0.53 | 13.66 | 119 files, 9,094,199 bytes |
| urllib3 2.8.0 -> 2.8.1 | `merge-check` | 17.35 | 0.34 | 18.37 | 121 files, 15,817,580 bytes |
| requests 2.34.1 -> 2.34.2 | `impact --diff` | 4.51 | 0.39 | 5.12 | 41 files, 2,868,592 bytes |
| requests 2.34.1 -> 2.34.2 | `merge-check` | 7.57 | 0.5 | 8.45 | 43 files, 5,255,212 bytes |
| attrs 25.4.0 -> 26.1.0 | `impact --diff` | 10.95 | 0.32 | 11.53 | 70 files, 4,043,537 bytes |
| attrs 25.4.0 -> 26.1.0 | `merge-check` | 12.99 | 0.4 | 12.33 | 72 files, 7,155,349 bytes |


The times are the first of three runs of the table; the machine was busy with other work throughout. In the two
later runs, under a load average of about 18, the same cold runs took between 2.6 and 194 seconds and the warm ones
between 0.2 and 4.2: take the table as the order of size, not as a benchmark. A cold run works out the records of
two versions (`impact`) or four (`merge-check`: base, A, B and the merge result) of the whole code base; after an
edit of one file with the records of `HEAD` in the cache, `impact` on urllib3 took 2.1 seconds, and 0.2 when
repeated. The cuts above ran with a warm cache of file records and took 2 to 9 seconds each when the machine let
them.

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
  shell. git is called by argument list, and only for `--diff`, `--staged`, files that have CR LF, and the
  multi-agent commands (which read commits, the index and branches, and write nothing but a claim file or the hook).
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
python3 -I cli/tests.py                   # 25 checks and 25 planted faults; needs git; 35 minutes on the efficiency cores of a busy machine
python3 -I cli/tests.py --only agents     # the build and the six checks of the multi-agent commands, with their 13 faults
python3 -I cli/tests_go.py                # Rattle types in Go, go build and merge-check for Go; needs Go; half a minute
python3 -I cli/tests_python_types.py      # Rattle types in Python; half a minute
python3 -I cli/tests_java_types.py        # Rattle types in Java; needs a JDK 21
python3 -I cli/tests_kotlin_types.py      # Rattle types in Kotlin; needs the Kotlin compiler too
python3 -I cli/tests.py --update-golden   # after a change of the output that is meant: review cli/golden
```

`cli/tests.py`'s head lists what is checked; `cli/tests_multi.py` holds the checks of the multi-agent commands
(the workflow runs them through `cli/tests.py`: no index, no network). Every planted fault breaks one thing in the tool and must make its
check fail.

## Limits

- **Windows and Linux are untested** until `cli/ci/cli.yml` runs. The rules above are written for them; none was
  seen to work there.
- **Python only.** Other languages' files say `language not supported in this build`.
- **By default a function is read alone in its module**: no project, no typeshed stubs, no interfaces of callees.
  The survey that filled the index had all of these, so it proved obligations that the default leaves `unknown`.
  `--project` adds the project and `--typeshed DIR` the stubs; the index is still looked up by the hash of the
  function alone.
- **The multi-agent commands compare what the records hold** (functions, interfaces, resolved reads, checked
  obligations). "What "does not collide" means, and what it does not" above is the list; `cannot tell` is not
  `no conflict`, and `no conflict found` is not "the merged program is right".
- **Not a type checker.** A declared type is a claim; nothing compares it with what callers pass.
- **Claims are advisory and travel through git.** Two clones can claim the same function before either sees the
  other; nothing but a server could prevent it.
- **A moved precondition is checked at a call only when the arguments are constants**; otherwise the call says
  `not shown`.
- **A cold run on a new version of a large code base takes seconds** (see the times above): every function's
  reads and key are worked out once per version of the code base.
- **The hook and the claims were run on macOS only.**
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
