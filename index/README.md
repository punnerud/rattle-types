# The lookup index

A static index of functions. You give it one function's source, and it answers separate questions:

1. **Which known functions are similar?** Found by fingerprint. Approximate; may miss.
2. **Is this exact code validated, and under which assumptions?** Found by the hash of the function's checking tree,
   plus a context. Exact: one key lookup.
3. **Where does that code live?** Every record is a pointer (repository, commit or tag, path, lines) with two hashes
   to check it by. The index stores no source code.
4. **Is this whole file known? What changed between two versions of it?** Found by the file's git blob hash.

A similar function never answers the second question. If a fingerprint finds code that was proved, that only says
where to look. Python is the first language. The first corpus is Python 3.15.3's standard library.

Standard library only. The index parses the indexed code but never imports or runs it. Every file of the sharded
layout can be served by a plain static web server, with no server code.

## Terms

- **checking tree**: what the checker reads of a function (`shared/tree.py`), lowered by `pyport/loose.py` from the
  function and its module alone: no project, no stubs.
- **hash** (the core-tree hash): `shared.hashing.exact` over that tree. It is the identity of a function in the index
  and the only key of a validation. It covers the qualified name, the parameters, the body as the checker reads it,
  and the module-level constants that the body names. It does not cover places, comments, layout, docstrings, or what
  the lowering turns into `Unknown`. So it says "the same checking tree", not "the same text".
  It is the same on Python 3.12, 3.13, 3.14 and 3.15 and under every hash seed (tested). The hash over Python's raw
  `ast` that the first version used is not: on the test's files it differs between 3.15 and 3.12 to 3.14.
- **shape hash**: `shared.hashing.shape`: local names numbered by first use, the function's own name and the
  constants left out. A pure rename keeps it. `a-b` and `b-a` still differ.
- **anchor**: SHA-256 of the bytes of the function's lines in its file, from the first decorator line to the last
  line, line ends included. `sed -n 'FIRST,LASTp' FILE | shasum -a 256` gives the same. It ties a record to text.
- **blob**: the git blob hash of the whole file (`git hash-object FILE`). It ties a record to a file in a repository.
- **pointer**: repository URL, full commit hash (or a tag, if the commit is not known), path, line range, blob.
- **fingerprint**: up to 50 subtree features of the checking tree, in rank order. Used to find *similar* code only.
  A feature is a subtree of 2 or more tree nodes, hashed in three kinds: exact; local names numbered; shape (names
  and constants removed). 8 bytes of blake2b each. Chosen "spread": rarest first by document frequency in log2
  buckets, round robin over the top-level statements.
- **validation**: what a checker said about exactly one tree under exactly one context. Key:
  `(hash, context hash, checker, checker version)`. Value: the result, and for every obligation its own result
  (proved, moved, unknown, not tried, refuted, or none: no obligation) with the **grade** of the assumptions it rests
  on: `none`, `declared` (only declared or stated ones) or `guessed` (at least one that nobody wrote).
- **context**: what a result rests on besides the tree: the language and its version, the version of the tools and
  rules, and what the source of the row says about callees and declarations.
- **rules version**: a hash of the texts of the lowering (`coretree.rules`). The file layer holds under one rules
  version.

## How to build and query

Every command runs under `python3 -I`. `index/run.py` puts the repo on the path, because `-I` leaves the current
directory out. Generated files go to `scratch/index2/` (ignored by git).

```sh
LIB="$(python3 -c 'import sysconfig;print(sysconfig.get_paths()["stdlib"])')"

# build: static/ (the shards), index.sqlite, records.jsonl.gz, state.pickle (the builder's own state)
taskpolicy -b python3 -I index/run.py build "$LIB" scratch/index2/out --version 3.15 --cpython \
    --lock index/data/samples.lock --lock-base . \
    --survey survey/sample-results-C.jsonl --sample survey/sample.json
# other code: --repo URL --commit FULL_HASH --prefix PATH_IN_REPO/ in place of --cpython

# query: a file and a function name, or - for stdin
python3 -I index/run.py query "$LIB/statistics.py" pvariance --index scratch/index2/out
python3 -I index/run.py query some.py Class.method --index http://127.0.0.1:8741 --bytes

# the client-side check: one file, standard library only, imports nothing of this repo
python3 -I index/verify.py scratch/index2/out/static "$LIB/statistics.py" pvariance
python3 -I index/run.py serve scratch/index2/out/static 8742 &      # or any static server
python3 -I index/verify.py http://127.0.0.1:8742 "$LIB/statistics.py" pvariance

# one file added or replaced (or --remove), writing only the shards whose bytes change
python3 -I index/run.py update scratch/index2/out SRC_ROOT path/in/root.py

taskpolicy -b python3 -I index/run.py test                               # a few minutes on the efficiency cores
taskpolicy -b python3 -I index/run.py measure files quality sizes incremental   # about 20 minutes
taskpolicy -b python3 -I index/run.py measure tune                       # the other feature size (3+ tree nodes)
```

A function that the survey proved under a guessed assumption, queried by its source:

```
query pvariance: 23 nodes, core-tree hash 50c7f121414b6301
validation by rattle-types checker with AnTT 61b8d6a3fed790f71fd5bb32, context 30a80f4b9c86 (python 3.15.3)
  proved: 1 proved; of the proved or moved: 1 under GUESSED assumptions. GUESSED ASSUMPTIONS (guess): nobody wrote them, so these results are not unconditional
  from sample-results-C.jsonl (statistics:pvariance, statistics.py), not re-checked
similar (read 4 of 28 features):
  1. pvariance  statistics.py:567-607  score 1.00  the same checking tree  [python 3.15]
     at https://github.com/python/cpython @ v3.15.3 (a derived pointer, not checked)  Lib/statistics.py:567-607  blob 01ca6c51dafcafe7aa69567270619e6c4559956a
  2. pstdev  statistics.py:633-653  score 0.24  48 nodes (+25)  [python 3.15]
```

A 3.10 function, queried in the 3.15 index:

```
query JSONEncoder.iterencode: 120 nodes, core-tree hash 8c7f699ad266e293
validation: none for this exact code (similar code below says nothing about validity)
similar (read 4 of 134 features):
  1. JSONEncoder.iterencode  json/encoder.py:207-263  score 1.00  134 nodes (+14)  [python 3.15]
```

The query is adaptive. It reads the 4 rarest stored features first, and goes on to 10 only when the best score is
under 0.5. **score** is the share of the read features' idf weight that the candidate matches.

## Files

| Module | What |
|---|---|
| `coretree.py` | the checking tree of every function of a module, the core-tree hash, shape hash, features on the tree, anchor, blob hash, rules version |
| `features.py` | spread selection and feature hashing; and the first version's hashes and features over Python's `ast`, kept for the before/after measurement and the planted fault. No lookup uses them |
| `build.py` | walks a source tree; `State` (records, document frequencies, postings); writes the shards, SQLite and records; `update` for one file; `audit` of a folder against a state |
| `store.py` | file formats; readers `Static` (shards), `SqlitePages` (our own SQLite page reader, for Range requests), `SqliteLocal` (Python's sqlite3, the reference); fetchers `Dir` and `Http` that count requests and bytes |
| `validate.py` | the validation table: rows from a pyport lock and from the survey's results, lookup by hash, grades, and the guard `checked` |
| `files.py` | the file layer: `known`, `compare`, the diff `hint`, and the guard `checked` |
| `query.py` | the query tool |
| `verify.py` | the standalone client check (274 lines, standard library only) |
| `serve.py` | a static server on 127.0.0.1 that answers Range requests |
| `measure.py`, `tests.py` | measurements and tests |
| `data/samples.lock` | a copy of the lock that `pyport.lock prove` wrote for `samples/` (22 functions) |
| `NOTES.md` | decisions and why, the hot-tier rule, requests to other parts of the repo |

## Layout

All files are gzip. Every prefix shard is written, empty ones too, so a missing file is an error and not "none".
Function ids are `file slot * 4096 + place in the file`.

| File | Holds | Split |
|---|---|---|
| `meta.json.gz` | formats, the rules version, shard bits, and the **sources**: per corpus the repository URL, commit, tag, path prefix, and a note if the pointer is derived | 1 file, 410 bytes |
| `exact/XXX.bin.gz` | 32-byte key to function ids, for three kinds of key: hash, shape hash, anchor | 2^12 by key prefix |
| `fn/N.json.gz` | function records, 8 ids per file: path, qualified name, lines, language, hash, shape, anchor, blob, source number, whether it is a unit of the checker, node count | one per 8 ids in use |
| `file/XX.bin.gz` | **the file layer**: git blob hash to the places of the file (source, slot, path) and the hashes of its functions in source order | 2^8 by blob prefix |
| `valid/XX.json.gz` | validation rows with their context and obligations | 2^8 by hash prefix |
| `post/XXX.bin.gz` | postings: feature hash, df, function ids with ranks | 2^12 by feature prefix |
| `hot.bin.gz` | the header and the rarity sketch (4 bits per cell). Needed for similarity only | 1 file |

A record plus its source gives the full pointer: `sources[record.source]` has repository, commit and prefix;
the record has the path, the line range, the blob and the anchor.

**The standard library's pointer is derived, and says so.** It is the tag `v3.15.3` of
`https://github.com/python/cpython`, taken from the installed version. Nothing was read online. So the commit hash
of the tag is not known and not claimed (`commit: null`), and nothing here says that the installed files are the
tag's files (a packager may patch them). What a reader can check is the blob: `git rev-parse v3.15.3:Lib/PATH` in a
clone must print the record's blob hash. For the samples the test does exactly that against the local clone.

`index.sqlite` holds the function records and validations in the same form (it is rebuilt whole; `update` does not
touch it). The anchor and file lookups are in the sharded layout only.

## Validations from real results

`validate.from_survey` loads `survey/sample-results-C.jsonl`: the checking results of the frozen sample of 300
standard-library functions. A row is taken only if the function's text in the installed library still has the
SHA-256 that `survey/sample.json` recorded. All 300 match. They hold 868 sites:

| Result | none | declared or stated only | guessed | all |
|---|---|---|---|---|
| proved | 47 | 39 | 212 | 298 |
| moved to the caller | 2 | 2 | 17 | 21 |
| unknown | | | | 412 |
| not tried | | | | 3 |
| no obligation at the site | | | | 134 |

These are the counts of `survey/SAMPLE-C.txt`. By function: 79 proved (every obligation proved), 204 not proved,
17 without any obligation. Of the 155 functions with something proved or moved, the worst grade of it is none for 15,
declared for 28, guessed for 112.

A lookup by hash returns the row with every obligation's result, grade and assumption classes. `validate.says`
and `verify.py` print the grade, and a guessed one in capitals. `validate.checked` refuses a row whose hash is not
the one asked for, that is not keyed on the core tree, or in which a proved or moved obligation lacks its grade or
classes, or whose overall grade is better than its results'.

What a row does not hold:

- **No source text.** A site is named by its kind, its number and its line counted from the function's first line.
  The texts of the assumptions quote names of the code, so only their classes and one SHA-256 of the texts are kept.
- **No proofs.** `proof` is the hash of the theorem texts; the theorems are in AnTT's cache of the survey run.
- **Not every callee's interface.** The survey checked each function inside the whole standard library, with
  annotations and typeshed's stubs. Its rows name the units a function called, not their interface hashes. The context
  names the project, the stubs and the calls; it cannot pin the callees. See NOTES.md.
- **The rows are not re-checked,** and the tools version in them (`61b8d6a3..`) is the survey's. The core-tree hash
  beside it was computed by today's lowering from the same text.

The 22 rows of `index/data/samples.lock` are loaded the same way (12 proved, 10 not proved).

## The client-side check (`verify.py`)

One file, standard library only, no import from this repo. Given a source file and a function name, it:

1. computes the **anchor** itself and asks the index for records with it; a record with another anchor is refused;
2. computes the file's **blob hash** itself; a record that points at another blob, at other lines, or at another
   repository, commit, tag or path than the caller expects is refused;
3. checks the **hash**: the file table must list the record's core-tree hash for this blob at this place, and every
   validation row must carry that hash, be keyed on the core tree and state its grades.

Exit status 0 accepted, 1 refused, 3 not in the index. It takes 5 GETs (meta, exact shard, record block, file shard,
validation shard), more when the same lines stand in several files.

**What it cannot check.** It cannot compute the core-tree hash: that needs the lowering and `shared/hashing.py`. So
the step from "these bytes" to "this checking tree" is the index's word. The anchor and the blob make that word
precise (exactly this file, exactly these lines), and anyone with the tool can recompute the hash from the same
bytes; the client alone cannot. It checks no proof. There is no signature on the index: whoever can write it can
write "proved" (DESIGN.md section 7). It does not check that the repository holds the blob. The whole file must
match, not only the function, because a function's tree also depends on the module around it.

## Measured

The corpus is Python 3.15.3's standard library without tests: 695 files, 16,876 functions (16,267 units of the
checker, 609 nested in another function), all with a tree. 16,562 distinct hashes. One hash is shared by functions
whose raw ast differs.

### Query quality, before and after the key change

Each 3.10 function is queried in the 3.15 index and counts as found when its 3.15 version (or a copy with the same
hash) is ranked. Set A is the set measured before: same path and name in both, 10 or more ast nodes, raw ast hash
changed (2,648 pairs). Set B is the same with the core-tree hash changed (2,616 pairs; 2,572 are in both). Default
query (4 features, then 10 if the best score is under 0.5).

| Fingerprints | set | found first | top 3 | top 5 | not found |
|---|---|---|---|---|---|
| over Python's ast (before) | A | **84.7 %** | 90.0 % | **91.1 %** | 5.9 % |
| over the checking tree, 2+ nodes (now) | A | **82.9 %** | 89.0 % | **90.1 %** | 6.8 % |
| over the checking tree, 3+ nodes | A | 81.5 % | 87.2 % | 88.0 % | 9.8 % |
| over Python's ast | B | 85.1 % | 90.4 % | 91.6 % | 5.4 % |
| over the checking tree, 2+ nodes (now) | B | 83.3 % | 89.4 % | 90.5 % | 6.4 % |
| over the checking tree, 3+ nodes | B | 81.9 % | 87.6 % | 88.4 % | 9.4 % |

**Retrieval got worse by 1.8 points first and 1.0 point in the top 5.** The first row reproduces the earlier
measurement exactly. The tree is coarser than the ast: it has 388,244 distinct features against 407,143, and what the
checker does not read is not there to match on. With the ast's threshold of 3 nodes the loss was 3.2 and 3.1 points,
because a tree node is larger than an ast node (`a.b` is 2 tree nodes and 4 ast nodes); 2 tree nodes is the default
now. Reading 10 features gives 84.1 % first and 90.8 % top 5 on set A.

What the tree fingerprints give in return: one tree for key and fingerprint, and features that are the same on every
Python version. If retrieval matters more, the ast features can be put back without touching the key; that is a
choice, not done here.

By size of change (tree fingerprints, set A; the share of the 3.15 function's features that the 3.10 version has):

| Change | n | found first | top 5 | not found |
|---|---|---|---|---|
| small (75 % or more kept) | 1,194 | 96.6 % | 99.3 % | 0.0 % |
| medium (40-75 %) | 935 | 88.3 % | 96.7 % | 1.5 % |
| large (under 40 %) | 519 | 41.2 % | 56.8 % | 32.2 % |

### The file layer: 3.14.7 against 3.15.3

652 files are in both (4 only in 3.14, 43 only in 3.15).

| | |
|---|---|
| files identical (same blob hash) | 361 of 652 = **55.4 %** |
| functions in identical files | 3,371 of 16,409 = 20.5 % |
| functions in the 291 changed files | 13,038 |
| of them with a hash that the old file has | 11,517 = **88.3 %** |
| to check again | 1,521 |
| all functions that need no recheck of their own tree | 14,888 of 16,409 = 90.7 % |
| changed files in which every function is unchanged | 30 |

The identical files hold few functions: the large files all changed. Within changed files the hash does the work.

- With the module's whole constant table in every tree (not trimmed to what the body names), only 8,338 = 64.0 % of
  the functions in changed files would be identical: one new constant would change every function of its file.
- By the raw ast hash, which sees the def only, 11,469 = 88.0 %. It misses that a constant changed (too many
  "unchanged") and counts changes that the checker does not read (too few).
- **The text diff as a hint.** It touches 1,817 functions. 328 of them are unchanged by hash (comments, docstrings).
  **32 functions changed by hash without being touched by the diff**: a diff taken as evidence would have called
  them unchanged. So `files.compare` hashes every function, and `files.checked` rehashes whatever an answer calls
  unchanged.

"No recheck of its own tree" is what this layer says. A result may also rest on callees that changed; that is the
context of a validation.

### Sizes and requests (the full 3.15.3 build, 2^12 posting shards)

| Part | files | MB | stored (gzip) MB | mean file | largest file | stored bytes per function |
|---|---|---|---|---|---|---|
| `post/` | 4,096 | 4.35 | 4.16 | 1,015 | 10,177 | 246.2 |
| `fn/` | 2,414 | 8.00 | 2.90 | 1,200 | 1,463 | 171.6 |
| `exact/` | 4,096 | 1.80 | 1.90 | 463 | 921 | 112.4 |
| `file/` | 256 | 0.57 | 0.58 | 2,252 | 24,659 | 34.2 |
| `valid/` | 256 | 0.51 | 0.20 | 766 | 2,134 | 11.6 |
| `hot.bin.gz` | 1 | 0.52 | 0.17 | 167,959 | | 10.0 |
| `meta.json.gz` | 1 | | | 410 | | |
| **all** | 11,120 | 15.77 | **9.89** | | | **586.0** |

The first version stored 7.44 MB (441 bytes per function). The added 145 bytes are the anchor and blob in every
record and exact shard, the file table, the sparse ids in the postings, and the validation rows. `index.sqlite` is
17.64 MB (1,045 bytes per function).

Requests per lookup, each from nothing cached, as a static server sends the files:

| Lookup | GETs | KB (95th percentile) |
|---|---|---|
| validations of a hash | 1 | 0.75 (1.70) |
| validations of a hash that has a survey row | 1 | 1.23 (2.01) |
| the same, and where the code lives (exact shard, record block, meta) | 4 | 2.93 (3.92) |
| is this file known? (blob to all its function hashes) | 1 | 3.26 (9.01) |
| `verify.py`: anchor, pointer and hash of one function (300 functions, all accepted) | 5.7 | 9.26 (20.20) |
| full query, hot file cached (similar, exact, shape, top 3 records, validations) | 9.6 | 9.8 (14.2) |
| full query, nothing cached (the 168 KB hot file dominates) | 10.6 | 177.8 (182.1) |
| full query in one session, everything fetched is kept | 5.0 | 4.6 (10.4) |

None of the first five needs the hot file. `verify.py` takes 5 GETs when the anchor is in one file; the mean is
5.7 because some lines stand in several files.

The comparison of shard counts and of SQLite page sizes was measured on the first version's layout and is in this
file's git history. Its choices are kept (2^12 posting shards, 8 records per file). `measure formats` runs it on the
new layout; it was not run again.

### Incremental build

`build.update` changes the state for one file, works out again only the shards that the change can touch, and
writes those whose bytes differ. On the full build (11,120 files), one function added to a file:

| File | functions | shards worked out | files whose bytes changed | seconds | byte-identical to a full build |
|---|---|---|---|---|---|
| `heapq.py` | 18 | 401 | 21 | 8.5 | yes |
| `json/decoder.py` | 10 | 365 | 20 | 5.3 | yes |
| `argparse.py` | 153 | 2,854 | 38 | 9.1 | yes |

"Byte-identical" was checked for all 11,120 files against a full build's state of the same content
(`build.audit`). The seconds are on the efficiency cores, for the update alone; loading the state (36.5 MB) takes
1.9 s more. A full build of the layout, SQLite and records took 55 s after the scan.

- **Replacing a file** keeps every other function's id, so the result equals a *fresh* full build (tested).
- **Adding a file** gives it the next free slot. The result equals a full build *with the same file numbers*
  (`slots`), not a fresh one, which numbers files by path (tested; in the test's small build a fresh one differs in
  1,815 of 4,965 files).
- **Removing a file** leaves its slot empty; the same holds.
- `index.sqlite` and `records.jsonl.gz` are not updated.

## Tests (`index/run.py test`): 95 checks, all pass

- **Hashes over the tree:** a rename of locals keeps the shape hash and changes the hash; a renamed function too;
  `a-b` and `b-a` differ; docstring, comments and layout change nothing (the anchor does change); a constant changes
  both; a module constant that the function reads is in its hash, one that it does not read is not; a `global`
  elsewhere in the file that rebinds a name it reads changes it. The first version's tests on the ast hashes still pass.
- **Stability:** hashes, shapes, anchors, all features and fingerprints are equal under three hash seeds, and equal
  on Python 3.12.12, 3.13.12, 3.14.7 and 3.15.3 (244 functions; the same files' raw ast hashes differ between 3.15
  and the other three).
- **Formats agree:** shards, SQLite through our page reader, sqlite3 and memory give the same answers on 410 queries
  (originals and edited copies), validations with all their detail included; also at page sizes 512 and 4096.
- **Validations only by the hash:** `crc32` gets its row; with one constant changed or its locals renamed it gets
  none, in every store, while the original is its top similar function.
- **Survey rows:** all 300 load; the counts are those of the table above; a lookup of a function proved under a
  guess says GUESSED per obligation and in the printed line; no site text of the survey and no source line of the
  samples is in any record.
- **Pointers:** the anchor is the SHA-256 of the lines pointed at; the blob is what `git hash-object` prints, and the
  local clone holds that blob at the pointer's commit and path; the standard library's pointer is the derived tag
  with no commit.
- **File layer:** one GET by blob hash gives a file's hashes; one more comment line makes the file unknown; another
  rules version makes the stored hashes unused; of two versions, the unchanged, the edited and the function whose
  constant changed elsewhere are told apart.
- **verify.py:** accepts from a folder and over http from `serve.py` (as its own `python3 -I` process), refuses
  another repository, another blob, a grafted row of another hash, a file that the file table does not know; says
  "not in the index" for an edited function.
- **Incremental:** replace, replace by itself (0 files written), add, remove: byte-identical as described above.
- **Planted faults, all caught:**
  - a lookup that falls back to fingerprint similarity returns the original's "proved" for an edited copy; the guard
    raises, in all four stores;
  - **a lookup that falls back to the raw ast hash** returns "proved" for `scale()` in a module with `N = 0`, from
    a row of the same def text beside `N = 4`; the guard raises, in all four stores. A row keyed on the raw ast
    hash is refused even when asked for by that hash;
  - a shard read that drops the full-hash check returns another function's row; the guard raises;
  - **a record that drops its assumption class** is refused at the lookup in all four stores, and by `verify.py`;
  - **a file-layer answer taken from a text diff** calls a function unchanged whose constant changed in another
    line; `files.checked` raises;
  - **a verifier that skips the anchor check** returns `check_digit`'s "proved" for `valid` from a wrong index; the
    real verifier refuses it;
  - **an incremental build that leaves a stale record**: removed functions and the old file are still found by
    hash; `build.audit` and the byte comparison with a full build both catch it.

## Not done

- **The full commit hash of the standard library's pointer.** Only the tag is known offline. `--commit` fills it for
  other code, and the samples' pointer has it.
- **Callee interfaces in a validation's context.** The survey's rows do not record them (NOTES.md).
- **Re-checking.** No row is checked again by AnTT here, and no proof is stored.
- **No signature.** The client check is about consistency with the reader's own bytes, not about who wrote the index.
- **The client cannot recompute the hash** without the tool. A JavaScript or single-file lowering does not exist.
- **Fresh numbering after an add.** An updated layout equals a full build with the same file numbers only.
- **SQLite is not incremental** and has no anchor or file table.
- **The format comparison** (shard counts, SQLite page sizes, over HTTP) was not measured again on this layout.
- **4,096 functions per file** is a limit of the id scheme (the largest file of the library has 533).
- **Hot tier from usage, borrow counts, licences** (all `unknown`), **merging several corpora**: as before. One
  build can hold several sources (the test's has two), but there is no tool to merge two builds.
- **A function whose lowering fails** would be left out and counted. None did in the 3.10 or the 3.15 library.
- **The query does not resolve callees,** so it cannot compute a context hash itself. It shows every context stored
  for the hash, or one exact key with `--context`.
- **A browser client is not written.** `verify.py` is the reference; its formats are a few lines each.
