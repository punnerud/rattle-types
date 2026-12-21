# compile: from the checking tree to a native program through Rattle (a pre-study)

A study with a working small example and measured answers, not a product. Everything here ran on one Mac
(arm64, macOS, 21 December 2026) with the Rattle compiler `rattle-aarch64-macos` of `scratch/rel2/rc3/dist`
(sha256 `5b3a72f703b4e45b…`) from the fork at `/Volumes/StorSSD/rattle`, branch `arm64-macos`, which was only read.
Every number below was measured by the scripts in this folder; where something did not work, it says so.

| File | What it is |
|---|---|
| `emit.py` | The emitter: one `shared/tree.py` function to Rattle source, or `Refused` with the reason. |
| `run.py` | Emits the `index/xcorpus.py` corpus per language, builds it natively, runs it, compares every call with the adapter's reference evaluator. Also `samples` (calls) and `sizes` (cost). |
| `contracts.py` | The checker's moved preconditions and the tree's entry facts as Rattle `requires` clauses. |
| `prove.py` | A few functions in plain Rattle with those contracts, given to `rattle-prove`. |
| `samples/calls.c`, `samples/proofs.c` | Hand-written C for what the corpus does not have: calls, and small proof targets. |

All build output is in `scratch/compile/` (ignored by git): `results-LANG.json`, `results-samples.json`,
`sizes-java.json`, `prove/NAME/result.json`, and the emitted sources (`corpus/LANG/xLANG.rt`, `prove/NAME/crate/`).

## The short answers

1. **Emit: yes, for the subset.** All 418 Java, 406 Go, 406 C and 406 Python functions of the corpus are emitted;
   nothing was refused. Java and Go are closest for running (their `Wrap` is Rattle's `wrapping_*`), C is closest
   for proving (its undefined behaviours are Rattle's proof goals, one to one), Python is the hard case (64 bits
   are an approximation that traps instead of going wrong).
2. **Run and compare: they agree.** 70,727 calls compared with the reference evaluators; no call gave another
   value. Where the reference ends with an error (1,264 calls), the Rattle program dies by SIGILL with a message of
   the same kind in 1,262 and of another kind in 2. In 278 Python calls the program traps because 64 bits were
   not enough.
3. **Obligations as contracts: Rattle's verifier agrees with the helper on everything tried**, and adds a
   counterexample where it refuses. It accepted every obligation the helper called proved, accepted the moved
   ones once their precondition was a `requires` (and one of them without it, where the helper was less precise),
   refused the one the helper called unknown, and refused the control without preconditions. It needs a loop
   invariant that the checker cannot export yet (one line each, written by hand here), and its default tactic
   did not prove a product of two bounded variables. A run takes 2 to 6 minutes per crate, whether the crate
   has 1 function or 30. It can back the AnTT theorems of
   `shared/prove.py`; it cannot replace them at that price. The binary guarantee exists for x86_64-linux only:
   on this Mac the verdict covers the MIR and the arm64 generator is tested, not proved.
4. **Cost: 23 s for a one-function program** (14 s of it the link), about 0.05 s and 1.8 KB more per function,
   586 KB at least with `std`. Beyond integers and slices everything is open: text, objects, exceptions, dynamic
   calls and the libraries each need a design, not just an emitter rule.

**Recommendation.** Build the verifier path next, not the compiler path: "Rattle as the second checker" for the
integer and array obligations of C, Java and Go. First milestone: the whole C corpus (406 functions) in prove
mode, 30 to 50 functions per crate, with the helper's preconditions as `requires` and the checker's loop facts
exported as `Invariants.antt`, and a table per obligation of helper against Rattle (accepted, refused with a
counterexample, no invariant). It needs two things that are missing: loop facts with a text over the function's
names, and a reader of rattle-prove's goals (they carry the kind and the line). A general compiler from Python or
Java to Rattle is a different and much larger project (strings, objects, exceptions, libraries); the run mode
here is enough to test the emitter, and should stay a test.

## 1. Emit

### The subset

- **Values**: integers of one width, booleans, and lists of integers that are parameters (a Rattle slice,
  `&[iN]`, or `&mut [iN]` if the function stores to it).
- **Expressions**: `Const`, `Name`, `Op` (add sub mul bitand bitor bitxor truncdiv truncmod floordiv floormod),
  `Un` (neg not), `Cmp` (eq ne lt le gt ge), `Logic` over booleans, `Choose`, `Item`, `Prim` (len min max truth),
  `Wrap`, `Fits`, `Call` of another emitted function.
- **Statements**: `Assign` (a name, or `xs[i]`), `Aug`, `If`, `While`, `For` over `range(..)` or over a list
  parameter, `Return`, `Do`, `Break`, `Continue`.
- **Refused, each with its reason**: shifts, `pow`, true division, text, maps, sets, tuples, new lists, slices,
  attributes, methods, closures, exceptions, generators, `Unknown`, a loop's `else`, a function that may reach its
  end without a return.

The tree has no types, so the emitter reads kinds from use: a parameter that is indexed, looped over or measured is
a list; a name assigned a comparison is a boolean. Locals are declared at the top of the function (Rattle's scopes
are blocks, the tree's are functions). A counting loop keeps a hidden counter, so the bound is evaluated once and
the loop variable keeps its last value, as in the source languages. `Break` and `Continue` have a rule, but no
corpus function has one: that rule is untested.

The corpus needs nothing outside this subset: **every function of the corpus was emitted, in all four languages**
(Kotlin was left out: its rules are Java's). Sequences were straightforward: a slice parameter and `xs[i as usize]`.
Functions calling functions are not in the corpus; `samples/calls.c` has four, lowered by cport, and they are
emitted as plain calls (`Call` nodes; a list argument is reborrowed).

### What Rattle does, measured (`scratch/compile/t0`, a probe built with `build.sh`)

Rattle has two dialects with different rules, and the emitter uses both:

| | Rust dialect (`#![dialect(Rust)]`), measured | Plain Rattle (docs/GUIDE.md) |
|---|---|---|
| `a + b`, `a - b`, `a * b`, `-a` leave the width | panic `attempt to add with overflow` (.. subtract, multiply, negate), SIGILL, exit 132 | a proof goal; nothing is checked at run time |
| `a.wrapping_add(b)` .. | wraps (`2147483647 + 1` gives `-2147483648`) | the same, with a contract (`result ≡ wrapped bits (a + b)`) |
| `a / 0`, `a % 0` | panic `attempt to divide by zero` / `.. remainder with a divisor of zero` | a goal: the divisor is not zero |
| `MIN / -1`, `MIN % -1` | panic `attempt to divide with overflow` / `.. remainder with overflow` | a goal: the quotient fits |
| `MIN.wrapping_div(-1)`, `MIN.wrapping_rem(-1)` | `MIN`, `0`; by zero they still panic | the same |
| `a << n`, `a >> n` with n < 0 or n >= 32 | panic `attempt to shift left with overflow` | a goal: 0 <= n < the width |
| `a.wrapping_shl(33)` on i32 | masks the count (gives `a << 1`) | |
| `xs[i]` out of range; a negative `i as usize` | panic `index out of bounds` | a goal: i is in bounds, and the cast fits |
| `n as i32` that does not fit | truncates silently (65536 * 65536, computed in `i64`, gives 0 `as i32`) | a goal: the number fits |
| `-7 / 2`, `(-7).wrapping_rem(2)` | `-3`, `-1`: truncating, like Java, Go and C | |

A panic is an abort: the process dies with SIGILL after printing the message; there is no unwinding and nothing to
catch.

### Which language is closest

- **For running, Java and Go.** Their adapters put a `Wrap` around every `+ - *` and `/`, and Rattle has exactly
  that operation as a method, at the same widths (Java `int` = `i32`, Go `int` = `i64` on this platform). Truncating
  division, the wrap of `MIN / -1`, an index from the start only, and a trap on a zero divisor and on a bad index
  are the same rules. Nothing has to be proved, and nothing was approximated. (Java's masked shift count is
  `wrapping_shl`; Go's shift by the width or more gives 0 and would need its own code. Shifts are refused here.)
- **For proving, C.** What C calls undefined behaviour is, operator by operator, what plain Rattle asks a proof
  for: signed overflow, a zero divisor, `MIN / -1`, a shift count outside the width, an index outside the array.
  cport's `Fits` nodes and the checker's `overflow`, `divisor`, `index` obligations are Rattle's operator goals one
  to one, so a C tree is emitted with bare operators and the obligations need no encoding at all. In the Rust
  dialect the same text turns each of them into a trap.
- **Python is the hard case**, for two reasons that the tree already names in `Language`:
  - `ints = "unbounded"`. The emitter uses `i64` and bare operators. So the Rattle program equals the Python
    function exactly as long as no intermediate value leaves 64 bits, and traps (`.. with overflow`) where one
    does: it never continues with a wrong number. To make it the Python function without that condition, one needs
    either a proof that every operation stays in 64 bits (a bound on the arguments as a `requires`, and for a loop
    an invariant that bounds the accumulators), or a big-integer type. The first was done for one function, see
    section 3 (`width`): cheap for straight-line code, and it needs an invariant per loop otherwise.
  - `index = "from_end"`. `xs[i]` becomes `xs[py_index(i, xs.len())]`, which adds the length to a negative index;
    the slice's own bounds check does the rest. In run mode that is exact. For proving, `-len <= i < len` has to
    be the goal instead of `0 <= i < len`; not done here (prove mode refuses an index from the end).
  - Also `//` and `%` round down: two helpers on top of the truncating operators. Exact in run mode.

### One rule for integers

`Op` in the tree is unbounded in every language; the adapter says where a width matters. The emitter follows that
with one rule for all languages, so no language gets a special case:

| In the tree | In Rattle | Meaning |
|---|---|---|
| `Wrap(W, signed, a op b)` | `a.wrapping_op(b)` | the value the tree says, at every input |
| a bare `Op` | the operator itself | exact, or a trap (Rust dialect) or a proof goal (plain) where the unbounded value leaves the width |
| `Fits(bits, signed, e, kind)` | `e`, and a range check where the range is narrower than the width | C's obligations |

So an emitted program never goes on with a value that differs from the tree's: it is exact or it stops.

## 2. Run and compare

`python3 -I compile/run.py corpus` reads the trees of the plain corpus from the newest cache of
`index/run.py xlang corpus` (`scratch/xlang/cache/corpus-c9f180e328543e2f-run.pickle`, read only), emits one crate
per language with a driver, builds it with `rattle/tools/rattle-mac/build.sh` (unproved, baseline arm64 generator,
linked by `cc`), runs it and compares each call with the reference.

- **The reference** is the adapter's evaluator on the same tree and arguments (`javaport`, `goport`, `cport`
  `evaluate.Run`). pyport has no evaluator of the checking tree, so for Python the reference is CPython itself, by
  the corpus's own runner.
- **Corpus inputs**: the corpus's own 36 per function (inside the domains: no obligation fails). C leaves out the
  empty lists, as its own harness does (`[static n]`).
- **Hostile inputs**: 8 more per function, seeded: extreme integers of the language's width, empty and short lists,
  and for C a wrong length in one call of five. A call that the reference could not finish (out of fuel, mostly a
  loop to 2^31) is left out and counted.
- A call that the reference ends with an error runs in a process of its own and must die by a trap of the same
  kind, read from the panic message.

| | Java 21 | Go 1.27.5 | C (clang 21) | Python 3.15.3 |
|---|---|---|---|---|
| Functions in the corpus | 418 | 406 | 406 | 406 |
| Emitted | 418 | 406 | 406 | 406 |
| Compiled | 418 | 406 | 406 | 406 |
| Calls compared | 18,307 | 17,778 | 16,875 | 17,767 |
| Corpus inputs: agree | 15,048 | 14,616 | 13,672 | 14,616 |
| Corpus inputs: disagree | 0 | 0 | 0 | 0 |
| Hostile inputs, the reference gives a value: agree | 3,188 | 3,100 | 2,134 | 2,811 |
| .. Rattle traps because 64 bits were not enough | | | | 278 |
| Hostile inputs, the reference gives an error: a trap of the same kind | 71 | 62 | 1,069 | 60 |
| .. a trap of another kind | 0 | 0 | 0 | 2 |
| .. no trap, or another value | 0 | 0 | 0 | 0 |
| Functions with no call that differs (Python: the 64-bit traps aside) | 418 | 406 | 406 | 405 |
| Calls left out (the reference did not finish) | 85 | 86 | 45 | 97 |

**No call returned another value than the reference, in any language.** For Java, Go and C every call agrees,
including the wrapped results of the hostile inputs.

**At a failed obligation the Rattle program traps**: SIGILL (`subprocess` status -4, shell 132) with a message on
standard error, always. The kinds, reference to Rattle:

| | Java | Go | C | Python |
|---|---|---|---|---|
| divisor -> `divide by zero` / `divisor of zero` | 4 | 3 | 3 | 3 |
| index -> `index out of bounds` (or the entry check of C's `[static n]`) | 67 | 59 | 728 | 57 |
| overflow -> `attempt to .. with overflow` | (none: wraps) | (none: wraps) | 338 | (none in Python) |
| index -> overflow (another kind) | 0 | 0 | 0 | 2 |

It is the same *kind*, not the same *thing*: Java throws an exception that a caller can catch, Go panics and can
recover, C has undefined behaviour, and Rattle aborts the process. A program that catches
`ArithmeticException` cannot be emitted this way; the subset has no exceptions, so nothing here depends on it.

What is not the same, all of it measured:

- **Python, 278 calls**: Python's result or an intermediate value is outside 64 bits (for example
  `f001([1, -1073741824, -9223372036854775808])` is `-18446744073709551616`), and the Rattle program panics with
  `attempt to multiply with overflow`. That is the stated limit of `i64` for Python, not a wrong value.
- **Python, 2 calls**: Python raises `IndexError`; the Rattle program traps earlier, on the overflow of the index
  arithmetic itself (the index is near 2^63). A trap in both, of another kind.
- **Calls sample, 2 of 24 errors** (`run.py samples`, below): C's entry obligation `Fits(31 bits, n - 1)` with
  `n = INT_MIN`: the reference says `index`, Rattle traps on the bare `n - 1` (`attempt to subtract with
  overflow`) before the range check. The same cause: a bare `Op` inside a narrower `Fits` traps as overflow.
- **The order of two failures in one statement** is not modelled: for `xs[i] = e` the emitter evaluates `e`, then
  the index. The subset's index expressions have no effects, so only which of two traps comes first could differ.
  No corpus call shows it.

**Functions calling functions** (`python3 -I compile/run.py samples`, `samples/calls.c`: `square`, `sum_squares`,
`safe_mod`, `gcd_steps`, lowered by cport with `Call` nodes, 40 seeded calls each): 4 emitted, 4 compiled; of 160
calls 136 give the reference's value; of the 24 that the reference ends with an error, 22 trap with the same kind
(17 overflow, 4 index, 1 divisor) and 2 with another kind (above). Build 24.5 s.

## 3. Obligations as contracts

`python3 -I compile/prove.py run NAME...` emits functions in **plain Rattle**, where every operator is a proof goal
and nothing is checked at run time, adds `requires` clauses, and runs `rattle/tools/prove/rattle-prove` (2 threads,
`taskpolicy -b`, target aarch64-macos, the library's proofs from a cache). The proofs are Rattle's default tactic
(`proofs/Lib.antt` is one line: `auto as default_tactic`); no proof was written by hand.

Where the contracts come from (`contracts.py`):

- **moved**: an obligation that the helper moves to a precondition (`Planner.plan`, "what would be the result if
  AnTT accepted everything": the helper's opinion, no AnTT run). Its text is parsed and written in AnTT's
  notation, for example `add3`: `requires { (pos 0 ≤ℤ ((a +ℤ b) +ℤ pos 2147483648)) × ((a +ℤ b) ≤ℤ pos 2147483647) }`.
  A hypothesis that the type's width already gives is left out.
- **given**: an entry fact of the tree. C's `xs[static n]` claims `len(xs) >= n`, and nobody checks it. In Rattle
  it has to be a `requires { n ≤ℤ pos (length xs.now) }`: the claim becomes the caller's goal.
- **ours**: what the checker has no obligation for, marked as such in each result (the bound for Python's
  integers; that a Java array's length is an `int`).

| Experiment | Functions | Contracts | Expected | rattle-prove | Seconds |
|---|---|---|---|---|---|
| `one` | C `scale` | none (helper: 2 overflow proved) | holds | **holds** | 374 |
| `straight` | C `add3`, `scale`, `rem` | 3 `requires` from the helper's moved preconditions | holds | **holds**; the program returns 0 | 371 |
| `straight-bare` | the same | none | refused | **refused** at `theorem`: `add3`, goals `overflow_add-result` and `-2`, with a counterexample (a = -2147483648, b = -4) | 175 |
| `rem-bare` | C `rem` alone | none (the helper moved `a > INT_MIN` for it) | holds | **holds**: Rattle needs no precondition here | 262 |
| `unknown` | C `count_steps` | none (helper: divisor proved, `k + 1` unknown) | refused | **refused**: exactly the goal `overflow_add-k` (k = 2147483647); the divisor goal passes | 141 |
| `loop-bare` | C `rising` | given `n <= len(xs)`, moved `1 <= n`; no invariant | refused | **refused**: 3 goals, all the lower bound of the loop counter (`overflow_sub-i`, `cast-i`, `cast-i-2`); the upper bounds pass | 167 |
| `loop` | C `rising` | the same, and a one-line invariant by hand | holds | **holds** | 271 |
| `java-loop` | Java `f091` | ours: `len(xs) <= 2147483647`; a one-line invariant by hand | holds | **holds** | 210 |
| `width` | Python `f262` (`(a + b + 5) * a`) | ours: each argument within ±2^31 | holds | **refused**: the two additions pass, `overflow_mul-result` (a product of two bounded unknowns) does not | 164 |
| `width-bare` | Python `f262` | none | refused | **refused** at `a + b`, counterexample a = -2^63, b = -1 | 134 |
| `width-linear` | Python `f258`, `f286` | ours: each argument within ±2^31 | holds | **holds** | 241 |
| `java-scalars` | 30 Java functions (`f222` to `f251`) | none needed: all arithmetic wraps | holds | **holds** | 271 |
| `dialect` | Java `f000`, `f091`, `f309` in the Rust dialect (the run-mode text) | none, and no invariant | holds | **holds** | 258 |

Each "holds" is the driver's line `the verdict holds; wrote the MIR that it verified`, and the executable it then
built ran with exit status 0. Each "refused" is the `theorem` step's error, kept in `prove/NAME/prove.log`.

### Does Rattle accept what the helper called proved?

Yes, in every case tried: the overflow goals of `scale`, the divisor goals of `rem` and `count_steps`, and (with
the invariant) the index and `i - 1` goals of `rising` and the index goal of `f091`. Obligations that the helper
**moved** were accepted once the precondition was a `requires` (`add3`, `rising`), and refused without it
(`straight-bare`).

Rattle states the same obligations by itself. Nothing in `emit.py` encodes them: the compiler derives a goal from
each operator, and they read like the checker's: `goal overflow_add-result, line 5 : InRange (int_sort i32)
(args.a +ℤ args.b)` is `Fits(32, signed, a + b)`; `cast-i` and the bounds goal are the two halves of `index`.

### What does it reject?

- **What the helper calls unknown**: `count_steps`' counter `k + 1`, with the values at which it fails.
- **A function without its moved precondition**, with a counterexample.
- **A loop without an invariant.** Rattle knows the loop's test and the `requires` inside the loop (so the upper
  bound of the index was proved without help), but nothing else about a variable that the loop changes. `rising`
  needed `loop-it_1 = λ now. pos 1 ≤ℤ now.it_1`, which is the checker's own loop fact `1 <= i`. The checker has
  such facts internally, but today without a text (`Run.said` gives `(line, None)` for them), so they could not be
  exported; the two invariants here are by hand, in `prove.py`.
- **A product of two unknowns** (`width`): the default tactic does linear arithmetic. `shared/prove.py` has the
  same limit (DESIGN.md 9.7), so this is no difference between the two.
- **What our tree does not say at all**: `xs.len() as i32` is a goal in Rattle (a slice can be longer than a Java
  array), and so is every Python operation on `i64`. These are differences between the source language and the
  target, and Rattle finds them without being told.

One difference went the other way. For `rem` the helper moves a precondition (`a > INT_MIN`, for the `-a` in
cport's guard of `b == -1`). `rem-bare` shows that Rattle proves `rem` with no precondition: after
`if (b <= 0) return 0` that branch cannot be reached, and the tactic sees it. So in `straight-bare` only `add3`
failed. The helper was sound and less precise; nothing that it called proved was refused anywhere.

### Time

Between 134 and 374 s per run, measured while other agents' jobs were running on the machine (a first trial
crate, `scratch/compile/p0`, took 131 s). It is a cost per crate, not per function: 1 function 374 s and 210 s,
3 functions 371 s, 30 functions 271 s (13 runs in all, `prove/NAME/result.json`). By the times of the step files of `one`: about 90 s before the first step
ends (start, cache keys, `interface`), `contracts` 65 s, `theorem` 90 s, `typing` 20 s, `verdict` 100 s. A refusal
comes at `theorem`, after 2 to 3 minutes. A refusal lists every failing goal of the
function with its kind and line, so a table per obligation needs that text parsed.

A crate over `std` was not measured: the cache given has `std`'s proofs under other keys, the driver began to
prove `os`, `access` and `global` again, and the run was stopped after 6 minutes (the Rattle README says about an
hour on 4 threads for the library). All experiments here are over `core` alone.

### Could Rattle's verification replace or back the AnTT theorems of `shared/prove.py`?

**Back them: yes, for this subset.** It is a second route to the same statements with a different trusted part.
`shared/check.py` is trusted to list every goal with hypotheses that hold on the path; here the goals and their
hypotheses come from Rattle's own compiler and program logic, from the emitted program. What is trusted instead is
`emit.py` (that the Rattle text means what the tree means; tested on 70,727 calls above, not proved) and Rattle's
front end. Both routes end in AnTT's kernel, so they are not independent of it. Rattle also gives what the helper
does not: a counterexample when a goal fails, and the goals that a caller owes (`requires`) checked at every call.

**Replace them: not now.** A verdict costs minutes per crate where the index needs an answer per function for
hundreds of thousands of functions; a loop needs an invariant in Rattle's own file and vocabulary; and only this
subset can be emitted at all. A reasonable use is as an audit: a sample of what the helper calls proved, batched
30 to 50 functions to a crate.

**Does a verified Rattle program come with the compiler's guarantee?** Three limits, all from Rattle's own
documents and from what the driver printed:

- On **x86_64-linux**, yes: the verdict compiles the MIR that it proved, and the backend has a theorem
  (docs/THREAT_MODEL.md says what is trusted). On **this Mac** the verdict checks the MIR and the executable is
  `compiled for aarch64-macos by the baseline generator from the sources that the verdict holds for`: the arm64
  generator, the linker and the runtime's C half are tested, not proved.
- The guarantee is about the **Rattle source**. That the source means the Java, C or Python function rests on the
  adapter's lowering and on `emit.py`.
- What is proved is the contract. With no `ensures`, that is: no undefined behaviour. In plain Rattle that
  includes every obligation (they are goals); in the Rust dialect it does not (they are run-time panics, and a
  panic is allowed). The `dialect` experiment shows the second kind **for free**: the run-mode text of three Java
  functions, loops and indexes included, got a verdict with no contract and no invariant.

Without a verdict, plain Rattle checks nothing, measured (`scratch/compile/t1`, unproved): `2147483647 + 1` gave
`-2147483648`, `xs[7]` of a 3-item array gave `311672848` (a read outside the array), and `7 / 0` gave `0`, each
with exit status 0. So run mode must be the Rust dialect, and plain Rattle is only for text that has a verdict.

## 4. Cost and path

### Build (unproved, Rust dialect, `build.sh` with the library's steps from the cloned store)

`python3 -I compile/run.py sizes --lang java`: the first N Java functions of the corpus with one call each.

| Functions | Source lines | Seconds | of which `rattle` (compile) | `link` | Binary |
|---|---|---|---|---|---|
| 1 | 60 | 23.1 | 4.8 | 13.8 | 585,640 bytes |
| 10 | 238 | 26.1 | 4.9 | 13.9 | 606,632 |
| 50 | 1,034 | 28.1 | 6.7 | 13.9 | 690,088 |
| 150 | 3,013 | 32.1 | 11.1 | 14.3 | 884,408 |
| 400 | 7,318 | 45.5 | 23.4 | 15.4 | 1,305,992 |

So a program costs about 23 s whatever is in it (14 s is `rattle link` over the library's objects), and a function
about 0.05 s and 1.8 KB. The corpus builds of section 2 took 224 to 372 s and gave 15 to 16 MB because of the
test driver, not the functions: about 18,000 `println!` call sites, roughly 15 ms and 0.9 KB each.

| | Java | Go | C | Python |
|---|---|---|---|---|
| Source lines (functions and driver) | 25,464 | 24,831 | 24,326 | 24,833 |
| Build seconds | 371.5 | 248.0 | 224.0 | 314.6 |
| Binary bytes | 16,388,360 | 16,105,248 | 15,324,512 | 16,257,064 |
| Run seconds, all calls | 0.7 | 0.6 | 4.4 | 142.4 |

(C runs 1,069 processes for its traps; Python's batch dies at the first 64-bit trap, so every later call is a
process of its own: that is the harness, not the program.) The first build of the library itself was not
measured: the store was a clone of an existing one. A proved program over `core` alone is 219 KB.

### Proof

2 to 6 minutes per crate over `core`, independent of the number of functions up to 30 (section 3). Over `std`:
not measured.

### What breaks at scale

- **Types.** The tree has none; the emitter guesses int, bool or list from use, and one width per language. Real
  code mixes widths (`long`, `byte`, `uint8`, C's unsigned types and promotions), and has floats, where Rattle's
  operators ask for a proof that the result is no NaN.
- **Unbounded integers.** Python needs a bound per value or a big-integer type; there is none in the subset.
- **Lists that are not parameters.** A list that is created, appended to, returned, or reached by two names needs
  an owner. Rattle's types are linear by default and borrow-checked; Java, Python and Go (slices that share
  storage: `Reslice`, `append`) alias freely. Either the emitter proves that there is one owner, or it uses shared
  cells, or it refuses.
- **Text.** Rattle's strings are UTF-8 with byte offsets and a proof that a cut falls on a character boundary;
  Python indexes code points and Java UTF-16 units. A faithful text type per source language is needed.
- **Objects, null, classes, dynamic calls.** No rule here. `Unknown` and unresolved `Call` nodes have nothing to
  be emitted as; a gateway to the original runtime is foreign code, and a verdict for aarch64-macos takes none.
- **Exceptions.** A panic aborts the process; there is no unwinding. Code that catches an error needs every
  obligation as a value (`Result`), which changes every signature.
- **The standard libraries.** Each source library function needs a Rattle function with the same meaning, and for
  proofs a contract. Rattle's own guide says that most of its library has no functional contracts yet.
- **Proof size.** Minutes per crate, an invariant per loop, and Rattle's documented limits (AnTT's step limit on
  very large functions; proofs that the generator cannot produce for some safe code).
- **Recursion.** A stack overflow kills the process silently (SIGTRAP); not tried here.

### What a real compiler path would need, in order

1. **Types from the adapters** into the emitter (declared widths and kinds), instead of kinds read from use; then
   mixed widths, casts, and `Wrap` at other widths.
2. **A line map** from the emitted text back to the tree's `at`, and a reader of rattle-prove's output, so that a
   goal (`overflow_add-result, line 5`) becomes a result for one obligation, in the index's own format.
3. **Loop facts as text**: the checker's facts over the function's names, written as `proofs/Invariants.antt`.
   Without this only straight-line code is proved without hand work.
4. **Interfaces across calls**: a callee's `requires` from `shared/project.py`'s interfaces. Rattle then checks
   every call site by itself.
5. **Owned data**: local lists and their stores, with a decision on aliasing (prove one owner, or refuse).
6. **The error model**: traps are done; catching needs `Result`.
7. **Text, maps, objects**, each with a small runtime library in Rattle per source language, with contracts.
8. **Proofs over `std`** in a warm cache, and x86_64-linux as the target where the binary guarantee is wanted.
9. **The emitter's own correctness**: today differential tests. A proof would relate `emit.py` to the AnTT model
   of the tree (DESIGN.md section 4).

## The earlier notes (`research2.txt`, sections 16 to 18)

They are notes by another assistant; read as background. What they cover and what was reproduced:

- **Section 16** is about parallel edits (Rattle's `PARALLEL-AGENTS.md` and graph tools, the hot-swap AnTT model,
  mpedb's rRETL, a Lean prototype). Nothing in it is about compiling a tree. None of it was rerun here: it is
  outside this study, and it needs the `antt` binary, which was not among the binaries this study could run.
- **Section 17** ("from a foreign AST to runnable Rattle") is a design; the notes ran nothing for it. This study
  ran its pipeline for the first time, for the subset: a tree without `Unknown` to Rattle source with a contract,
  through the ordinary Rattle front end, with the verdict. Not done from its list: the map back to source places,
  a proof of the relation to the original (differential tests only), and its proposed first delivery, a Rattle
  function called from the original language (that is foreign code; see section 3 on what a verdict takes).
  Its example was confirmed concretely: for `0 <= i < len(xs)` Rattle asks separately that `i` fits a machine
  index (`cast-i`) and that it is in bounds, and for Java that the length fits an `int`.
- **Section 18**: `python3 research2-proof/check_merge.py` was rerun and printed `{'accepted': 2025, 'rejected':
  1125}`, the numbers of the notes (3,150 combinations). The AnTT check of `research2-proof/src/Lib.antt` and its
  negative control were **not** rerun (the `antt` binary again). By reading, the file has the nine public
  declarations that the notes name. The mpedb proposal in that section was not examined.

## Commands

```sh
cd /Volumes/StorSSD/rattle-types
export TMPDIR=$PWD/scratch/compile/tmp

python3 -I compile/run.py corpus                      # all four languages: about 20 minutes of builds, then the comparison
python3 -I compile/run.py corpus --langs java --limit 12      # a slice: 21 s
python3 -I compile/run.py samples                     # functions that call functions (needs clang, for cport)
python3 -I compile/run.py sizes --lang java           # build time and size against the number of functions
python3 -I compile/prove.py list                      # the proof experiments
python3 -I compile/prove.py show loop                 # the emitted crate and its contracts, without proving
python3 -I compile/prove.py run straight straight-bare        # about 3 minutes each
```

`run.py` clones the library step store (`cp -Rc`, free on APFS) from
`/Volumes/StorSSD/rattle/scratch/rel2/cache/lib-store` to `scratch/compile/store`, and `prove.py` clones the proof
cache from `/Volumes/StorSSD/tmp/m7-all/cache` to `scratch/compile/pcache` (with `--key-cache
/Volumes/StorSSD/rattle/scratch/rel2/pcache --key-source /Volumes/StorSSD/rattle/rattle`, so the library's proofs
hit): both tools write to their cache, and nothing may be written in the Rattle checkout. A build of the same text
is not repeated (`NAME.build.json` keeps its measured time). Heavy steps run under `taskpolicy -b`, 2 jobs or
threads. The corpus trees come from the cache that `index/run.py xlang corpus` wrote; this folder runs no adapter
front end except cport's clang dump for the two sample files.
