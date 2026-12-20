# The lookup index

A static index of functions. You give it one function's source, and it answers two separate questions:

1. **Which known functions are similar?** This is found by fingerprint. It is approximate and may miss.
2. **Is this exact code validated?** This is found by hash, plus a context. It is exact: one key lookup.

A similar function never answers the second question. If a fingerprint finds code that was proved, that only says
where to look. Python is the first language. The first corpus is Python 3.15's standard library.

Standard library only. The index parses the indexed code but never imports or runs it. Every file can be served by a
plain static web server, with no server code.

## Terms

- **hash**: the exact identity of a whole function tree. It is SHA-256 over our own text of the def: decorators, name,
  parameters, return annotation and body, without the docstring. Comments and layout do not count.
- **shape hash**: the same text, with local names (parameters and stored names) numbered by first use and the function's
  own name left out. A pure rename keeps it. `a-b` and `b-a` still differ.
- **fingerprint**: up to 50 subtree features of a function, kept in rank order (the order *is* the rank). It is used to
  find *similar* code only. A feature is a subtree of 3 or more nodes, hashed in three kinds:
  - exact;
  - local names numbered;
  - shape (names and constants removed).

  A feature hash is 8 bytes of blake2b. The features are chosen "spread": rarest first by document frequency in log2
  buckets, round robin over the top-level statements.
- **validation**: what a checker said about exactly one tree under exactly one context. Its key is
  `(hash, context hash, checker, checker version)`. Its value is the result (proved, not proved or not tried), the proof
  hash, where the proof is, and a note.
- **context**: what a result rests on besides the tree itself: the language and its version, the tool versions, the
  callees' interfaces and the assumptions. It is hashed the same way.

The text over Python's `ast` leaves out fields that are None or an empty list. So a field that a newer Python adds with
an empty default does not change any hash (tested with `type_params`).

## How to build and query

Every command runs under `python3 -I`. A small launcher, `index/run.py`, puts the repo on the path, because `-I` leaves
the current directory out.

```sh
# build: index.sqlite, static/ (the shards), records.jsonl.gz (full records with fingerprints)
taskpolicy -b python3 -I index/run.py build "$(python3 -c 'import sysconfig;print(sysconfig.get_paths()["stdlib"])')" \
    scratch/index/out --version 3.15 --lock index/data/samples.lock --lock-base .

# query: a file and a function name, or - for stdin
python3 -I index/run.py query samples/crc32.py crc32 --index scratch/index/out
python3 -I index/run.py query some.py Class.method --index http://127.0.0.1:8741 --bytes
python3 -I index/run.py query some.py f --index http://127.0.0.1:8742 --sqlite     # SQLite read with Range requests

python3 -I -m http.server -b 127.0.0.1 -d scratch/index/out 8741    # the shards need plain GET
python3 -I index/run.py serve scratch/index/out 8742                 # SQLite needs Range (http.server ignores it)

taskpolicy -b python3 -I index/run.py test        # about a minute
taskpolicy -b python3 -I index/run.py measure     # quality and formats, about 15 minutes; working files in scratch/index/
```

The query prints a few lines. This one is against the full standard-library build over HTTP, with the sample lock's validations:

```
query crc32: 69 nodes, hash f865d687eda42551
validation: proved by antt src-3634ee2af1f811e3cf1f, context 1439d5e4df4c (python 3.15.3; assumes trusted builtin range)
  from lock samples.lock (samples/crc32.py:crc32), not re-checked; proved; 2 obligations: proved, proved
similar (read 4 of 41 features):
  1. _gen_crc  zipfile/__init__.py:706-712  score 0.76  35 nodes (-34)  [python 3.15]
  2. _ZipDecrypter.<locals>.decrypter  zipfile/__init__.py:746-755  score 0.24  68 nodes (-1)  [python 3.15]
```

A 3.10 function, queried in the 3.15 index:

```
query JSONEncoder.iterencode: 216 nodes, hash a01efbb337f4f277
validation: none for this exact code (similar code below says nothing about validity)
similar (read 4 of 123 features):
  1. JSONEncoder.iterencode  json/encoder.py:207-263  score 1.00  241 nodes (+25)  [python 3.15]
```

Notes on the output:

- **score** is the share of the read features' idf weight that the candidate matches: 1.00 means it has every feature
  that was read.
- **what differs** is one of three things: `identical` (same hash), `same code, other local names` (same shape hash), or
  the candidate's node count against the query's.

The query is adaptive. It reads the 4 rarest stored features first, and goes on to 10 only when the best score is under
0.5.

## Files

| Module | What |
|---|---|
| `features.py` | the text of a tree, hash, shape hash, features, spread selection |
| `build.py` | walks a source tree; fingerprints; the hot order; writes SQLite, shards and records |
| `store.py` | file formats; readers: `Static` (shards), `SqlitePages` (our own SQLite page reader, for Range requests), `SqliteLocal` (Python's sqlite3, the reference); fetchers `Dir` and `Http` that count requests and bytes |
| `validate.py` | the validation table: rows from a pyport lock file, lookup by hash, and the guard `checked` |
| `query.py` | the query tool |
| `serve.py` | a static server on 127.0.0.1 that answers Range requests |
| `measure.py`, `tests.py` | measurements and tests |
| `data/samples.lock` | a copy of the lock that `pyport.lock prove` wrote for `samples/` (22 functions) |
| `NOTES.md` | the hot-tier rule, and requests to other parts of the repo |

## Formats

**Rarity sketch.** Before its first read, every query must know which of its features are stored and how rare they are.
That information is the most-used part of the index. So it sits in the hot file: one 4-bit df bucket per cell, 2^20
cells, 512 KB raw, and 172 KB in `hot.bin.gz`. A wrong cell costs at most one extra read; the posting read after it has
the true df.

**a. One SQLite file.** These tables are WITHOUT ROWID, with small integer feature ids inside and full hashes only for
checking:

- `feature(hash, id, df)`
- `hit(feature, function, rank)`
- `validation(hash, context, checker, checker_version, ...)`
- `context`
- `meta` (holds the header and the sketch)

`function` is a rowid table, with indexes on `hash` and `shape`. A function's fingerprint is its `hit` rows in rank
order.

**b. A sharded static layout.** All files are gzip, and every shard is written, empty ones too, so a missing file is an
error and not "none".

- `hot.bin.gz`: the header and the sketch.
- `post/XXX.bin.gz`: postings, split by feature-hash prefix into 2^bits files. Each entry has the hash, the df, and the
  function ids (as deltas) with their ranks.
- `fn/N.json.gz`: 8 function records per file.
- `exact/XXX.bin.gz`: full hash to function ids, for both hash and shape hash, in 4096 files.
- `valid/XX.json.gz`: validations by hash prefix, in 256 files.

## Measured

The corpus is Python 3.15.3's standard library without tests: 16,876 functions, 407,143 distinct features and 282,032
stored features (in up to 50 per function). The query set is every function present in both 3.10 and 3.15, under the
same path and name, with 10 or more nodes and a changed hash: 2,648 pairs. Each 3.10 version is queried in the 3.15
index, and counts as found when the 3.15 version (or an identical copy) is ranked.

### Query quality (all 2,648 changed pairs)

| Query | found first | top 3 | top 5 | not found | features read | probes |
|---|---|---|---|---|---|---|
| fixed 3 | 83.3 % | 89.0 % | 90.0 % | 7.1 % | 3.0 | 3.6 |
| fixed 4 | 84.3 % | 89.7 % | 90.7 % | 6.3 % | 4.0 | 4.7 |
| fixed 10 | 85.5 % | 90.4 % | 91.7 % | 4.2 % | 9.6 | 11.0 |
| **adaptive 4, then 10 if best < 0.5 (default)** | **84.7 %** | **90.0 %** | **91.1 %** | **5.9 %** | **4.1** | **5.0** |
| adaptive 5, then 10 if best < 0.5 | 85.3 % | 90.1 % | 91.3 % | 5.3 % | 5.1 | 6.1 |

The default goes on to 10 features in 3.1 % of queries. "Probes" counts reads, including those where the sketch was
wrong and nothing was stored.

The pairs are split by how much of the 3.15 function's features the 3.10 version still has. With the default query:

| Change | n | found first | top 5 | not found |
|---|---|---|---|---|
| small (75 % or more kept) | 1,240 | 97.5 % | 99.4 % | 0.0 % |
| medium (40-75 %) | 936 | 89.4 % | 97.4 % | 1.3 % |
| large (under 40 %) | 472 | 41.7 % | 56.8 % | 30.3 % |

This agrees with the prototype (85 % first, 92 % top 5; small 98 %, large about 45 %). Reading 10 features instead of
4 gains less than one point overall. Most of that gain is on large rewrites.

### Formats (1,000 of the pairs, full queries)

Each query is a full one: the search, exact and shape lookups, the top 3 records, and the validations. Three cache
states are measured:

- **cold**: nothing is cached.
- **hot**: only the hot file is cached. For SQLite, that means the header, the schema and the sketch pages.
- **warm**: one session, in which every file or page fetched is kept.

All three readers gave the same answers on all 1,000 queries. The values below are means, with the 95th percentile in
brackets.

| Format | files | size | gzip | cold: requests, KB | hot: requests, KB | warm: requests, KB |
|---|---|---|---|---|---|---|
| static, 2^8 post shards | 5,137 | 11.3 MB | 6.9 MB | 10.4, 257 | 9.4, 85 (138) | 2.5, 5.7 |
| static, 2^10 post shards | 5,905 | 11.3 MB | 7.0 MB | 10.5, 198 | 9.5, 27 (42) | 3.2, 5.4 |
| **static, 2^12 post shards** | 8,977 | 11.3 MB | 7.2 MB | 10.5, 183 | **9.5, 11.7 (18.7)** | 4.5, 4.3 |
| static, 2^14 post shards | 21,265 | 11.3 MB | 7.6 MB | 10.5, 180 | 9.5, 7.9 (13.6) | 5.9, 3.1 |
| SQLite, 1 KB pages | 1 | 16.0 MB | 8.5 MB | 564, 577 | 45, 46 (70) | 7.9, 8.1 |
| SQLite, 1 KB pages, read-ahead | 1 | 16.0 MB | 8.5 MB | 51, 577 | 45, 46 (70) | 7.9, 8.1 |
| SQLite, 4 KB pages | 1 | 15.7 MB | 8.8 MB | 160, 651 | 29, 118 (156) | 3.2, 13.1 |

How to read the table:

- For the static layout, "size" is the sum of the uncompressed files and "gzip" is what is stored and sent. For SQLite,
  "gzip" is the whole file compressed, which a Range reader cannot use.
- Static at 2^12 in the hot state uses 11.7 KB a query: postings 5.7 KB, three function-record files 5.4 KB, the exact
  and shape shards 0.6 KB, and the validation shard 0.1 KB.
- These rows were measured with 32 function records per file. A second run measured smaller files:

  | records per file | files | gzip | hot: requests, KB (p95) | of which records | warm: requests, KB |
  |---|---|---|---|---|---|
  | 32 | 8,977 | 7.18 MB | 9.5, 11.7 (18.7) | 5.37 KB | 4.5, 4.3 |
  | 16 | 9,504 | 7.27 MB | 9.6, 9.3 (14.8) | 2.96 KB | 4.7, 4.0 |
  | **8 (the default now)** | 10,559 | 7.44 MB | 9.7, **8.0** (12.6) | 1.67 KB | 5.0, 3.8 |
- Cold, the hot file (172 KB) dominates the static layout. For SQLite the sketch dominates: 512 KB raw in overflow pages.
  Read-ahead fetches the contiguous overflow chain in one request (564 requests become 51), but it still moves 512 KB
  because Range responses are not gzipped.

### Over HTTP on 127.0.0.1

The shards were served by `python3 -m http.server -b 127.0.0.1`, and SQLite by `index/serve.py`. The counts are body
bytes as received; HTTP headers are not counted, at about 200-300 bytes a request.

| Served | state | requests | KB per query (p95) | ms per query |
|---|---|---|---|---|
| shards 2^12, `http.server` | cold | 10.5 | 183.4 (190.4) | 22.4 |
| | hot | 9.5 | 11.7 (18.7) | 19.3 |
| | warm | 4.5 | 4.3 (10.8) | 11.8 |
| SQLite 1 KB pages, `serve.py` | cold | 51.2 | 576.8 (600.2) | 98.6 |
| | hot | 45.2 | 46.3 (69.6) | 88.6 |
| | warm | 7.9 | 8.1 (18.4) | 27.6 |
| SQLite 4 KB pages, `serve.py` | cold | 32.9 | 650.8 (688.2) | 88.0 |
| | hot | 28.9 | 118.2 (155.6) | 85.5 |
| | warm | 3.2 | 13.1 (41.0) | 41.2 |

The bytes received over HTTP are the same as counted from the local files, and the answers were the same. Times are
on one machine with the Python reader; network latency is not included.

### Recommendation

**Use the sharded static layout with 2^12 posting shards and 8 records per file.** A query that has the hot file moves
about 8 KB in about 10 small GETs; in a session it moves 4 KB. The first query also loads the 172 KB hot file once. Any static host can serve
it as it is, with no Range support needed. SQLite needs about 6 times the bytes per query with the hot data cached (46 KB),
and about 580 KB cold. It also needs a server that answers Range requests, and the client cannot use gzip. 2^14 shards
would save about 4 KB more per query but mean 21,000 files. The rest is mostly postings, and the next large step would
be the hot file itself: it is downloaded once, and it is the price of knowing rarity without any server.

SQLite stays useful as the one-file form for local use, for copying, and as the build's reference (Python's sqlite3
reads it directly).

## Validations

The table is filled from the repo's existing lock results, in `index/data/samples.lock` (written by
`pyport.lock prove` for `samples/`):

- 22 rows: 12 proved (3 of them with no obligations), 10 not proved.
- **checker**: `antt`.
- **checker version**: the lock's prover build.
- **context hash**: over the language, the language version, the tool versions in the lock, the callees' interfaces and
  the assumptions.

A row is taken only if `pyport.lock.functions` gives the same interface and body hashes for the current source as the
lock has. Otherwise the lock says nothing about that code.

**These rows are not re-checked.** Whoever can edit a lock can write "proved" (DESIGN.md section 7). The note on each
row says so. The proofs themselves are not kept: `proof_at` says they are in AnTT's cache.

## Tests (`index/run.py test`): all pass

- **Hashes:**
  - a pure rename of locals keeps the shape hash and changes the exact hash; a renamed function does too;
  - `a-b` and `b-a` differ in shape hash and in their numbered features;
  - a docstring, comments or layout change nothing;
  - a constant changes both hashes;
  - an empty new field is ignored.
- **Stability:** hashes, shape hashes, all features and the fingerprints are equal in three processes with
  `PYTHONHASHSEED` 0, 1 and 4242. The test checks that the seeds really differed. The child runs with `-P -s`, because
  `-I` implies `-E`, which would ignore the seed.
- **Formats agree:** the shards, SQLite through our page reader, Python's sqlite3, and memory give the same answers on
  398 queries (originals and edited copies) of a small build. The page reader also agrees at page sizes 512 and 4096.
- **Validations only by exact hash:**
  - the original `crc32` gets its proved row;
  - crc32 with one constant changed, and crc32 with its locals renamed, get **no** validation in every store, while the
    original is their top similar function.
- **Planted faults, all caught:**
  - a lookup that falls back to fingerprint similarity returns the original's "proved" for the edited copy. The guard in
    the query tool raises, in all four stores.
  - a shard read that drops the full-hash check returns another function's row. The guard raises.

## Not done

- **Hot tier from usage.** The ordering mechanism exists (`--prior`, package weights), but there is no prior data, so
  the order is by path. The rule is in NOTES.md.
- **No real borrow counts** exist yet.
- **Licence** is `unknown` for every record.
- **One corpus at a time.** There is no merge of several builds, and no incremental update.
- **Exact hash vs core hash.** The exact hash is over Python's AST, not pyport's core tree, because only a few functions
  fit the core. For those that do, the core hashes are the stronger identity; see NOTES.md.
- **The query does not resolve callees,** so it cannot compute a context hash itself. It shows every context stored for
  the hash, or one exact key with `--context`.
- **A browser client is not written.** The readers are Python; the formats are simple enough for JavaScript.
- **The serialization is pinned to Python's `ast` field names.** It is stable across versions only where new fields
  default to empty, and it has been measured only on 3.15.
