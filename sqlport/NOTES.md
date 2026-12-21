# Notes for the coordinator: sqlport and `shared/`

**There is no `sqlport/shared-changes.patch`: SQL needs no change to `shared/`.** Nothing outside `sqlport/` and
the ignored `scratch/sqlport/` was edited.

## Why no change is needed

The relational tree stands beside `shared/tree.py` (`sqlport/algebra.py`), with its own format tag for hashes. The
reasons are in the README under "The algebra": `shared/tree.py` is the body of an imperative function, its `Cmp` and
`Logic` have Python's meaning, and DESIGN.md section 2 asks for a name of its own for every choice that differs.
`shared/check.py` (obligations for division, indexing and shifts) has nothing to say about a query: the subset has no
operation that fails, since SQLite's division by zero gives NULL and an overflow gives a REAL.

sqlport reads one thing from `shared/`: `shared.assume.grade`, in `planner.py`, to grade what a plan rests on.

## One proposal, not written as a patch

A plan record lists its assumptions as `(class, text)` pairs in the form of `shared/assume.py`, with two classes of
sqlport's own:

| Class | Meaning | Grade it should have |
|---|---|---|
| `rewrite` | a rewrite rule of the chain was only tested, not proved | guessed |
| `model` | a rule of the chain is proved over the AnTT model; that the model is what the evaluator does is tested | declared (a stated assumption, like `library`) |

`shared.assume.grade` counts a class it does not know as guessed, so today **every** plan is graded `guessed`, also
one whose rules are all proved. That is the cautious answer and nothing breaks. If the coordinator wants the two
told apart, the change is two entries: `"model"` in `STATED` and `"rewrite"` in `GUESSED`, each with a line in
`TEXT`. It was left out because it is a decision about what the grades mean across languages, not something SQL
needs to run.

## What a later step would need from shared code

- **A store for plans.** `planner.Plans` is a JSON file under `scratch/sqlport/`. `index/store.py` keeps validations
  by hash; a plan is the same kind of record (key, chain, result hash, what it rests on) and could live there. The
  lookup rule is already the index's: exact hash only, and here the chain is also replayed.
- **A fingerprint for relational trees**, if similar queries are to be found (`index/features.py` reads Python's
  `ast` only). Not attempted.
- **The algebra in AnTT.** The proofs are over a model written for them (`sqlport/antt/src/Rules.antt`), in a project
  of its own that is checked in a copy under `scratch/sqlport/antt`; the main project (`antt/`) is not touched and
  not imported. To prove the step from the model to the evaluator, the algebra and its evaluator would have to be
  AnTT definitions, as `antt/src/Core.antt` and `Eval.antt` are for the Python core.

## How it was tested

All numbers are in the README, each with its command. `sqlport/check_all.sh --antt` runs everything.
