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

## Lookup across languages (`xlang.py`): decisions, and why

- **The language is part of the key of a validation, and the lookup must ask for it.** The core-tree hash covers the
  qualified name, the parameters and the body. Nothing in it names the language, and two adapters can write the very
  same tree: 50 of 406 generated functions do so in Python and Kotlin, and 5 of the adapters' 25 samples, one of them
  (`xs[i]`) with another meaning for a negative index. DESIGN.md already puts the language into every result key
  (`hashing.reuse_key`); the index's `validate.lookup` reads by the hash and, unless a context is given, returns the
  rows of every context. `xlang.validations` and `xlang.checked` read and guard by the language and version as well.
  The stored index should do the same before it holds a second language.
- **A second hash beside the first, never in place of it.** `xshape` is over the erased tree and finds candidates;
  the core-tree hash is over the tree as lowered and is the only thing a row is keyed on. `describe` computes the
  hash before anything is erased, and a test compares it with `hashing.exact`.
- **An erasure is allowed only if a pair that differs there is worth showing AND the difference can be said in one
  line.** Each one in the README's table has both columns. The answer prints the stated rules in which the two
  languages differ (`Language.ints`, `index`, `division`, `bool_is_int`) and the erasures that fired, so the reader
  sees "integers: unbounded here, wrap there" beside every candidate from another language.
- **The two divisions are not erased from the shape; they are merged in one extra kind of fingerprint feature.**
  `a // b` and `a / b` differ on negative operands, so one shape for both would turn the commonest near miss between
  Python and the others into an exact match (the planted fault: 722 of 10,970 pairs of a near miss and its base get
  one shape). But a Python function with a division shares no strict feature with its Go twin above the division
  node, so it would not be found at all; the loose kind (hashed apart, so it can only meet itself) finds it, and
  the candidate's line says `DIVISION DIFFERS`. Measured: +2.3 points found first in the plain setting, +1.1 varied.
- **`compare`, `loop` and `items` go beyond what the adapters' cross-checks erased.** They were added after
  measuring: with the adapters' erasures alone the shape finds 77.8 % (plain) and 39.6 % (varied); with all, 88.3 %
  and 69.3 %. `loop` is not only for the generated variation: the Java and Go adapters lower
  `for (i = 1; i < n + 1; i++)` to a `while` and the Kotlin and Python adapters write a `for` over a range, so the
  plain printings differed there too. Each of the three changes what is evaluated when (the README says how), which
  is fine for finding and is why none of them may ever touch the key.
- **A loop is normalised towards `while`, not towards `for`.** Every `for` over a range can be written as the
  `while` form by looking at the loop alone; the other direction needs to know that the body does not assign the
  counter and that the bound does not change.
- **What is not erased, though it costs hits:** a helper local (`t = xs[i]`: 1,448 varied pairs, none found by
  shape) and the order of independent leading statements (312, none). Both need a data-flow argument (copy
  propagation; commuting statements), not a rewrite of one node, and a wrong one would merge functions that differ.
  They are left to the fingerprint.
- **The corpus is generated from descriptions, and every printing is run.** A corpus written by hand in five
  languages would be small; one taken from the network was ruled out. The generator's risk is that it measures
  itself, so: each language draws its own variation; two algorithms with the same outputs are never both kept;
  every printing is compiled and run in every language and compared (a wrong Kotlin precedence in the printer was
  found by comparing trees, not outputs: `s xor x and 7` happened to compute the same as `s xor (x and 7)` there).
- **The corpus is harder for the fingerprint than real code, and easier for the shape.** Small sibling functions
  that differ in one operator are the worst case for "rarest 4 features" and the best case for an exact hash. The
  README says so beside the numbers; they are not numbers for real code.
- **The in-memory index reuses `query.search`, `features.spread` and the sketch of `store.py` unchanged,** so the
  fingerprint numbers are those of the stored index's query on the same features.
- **Test rows are test rows.** The measurement gives every record a row marked `xlang test rows` so that "0
  validations returned" means something. No row from the planner is called a validation, and AnTT was not run.

## Requests to other parts of the repo, from the cross-language work (not done here)

- **index/store.py, build.py, query.py**: a fourth exact kind (`xshape`), the language-neutral fingerprint
  (features of the erased tree, and the loose division kind), and a lookup of validations that takes the language
  and version. `coretree.rules()` hashes only the Python lowering's texts: with other languages in one index, the
  rules version must cover each adapter's lowering, per language.
- **query.py**: the budget of 4, then 10 features is too small for functions of about 30 nodes among many siblings:
  on the varied corpus, reading up to 50 gives 74.7 % found first against 49.2 %. A budget that grows as the
  function shrinks was not tried.
- **goport, javaport**: `for (i = lo; i < hi; i++)` is lowered to a `For` over a range when the bound is a name or a
  length, and to a `While` when it is `n + 1`. One form for both would make the `loop` erasure unnecessary there.
- **javaport/klower.py**: `xs[i - 1] = t` is lowered through a temporary (`$t1 = i - 1`), which Java's lowering of
  the same statement does not have; the two then differ in shape.
- **shared/borrow.py**: a goal is matched as one text. Between Python and the fixed-width languages the index
  obligation shares its upper bound and not its lower one (`0 <= len + i` against `0 <= i`), so half of the formulas
  and only a quarter of the goals are the same. A bank that matches formula by formula, or that knows that
  `0 <= i` gives `0 <= len(xs) + i`, would offer Java's proof to Python (the other direction does not follow).
- **A bank across languages needs the index.** The donor is "the same algorithm in another language", which the
  neutral shape finds; `borrow.Bank` today is filled from the same run. The link is not built: `xlang borrow` only
  counts what such a link would offer.
