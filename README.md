# rattle-types

**The goal: a type system that belongs to no single language.** Rust, Python, Go, C, C++, C#, Java and Kotlin each keep their
own syntax tree (AST). An adapter lowers it to one shared core tree, and from there it goes to Rattle's MIR, so that most of
what Rattle can check becomes available to the other languages. The steps, and what each language has today, are in
[Languages](#languages).

This repository is what people install. The database, the website and the surveys of published packages are in
`rattle-types-server`, which uses this one.

**The tool works alone.** Checking, types, `go build` and `merge-check` run on your machine and open no network connection: no
account, no server, nothing sent. Looking a function up in an index of code that others have checked is optional and off until you
give `--index` (or set `RTCHECK_INDEX`), which can also be a folder on your own disk. Go itself still downloads your modules as usual.

Python is the first language adapter (`pyport/`; the language-neutral part is `shared/`). Rattle-style types for ordinary Python functions, checked by [AnTT](https://github.com/punnerud/rattle), Rattle's
proof checker. The goal is to give **many** Python functions types such as `0 <= i < len(xs)`, prove them
automatically where possible, and recheck only what changed. Porting single functions to Rattle comes second.

> **Status: milestone C built. Declared types help; templates and module-level maps do not.** For division, indexing
> and shifts in ordinary code, AnTT proves 28% of the obligations that are not trivial, on a fixed random sample of the
> standard library (milestones A and B: 25%). Milestone C reads written annotations and typeshed's stubs as claims,
> and reports three grades: of all 298 proved obligations, 47 rest on no assumption (as before), 39 only on declared or
> stated ones (before: 3), and 212 on a guess (before: 232). On a second fixed sample of annotated functions from
> installed packages, 42 of 108 proved obligations have no guessed assumption. Most obligations stay unknown: a read by
> a text key from a map that may lack it is not decided by any type. Loop templates settled nothing, borrowed proofs
> 8 obligations in 3 functions, and no result in either sample rests on a module-level map that nothing changes.
> No model was called: the step for suggestions reads a file, and nobody has written one.

## Languages

`source -> the language's own AST -> core tree -> Rattle -> MIR -> verdict`

Each language has its own page with what is checked, how to turn it on and what is missing: **[languages/](languages/README.md)**.
Go, Python, Java and Kotlin have types with conditions, ready ones and your own. In Go they stop an ordinary `go build`; for
the others `rtcheck types` checks them, in CI or a build task (in Python beside mypy or Pyright).

| Language | AST to core tree | Obligations checked with AnTT | Core tree to MIR (`compile/`) |
|---|---|---|---|
| [Python](languages/python/README.md) | `pyport/` | yes, the most complete | integers and lists |
| [Java](languages/java/README.md) | `javaport/` | yes | integers and arrays |
| [Kotlin](languages/kotlin/README.md) | `javaport/` | yes | not tried; its rules are Java's |
| [Go](languages/go/README.md) | `goport/` | yes, with structs and pointers | integers and slices |
| [C](languages/c/README.md) | `cport/` | yes, with structs and pointers | integers and arrays; closest to Rattle's own rules |
| [SQL](languages/sql/README.md) | `sqlport/` | the rewrite rules for query plans, not the queries | no |
| The others | no adapter yet | no | no |

### The twenty languages we want

The goal is the twenty most used languages. The order is [RedMonk's ranking of January 2026](https://redmonk.com/sogrady/2026/04/14/language-rankings-1-26/),
which counts code on GitHub and questions on Stack Overflow. CSS is on it too (shared 7th place) and stands below the table; SQL has its place here.
"Wanted" means that nothing is built, and no date is promised.

| | Language | Today |
|---|---|---|
| 1 | JavaScript | wanted, together with TypeScript; types would stand in JSDoc comments |
| 2 | [Python](languages/python/README.md) | **types**, full and weak cover |
| 3 | [Java](languages/java/README.md) | **types** |
| 4 | PHP | wanted |
| 4 | C# | wanted, among the next |
| 6 | TypeScript | wanted |
| 7 | C++ | wanted, among the next |
| 9 | Ruby | wanted |
| 10 | [C](languages/c/README.md) | checked, no types yet; among the next |
| 11 | Swift | wanted |
| 12 | [Go](languages/go/README.md) | **types**, in plain `go build` |
| 13 | R | wanted |
| 14 | Shell | wanted |
| 14 | [Kotlin](languages/kotlin/README.md) | **types** |
| 14 | Scala | wanted |
| 17 | PowerShell | wanted |
| 18 | Dart | wanted |
| 18 | Objective-C | wanted |
| 20 | Rust | wanted, among the next: Rattle's own home |
| – | [SQL](languages/sql/README.md) | the rules of query plans; types for queries wanted (a column that may be NULL, a divisor that may be 0) |

**HTML and CSS** are wanted as well, as another kind of check. Nothing in them runs and fails, so there is no division or index to
prove. What can be checked is that names meet: an `id`, a class or a link that a page, a style sheet or a script uses exists where it points.

The step to MIR is a study with a small corpus, not a product. **Ownership and borrowing are not checked for any of these
languages yet.** DESIGN.md 14 says what is missing, and why it will be "most of" Rattle and not all of it.

## What works

| Part | State |
|---|---|
| Python to a small core AST and back, byte for byte (`pyport/front.py`, `layout.py`) | tested |
| Evaluator for the core, compared with CPython (`pyport/evaluate.py`) | tested |
| The same core and evaluator in AnTT (`antt/`) | AnTT admits it all; it reproduces CPython's answers on 231 runs |
| Hashes per function, and a lock file that plain Python can check (`pyport/index.py`, `lock.py`) | tested, within one file; records what AnTT accepted |
| Checking path for any function: what it can't read becomes an explicit unknown (`pyport/loose.py`, `shared/`) | tested against CPython, with planted faults |
| Obligations for `//`, `%`, `/`, indexing and shifts, each proved, refuted, moved to the caller, or unknown | measured: [survey/SAMPLE.txt](survey/SAMPLE.txt) |
| Lemmas for Python's `//` and `%` on Rattle's integers (`antt/src/Floor.antt`) | AnTT admits them |
| Survey of the standard library (`survey/`) | measured |
| Across files (milestone B): names qualified by module, imports followed, calls resolved, each function's checked interface used by its callers, gateways per module, one verdict per module (`shared/project.py`, `pyport/project.py`) | tested against CPython, with planted faults; measured |
| Methods: the receiver as an instance of its class, attribute kinds from the class, `self.f()` resolved (`pyport/project.py`) | tested against CPython, with planted faults |
| Lock file across files: interfaces used, gateways, module verdicts; still checked by plain Python | tested |
| Shape hashes and stored subtrees (`shared/hashing.py`) | tested, measured; no result is reused by them yet |
| Declared types (milestone C): annotations in the code and typeshed's stubs for the library, read as claims that every result lists (`shared/types.py`, `pyport/declared.py`) | tested against CPython, with claims that are wrong on purpose and planted faults; measured |
| Three grades of a result: no assumption, only declared or stated ones, at least one guessed (`shared/assume.py`) | in every report |
| Module-level maps that nothing changes, and stores by a text key (`pyport/mapkeys.py`) | tested against CPython, with planted faults; measured |
| Proofs on demand: trivial, `omega`, loop templates, borrowed proofs, suggestions read from a file; `not tried` apart from `unknown`; budgets for interfaces (`shared/demand.py`, `borrow.py`, `templates.py`, `formulas.py`) | tested through AnTT, with planted faults; measured |
| A second fixed sample: 300 annotated functions of installed packages (`survey/typed.py`) | measured |
| What a function asks of its callers (milestone D, the border in `shared/project.py`): a condition on the arguments, or a key that a parameter's map must have, is a requirement in the callee's interface and an obligation at every call that the project resolves; a declared parameter type is an obligation at every such call, a declared result type at every return | tested against CPython, with planted cases and planted faults; measured |
| A fourth standing of a result, `checked`, inside "declared": the declaration was proved at every call (or return) that the project shows, and it shows them all | in every report of `survey/measure.py` |
| Rattle's own type annotations, whole call subtrees as proofs, Rattle functions in the same tree | designed in [DESIGN.md](DESIGN.md), or planned |

The subset is small: int, bool, bytes and flat lists, with annotations. Everything else is rejected with a place and a
reason. Of the 16,266 functions in Python's standard library, 2 fit it whole. So the checking path does not reject a
function for one unsupported line: it treats that line as unknown and checks the rest.

On the fixed sample of 300 library functions (816 obligations):

| | Proved | Moved to the caller | Refuted | Unknown |
|---|---|---|---|---|
| all | 281 | 26 | 0 | 509 |
| without the 105 that a trivial check settles | 176 (24.8%), 13 with no assumption | 26 | 0 | 509 (71.6%) |
| milestone B, all | 282 | 25 | 0 | 505, and 3 not tried |
| milestone B, without the 106 that a trivial check settles | 176 (24.8%), 13 with no assumption, 15 with no guessed one | 25 | 0 | 505 (71.2%), and 3 not tried |

| milestone C, all | 298 | 21 | 0 | 412, and 3 not tried |
| milestone C, without the 126 that a trivial check settles | 172 (28.3%), 13 with no assumption, 24 with no guessed one | 21 | 0 | 412 (67.8%), and 3 not tried |
| milestone D, all | 299 | 36 | 0 | 396, and 3 not tried |
| milestone D, without the 126 that a trivial check settles | 173 (28.5%), 13 with no assumption, 24 with no guessed one | 36 | 0 | 396 (65.1%), and 3 not tried |

Milestone C counts 734 obligations, not 815: 81 more sites have no obligation, most of them a store by a text key
into a value that is guessed to be one of the language's own containers (the guess is listed, and the site is not
counted as proved). On the typed sample's test half (150 annotated functions of installed packages, 369 obligations):
108 proved, 7 moved, 238 unknown, 16 not tried; of the 330 that are not trivial, 69 proved (20.9%), 5 with no
assumption and 28 with no guessed one.

Milestone B's results: [survey/SAMPLE-B.txt](survey/SAMPLE-B.txt) and DESIGN.md 11.4, with what a recheck saves when one
library function changes (with gateways, 1 to 9 functions to work out again; without, 17 to 481). Milestone C's:
[survey/SAMPLE-C.txt](survey/SAMPLE-C.txt) and DESIGN.md 11.5.

Median 0.37 s per function, 95th percentile 2.9 s, at most 11.4 s, proofs checked by AnTT included; the whole sample
takes 250 s (milestone B: 514 s).

## Try it

Python 3.12 or later, standard library only (the checking path also reads 3.10 and 3.11 code, untested there). The scripts
run at low priority on a Mac.

```sh
./run_tests.sh             # all checks, about a minute
./run_tests.sh --faults    # planted faults that the checks must catch, about two minutes
./run_tests.sh --loose     # the checking path, milestones B to D, about 13 minutes on a busy machine (8 before D, on a quiet one); with --faults, its planted faults (--part=0/3, 1/3, 2/3: thirds, 26 to 41 minutes each on a busy machine; about 18 before D, on a quiet one)
python3 -m pyport.lock write my.lock samples/*.py
python3 -m pyport.lock prove my.lock samples/*.py      # needs AnTT; the results of each obligation
python3 -m pyport.lock check my.lock      # what changed since, and why; never runs the checked code
python3 survey/survey.py
python3 survey/measure.py  # needs AnTT: the fixed sample of 300 library functions; it goes on where it stopped
python3 survey/measure.py --typed    # the test half of the typed sample; --dev: a development half; --without stubs,annotations: levers off
python3 survey/compare.py C=survey/sample-results-C.jsonl D=survey/sample-results-D.jsonl --moves      # or A=.., B=..
python3 survey/ask.py      # writes the questions for suggestions (scratch/c/ask.json); it asks nobody
python3 survey/recheck.py  # what one edit in a library module makes work out again, with gateways and without
python3 survey/shapes.py   # how much of the library repeats, by exact and shape hashes
python3 -I tools/get_rattle.py            # AnTT and its libraries from GitHub, to ../rattle; no build (Apple silicon Mac, x86-64 Linux)
antt/check.sh --no-cache   # needs that, a built checkout of Rattle in ../rattle, or ANTT=/path/to/antt
```

A matching lock file says that the code and its obligations are unchanged. It does not show that AnTT ever accepted
them: whoever can edit the file can write `proved`.

Milestone D adds obligations at the border of a function, counted apart from the table above. On the library sample:
94 type obligations at calls and returns, 61 proved and 33 unknown; 38 requirements that the sampled functions state
in their interfaces, 16 of them a key that a parameter's map must have. 15 key reads that C left unknown are now
moved, and they moved to callers that the project does not show: 29 of the 38 requirements are required of callers
outside, and of the 26 calls in the project that are charged with one, none was proved to meet it (5 moved it on,
21 unknown). 7 declared parameter types were proved at every call; no result rests on checked declarations only. On
the typed sample's test half: 269 type obligations, 181 proved; 8 requirements; 9 declared parameter types checked.
The runs took 609 s and 551 s on a machine that was busy with other work, so the times do not compare with C's.
[survey/SAMPLE-D.txt](survey/SAMPLE-D.txt) and DESIGN.md 11.6.

## Next

1. Suggestions for the unknown obligations that a loop fact or a type would settle: `survey/ask.py` writes the
   questions, `shared/demand.py` reads the answers from a file, and AnTT checks every one. Nobody has been asked yet.
2. Facts about maps that milestone D does not reach: keys of maps held in attributes, keys that are computed, and
   which keys the callers of a library function give when they are outside the project.
3. Run-time checks where a call is not proved to give a declared type, and where a stub's claim enters, so that a
   result rests on a check and not on the claim.
4. Rattle functions in the same tree, and proofs for only what the requested entry points reach.

## Growing on demand

Not everything has to be supported from the start. Unsupported code is an explicit unknown, and the report ranks the
unknowns by how many functions they block. An LLM can then add one piece at a time. What it takes to accept a piece
depends on whether AnTT can catch a mistake in it:

| Piece | A mistake is caught by | Accepted when |
|---|---|---|
| a type for a function, a loop invariant, a lemma | AnTT, which checks the proof | AnTT accepts it; a person still judges whether the type says what was meant |
| a type for a builtin, a C function or a library | tests only: it is an axiom | it agrees with CPython on generated and edge inputs, and a person approves it |
| a new language construct (translation and model) | tests only: it defines what Python means | the same, and planted faults in the new rule are caught |

This is a plan. Today new pieces are added by hand.

## Licence

Apache-2.0, see [LICENSE](LICENSE).
