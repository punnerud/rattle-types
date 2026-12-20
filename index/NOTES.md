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

## Requests to other parts of the repo (not done here; this folder must not change them)

- **pyport/lock.py**: a stable machine-readable export of a lock's results per function (hash of the core tree, the
  context, the checker version, the proof hashes) would let `index.validate.from_lock` stop re-deriving the context. Today
  it reads the lock JSON directly, and checks with `pyport.lock.functions` that the lock still matches the source.
- **pyport/index.py**: the index's exact hash is over Python's full AST (most functions are outside the core subset).
  For functions inside the subset, the core hashes (interface, body) are the stronger identity. A future key could hold
  both; that needs a decision in DESIGN.md section 6.
- **DESIGN.md**: the terms *fingerprint* (approximate, to find similar code) and *hash* (exact identity; the only key of a
  validation) could go into the design text, with the rule that a fingerprint hit never answers whether code is valid.
- **Proof objects**: the lock keeps proof hashes, not proofs. The validation table's `proof_at` says so. When proofs are
  kept, `proof_at` should point to them, so a reader can have AnTT check them again.
