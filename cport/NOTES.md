# Notes for the coordinator: the change to `shared/` that C needs

`cport/shared-changes.patch` is NOT applied in the working tree. Apply it at the root with
`patch -p1 < cport/shared-changes.patch`. It was made against the working tree as it stood early on 21 December 2026
(milestone C plus javaport's patch, already applied there, uncommitted). During the work goport's shared change
(`Reslice`, `cap`, `append`) appeared in the working tree too (08:40); the patch applies to that tree as well, with
no rejects, and everything below was measured again on it. It changes `shared/tree.py`, `shared/check.py` and
`shared/hashing.py`, and adds one entry to the `errors` table of each existing adapter (`pyport/lang.py`,
`javaport/rules.py`). 130 lines of diff: 43 lines added, 4 removed (four lines replaced, the rest new).

**goport is not in the patch** (another agent was writing it, and it was left alone). After the patch
`Language.check()` demands an error for each of the four kinds, so `goport/rules.py` needs one more entry in its
`ERRORS`: `"overflow": None` (Go's fixed-width arithmetic wraps). Without it `goport` raises
`Unsupported: go: an error for each of divisor, shift, index, overflow is needed`.

## Why C needs anything

Java, Kotlin and Go wrap, and Python is unbounded. In C a signed result that leaves its width is undefined behaviour:
the program has no meaning from there on. That is neither a `Wrap` (which gives a value) nor any of the three
obligations that shared has. And C's only statement about an array's length is a claim in a declaration
(`int xs[static n]`), which relates two parameters; `Function.claims` can give a parameter a type, but no relation
between two of them.

## What it changes

| Change | Why | Python affected? |
|---|---|---|
| `tree.OBLIGATIONS` gets a fourth kind, `overflow` | "this value must lie in its width, and it is an error if it does not". A site of its own kind, so reports, grades and the index can tell an overflow from a division by zero | one entry in `PYTHON.errors`: `"overflow": None` (never fails; Python's integers are unbounded) |
| `tree.Fits(bits, signed, e, kind="overflow")`, a new node | the value of `e`, with the obligation that it lies in `bits` bits (two's complement if signed, else `[0, 2^bits)`). The mirror of `Wrap`: same fields, but leaving the width is a failed obligation, not another value. `kind` says which obligation it is: `overflow` for C's signed `+ - *`, unary minus, `++`, `--` and the least value over -1; `shift` for a shift count (`Fits(5, unsigned, n, "shift")` is `0 <= n < 32`) and for a signed left shift whose result must be representable; `index` for the bound of a declared array (`int xs[static n]` with `n < 1` is undefined) | no: Python never writes one, and `Run.fits` refuses it there (Unsupported), since `errors["overflow"]` is None |
| `Run.fits` in `shared/check.py` (13 lines) | the goal is `lo <= e <= hi`, through `Run.goal` like every other obligation, so the planner, the assumptions and AnTT's proofs need nothing new. After the node the value is `e` itself; nothing is forgotten | no |
| `Function.given`, a new field, default `()` | facts that hold at entry because a declaration claims them: `(le / lt / ge / gt / eq, left, right, (class, text))`. The C adapter writes one per declared array: `len(xs) >= n`, class `declared`, text "xs has at least n items, as its declaration says". Every proof that uses it lists it, so its grade is `declared`, never `none` | no: Python's functions have none, and the loop over `given` is empty |
| `Run.given` in `shared/check.py` (10 lines) | evaluates both sides at entry and adds the hypothesis with the assumption's tag. Anything that is no comparison of two numbers known at entry is refused (Unsupported) | no |
| `hashing.reuse_key` includes `given`, only where there is one | two functions with the same body and different claims are different claims. The key of a function without `given` is byte for byte what it was, so no stored Python or Java result is orphaned | no: keys unchanged |
| `"overflow": None` in `JAVA_ERRORS`, `KOTLIN_ERRORS` | fixed width wraps there; `Language.check()` wants every kind named | no |

Not changed: `Wrap`, `truncdiv`/`truncmod`, `index="from_start"`, `division="trunc"`, `errors[kind] = None` are
javaport's and are used as they are. Declared item types of arrays use the existing `Function.claims`, `Typed` and
`Call.claim` with `shared.types.Ty`.

## What it does not do (next steps)

- **Lemmas for `truncdiv`, `truncmod`, `shl` and the bit operators.** Their value is a fresh number to the checker,
  so `a / 2 + 1` has an overflow site that stays unknown although it cannot fail, and `(lo + hi) / 2` proves no index.
  This is the largest source of "unknown" that is not a real risk (same gap as javaport's notes say).
- **Ranges of parameters and items.** The checker does not know that an `int` parameter lies in `[-2^31, 2^31)`, or
  that an item of `unsigned char xs[]` lies in `[0, 255]`. The lowering knows both and uses them to leave out `Fits`
  and `Wrap` nodes that cannot matter (`char + char` has no site), but it cannot hand a range to the checker except
  through `given`, and for an item there is no term to state it on. `given` could carry the parameter ranges
  (`ge a -2147483648`); that was not done, because each would be listed as an assumption on every proof.
- **A store into an array parameter runs no code in C, and the checker does not know it.** `Run.put` calls
  `Run.operator` on the container. For a list that the function made itself nothing happens, but for a parameter
  declared as a list it forgets what is known, except under the guess "operators, attribute reads, tests and iteration
  on values of unknown type change nothing that is used here" (right for Python, where a declared list may be a
  subclass with its own `__setitem__`). So the index proof of `xs[0] = 1`, and every proof after it in the function,
  has grade `guessed`, although in C nothing is guessed: about a fifth of the proved sites in the patch test. A
  `Language` flag "a store into a declared list runs no code" would make them `declared`. Not in the patch: it
  changes what a grade means and wants the coordinator's eye.
- **Null and lifetime.** A pointer parameter is a list of unknown length, and null is one of length 0, so a read is an
  index obligation that nothing proves. There is no obligation kind for "not null" or "still alive", so everything that
  could dangle is refused by the adapter (address-of, local pointers, pointers as results).
- **`Fits` in the Java evaluator and others.** Only `cport/evaluate.py` knows the node. Other adapters never write it.
- **The index (`index/`)** was not touched or run with the new kind. `index/` stores kinds as text; nothing there
  enumerates the three old ones as far as a grep shows, but it was not tested.

## How it was tested

Everything ran in copies of the working tree under `scratch/cport/`: `base2` (the tree as it is now, with javaport's
and goport's shared changes) and `patched2` (the same plus this patch); and before goport's change arrived, `base`
and `patched` in the same way. `patch -p1` of the patch file onto a fresh copy of `base` gives exactly `patched`.

- **Python unchanged.** `python3 -B tests/run.py --loose` ran in both copies on 21 December 2026, with the patch file
  exactly as it is here and with AnTT found (through a link `scratch/cport/rattle`), so "through AnTT" and "proofs
  on demand" ran too. On the current tree: `base2` 30,368 cases, 0 checks failed (472 s); `patched2` 30,368 cases,
  0 checks failed (398 s). With the timings and Python's SyntaxWarning lines cut, the two outputs are the same in all
  19 lines, counts included (`scratch/cport/lb3.txt`, `lp3.txt`; full outputs `loose-base-3.txt`,
  `loose-patched-3.txt`). On the tree before goport's change: `base` and `patched`, 30,368 cases and 0 failed in
  each, again the same line for line (`lb2.txt`, `lp2.txt`). An earlier pair without AnTT: 30,325 cases, 0 failed,
  the same. All ran at background priority (`taskpolicy -b`).
- **C through the patched checker:** `cport/patchtest.py` (it must run in the patched copy). Random programs and the
  edge cases are lowered, checked by the patched `shared/check.py` and planned by `shared/prove.py`, then run in the
  reference evaluator with every obligation watched; the harness holds that evaluator against the compiled binary
  under the sanitizers on the same programs. No site that the planner calls proved may fail in a run, every failed
  obligation must be a site, and a failed `moved` site is the caller breaking the precondition. A border test on ten
  small functions checks what must be proved, what must not be, that the proof of an index lists the declared length
  as its assumption, that the same proof is not found when the claim is taken away, that Python refuses a `Fits`
  tree, and that a `given` fact that is no comparison of numbers is refused. The numbers are in the README; the run
  in `patched2` and the run in `patched` gave the same counts throughout.
- **AnTT as the judge** for a part of it (`--antt N`): the theorems of the border functions and of the first N random
  programs go through `shared/prove.results` to AnTT's kernel. Numbers in the README.

# Notes on structs and pointers to structs (the record model)

Nothing in `shared/` was changed for this. The model of commit 9d382a4 (`Record`, `Field`, `Ref`, `NonNil`, the kind
`nil`, aliasing by class) is used as it is. What is in `cport/README.md` is not repeated here; these are the choices
that someone merging or extending the work should know.

- **Two passes** (`clower.lowered`). The old lowering runs first and unchanged; the second pass (`records=True`) runs
  only on what it refuses. Every new branch in `clower.py` is behind `self.rec`. A refusal reason that is reported is
  the second pass's. One consequence: whether `struct S q` is three parameters (`q.x`, ..) or one (`q`, kind `ref`)
  depends on the body. `Function.mode` says which (`flat`, `records`), and the evaluator spreads a record over the
  parameters of a `flat` callee. A `Call` node of a records caller always passes one `Record` per struct argument.
  If C ever gets project interfaces (`shared/project.py`), a `flat` callee needs the same spreading there.
- **The exact hash of a C function was never the same twice.** `Function.claims` is an object of `clower.Claims`;
  `hashing.text` writes `repr()` of it, which held a memory address. `Claims.__repr__` now writes the content. The
  shape hash never included it.
- **A struct is copied twice at a call**: the caller writes a `Record` of the fields read, and a records callee
  begins with `q = Record(fields of q)`. One would do for the evaluator. Both are there for the checker, which sees
  each function alone: the caller's variable stays a record that nobody else holds (the argument is another one), and
  the callee's parameter is one that no pointer parameter can be.
- **Assignment to an existing struct is a store into each field**, never a new binding: `p = &s; s = t;` must show
  through `p`. A dereferenced side is taken once into a temporary (`$1 = NonNil(p)`), so one C dereference is one
  obligation.
- **A copy evaluates its source once**: `Record(.., (Field(Walrus($1, NonNil(p)), ..), Field($1, ..), ..))`. The
  Walrus stands where C reads the struct, so the order among the arguments of a call is kept.
- **Alias class of a struct held by value** is `rec`. No store ever targets such a place (a struct assignment stores
  the leaves), so the class only decides how long the checker keeps the identity of the inner record; any class is
  sound there.
- **The lifetime rule is stricter than the task asked** in one place: the address of a local is not passed to a
  function without a body in the file, since that function may keep it (`init(&s)` with `init` from a header is
  refused: "the address of a local passed to a call that may keep it"). For a callee in the file the lowering looks at
  the callee's own tree (`Function.keeps`, by parameter position). Loosening it means stating an assumption about
  the callee on the `Call` node (`assumes`); not done.
- **`int *` is still a list**, with no connection to records in the evaluator: the harness never passes the address
  of a struct's integer field as an array. The checker allows for it (an item store drops the fields of records that
  others hold); the edge case `probeitem` and the generator's probes with an array store in the middle run that path,
  but only with arrays that do not overlap a struct.
- **The sanitizer table.** "member access within null pointer", and "load of / store to null pointer of type
  'struct ..'" are `nil`; the same words for a scalar type stay `index` (a null `int *`). A whole struct read
  through NULL (`s = *p`, `g(*p)`, `return *p`) has no UBSan check: it faults at address 0 under ASan, and "SEGV on
  unknown address 0x000000000000" is `nil`. A null `int *` never gets that far (UBSan reports first), so the old
  cases are as they were. The harness programs use only `struct` names for structs, never a typedef.
- **What the checker gets out of it** today: a `nil` obligation is proved after a test or an earlier dereference
  of the same variable, and moved to the caller for a parameter. A field read is a fresh number unless the function
  stored it before and no store of the same class through another reference came between.
