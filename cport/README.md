# cport: an adapter for a small C subset

C has no safe subset by itself, so here the mapping to the checking tree (`shared/tree.py`) is the type checker.
Every piece of undefined behaviour (UB) that the subset can have becomes an obligation in the tree, and whatever the
tree cannot say is refused by name: a function is lowered whole or not at all. C is parsed by
`/usr/bin/clang -Xclang -ast-dump=json -fsyntax-only`; the lowering never works out a promotion or a conversion by
itself, it follows clang's `ImplicitCastExpr` nodes one by one.

Platform, asked of clang and recorded in the `Language` (name `c`, version = clang's version line, plus the target):
**Apple clang version 21.0.0 (clang-2100.4.1.1), arm64-apple-darwin25.6.0, LP64** (char 8 bits and signed, short 16,
int 32, long 64, long long 64, pointer 64), `__STDC_VERSION__` 201710L. No result crosses to another target.

The two things C first needed from `shared/` (an obligation kind `overflow` with a node `Fits`, and facts at entry
`Function.given`) are in `shared/` now; `shared-changes.patch` and the first half of `NOTES.md` are the record of
that change. Structs and pointers to structs use the record model of `shared/tree.py` (`Record`, `Field`, `Ref`,
`NonNil`, the obligation kind `nil`) as it is: see "Structs and pointers to structs" below. Sections that are older
than that say so; their numbers were measured on the code of their time.

## What is here

| File | What it does |
|---|---|
| `rules.py` | every rule, stated; the platform facts (asked of clang per target); the `Language`; reference `wrap`, `fits`, `truncdiv`, `truncmod` |
| `cdump.py` | runs clang, reads the JSON AST from a file under `scratch/cport` (never more than 150 MB of JSON in memory), fills in the delta-coded locations, collects typedefs, enums, structs, constant globals and the functions with a body in the file itself |
| `clower.py` | the lowering: `functions(unit)` gives `(name, decl, tree or None, (reason, detail) or None)` |
| `proposed.py` | the `Fits` node where `shared/tree.py` has none, `given` on a `Function`, `needs_shared()` |
| `evaluate.py` | a reference evaluator of the tree with C's rules; records every obligation met and whether it held |
| `harness.py` | edge cases, refusal snippets and random programs: evaluator against the compiled binary under the sanitizers and against a plain `-O2` build |
| `faults.py`, `planted.py` | 11 planted faults and which check catches each |
| `patchtest.py` | every lowered function through `shared/check.py` and the planner of `shared/prove.py` (and through AnTT on request): no obligation called proved may fail in a run, every failed one must be a site |
| `coverage.py` | share of functions lowered in musl, zlib and zstd as found on this disk; refusal reasons ranked |
| `samples/cross.c`, `crosscheck.py` | javaport's 25 sample functions in C; what the trees of C, Python and Java share |
| `shared-changes.patch`, `NOTES.md` | the proposed change to `shared/`, and why |

## The subset

**Lowered:** functions whose parameters and result are integer types (`char` to `long long`, signed and unsigned,
typedefs of them, enums), `_Bool`, `void` results; arrays of integers as parameters (`T a[]`, `T *a`, `T a[n]`,
`T a[static n]`, `const` or not) used only as `a[i]`, `*a` (which is `a[0]`) and as an argument of a call; local
arrays of constant size with an initialiser; structs of integer fields by value as parameters and locals (flattened
to one variable per field; whole-struct assignment and initialiser lists); `if`, `while`, `do`, `for`, `switch`
without fall-through, `break`, `continue`, `return`; `+ - * / % << >> & | ^ ~ !`, comparisons, `&& || ?:`, casts
between integer types and to `_Bool`, `sizeof` of an integer type or expression; `=`, `op=`, `++`, `--` as statements
and `for` clauses; calls of named functions with integer and array arguments; `const` integer globals and enum
constants (inlined); `__builtin_expect`.

**Refused by name** (`clower.Refused`; 57 snippets in `harness.REFUSALS` fix the names): pointer arithmetic, a cast
between pointer types, a cast between a pointer and an integer, a union, a function pointer, a call through a
function pointer, varargs, a call of a variadic function, goto, setjmp or longjmp, floating point, volatile, inline
asm, a pointer to a struct, a pointer as a result, a void pointer, a pointer to a pointer, a local pointer, the
address of a variable, a global variable, a string literal, a bit-field, a variable-length array, an array of
arrays, a struct as a result, a struct passed to a call, a switch with fall-through, a side effect inside an
expression, a comma inside an expression, a 128-bit integer, an atomic type, a statement expression, a compound
literal, a call of a builtin, and some eighty more of the same kind (`grep 'Refused("' clower.py`).

## Structs and pointers to structs

**Two passes, so that no old tree moves.** A function is first lowered as before. Only if that is refused it is
lowered again with every struct as a record. So a function of integer structs by value keeps its tree (one variable
per field) and its hashes; checked on the 335 functions of the cross-check sample and of the harness programs of seed
7 as the old code generated them: 335 the same, 0 moved (`hashing.exact` without `claims`, and `hashing.shape`).
`Function.claims` had no repr by content, so the full exact hash of a C function held a memory address and differed
from run to run; `Claims.__repr__` now writes the content.

**Lowered in the second pass:**

| C | Tree |
|---|---|
| `struct S *p` as a parameter, a local, a result, an argument | a reference: parameter kind `ref`, claim `Ty("ref")` of class `declared` |
| `p->f`, `(*p).f` | `Field(NonNil(p), "S.f", class, kind)`: the obligation `nil` |
| `s.f` on a struct variable, `s.in.f`, `p->in.f` | `Field(s, ..)`, `Field(Field(.., "P.in", "rec", "record"), "S.f", ..)`: no obligation of its own |
| fields | integers, `_Bool`, pointers to structs (also to the struct itself, and to a struct that is only named), structs by value |
| `struct S s = {a, b}`, `= t`, `= *p`, `= f(x)` | `s = Record(..)`: a new record. From another struct: a `Record` of the fields read (C copies) |
| `struct S s;` | a record whose fields count as unassigned one by one (below) |
| `s = t`, `*p = *q`, `p->in = s`, `*p = f(x)` | a store into every field of the record that exists (others may point to it). The target is found first, as clang does for a struct |
| `p->f = e`, `p->f op= e`, `p->f++` | `e` first, then `p`, as clang does: `Assign(Field(NonNil(p), ..), e)`; for `op=` the record is taken once (`$1 = NonNil(p)`) and read and stored through it |
| a struct argument | a `Record` of the fields read, and the callee copies its parameter again at entry: no pointer of the caller reaches it |
| a struct result | `Return(Record(..))` |
| `NULL`, `p == NULL`, `p != 0`, `!p`, `if (p)`, `p && q`, `p == q`, `_Bool b = p`, `c ? p : q` | `Const(None)`; `Cmp` with `same` / `notsame` |
| `&s` | `Ref(s)`, only of a struct variable that lives for the whole call |

**Alias classes** (`Field.cls`; `rules.alias_class`), after C's effective-type rule (C17 6.5p7): integer fields by
width with signed and unsigned in one class (`i16`, `i32`, `i64`; `long` and `long long` share `i64`, which is more
careful than C asks); every character type `?`, which is in every class (a char lvalue may alias anything); `_Bool`
is `bool`; every pointer is `ptr`; a struct held by value is `rec` (nothing is ever stored to that place as a whole).
A pointer parameter that does not point to an object of its declared type breaks the claim `declared` of that
parameter; inside a lowered function no cast or union can make one.

**The lifetime rule.** `&x` is taken only of a struct variable that lives for the whole call: a parameter, or a local
declared in the outermost block of the function. For every pointer variable the lowering works out, without regard to
order, whether it may hold such an address (`p = &x`, `q = p`, `c ? p : q`). A pointer that may is

- never returned ("the address of a local as a result"),
- never stored in a field, also not through a struct initialiser ("the address of a local stored in a field"),
- passed to a call only if the callee is a function of the same file that is lowered and keeps that parameter
  nowhere: it does not return it, store it in a field, or pass it on to a function that may ("the address of a local
  passed to a call that may keep it"). A function without a body in the file may keep it.

So no field ever holds the address of a local, a pointer read from a field or returned by a call is never one, and
no pointer outlives what it points to. Only structs: `&x` of an integer, and `int *` locals, stay refused.

**Uninitialised structs.** `struct S s;` is a record whose fields are unassigned one by one in the flow check:
`s.x = 1` assigns one, a read of `s.x` needs that one, and a read of the whole struct (a copy, `&s`, an argument)
needs them all; otherwise "a local that may be read before it is assigned".

**Order.** Checked against clang by the harness: `p->f = a / b` evaluates `a / b` before `p`; `p->f op= e` evaluates
`e`, then `p`, then the operator's own checks; `*p = f(a / b)` checks `p` first. A struct argument that is read
through a pointer (`g(*p, x)`) is loaded when the call is made, after the arguments that follow it (clang passes it
uncopied), so it is refused before an argument that can fail, and a read of a field or of a whole struct counts as a
memory read beside a call (`g(s, h(&s))` is refused: clang gives `g` the struct as `h` left it).

**Still refused by name:** pointer arithmetic (also `p++`, `p - q`), a pointer to a struct used as an array (`p[1]`),
a cast between pointer types, a void pointer, a cast between a pointer and an integer, an ordered comparison of
pointers, a union, a function pointer and a call through one, the address of a field, the address of a variable
(an integer), the address of a variable that does not live for the whole call, the three lifetime refusals above, an
array inside a struct and an array or pointer inside a struct (when it is used or the struct is copied; `p->n` beside
an array field is lowered), a pointer inside a struct that points to no struct, a bit-field, an unnamed field, a
struct argument read through a pointer before an argument that can fail, a compound literal, a conditional that gives
a struct, a struct as a value (a call's result used as `f(x).v`), an array of structs or pointers, a local pointer
(to an integer). A field whose type is outside the subset is refused only where it is read or the struct is copied.

## Every UB of the subset, and what it became

| UB (C17) | In the tree | Kind |
|---|---|---|
| index out of bounds, `a[i]` | `Item(a, i)` with `index="from_start"`: `0 <= i < len(a)`. The length is the constant size of a local array, or what the parameter's declaration claims: `T a[static n]` and `T a[n]` give the fact at entry `len(a) >= n`, an assumption of class `declared` that every proof resting on it lists. `T *a` and `T a[]` claim nothing: a list of unknown length, never proved. A null pointer is a list of length 0 | `index` |
| `T a[static n]` or `T a[n]` with `n < 1` at entry | an obligation at entry, `Do(Fits(31, unsigned, n - 1, "index"))` for an `int n`; the planner moves it to the caller. (UBSan: "variable length array bound evaluates to non-positive value") | `index` |
| division or remainder by zero | `truncdiv`, `truncmod`: the operator's own obligation | `divisor` |
| `INT_MIN / -1`, `INT_MIN % -1` (each signed width) | `Choose(r == -1, Fits(neg(l)), truncdiv(l, r))`; for `%`, `Choose(r == -1, mul(Fits(neg(l)), 0), truncmod(l, r))`. Only written where the ranges of the operands allow the least value and -1 | `overflow` |
| signed overflow in `+ - *`, unary minus, `++`, `--`, `op=` | `Fits(bits, signed, Op)`: the unbounded result must lie in the width. Never a `Wrap`. Left out where the operand ranges show it cannot happen (`char + char`) | `overflow` |
| unsigned `+ - *`, unary minus | not UB: `Wrap(bits, unsigned, Op)` | none |
| shift by a negative count or by the width or more (signed and unsigned) | `Fits(5 or 6, unsigned, n, "shift")`, that is `0 <= n < width` of the promoted left operand | `shift` |
| left shift of a negative value, or into or past the sign bit | `Fits(bits - 1, unsigned, shl(x, n), "shift")`: one obligation, after both operands, as clang checks it. `1 << 31` fails (it is UB in C17; UBSan agrees) | `shift` |
| `>>` of a negative value | implementation-defined; clang shifts arithmetically: `ashr` | none |
| conversion to a narrower signed type | implementation-defined; clang reduces modulo 2^N: `Wrap(bits, signed, e)`. To an unsigned type: defined, `Wrap(bits, unsigned, e)`. To `_Bool`: `e != 0` | none |
| integer promotions, usual arithmetic conversions | exactly clang's `ImplicitCastExpr` nodes (and `computeLHSType` / `computeResultType` of a compound assignment); a comparison is made at the type the casts give | none |
| read of an uninitialised local | **refused**, not an obligation: a definite-assignment flow check refuses "a local that may be read before it is assigned". A local array must have an initialiser | refusal |
| unsequenced modification | **refused**: a side effect is a statement of its own or a clause of `for`, so nothing is modified twice or modified and read without a sequence point | refusal |
| unspecified order of evaluation | a call beside another call or a memory read in one expression is refused. For what is left the order only decides which of two failing obligations is met first; the tree has clang's order (operands left to right; for `a[i] = e` and `a[i] op= e` the right side first) | refusal |
| the end of a non-void function reached | refused where the flow check cannot rule it out | refusal |
| null `int *` | null is the list of length 0, so an index obligation, as before | `index` |
| `p->f`, `(*p).f`, `*p` with a null pointer to a struct | `NonNil(p)`. (UBSan: "member access within null pointer", "store to null pointer of type 'struct ..'"; a whole struct read through NULL has no check of UBSan's and faults at address 0 under ASan) | `nil` |
| use of a pointer after its object's lifetime | **refused** where the function itself could make one: the lifetime rule. A pointer parameter is alive by its claim (`declared`) | refusal |
| access through a pointer of another type (effective type) | cannot arise inside a lowered function (no pointer casts, no unions); for a parameter it is the claim `declared`. The alias classes are what the checker may assume from it | refusal, claim |
| read of an uninitialised struct or field | **refused** by the flow check, field by field | refusal |
| a store through one pointer that changes what another reads | not UB: the tree's records have identity, and the checker drops what it knows by alias class (`shared/check.py`) | none |
| pointer arithmetic, comparison of unrelated pointers with `<`, provenance | refused | refusal |

`_Bool` is the tree's bool (`bool_is_int=False`); a comparison is a `Cmp`, wrapped in `Prim int` where C uses it as a
number.

## How to run

Python 3.12+, standard library only. Everything is written under `scratch/cport/` and
`/Volumes/StorSSD/cache/cport-tmp` (clang's TMPDIR). From the root of the repository:

    python3 -B -m cport.harness --programs 300 --runs 12 --seed 1    # reference check; exit 1 on any disagreement
    python3 -B -m cport.faults                                       # 15 planted faults; exit 1 unless all are caught
    python3 -B -m cport.coverage                                     # musl, zlib, zstd (or name one of them)
    python3 -B -m cport.crosscheck                                   # C against Python and Java

    python3 -B -m cport.patchtest --programs 300 --runs 12 --seed 1  # the same programs through the shared checker; exit 1 on any problem

`patchtest.py` runs in place (the changes of `shared-changes.patch` are in `shared/` now; the file is kept for the
record). `--antt N` asks AnTT about the first N functions (`ln -sfn /Volumes/StorSSD/rattle scratch/cport/rattle`).

## The reference check (harness)

A batch is one C file of lowered functions and one driver that includes it, with a stub per (function, input).
Arrays are allocated between two 64 KiB guards that ASan poisons, so an access outside an array is seen whatever a
declaration claims. The file is built twice: `-O0 -fsanitize=undefined,address -fno-sanitize-recover=all`, and
plain `-O2`. The sanitized binary runs the stubs in one process until one traps and is then started again after it.
For each run the evaluator's answer must match: a failed obligation of kind K against a sanitizer report of kind K
(table `harness.KINDS`), and a value against the same value from BOTH builds (result and the final contents of every
array). Each array argument is given exactly its declared length, so the claim `len(a) >= n` is tested, not assumed.

**With structs (final code of the branch `structs-c`, 21 December 2026).** 164 edge cases (55 of them for records)
and random programs of which about half have pointers to structs, struct values, struct arguments and results, NULL
checks, `&local`, and writes through one pointer followed by reads through another; the driver often passes one
struct for two pointer parameters. 118 refusal snippets.

| | `--programs 300 --runs 12 --seed 1` | `--programs 200 --runs 6 --seed 7` |
|---|---|---|
| functions, all lowered | 462 | 362 |
| runs (function, input) | 4,183 | 1,783 |
| runs with a struct | 2,310 | 936 |
| same value (result, arrays, every field of every struct of the pool) in the evaluator, the sanitized and the `-O2` build | 1,845 | 875 |
| failed obligation = sanitizer report of the same kind | 2,335 (divisor 745, index 654, shift 447, overflow 290, **nil 199**) | 908 (divisor 250, index 187, shift 180, overflow 166, **nil 125**) |
| **disagreements** | **0** | **0** |
| not comparable (an index beyond the guard) | 3 | 0 |
| **runs that exercised aliasing**: a field read through another reference than the one it was last written through, in one call | **316** | **99** |
| runs where a field written in one call was read in another | 25 | 12 |
| obligations met in the evaluator (held or not) | overflow 14,098, index 11,498, nil 9,589, divisor 5,983, shift 1,265 | overflow 4,467, nil 3,801, index 3,743, divisor 1,927, shift 573 |
| refusal snippets with the expected reason | 118 of 118 | 118 of 118 |
| seconds (at background priority) | 603 | 253 |

The numbers below this line are older: the code before structs, 109 edge cases, 57 snippets.

Measured on the code before structs, 21 December 2026, `--programs 300 --runs 12 --seed 1` (76 s):

| | |
|---|---|
| functions (109 edge cases + 300 random programs and their helpers) | 410, all lowered |
| runs (function, input) | 4,013 |
| same value in the evaluator, the sanitized build and the `-O2` build | 1,803 |
| failed obligation = sanitizer report of the same kind | 2,206 (index 705, divisor 665, shift 460, overflow 376) |
| **disagreements** | **0** |
| not comparable | 4: an index so far out that it lands beyond the guard, where ASan sees nothing |
| obligations met in the evaluator, and held | 37,020 (overflow 15,664, index 12,789, divisor 6,669, shift 1,898) |
| refusal snippets with the expected reason (or lowered, where that is expected) | 57 of 57 |

Earlier runs, on earlier code, found five real mistakes that are fixed: the layout of clang's `array_filler` in an
initialiser list; the order of the checks in `p <<= (.. a[i] ..)`; `T a[n]` with `n <= 0` (UB that had no
obligation); and two sanitizer messages for a far index that the kind table did not know.

## Planted faults

`faults.py` plants each fault in the lowering (or the evaluator, or for "alias kept" the shared checker, for the run
only) and runs the refusal snippets, the harness and the checker step (`patchtest.programs`) on the edge cases and 40
random programs with 6 inputs each. Final code of `structs-c`: **15 of 15 caught, and "nothing
planted" passes** (harness, refusals and checker step all empty), 2895 s at background priority, 823 runs per fault.
The last four rows are the faults of the record model; their third column is from this run.

Before structs (11 faults, no checker step): 11 of 11 caught, "nothing planted" passes, 143 s; the runs that
disagreed then are the third column of the first eleven rows.

| Fault | Caught by | Runs that disagree |
|---|---|---|
| signed overflow taken as a wrap | harness | 60 |
| no promotion for `char + char` | harness | 12 |
| unsigned comparison taken as signed | harness | 7 |
| shift bound off by one (count = width let through) | harness | 7 |
| least value over -1 forgotten | harness | 8 |
| array length from the wrong parameter | harness | 111 |
| `%` taken as floor | harness | 10 |
| narrowing to a signed type keeps the value | harness | 29 |
| conversion to `_Bool` without `!= 0` | harness | 32 |
| a read of a maybe-unassigned local let through | refusal snippets | (1 snippet) |
| `a[i] = e` checks the index before `e` (in the evaluator) | harness | 1 |
| a fact about a field kept across a store through another pointer of the same class (`State.written` does nothing) | checker | 10 problems |
| `struct S c = s` shares the record instead of copying it | harness, refusals | 10 of 823 runs disagree |
| `p->f` and `*p` with no obligation that `p` is not NULL | harness, refusals, checker | 1 of 823 runs disagree |
| a struct passed by value is the caller's own record in the callee | harness | 1 of 823 runs disagree |

The first seven are the ones the first task names; the index-order fault is caught by one edge case only
(`xs[a / b] = xs[a + 5]`). Of the record faults, "no nil" and "by reference" disagree in one harness run each (edge
cases `ordermk` and `usebump`): without the obligation the evaluator still stops at a NULL, so only the order of two
failures shows it there, while the checker step sees 54 failed obligations with no site (measured apart, seed 2).

## Through the checker, with structs

`patchtest.py` runs in place now (the patch is in `shared/`). Final code of `structs-c`; the same functions and runs
as the two harness runs above. Each function is checked by `shared/check.py` and planned by `shared/prove.py` (the
helper's opinion; AnTT was not asked in these runs), then every run is watched in the evaluator.

| | seed 1, 300 programs, 12 runs | seed 7, 200 programs, 6 runs |
|---|---|---|
| functions checked / checker crashes / too large for the budget | 462 / 0 / 1 | 362 / 0 / 2 |
| obligation sites | 6,376 | 4,243 |
| proved / moved to the caller / unknown | 3,507 / 980 / 1,889 | 2,277 / 729 / 1,237 |
| `nil` sites: proved / moved / unknown | 1,378 / 300 / 19 | 894 / 213 / 18 |
| proved, by grade | declared 2,701; none 415; guessed 391 | declared 1,757; none 250; guessed 270 |
| runs / runs that exercised aliasing | 4,183 / 316 | 1,783 / 99 |
| failed obligations in the runs | 2,228: 1,400 at unknown sites, 821 at moved sites, 7 in the function too large for the budget | 849: 467 unknown, 370 moved, 12 in the two too large |
| failed obligations inside a callee | 110 | 59 |
| **proved, and it failed** | **0** | **0** |
| a failed obligation that is no site | 0 | 0 |
| border test | 0 problems | 0 problems |
| seconds | 242 | 195 |

That no fact survives a store through an alias is what "proved, and it failed: 0" says here, and the planted fault
"alias kept" shows that the programs would see it. The most common reasons for unknown (seed 1): a number that a
loop changes (467), the result of a call (395), "an attribute or its length" (367: a field that was not stored in
this function, or whose value a store of the same class may have changed), an array item (255).

## Through the patched checker (before structs)

`patchtest.py`, in `scratch/cport/patched2` (the working tree as it is now, plus `shared-changes.patch`), final code,
`--programs 300 --runs 12 --seed 1 --antt 25` (47 s). The same 410 functions and 4,013 runs as the harness; each
function is checked by the patched `shared/check.py` and planned by `shared/prove.py` (the helper's opinion, AnTT not
asked), then run in the evaluator with every obligation watched.

| | |
|---|---|
| functions checked / checker crashes | 410 / 0 (5 of them too large for the checker's budget: no claim about those) |
| obligation sites | 5,242 |
| proved | 2,696 (index 943, overflow 727, divisor 564, shift 462); 634 of them by constants alone |
| moved to the caller | 717 |
| unknown | 1,829 |
| proved, by grade | declared 1,560; none 588; guessed 548 |
| failed obligations in the runs | 2,075: 1,309 at unknown sites, 721 at moved sites (the caller broke the precondition), 45 in the too-large functions |
| failed obligations inside a callee, checked against the callee's sites | 135 |
| **proved, and it failed** | **0** |
| a failed obligation that is no site | 0 |
| border test (10 small functions, and what must be refused) | 0 problems |

The `guessed` grade is not a guess of the adapter: after a store into an array parameter the checker keeps what it
knows only under its guess that operators run no code (see `NOTES.md`). The most common reasons for unknown: a number
that a loop changes (606), the result of a call (419), an array item (288), a value that differs between paths (258).

The border test, in words: with `int xs[static n]`, `xs[0]`, `xs[n - 1]` and `xs[i]` in `for (i = 0; i < n; i++)` are
proved, each proof lists "xs: at least n items, as its declaration says" (grade `declared`), `n - 1` is proved not
to overflow because `n >= 1` was moved to the caller, and without the claim (`int *xs`) nothing is proved.
`a * 1000` under `-1000 < a < 1000` is proved; `a + a` is moved to the caller; `signed char a; a + a` has no site.

**AnTT as the judge** (kernel build `src-3634ee2a...`, found at `/Volumes/StorSSD/rattle`): the 10 border functions
and the first 25 random programs, 35 functions with 454 sites. The helper said 237 proved, 48 moved, 169 unknown;
with every theorem checked by AnTT's kernel the result is the same 237 / 48 / 169. Nothing was withdrawn. The
other 275 programs were not sent to AnTT.

**Python is unchanged by the patch:** `tests/run.py --loose` in a copy of the tree with the patch and in one
without, with AnTT: 30,368 cases and 0 checks failed in each, and the two outputs are the same line for line once
the timings are cut (`NOTES.md`).

## Coverage on real code

Found on this disk under /Volumes/StorSSD (nothing was downloaded; Xcode's SDK headers were not counted): musl as
bundled with Zig (`rscode-build/zig/lib/libc/musl`; Zig leaves out the files it has its own code for, such as most of
`string/`), zlib's inflate side as FreeType carries it (`freetype-sys-0.20.1/freetype2/src/gzip`), and zstd 1.6.0
(`zstd-sys-2.2.0+zstd.1.6.0`). sqlite's amalgamation is on disk too (libsqlite3-sys) and was not used: its AST is far
over the memory budget in one piece, and three other code bases were there.

Only parsed, never compiled or run. A function counts once, under the FIRST thing the lowering refuses in it, so the
ranking says what to add first, not how much each addition would gain. A lowered function may call functions that
are not lowered (a call is an unknown to the checker).

**Before and after structs** (same script, same corpora; "before" is the baseline run of commit 1616cf8 on the same
day, equal to the older table below). After: the final code of `structs-c`; every lowered function also went through
the checker and the planner: **0 crashes of the lowering, 0 of the checker**, none too large.

| | musl | zlib | zstd |
|---|---|---|---|
| functions with a body | 1,698 | 45 | 384 |
| lowered before | 171 (10.1 %) | 14 (31.1 %) | 42 (10.9 %) |
| **lowered after** | **316 (18.6 %)** | **15 (33.3 %)** | **80 (20.8 %)** |
| of those, with structs as records (refused before) | 145 | 1 | 38 |
| lowered, with at least one obligation | 64 | 3 | 33 |
| `nil` sites: proved / moved / unknown | 35 / 37 / 1 | none | 69 / 23 / 0 |
| all sites: proved / moved / unknown | 129 / 79 / 28 | 19 / 1 / 3 | 130 / 37 / 49 |

Refusals after, by the first reason met (second pass):

| musl | | zlib | | zstd | |
|---|---|---|---|---|---|
| floating point | 266 | a cast between pointer types | 14 | a void pointer | 180 |
| a void pointer | 191 | a pointer or array as a value | 3 | a function pointer | 17 |
| a pointer as a result | 128 | a pointer as a result | 3 | an array or pointer inside a struct | 14 |
| a cast between a pointer and an integer | 119 | a local pointer | 3 | a local pointer | 13 |
| a pointer to a pointer | 80 | a side effect inside an expression | 2 | a pointer to a struct used as an array | 13 |
| a local pointer | 51 | a global variable | 1 | the address of a field | 11 |
| volatile | 49 | a function pointer | 1 | pointer arithmetic | 7 |
| an array or pointer inside a struct | 47 | a static or extern local | 1 | a pointer as a result | 6 |
| a struct that is not defined here | 43 | a local array without an initialiser | 1 | a global variable | 6 |
| varargs | 40 | a pointer to a pointer | 1 | a call of a builtin | 6 |

"A pointer to a struct", the first reason in every corpus before (534, 22, 202), is gone. What stands behind it
now: `void *` (zstd passes its buffers as `void *`; musl too), zlib's cast of `strm->state` to its own struct type,
and `char *` / `int *` used as more than an array parameter ("a pointer as a result", "a local pointer": pointers to
integers, which this work did not touch).

Measured on the code before structs (clang parses musl for `aarch64-unknown-linux-musl`, the others for the host):

| | musl (Zig's copy) | zlib (inflate side) | zstd 1.6.0 (common, compress, decompress) |
|---|---|---|---|
| files | 1,061 | 6 | 26, and 4 more skipped: AST over the memory budget |
| functions with a body in the file | 1,698 | 45 | 384 |
| **lowered whole** | **171 (10.1 %)** | **14 (31.1 %)** | **42 (10.9 %)** |
| of those, with at least one obligation | 23 | 3 | 15 |
| array parameters of lowered functions / with a declared length | 40 / 0 | 6 / 0 | 14 / 0 |
| files clang could not parse with these flags | 0 | 0 | 0 |

Refusals, by the first reason met:

| musl | | zlib | | zstd | |
|---|---|---|---|---|---|
| a pointer to a struct | 534 | a pointer to a struct | 22 | a pointer to a struct | 202 |
| floating point | 262 | a pointer as a result | 3 | a void pointer | 79 |
| a pointer as a result | 218 | a pointer or array as a value | 2 | a pointer as a result | 25 |
| a void pointer | 87 | a side effect inside an expression | 2 | a struct as a result | 12 |
| a pointer to a pointer | 54 | a global variable | 1 | a struct with a field that is no integer | 5 |
| a struct that is not defined here | 49 | a pointer to a pointer | 1 | a local pointer | 4 |
| a cast between a pointer and an integer | 43 | | | |
| varargs | 40 | | | |
| a local pointer | 39 | | | |
| a function pointer | 26 | | | |

What it says: the subset covers about a tenth of the functions of real C libraries, mostly small integer helpers
(most lowered functions have no obligation at all). Pointers to structs are the first thing to add. **No array
parameter in any of the three code bases declares its length** (`[static n]` is not used), so every index into a
parameter in real code would be unknown: a length convention from documentation or an annotation would have to be
the declared claim there. That is not built.

## Cross-check with Python and Java

`samples/cross.c` has javaport's 25 functions (20 that mean the same in Python and Java, 5 `d_` ones that differ by
design). A list is `int n, const int xs[static n]`. Final code:

| | C against Python | C against Java |
|---|---|---|
| same group (20): body shape equal as lowered | 1 (`clamp`) | 2 (`clamp`, `sign`) |
| same group: equal after erasing `Fits`, `Wrap`, `Typed`, the entry bound, the `-1` division pattern, `n` for `len(xs)` | 12 | 13 |
| different group (5): equal after erasing | 3 | 4 |
| result keys (`hashing.reuse_key`) differ between the languages | 25 of 25 | |

The eight that stay different from Python, and why: `sum_items`, `count_positive`, `contains`, `xor_all` (Python
iterates the list, C has only the index loop); `gcd`, `digit_sum`, `lower_bound` (`truncmod` / `truncdiv` against
Python's floor operators; not erased, since they mean different things; Java's samples use `floorMod` and `floorDiv`
in two of them, and `%` and `/` in `digit_sum`, which is why that one matches Java); `max3` (`max()` against `?:`).
In the different group `d_divide` and `d_remainder` differ from Python by the operator and are equal to Java;
`d_multiply`, `d_shift` and `d_last` have the same shape as Python once `Fits` is erased, and that is the point of
the node: the difference between the languages is exactly the obligation. `d_shift` differs from Java, which masks
the count.

Outputs, 76 inputs: on the 64 where C is defined, compiled C (`-O2` and sanitized) gives CPython's value in all 20
functions of the same group; `d_divide` and `d_remainder` give other values, as they should. On 12 inputs C is
undefined, and the evaluator names the same kind as the sanitizer on each: 7 are an empty list (not expressible
under `[static n]`, so an `index` failure at entry), and `d_multiply`, `d_shift` (twice each) and `d_last` (once)
fail where Python gives a big number or counts the index from the end. Evaluator against compiled C: 0 disagreements.

## What is not done

- **Pointers to integers are as before**: an array parameter only. No `int *` local, result or field, no `&x` of an
  integer (so no out-parameters), no pointer arithmetic. After structs these are most of what is refused.
- **`void *`, casts between pointer types, unions, function pointers**: refused. No allocation (`malloc` gives
  `void *`), so every struct in a lowered program is a local or comes from the caller.
- **Arrays inside structs, arrays of structs, `p[i]` on a pointer to a struct, `&p->f`, compound literals, a
  struct from `?:`**: refused.
- **The address of a local goes to no function outside the file**, and to one inside only if it keeps the pointer
  nowhere; the analysis has no order (a pointer that holds a local's address anywhere holds it everywhere).
- **An uninitialised struct** must have every field assigned by name before it is used whole; `init(&s)` on an
  unassigned `s` is refused.
- **Aliasing between an `int *` array and a struct's field** is allowed for by the checker but never happens in the
  harness, whose arrays and structs do not overlap. The effective-type rule itself (a `long` store does not change
  an `int` field) is only ever run with pointers that obey it.
- **AnTT** was not asked about the record programs; "proved" in the struct tables is the planner's opinion.
- **Designated initialisers** of a struct are read in clang's field order, as the old lowering did; their order of
  evaluation was not tested.
- The cross-check with Python and Java has no struct sample.
- **Proof strength.** `truncdiv`, `truncmod`, `shl`, the bit operators and array items have no lemma or range in the
  checker, so obligations after them are unknown or moved although the lowering's own interval analysis knows more.
  Parameter ranges (`int` lies in 32 bits) are not handed to the checker either.
- **Pointers beyond "an array of integers passed in".** No pointers to structs (the first refusal reason in every
  corpus), no pointer results, no `void *`, no local pointers, no address-of. That is most of real C: coverage is
  low, by design of the subset.
- **Side effects inside expressions** (`while (n--)`, `a[i++]`, `x = y = 0`) are refused, not rewritten.
- **Structs** only by value as parameters and locals: not as results, not as arguments of calls, no arrays of them.
- **Uninitialised reads** are refused by a flow check, never an obligation, so `int x; if (c) x = 1; if (c) use(x);`
  is refused though it is fine.
- **Globals** other than `const` integers, string literals, floating point, VLAs, bit-fields, unions: refused.
- **Other targets.** The harness ran on arm64 macOS only. `coverage.py` parses musl for aarch64-linux-musl and asks
  clang for that target's widths, but nothing was run there. Implementation-defined rules (narrowing, `>>`) are
  clang's; no other compiler was tried.
- **What the sanitizers do not see** is not checked by the harness: an index so far out that it lands beyond the
  64 KiB guard in mapped memory is counted as "not comparable", and unspecified evaluation order is only ever
  compared with clang's choice at -O0 and -O2.
- **Calls in the harness** go to functions of the same file, lowered too; recursion is not generated.
- **AnTT** judged only a sample (see above), not every site of the 300 programs.
