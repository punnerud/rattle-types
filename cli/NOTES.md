# Notes on the tool of `cli/`

Decisions, what the bundled code depends on, and patches proposed for the folders that `cli/` may not edit.
`cli/README.md` is for a user of the tool; this file is for whoever changes it.

## 1. The working tree's hashes are not the index's (found while building this)

`cli/build.py` runs the sources on a fixed sample before it packs them, and compares with the pinned hashes of
`cli/sample/expected.json`. The pin was written from commit `4a0df57` (`--source HEAD`), whose hashes are the ones of
the standard-library index in `scratch/index2/out` (284 of 284 functions of five library files have a record there).

With the uncommitted changes that were in the working tree while this was written, **every Python core-tree hash is
another one**: 0 of the same 284 functions are found in the index, and all 14 functions of the fixed sample differ in
their hashes and in nothing else. The cause is in `shared/tree.py`: `Function` got a new field (`given: tuple = ()`),
and `shared/hashing.py`'s `text` writes every field of a node but `at`, so the text of every function grew by `[],`.
(`Fits` and the `overflow` obligation come with the same patch and do not touch Python's trees.)

So a zipapp built from that working tree would look every function up under a hash that no existing index holds, and
every answer would be `not found`. The build refuses (`--accept-hash-drift` overrides it, and the tool then says
`pinned: false`); the zipapp in `scratch/cli/dist` was built with `--source HEAD`.

Proposed patch (one of):

- `shared/hashing.py`, in `text`: leave a field out when it has its default and was added after `trees-1`
  (`given`, when it is `()`), as `reuse_key` in the same patch already does for the reuse key; or
- raise `FORMAT` to `trees-2`, rebuild every index, and run `python3 -I cli/build.py --repin`.

Either way a test in `shared/`'s own suite should pin a few Python hashes; today nothing there notices.

## 2. What the zipapp holds

The explicit list is `MANIFEST` in `cli/app/info.py`:

- `shared/`: everything but nothing else of the repository's languages (`assume, borrow, check, demand, formulas,
  hashing, linear, project, prove, templates, tree, types`);
- `pyport/`: `loose` (the lowering), `lang`, and what `loose` imports at the top: `refute` and through it `core`,
  `check`, `evaluate`, `front`, `layout`. Not `project`, `declared`, `mapkeys`, `lock`, `index`: the tool reads each
  function alone in its module;
- `index/`: `coretree`, `features`, `store`, `validate`, `files`, `query`;
- `antt/src/{Core,Eval,Floor}.antt` as data, for `--antt`;
- `cli/app` and the fixed sample.

The build stops if the packed sources do not run on the fixed sample, so a missing module is found at build time
(this is how `shared/project.py`, which `shared/check.py` imports inside a function, got on the list).

## 3. Operating-system dependencies in `shared/`, `pyport/`, `index/` (the bundled files)

Found by reading every use of `os`, `open`, `__file__`, `subprocess`, `sys`, `time`, `random`, text encodings and
line splitting in the 29 bundled files. None of them uses `fork`, `resource`, `signal`, symlinks or a shell.

| Where | What | Effect outside a Mac checkout | In `cli/` |
|---|---|---|---|
| `index/coretree.py` `rules()` | opens its own sources beside `__file__` | fails inside a zipapp on every platform (the sources are not files) | the build computes the same number from the same texts; `info.seed_rules()` puts it in `coretree._RULES` |
| `pyport/index.py` (module level) | `files_digest` opens `../antt/src/*.antt` at import | cannot be imported from a zipapp | not bundled; nothing bundled imports it (`index/validate.py` does so only inside `from_lock`, which the tool never calls) |
| `shared/prove.py` `Antt.__init__` | default binary `…/build/cargo-mac/release/antt`; Rattle expected at `home/../rattle`; `os.path.relpath` for the mounts | the default path is a Mac build's; `relpath` raises `ValueError` on Windows when the folders are on two drives | `anttrun.Local` subclasses `Antt` and sets the same fields from absolute paths; `accepted` is used unchanged |
| `shared/prove.py` `Antt.accepted` | writes `.antt` files in text mode (CR LF on Windows); `p.stderr.decode()` | whether AnTT reads CR LF sources is not known here; a non-UTF-8 error text would raise in the error path | not worked around; `--antt` is tested on macOS only |
| `shared/demand.py` `suggest` | default file below `__file__/../scratch/c` | inside a zipapp the open fails and is caught: no suggestions | the tool passes no suggestions |
| `index/store.py` `Dir` | `f"{root}/{name}"`, `root.rstrip("/")` | fine on Windows for ordinary paths; not for `\\?\` long paths | the tool has its own `DirFetch` (`os.path.join`, long paths) |
| `index/store.py` `Http` | asserts `http://127.0.0.1` or `localhost`; fixed time-out; no cache; a 404 is an exception like any other | cannot read a remote index | the tool has its own `HttpFetch` |
| `index/query.py` `open_index` | a place is a URL if it starts with `http`; default `scratch/index2/out` | a folder named `http…` is taken for a URL | not used; the tool has no default index |
| `pyport/lang.py` | `PYTHON.version` is the running interpreter's | part of reuse keys, not of any tree or hash | none needed; the self-test's hash is the same on 3.12 to 3.15 here |
| `shared/hashing.py`, `index/features.py` | `repr` of constants, sets sorted before hashing, `utf-8` with `surrogatepass` | none found: the same on every platform and hash seed | the pinned sample checks it |
| `index/coretree.py`, `pyport/loose.py` | recursion over the tree; `RecursionError` is caught in the lowering only | the depth at which Python gives up differs by platform and version, so a very deeply nested function may hash on one platform and not on another | the tool reports such a file as `syntax error` (with the reason) and such a function's sites as not tried, never a crash |
| every bundled `open` | binary, or `encoding="utf-8"` given | none | |

`taskpolicy`, `/usr/sbin`, and fixed paths below `/Volumes` exist in `survey/` and `pyport/declared.py`; neither is
bundled.

### Proposed patches (not applied: `cli/` may not edit these folders)

1. `index/coretree.py`: let `rules()` read through the loader, so that it works from a zip:
   ```python
   import pkgutil
   for package, name in (("index", "coretree.py"), ("pyport", "loose.py"), ("pyport", "lang.py"), ("shared", "tree.py"), ("shared", "hashing.py")):
       data = pkgutil.get_data(package, name).replace(b"\r\n", b"\n")
   ```
   The `replace` matters by itself: a Windows checkout with `core.autocrlf=true` has CR LF in these files, and
   `rules()` hashes their bytes, so it would give another number there than on Linux for the same commit (read from
   the code; not run on Windows).
2. `shared/prove.py`: let `Antt` take the mounts as a parameter (absolute paths allowed), and write the theorem
   files with `newline="\n"`.
3. `index/store.py`: put a build number (or the hash of all shard hashes) in `meta.json.gz`. The tool's cache can
   then be exact; today it trusts a cached shard for an hour unless the meta file changed (it changes only when the
   rules or the sources do).
4. `shared/hashing.py`: see section 1.

## 4. Decisions

- **Alone in its module.** A function is lowered and checked as the index hashes it: no project, no stubs, no
  callee interfaces. The finding is then about exactly the tree that the hash names, and no file but the one given
  is read. The price: fewer plans than the survey found with the whole library and typeshed around a function.
- **`planned`, not `proved`.** `shared/prove.py` plans a proof and would call the result `proved` once AnTT accepts
  it. The tool has no AnTT inside, so `proved` and `moved` become `planned`. With `--antt` the plans go through
  `shared/demand.results`, and what comes back as proved is `proved (local)`.
- **`moved_to_caller` is a field of its own.** A plan that moves the condition to the caller holds only if every
  caller meets the precondition; the status word alone would not say so.
- **A site is `validated` only by a row that matches it.** The index's rows number their obligations in the
  order of `survey/sample.py`'s `sites`; `pyadapter.syntactic_sites` repeats that order. A row is put on the sites
  only if it has as many obligations as the function has sites, of the same kinds in the same order, each on the
  same line of the function. Two sources with one hash may differ inside what the lowering turns into `Unknown`, so
  without the line check a row's "obligation 2" could land on another site. A row of a lock file has no lines and is
  shown for the function only.
- **The context of a row is not compared.** The tool cannot compute a context hash (it does not resolve callees), so
  it shows every row stored for the hash with `context_checked: false`.
- **CR LF.** One call of `git hash-object` on a working-tree file that has CR LF decides: if git would store the LF
  form, the LF form is hashed (`crlf-normalised`); else the bytes are kept (`crlf-kept`) and the record says why.
  A file without CR LF costs no call. Core-tree hashes never depend on it.
- **The byte order mark stays** in the bytes, as it does in git's blob. The core-tree hash ignores it. The anchor of
  a function covers its own lines, so only a function that starts on line 1 has another anchor in a copy with a mark.
- **`--diff`.** git lists the files (and renames, and untracked files); both versions of each are hashed whole. A
  function is reported if its hash is not among the old file's hashes. `text_changed` is the hint: whether the bytes
  of its lines are among the old file's anchors. A function that moved from one file to another without a rename of
  the file is reported as added.
- **`--jobs`.** One file per task, `spawn` on every platform (the only start method that Windows has), index lookups
  in the parent. With `--antt` it is 1: the kernel's project folder is one.
- **The zip is stored, not deflated**, because deflate's bytes depend on the zlib of the Python that builds.
- **Exit 3 for a failing self-test**: the tool does not work on that platform.
- **No default index, and no fallback**: a failure to read the index is a status of its own for every function and
  is met once per run.
- **`pyport/refute.py` is bundled and not called.** Its counterexamples (a run of the repository's evaluator) would
  be a sixth status; the first version keeps to the five words that were asked for.

## 5. Privacy of an http(s) index

A lookup asks for shard files by name. The server sees the first 8 bits of a core-tree hash (`valid/`), 12 bits for
records, and for `similar` the 12-bit prefixes of up to 10 feature hashes. No source text, path or name is sent. The
user agent is the tool's name and version.

## 6. Not measured or not done

See `cli/README.md`, "Limits". In short: Windows and Linux have not run; no AnTT binary for them was tried; no
project context; Python only.

## 7. Several agents on one code base (version 0.2.0, schema 2)

`cli/app/context.py` (the records), `gitio.py` (versions read through git), `collide.py` (comparisons and claims),
`multi.py` (the commands). `cli/README.md` has the user's view; these are the decisions.

- **Two notions of "the same function".** The core-tree hash (the index's key) covers the module constants that a
  function names, so a constant changed by A and a body changed by B would both look like "written". `own` is the
  same tree without the constants: that is what a write conflict compares. And because the lowering turns what the
  checker does not read into `Unknown`, two different bodies can have one tree; `code` (a hash of Python's own
  syntax tree of the def, without places and docstring) is compared as well. `code` may differ between Python
  versions, so it is compared only inside one run and the cache is per Python version; a claim's staleness uses
  `own` alone.
- **Interfaces are items.** An item is a module-level name or a class member. Its hash is syntactic (signature
  with defaults, decorators and annotations as text; class head; the binding statements of a value; an import's
  target), because that is what another agent's code can break on, whatever the checker reads from it. A unit of
  the project also has the checker's own interface hash (`shared/project.py`, `Interface.digest`). Both count.
  A class's hash leaves its member list out: members are items of their own, so that adding a method does not
  flag every user of the class.
- **A module that becomes open as a whole** (a star import, `globals()` at module level) does not change the hash
  of every name in it: on attrs 25.4.0 that made every def of `_next_gen.py` an "interface change" with dozens of
  false dependency conflicts. It is a change of the module (`names that may be rebound`), and readers of the
  module get `cannot tell`. A single name that another module assigns to does change that name's hash.
- **Reads have three strengths**, and only the first makes a conflict: resolved (the text leaves one reading;
  `pyport/project.py`'s bindings with imports followed, plus decorated defs, classes, values, `self.x` through the
  bases that the project shows, and imports made inside a def), member (`.name` on something unresolved), dynamic
  (getattr with a computed name, `globals()`, `eval`, `exec`, `__import__`, `import_module`, `__dict__`). The last
  two are `cannot tell`. A member read matches every changed item whose last name is that name: coarse on purpose.
- **Gateways.** The checker's gateway (`P.gateway`: exports, top-level code, open names) is computed and shown by
  `deps`. For conflicts the tool uses a narrower hash of the module's top-level code that binds no name
  (`effects`), because names are tracked one by one: `info.top` holds every decorator and default of the module,
  and would flag every reader of a module when one decorated function is added. A changed `effects` is
  `cannot tell` for code that reads names of that module.
- **The key of a result** is `digest(project tree, {callee: checked interface}, which callees are in its own cycle,
  language)`. The project tree has the constants trimmed to those the body names (as `index/coretree.py` does)
  and holds the receiver's facts, so a change of a class's attribute sets invalidates the methods of the family.
  The recheck set of a merge is the functions whose key in the merge result is none of base's, A's, B's.
- **Checked interfaces are worked out for every unit**, not only for those that something calls: the other side
  may add the first caller. Each is cached under the hash of what it was worked out from (the trees of its cycle
  of calls and the interfaces below it), together with its step count, which `Project.below` needs for its budget.
- **Semantic conflicts compare the merge result with the side the text came from**, not with the base: what one
  side did alone is that side's `impact`. A function whose merged text is neither side's is compared with the base
  and says so.
- **Moved preconditions at call sites** are checked in `cli/` (context.py `call_sites`, `holds`): the checker's
  words (`b != 0`, `1 <= the length of xs`) are parsed and evaluated when the arguments at the call are literals:
  `met`, `violated`, else `not shown`. This is weaker than a real obligation at the call (patch 2 below).
- **Claims are files in the repository** (`.rtcheck/claims/<id>.json`, sorted keys, LF, forward slashes). A random
  id per file means two branches never write the same file, so they merge without conflicts. A release marks the
  file instead of deleting it, because a deletion on one branch loses against the open copy on another when the
  tool reads all branches; `--delete` exists for when every branch has the release. The tool reads claims from
  the working tree and from every local and remote-tracking branch with `git ls-tree`; it never fetches.
  **Two agents can claim the same function at the same moment in two clones**: nothing but a server could
  prevent that. `claims` shows such a pair as a collision as soon as both files are visible in one clone.
- **Exit status 1** also means "refused" (`claim`) and "blocked" (`guard`): the condition that these commands
  exist for holds. 2 and 3 are as before.
- **The hook is a Python file** whose first line names the interpreter. Git for Windows runs hooks through its own
  `sh`, which reads that line; `python3` often does not exist there, so the default name is `python` on Windows
  and `--python` overrides it. The hook file gets mode 0755 where files have modes. **Not run on Windows.**
- **`check --project` uses no cache** and, with `--typeshed`, `pyport/declared.py`. The multi-agent commands
  never use declarations beyond the kinds that parameter annotations name: with declarations a result can depend
  on a class or stub that is not in the function's key (`claims.member` is asked lazily), so keys would no longer
  be exact.
- **Paths** in these commands are git's: relative to the top of the repository, forward slashes. Links are
  resolved before a path is compared with the top (`source.below`).

### Known gaps (also in the README's limits)

- `locals_of` takes a name for local if it is bound anywhere inside the def, also in a nested def: a read of a
  module-level name that a nested function shadows is missed.
- A function inside an `if` or `try` at module level, a second definition of a name, and methods of nested
  classes are no units of the project (`Info.defs`): they are checked alone, and no call to them is resolved.
- Renames are not followed: a moved function is `removed` + `added`.
- Site matching between two versions of a function is by kind, text and order among equals. A new site with the
  same text before an old one shifts the order (seen on urllib3: one `worse` and one `better` for the same text).
- `guard` does not consult the index: "validated before, not now" is not a reason yet; only local plans are.
- A state's record is about 2 KB per function (urllib3: 3.3 MB for 1,677 functions); the cache keeps the newest 40.

### Proposed patches outside `cli/` (not applied)

1. **`shared/hashing.py`, `text`: a tree with declarations has no stable hash.** `tree.Function.claims` is an
   object (`pyport.declared.Unit`); `text` writes it as `Unit:<... object at 0x...>`, so `exact(f)` of the same
   function differs between two runs (checked: two builds of one module with `declared=` give two hashes).
   Skip the field as `at` is skipped, and let the adapter give a canonical form of what the claims say
   (`sorted((name, repr(ty)) ...)`), as `context.py` does around it today.
2. **`shared/check.py` and `shared/project.py`: a callee's moved precondition as an obligation at the call.**
   `Interface` gets `requires` (the preconditions over the parameters, in the digest); at a `tree.Call` the checker
   states one obligation per precondition with the arguments substituted, and `prove.py` plans it like any other.
   Then a call with a variable argument can be proved or moved on, and `cli/`'s constant-only evaluation goes away.
3. **`shared/project.py`, `Project.interface`: a hook for a store** (`get(key)`, `put(key, face, steps)`), in place
   of `cli/` writing into `faces`, `own` and `groups` from outside.
4. **`pyport/project.py`: expose the binding of a name** (`Modules.binding(mod, name)` giving def, class, value or
   import target also for decorated defs), and take defs inside a module-level `if`/`try` as units. `cli/`
   repeats part of `resolve` for this (`context.Reads.follow`).
5. **`shared/project.py`, `gateway`**: split `top` into "binds a name" and "only does something", so that a new
   decorated function does not change what importers see of the module.

## 8. A "type check" mode: what it would have to add (proposal; not built)

Today the tool is **not** a type checker. A parameter annotation gives the checker a kind (`int`, `list`, ...) as a
claim of the grade `declared`; a return annotation is read only by `pyport/declared.py` (`check --project --typeshed`),
as a claim about a call's result, and is never compared with what the function returns; nothing compares what a
caller passes with what the callee declares. `impact` notices that an annotation *changed* (as text) and nothing more.

A type-check mode would add, in this order:

1. **Arguments against declared parameters at resolved calls** (static). For every `tree.Call` the checker already
   has the kinds of the argument values (`V.kind`, with `tuple` shapes) and `pyport/declared.py` gives the callee's
   declared `Ty` per parameter. New: bind arguments to parameters (positional, keyword, defaults, `*args`), compare
   kind and shape, and report `matches`, `clashes` (both known and different) or `not known` per argument. A new
   obligation kind `argument` in `shared/check.py`, a `Result` for it in `prove.py` (no kernel: a comparison of
   kinds), and the site list of `pyadapter.py`. About 300 lines and their tests; 3 to 4 days.
2. **Returns against the declared return type** (static). At every `return`, `project.summary` already computes
   the kind; compare it with `declared.ty(node.returns)`. An obligation `result` per return. 1 to 2 days.
3. **The boundary check of DESIGN.md 9 ("designed, not built")**: where a value enters from code that is not
   checked (a stub, a library under the `boundary` policy, an unresolved call), insert or list the run-time test
   that the claim needs (`type(v) is tuple and len(v) == 2`), so that the result rests on `boundary` and not on
   `stub`. Needs the insertion pass in the adapter that milestone B left out; listing only (no insertion) is 2
   days, insertion with a reversible edit of the source about 2 weeks.
4. **What stays out even then**: unions of different kinds, protocols, generics beyond the item type, `TypeVar`,
   overload resolution beyond what `declared.pick` does. `declared.py` maps all of these to `any`, so this mode
   would say `not known` for them where mypy gives an answer. It would be a check of the kinds this checker has,
   not a replacement for mypy or pyright.

Estimate for 1 and 2 with tests and planted faults: one to one and a half weeks; with the listing form of 3, two
weeks. The honest name for the result is "kind check at call boundaries".
