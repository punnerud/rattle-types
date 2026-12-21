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
