# Notes for the lookup index

## The hot tier: what is used most goes first

Order decides which records sit in the first files (the hot file and the low-numbered `fn/` blocks, the first pages of
the SQLite tables). It is a cost matter only.

**Rule.**

1. **Popularity changes order only, never a result.** Scores, ranks, the set of similar functions and every validation
   answer are the same in every order. `index.build.order` only renumbers functions; the tests compare answers across
   formats, and the measurements check that all formats agree on every query.
2. **Starting prior: package downloads.** `--prior FILE` takes `{package: weight}`; functions of heavier packages get the
   low ids. Without a prior (as now) the order is by path. No download counts exist in this repo, and none are invented.
3. **Later: accepted borrows.** When a query's suggestion is used and the borrowed code is then checked by AnTT, count
   one accepted borrow for the suggested function. Order by accepted borrows (AnTT-checked), with package downloads as
   the prior for functions that have none yet. A borrow that AnTT did not check does not count. Raw query counts are not
   used: they are easy to inflate and say nothing about whether the code was useful.
4. **What is always hot, by construction:** the rarity sketch. Every query needs it before its first read, so it is in
   the hot file (`hot.bin.gz`) or the `meta` table, never ordered by usage.

What a hot tier would add later, once usage exists: the top few hundred function records and the posting lists of the
most read features copied into the hot file, so a typical query needs only the hot file and one or two shards.

## Decisions of the second version (the key change), and why

- **The key is the stand-alone checking tree.** `coretree.lower` lowers a function from its module alone
  (`pyport.loose`), without the project and without stubs. That is what a client with one file can compute, and what
  makes the file layer possible: the hashes of a file are a function of its bytes and of the rules version. What a
  result needs beyond that (callee interfaces, stubs, the receiver's class) is the *context* of a validation row, not
  the identity of the code.
- **Constants are trimmed to those the body names.** `shared/check.py` reads a module constant only through a `Name`
  (`module_level`). With the whole table in every tree, one new constant in a file would change every function of it;
  the measured difference is in the README (file layer). `shared.hashing.reuse_key` hashes the whole table; the index
  does not use it as it is for that reason, and builds its key the same way from the trimmed tree's hash.
- **The tree is coarser than the text, on purpose.** What the lowering turns into `Unknown` is not in the hash. Two
  sources with one tree get one validation, which is right: the result is about the tree. "The same checking tree" is
  therefore what the query prints, never "identical code"; the anchor (SHA-256 of the lines) is the identity of text.
- **Nested functions are indexed but are not units.** The checker checks them inside their outer function. They are
  lowered as the outer function sees them (free names known), marked `unit: 0`, and no validation row is made for one.
- **No fallback.** A function whose lowering raises has no key and is left out, and counted. The raw ast hash
  (`features.exact_hash`) is still in the code, for the before/after measurement and for the planted fault; no lookup
  uses it, and a row keyed on it is refused by `validate.checked`.
- **Function ids are `file slot * 4096 + place in the file`.** Dense ids (the first version) shift for every later
  function when one file gains a function, so one edit would rewrite nearly every shard. The price is about one more
  byte per posting hit and a limit of 4096 functions per file (the build stops with a message above it).
- **A new file takes the next free slot.** So an updated layout equals a full build *with the same file numbers*
  (`slots`), not a fresh one that numbers by path. A content-defined slot (a hash of the path) would remove that
  history, at about two more bytes per posting hit; not done.
- **Document frequencies make an update non-local, a little.** A stored df is exact, and fingerprints are picked by
  rarity bucket. So a new function changes the posting shard of each of its features, and where a feature crosses a
  bucket, every function that has it picks its fingerprint again. Measured on the full build: one added function
  changes the bytes of 20 to 38 of 11,120 files. `update` works out many more shards than that (all of the file's
  functions are taken out and put back) and writes only those whose bytes differ.
- **`update` does not look at the old source.** It replaces all records of the file. The file layer
  (`files.compare`) could tell it which functions kept their hash, so that only the others are taken out and put
  back; nothing uses that yet.
- **Assumption texts are not stored.** They quote names and expressions of the code, and the index stores no source.
  A row keeps the classes and one SHA-256 of the texts, so that someone who has the survey file can match them.

## Requests to other parts of the repo (not done here; this folder must not change them)

- **pyport/lock.py**: a stable machine-readable export of a lock's results per function (hash of the core tree, the
  context, the checker version, the proof hashes) would let `index.validate.from_lock` stop re-deriving the context. Today
  it reads the lock JSON directly, and checks with `pyport.lock.functions` that the lock still matches the source.
- **shared/hashing.py**: `reuse_key` takes a `Function` and hashes its shape and its whole constant table. The index
  needs the same key from an exact hash and a trimmed table (`validate.reuse_key` copies the construction). One function
  in `shared/hashing.py` that both use would remove the copy.
- **survey/measure.py**: a row names the units a function called (`calls`) but not their interface hashes. With
  `run.context.used` (unit -> interface hash) in each row, a validation's context could pin every callee, and a client
  could tell from the hashes alone whether a row still applies.
- **A rules version in one place.** `coretree.rules` hashes the texts of the lowering. `pyport/index.py` has `VERSIONS`
  for the tools; the two should be one table.
- **DESIGN.md**: the terms *fingerprint* (approximate, to find similar code) and *hash* (exact identity; the only key of a
  validation) could go into the design text, with the rule that a fingerprint hit never answers whether code is valid.
- **Proof objects**: the lock keeps proof hashes, not proofs. The validation table's `proof_at` says so. When proofs are
  kept, `proof_at` should point to them, so a reader can have AnTT check them again.
