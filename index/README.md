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
| `xlang.py`, `xcorpus.py`, `xtests.py` | lookup across languages: the neutral shape, an in-memory index of several languages, a generated parallel corpus, the measurements and their tests (the section "Lookup across languages") |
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

## Tests (`index/run.py test`): 95 checks, all pass (and 24 more of `xtests.py`, below)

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

## Lookup across languages (`xlang.py`, `xcorpus.py`, `xtests.py`)

The index above holds Python. The adapters `javaport/` (Java, Kotlin), `goport/` (Go) and `cport/` (C) lower other
languages to the same checking tree, so one index can hold them all. This section measures whether a function of one
language finds the same-meaning function of another, and how much of a proof could then be offered. It is a
measurement on an in-memory index (`xlang.Index`); the sharded layout does not hold the new shape hash yet (NOTES.md).

```sh
taskpolicy -b python3 -I index/run.py xlang corpus     # print, run and lower the parallel corpus: 5.6 minutes
taskpolicy -b python3 -I index/run.py xlang all        # retrieval, near misses, ablation, borrowing: 9 minutes
taskpolicy -b python3 -I index/run.py xlang query f309 python go plain    # one answer, as text
taskpolicy -b python3 -I index/run.py xtest            # the tests of this section alone (20 seconds)
```

Everything is written under `scratch/xlang/` (results in `results.json`, the printed sources in `corpus/`). The
adapters are imported as they stand and what they write is sent there too. Needs the tools the adapters need: JDK 21,
the Kotlin 2.5.0 compiler jars, Go 1.27.5, `/usr/bin/clang`.

### Two rules

1. **A validation is returned only for the exact full key, and the language is part of the key.** The key is the
   core-tree hash of the tree as lowered, the language and its version (`xlang.full_key`). `xlang.validations` reads
   by all of them and `xlang.checked` refuses a row of another hash or of another language. The hash alone is no
   longer enough: **50 of the 406 functions of the plain corpus lower to byte-identical trees in Python and Kotlin**
   (same name, same parameters, same body), and so do 5 of the adapters' 25 own samples, among them `d_last`
   (`xs[i]`), whose meaning differs for a negative `i`. `validate.lookup` without a context returns every context
   stored for a hash; in an index of several languages that would hand Python's row to Kotlin's function.
2. **The neutral shape only finds candidates.** `xlang.normalise` erases what the adapters write differently for
   the same intent, `xshape` hashes the rest with the locals numbered, and the fingerprint features are taken from the
   erased tree. Every candidate is printed as `similar, not validated`, with the rules in which its language differs
   from the query's and what was erased to compare.

```
query f309 [python 3.15.3]: 35 nodes after erasing, core-tree hash 6f983b2176bcfb71
validation: none for this exact code in this language (what follows says nothing about validity)
candidates (read 4 of 54 features):
  1. f309  [go go1.27.5 darwin/arm64 int64]  score 1.00  similar, not validated: by fingerprint, 35 nodes (+0)
       integers: unbounded here, wrap there
       a negative index: from_end here, from_start there
       the language's / and %: floor here, trunc there
       a bool is an int: True here, False there
       DIVISION DIFFERS: floordiv here, truncdiv there (not the same on negative operands)
       erased to compare: wrap 64
       it has 1 validation(s) of its own code: where to look, not a result about yours
```

(`xlang query f309 python go plain`: a binary search, Python's asked in the Go index, in which every record was given
a test row. The score is the share of the read features that the candidate has, not a degree of sameness.)

### What is erased, and why such a pair is still not the same function

| Erasure | What is read as what | Worth offering because | NOT the same because |
|---|---|---|---|
| `wrap` | `Wrap(bits, signed, e)` as `e` | inside the width both compute the same; the fixed-width adapters put it around every `+ - *` | outside it one wraps, Python goes on counting |
| `fits` | C's `Fits(bits, signed, e)` as `e`; the entry statement "the declared bound is positive" dropped; C's guard `r == -1 ? -l : l / r` as `l / r` | as `wrap` | in C leaving the width is undefined behaviour: an obligation, not another value |
| `typed` | `Typed(e, claim)` as `e` | a declared type changes what may be assumed, not what is computed | the assumption is part of a result |
| `aug` | `x op= e` on a plain name as `x = x op e` | the Java, Kotlin, Go and C adapters already lower it so | on a name they are the same; `a[i] op= e` is kept, since its target is evaluated once |
| `neg` | `-(1)` as the constant `-1` | Python's parser writes the first, the others the second | the same |
| `param` | a leading `a = a0` of a parameter that is read nowhere else is dropped, `a` named `a0` | Kotlin cannot assign a parameter, so its writers copy it | the same |
| `compare` | `a > b` as `b < a`, `a >= b` as `b <= a` | the same truth value | the operands are evaluated in the other order: where both can fail, another error comes first |
| `loop` | `for i in range(lo, hi): body` as `i = lo; while i < hi: body; i = i + 1` (no `continue` of that loop) | the Java and Go adapters lower `for (i = 1; i < n + 1; i++)` to the second form, Kotlin's and Python's write the first | after the loop `i` differs; the bound is evaluated every turn or once; the body may assign `i` in one |
| `items` | `for x in xs: body` as `i = 0; while i < len(xs): body with xs[i]; i = i + 1` (the body does not assign `x`, `x` is not read later) | C has no loop over the items; the others use both forms | they part when the body changes the list's length; each `xs[i]` is an index obligation that the loop over the items does not have |
| `length` | C only: with `xs[static n]` and `n` never assigned, `n` as `len(xs)`, the parameter dropped | it is how C spells a list | the declaration claims at least n items, not exactly n |
| interface | the function's name, the kinds of its parameters, the module's constants | as in the adapters' cross-checks | a Java array may be null, a Python list may not |

**Not erased, on purpose:** `floordiv` / `floormod` against `truncdiv` / `truncmod` (they differ on negative operands),
constants, comparison operators, the order of statements. `Item` is one node everywhere but means "from the end if
negative" in Python only; there is nothing to erase, and every candidate of another language says so. So that
`a // b` still finds `a / b`, the fingerprint has a fourth kind of feature in which the two divisions are named
alike (`xlang.LOOSE`, hashed apart from the three strict kinds); a pair found that way prints `DIVISION DIFFERS`.

### The parallel corpus (`xcorpus.py`)

No network and no model: 341 descriptions in a small description language, from nine families (folds over a list,
searches, neighbours, two lists, counting loops and digits, scalars, in place, binary search, floor division), are
printed in Python, Java, Kotlin, Go and C. **324 algorithms** are kept (one of two with the same outputs on the
same inputs is dropped, so no two are the same function), plus **94 near misses**: mutants that look alike and
differ in meaning (`<` against `<=` 25, a loop that starts one later 25 or ends one earlier 4, a start value one more
28, truncating against floor division 12), each kept only if its outputs differ from its base's. 418 functions;
Python cannot say the 12 truncating ones and Go and C cannot say the 12 floor ones, so they hold 406 each.

Three printings: **plain** (every language prints the same description with the same names) and two draws of
**varied**, where each language draws for itself: other names; `x += e` or `x = x + e`; a counting loop as `for` or
`while`; a loop over the items or over the indexes; `a < b` or `b > a`; the leading declarations in another order;
a helper local for `xs[i]`. In the varied printings about half of the pairs differ in structure, not only in names.

**The generator was checked by running it.** Per printing: 14,616 calls in CPython, 15,048 each in Java and Kotlin
(one JVM, the adapters' `Runner`), 14,616 in a Go binary (goport's driver), 4,872 in C (cport's harness: 12 inputs
with non-empty lists per function, under `-fsanitize=undefined,address` and again at `-O2`). All three printings:
**0 disagreements, 0 calls with undefined behaviour**, and each of the 352 comparisons of a near miss with its base in
one language differs. All 418 / 406 functions of every printing were lowered by every adapter; none was refused.
`div` and `mod` are used only where both roundings agree on the inputs (non-negative operands, or `x % k == 0`):
Python writes `//` and `%`, the others `/` and `%`. Their trees differ in the operator, and must.

### Retrieval, per ordered pair of languages

Index one language (all its functions, near misses too), ask with every function of the other. Cells are
**found by shape / found first / in the top 5 / not found**, in per cent, where the answer is ordered as `xlang.ask`
orders it (the functions of the query's shape, then the fingerprint ranks, the query reading 4 features and 10 if
the best score is weak).

Plain:

| index \ query | python | java | kotlin | go | c |
|---|---|---|---|---|---|
| python |  | 83.0 / 94.8 / 95.1 / 0.0 | 82.8 / 94.3 / 94.6 / 0.0 | 82.2 / 94.4 / 94.9 / 0.0 | 71.8 / 83.2 / 87.3 / 0.5 |
| java | 83.0 / 95.6 / 96.1 / 0.0 |  | 99.8 / 100.0 / 100.0 / 0.0 | 99.8 / 99.8 / 100.0 / 0.0 | 87.9 / 88.9 / 92.9 / 0.5 |
| kotlin | 82.8 / 94.6 / 95.3 / 0.0 | 99.8 / 100.0 / 100.0 / 0.0 |  | 99.5 / 99.8 / 100.0 / 0.0 | 87.7 / 88.9 / 92.9 / 0.5 |
| go | 82.2 / 95.7 / 96.4 / 0.0 | 99.8 / 99.8 / 100.0 / 0.0 | 99.5 / 99.8 / 100.0 / 0.0 |  | 87.7 / 88.7 / 92.9 / 0.5 |
| c | 71.8 / 85.0 / 89.1 / 0.5 | 87.9 / 89.4 / 92.9 / 0.5 | 87.7 / 89.4 / 93.1 / 0.5 | 87.7 / 89.2 / 92.9 / 0.5 |  |

Varied (the diagonal asks a language with its own second draw: the same-language control):

| index \ query | python | java | kotlin | go | c |
|---|---|---|---|---|---|
| python | 81.0 / 82.8 / 84.0 / 1.7 | 61.8 / 67.5 / 74.6 / 3.7 | 63.5 / 68.2 / 74.1 / 3.4 | 65.5 / 70.6 / 75.1 / 4.8 | 53.0 / 60.7 / 65.0 / 5.1 |
| java | 61.8 / 70.4 / 76.6 / 3.0 | 80.9 / 82.5 / 85.4 / 3.1 | 80.6 / 82.8 / 84.7 / 2.6 | 80.0 / 81.5 / 84.0 / 3.0 | 69.0 / 71.2 / 73.9 / 2.0 |
| kotlin | 63.5 / 69.0 / 75.1 / 4.2 | 80.6 / 82.3 / 84.9 / 2.2 | 78.0 / 79.4 / 81.8 / 3.1 | 79.3 / 81.8 / 83.7 / 3.0 | 69.2 / 72.7 / 75.4 / 0.7 |
| go | 65.5 / 72.8 / 77.2 / 1.3 | 80.0 / 81.5 / 84.5 / 1.2 | 79.3 / 81.8 / 83.5 / 3.4 | 78.8 / 81.3 / 83.3 / 2.2 | 69.7 / 72.9 / 75.1 / 3.2 |
| c | 53.0 / 58.6 / 66.5 / 3.3 | 69.0 / 71.7 / 75.1 / 3.4 | 69.2 / 71.4 / 75.1 / 2.2 | 69.7 / 72.7 / 76.8 / 2.2 | 79.6 / 81.0 / 83.5 / 1.5 |

The fingerprint alone (no shape lookup), **found first / top 5 / not found**, over all 20 ordered pairs of different
languages (8,096 queries), against the same-language baselines of this README:

| | found first | top 5 | not found |
|---|---|---|---|
| Python 3.10 in 3.15, real code, fingerprints over the ast (above, not measured again) | 84.7 | 91.1 | 5.9 |
| the same over the checking tree (above, not measured again) | 82.9 | 90.1 | 6.8 |
| across languages, plain | 89.9 | 93.1 | 0.2 |
| across languages, varied | 49.2 | 64.5 | 5.2 |
| across languages, varied, reading up to 50 features | 74.7 | 83.3 | 0.2 |
| the same language against its second draw, varied (2,054 queries) | 51.1 | 69.3 | 5.1 |
| shape, then fingerprint: plain | 93.6 | 95.3 | 0.2 |
| shape, then fingerprint: varied | 73.2 | 77.1 | 3.1 |

What the numbers say:

- **The language is the smaller obstacle; how the code is written is the larger one.** Varied, the same language
  against itself finds 78 to 81 % by shape; Java, Kotlin and Go find each other as often (79 to 81 %). Where two
  printings have the same structure, another language is found by shape in 87.6 % and first in 89.6 %; where the
  structure differs, in 50.9 % and 56.7 %. Two of the variations are not erased, and no pair that differs in one is
  found by shape: a helper local for `xs[i]` (1,448 pairs, 0 found) and the leading declarations in another order
  (312 pairs, 0 found).
- **Among the fixed-width languages the erased shape is nearly exact**: plain, Java, Kotlin and Go find each other by
  shape in 99.5 to 99.8 %. As lowered, without erasing, 49.7 % of those pairs have one tree.
- **Python against a fixed-width language is limited by division, as it must be.** Plain, without division: 99.8 %
  by shape. With division (462 queries): 10.4 % by shape (those that use `Math.floorDiv`), 73.8 % first through the
  loose fingerprint kind, each printed with `DIVISION DIFFERS`.
- **C is the furthest**: it has no `min` and `max`, a conditional expression stands there, and that is not erased.
- **The fingerprint is weak on this corpus when the writing varies** (49.2 % first against 82.9 % on real Python).
  The functions are small (a median of 28 tree nodes after erasing, from 5 to 75) and many are siblings that differ in one
  operator or constant; four features do not tell them apart. Reading up to 50 features gives 74.7 % and 83.3 %.
  The query's "4, then 10" was tuned on the standard library and is too few here; it was not changed.
- **A shape never found the wrong function**: 0 of 16,192 cross-language queries had a shape hit without the right one.

Ablation, all ordered pairs of different languages (8,096 queries; found by shape / first / top 5, shape then
fingerprint):

| | plain | varied |
|---|---|---|
| nothing erased (the trees as lowered) | 20.3 / 55.9 / 70.2 | 9.9 / 30.0 / 40.8 |
| the adapters' erasures only (wrap, fits, typed, aug, neg, length) | 77.8 / 83.1 / 86.5 | 39.6 / 49.4 / 58.0 |
| all, without the loose division kind | 88.3 / 91.3 / 93.9 | 69.3 / 72.1 / 75.5 |
| **all (the default)** | **88.3 / 93.6 / 95.3** | **69.3 / 73.2 / 77.1** |
| without `wrap` | 37.1 / 65.3 / 77.1 | 24.1 / 39.9 / 49.3 |
| without `fits` | 56.7 / 79.5 / 85.9 | 45.1 / 56.8 / 63.7 |
| without `length` | 68.6 / 88.1 / 90.9 | 56.3 / 64.9 / 70.9 |
| without `aug` | 78.7 / 85.7 / 89.9 | 64.9 / 69.2 / 73.2 |
| without `loop` | 79.5 / 88.6 / 90.7 | 51.9 / 60.9 / 69.0 |
| without `items` | 80.4 / 85.9 / 88.3 | 58.7 / 63.7 / 68.1 |
| without `neg` | 81.7 / 93.1 / 95.1 | 64.5 / 71.2 / 75.8 |
| without `compare` | 88.3 / 93.4 / 95.1 | 56.0 / 62.9 / 70.1 |
| without `param` | 86.7 / 93.7 / 95.4 | 67.6 / 72.3 / 76.6 |
| without `typed` | 88.3 / 93.6 / 95.3 | 69.3 / 73.2 / 77.1 |

(`typed` never fired on this corpus: no adapter wrote a `Typed` node for it.)

### Near misses

For every near miss and its base that both languages have, the index holds both, and each is asked for from the
other language (3,328 queries over the 20 pairs):

| | plain | varied |
|---|---|---|
| the right one first (shape, then fingerprint) | 3,072 = 92.3 % | 2,298 = 69.1 % |
| **the near miss first** (shape, then fingerprint) | **0** | **174 = 5.2 %** |
| the near miss first, fingerprint alone | 60 = 1.8 % | 224 = 6.7 % |
| the near miss ranked above the right one, fingerprint alone | 104 = 3.1 % | 600 = 18.0 % |
| the near miss has the query's shape | 0 | 0 |
| candidates returned; of them marked `similar, not validated` | 16,376; 16,376 | 16,436; 16,436 |
| validations returned (every record of the index had a row) | 0 | 0 |

With the right one hidden, so that only the near miss can be found (1,760 queries): it comes first in 948 (plain)
and 416 (varied), never by shape, every time marked `similar, not validated`, and no validation is returned. Of the
120 queries whose near miss is the truncating division, it comes first with the line `DIVISION DIFFERS` in 80 and 90.

So a near miss does rank first sometimes, always through the fingerprint and always marked. What tells it apart is
the shape: over 10,970 pairs of a near miss and its base (every language with every language, every printing),
**no pair has one shape**. With the planted shape that merges the two divisions, 722 of them do.

### Borrowing: what the checker states in each language

For each base algorithm, `shared/check.py` and `shared/prove.py` (read, not changed) state the obligations of its
tree in each language. Nothing here ran AnTT: these are counts of candidates, and "proved" below is the helper's
plan ("what would be the result if AnTT accepted everything").

| plain printing | functions | sites | proved | moved | unknown | kinds |
|---|---|---|---|---|---|---|
| python | 324 | 254 | 232 | 3 | 19 | 176 index, 78 divisor |
| java | 324 | 254 | 196 | 3 | 55 | 176 index, 78 divisor |
| kotlin | 324 | 254 | 200 | 3 | 51 | 176 index, 78 divisor |
| go | 312 | 241 | 188 | 0 | 53 | 176 index, 65 divisor |
| c | 312 | 1,060 | 564 | 263 | 233 | 618 index, 374 overflow, 68 divisor |

Share of the target's obligations that are, text for text after renaming (`borrow.goal_text`: unknowns named in
the order in which they turn up), an obligation of the same algorithm in the source. **goals**: a whole goal (one
path to one site); **formulas**: its formulas one by one; **theorems**: of the target's settled sites, those whose
theorems (goal and the hypotheses used) are all theorems of the source, so that the very proof text is the same.

| source -> target | plain: goals | formulas | theorems | varied: goals | formulas |
|---|---|---|---|---|---|
| python -> java | 26.7 % (113 of 424) | 50.2 % | 75 of 199 | 25.2 % | 35.9 % |
| python -> kotlin | 27.8 % (119 of 428) | 50.7 % | 77 of 203 | 24.8 % | 37.5 % |
| python -> go | 22.1 % (90 of 407) | 48.6 % | 62 of 188 | 21.1 % | 36.9 % |
| java -> python | 30.6 % (79 of 258) | 58.2 % | 75 of 235 | 26.6 % | 37.6 % |
| java -> kotlin | 98.6 % (422 of 428) | 99.2 % | 98 of 203 | 76.0 % | 72.9 % |
| java -> go | 100.0 % (407 of 407) | 100.0 % | 175 of 188 | 75.9 % | 73.1 % |
| kotlin -> java | 99.5 % (422 of 424) | 99.7 % | 114 of 199 | 77.0 % | 73.8 % |
| go -> java | 100.0 % (401 of 401) | 100.0 % | 186 of 186 | 76.7 % | 73.9 % |
| c -> java | 87.0 % (349 of 401) | 85.4 % | 104 of 186 | 67.8 % | 64.6 % |
| java -> c | 24.1 % (258 of 1,069) | 21.5 % | 94 of 827 | 22.8 % | 20.6 % |
| python -> c | 6.5 % (69 of 1,069) | 12.3 % | 66 of 827 | 6.3 % | 9.8 % |

(All 20 pairs, with the counts behind every share, are in `scratch/xlang/results-borrow.json`.)

- **Among Java, Kotlin and Go nearly every obligation is the same statement** (98.5 to 100 % plain, 76 to 77 %
  varied), so a proof found for one is the first candidate for the other almost always. That is far better than the
  same-language bank of `shared/borrow.py`, which settled 8 obligations on the Python sample: there the donor is
  some other function with a goal of the same text; here it is the same algorithm, found by the index.
- **From Python to a fixed-width language about a quarter of the goals and half of the formulas carry over.** Two
  reasons, both real differences in meaning. The index obligation: Python's is `0 <= len(xs) + i` and
  `i + 1 <= len(xs)` (from the end), the others' is `0 <= i` and `i + 1 <= len(xs)`. The upper bound is the same
  formula; the lower bound is not, and Python's does not give the other. And width: a value behind `Wrap` is a new
  unknown to the checker, so `xs[(lo + hi) / 2]` is proved in Python and unknown in Java, Kotlin and Go (55, 51, 53
  unknown sites against Python's 19).
- **Towards C little carries over**, because C has obligations that no other language states (374 overflow sites,
  and an index obligation at entry for every declared bound). From C to Java 87 % of Java's goals are C's.
- **A fit is not a new result.** The helper is the same in every language, so what it proves for the source it
  proves for the target by itself: of the target's unsettled sites, a proof of the source fits 0 to 2 per pair.
  What cross-language borrowing can add is a proof that the helper does not find (written by hand, or found on
  demand) for a goal that is the same statement in the other language; the tables say how often it is.
  A borrowed proof must still be accepted by AnTT for the target, and the result is keyed on the target's own full key.

### Tests and planted faults (`xtests.py`, part of `run.py test`): 24 checks, all pass

They lower the adapters' own committed samples (the same 25 functions in Python, Java, Kotlin and Go, 5 of them
with a deliberately different meaning) with the adapters as they stand.

- The neutral shape: 19 of 20 same-meaning samples of Python and Java have one shape (5 as lowered), 20 of 20 for
  Java and Kotlin (18 as lowered), as many as the adapters' own cross-checks found or more; the hash of a record is
  the core-tree hash of the tree as lowered; `xs[i] += 1` is kept; Kotlin's parameter copy is erased; the built-in
  witnesses (the two divisions, `<` and `<=`, a constant, the operand order, an item) keep apart.
- `d_multiply` (wraps in Java) and `d_last` (a negative index) ARE offered by shape, as `similar, not validated`,
  and the line names the rule that differs.
- The exact rule: Python's `gcd` gets its row in the Python index; 79 Java, Kotlin and Go functions asked there get
  0 validations although every record has a row.
- **Planted faults, all caught:**
  - **a cross-language candidate returned as a validation**: Python's "proved" comes back for Java's `sum_items`;
    the guard raises;
  - **a lookup that ignores the language in the full key**: Kotlin's `index_of_max` has the core-tree hash of
    Python's; Python's row passes the hash guard of `validate.py`, and the language guard raises;
  - **a shape that erases truncating against floor division**: `d_divide` and `d_remainder` become exact matches;
    `xlang.merged` names them and the two built-in witnesses. The real shape keeps them apart, and Python's
    `d_divide` still finds Java's through the loose fingerprint kind, with `DIVISION DIFFERS`.

### What ran on which code

The retrieval, near-miss and ablation numbers are from one run of `xlang all` on the final `normalise`, `Index`
and `ask`. The borrowing rows that involve C are from a later `xlang borrow`, after one line was changed to let C in
(`shared/tree.py` had gained `Fits` meanwhile); its rows without C are equal to the first run's. The adapters'
lowerings were the committed ones (`javaport/jlower.py`, `klower.py`, `goport/golower.py`), `cport/clower.py` as it
stood untracked, and `shared/tree.py` and `shared/check.py` as modified in the working tree at that time (with
`Wrap`, `Reslice` and `Fits`). The corpus is cached by the texts of these files and is printed again when one changes.

### Left out

- **The sharded layout and `query.py` do not hold the neutral shape.** The cross-language index is in memory. To
  store it: one more exact kind (`xshape`) and the fingerprints taken from the erased tree, under a new rules
  version; the effect on the Python-only numbers above was not measured.
- **`query.ask` still calls `validate.lookup` without a context.** For an index of one language that is right. Before
  a second language goes into the stored index, the lookup must take the language (as `xlang.validations` does).
- **Not erased, and they cost shape hits**: a helper local (`t = xs[i]`), the order of independent leading
  statements, `min` / `max` against a conditional expression, Go's `if c { return a }; return b` against a
  conditional expression, Kotlin's evaluation-order temporaries.
- **No real-world parallel code.** The corpus is generated; the functions are small and the families few. The
  fingerprint's numbers in particular should not be read as numbers for real code.
- **The query's feature budget** (4, then 10) was left as it is.
- **AnTT was not run**; no borrowed proof was checked.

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
