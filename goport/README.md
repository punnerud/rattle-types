# goport: Go for the shared checker

An adapter that takes Go source to the checking tree of `shared/tree.py`, for a stated subset of Go, with the rules of
Go written down and held against real Go binaries. It follows `javaport/`: the tree stays unbounded, and what Go does
differently has a node or a `Language` field of its own.

Everything here is standard library only, on both sides: Python 3.12+ and Go (go/parser, go/ast, go/types). Nothing
is downloaded. The shared checker needs two patches that are not in the repository's `shared/` yet; see
[NOTES.md](NOTES.md). Until they are, every script runs against a patched copy under `scratch/goport/`.

| File | What it is |
|---|---|
| `gosrc/dump.go` | the Go side: parses and type-checks with Go's own packages and writes the typed tree as JSON (every expression with its type, every constant with the value that go/types worked out, every name with its object) |
| `godump.py` | builds and runs the dumper and the test binaries, with a fixed environment (below) |
| `golower.py` | the lowering: dumped tree to checking tree, or a refusal with every reason by name |
| `rules.py` | the rules of Go, stated; the `Language` object; the reference arithmetic |
| `evaluate.py` | the reference evaluator of lowered trees: slices with shared storage and capacity, maps, nil maps, every obligation watched |
| `harness.py` | edge cases and random programs: evaluator against a Go binary, and the shared checker against both |
| `faults.py`, `planted.py` | planted faults: each must be caught |
| `coverage.py` | how much of Go's standard library the subset lowers, and why not the rest |
| `crosscheck.py`, `samples/` | the same algorithms in Go and Python: what the trees share |
| `proposed.py` | stand-ins for `Wrap` and `Reslice` when `shared/` lacks them |
| `run.py` | starts any of the scripts with the right `shared/` on the path |
| `shared-changes.patch`, `NOTES.md` | what Go needs in `shared/` beyond javaport's patch |

## The subset

A function is either lowered exactly, to a tree with no `Unknown` node in it, or refused. A refusal lists every reason
found in the function, by name. Nothing is approximated in silence: that is the one deliberate difference from the
Python and JVM adapters, which write `Unknown` for what they do not model.

Lowered:

- **Types:** `int`, `int8` .. `int64`, `uint`, `uint8` .. `uint64`, `uintptr`, `byte`, `rune` and named types over
  them; `bool`; `string` (a sequence of bytes, kind `bytes`); slices and arrays of these and of each other (no array of
  arrays); maps with an integer, bool or string key.
- **Expressions:** constants, locals, `+ - * / % & | ^ &^ << >>`, unary `- + ^ !`, comparisons, `&&`, `||`,
  conversions between integer types and from string to `[]byte`, `s[i]`, `s[lo:hi]`, `s[lo:hi:max]`, `len`, `cap`,
  `append` (also `append(s, t...)`), `min`, `max`, `m[k]`, composite literals of slices, arrays and maps.
- **Statements:** `:=`, `=`, `op=`, `++`, `--`, `var`, parallel assignment, `v, ok := m[k]`, `if` (with an init
  statement), all three forms of `for`, `range` over a slice, an array or an int, `switch` on a value or on
  conditions (with `break`), `break`, `continue`, `return` with several and with named results, `make` as a whole
  right side, `delete`, `panic` of a constant string, and a call of a function of the same package where no other
  order of evaluation could be seen.
- **Functions:** plain functions, and methods with a value or a pointer receiver (the receiver becomes the first
  parameter).
- **Structs, pointers, nil, methods, errors:** see the next section.

Refused, each by name: goroutines, channels, `select`, `defer`, `recover`, function values and literals, interfaces
other than `error`, calls of interface methods, type switches and assertions, generics, floats and complex numbers,
`unsafe`, cgo (the dumper runs with cgo off), package-level variables, variadic functions, labels and `goto`,
`fallthrough`, `range` over a string, a map, a channel or a function, comparisons of a slice, map or function with
`nil`, `string(x)`, `copy`, `clear`, `print`, `make` inside a larger expression.

Refused as well, though every part is in the subset: **a statement in which the order of evaluation could be seen and
Go does not fix it.** See "order" below. `harness.py` holds a file of Go (`REFUSED`) with 60 functions
outside the subset, each of which must be refused for the reason written beside it, and some inside it, which must
not (the counts are under "Measured").

## The rules of Go that were chosen

All of them are in the docstring of `rules.py`, and `rules.language(header)` builds the `Language`:
`name="go"`, `ints="wrap"`, `index="from_start"`, `division="trunc"`, `bool_is_int=False`, `text_mod="error"`, and
errors for all three obligations. The version is e.g. `go1.27.5 darwin/arm64 int64`.

- **Fixed width.** Arithmetic is the unbounded `Op`; a `Wrap(bits, signed, e)` goes around every result that can
  leave its width: `+ - *`, `/` (MinInt / -1), unary minus, `<<`, `^x` on an unsigned type, and a conversion to a type
  that does not hold every value of the source. Signed and unsigned both wrap; nothing traps.
- **`int` is 64 bits here. That is a fact of the platform, not of Go.** The dumper asks go/types
  (`types.SizesFor("gc", GOARCH)`) and reports `int_bits` in its header; the lowering takes the width from there, and
  it is part of the Language's version, which is part of every result key. On a 32-bit target the same source gives
  other trees and other keys. Measured here: `int_bits = 64`, `uintptr_bits = 64` (go1.27.5, darwin/arm64).
- **Division** truncates: `/` is `truncdiv`, `%` is `truncmod`. A zero divisor panics (obligation `divisor`).
- **Shifts are not masked.** A negative count panics (obligation `shift`). A count at or above the width gives 0, or
  -1 for `>>` of a negative value. The lowering writes the plain unbounded `shl` inside a `Wrap`, and `ashr`: that
  already says all of it, with no rule of its own. Java's adapter masks the count instead; planting that here is
  caught (fault "shift masked").
- **Index** from the start only: `0 <= i < len`, else a panic (obligation `index`). The same for a byte of a string.
- **Slice expressions** are a node of their own, `Reslice(seq, lo, hi, max)`: `0 <= lo <= hi <= max <= cap(seq)`,
  never clamped (obligation `index`). The upper limit is the **capacity**, not the length; for a string and an
  array it is the length. The harness tells Go's two panics apart ("index out of range", "slice bounds out of range").
- **Constants** are exact and of any size, and Go's type checker has worked them out: the lowering takes go/types'
  value and never evaluates a constant expression itself. Go refuses a constant overflow, a constant zero divisor and
  a constant negative index at compile time; the harness lets Go's checker drop such random programs, and counts them.
- **Maps.** `m[k]` of a missing key is the zero value (`Method(m, "get", (k, zero))`), never an error. A store into a
  nil map panics. `delete` of a missing key does nothing. A nil map is a value of its own in the evaluator.
- **Arrays are values:** assigning, passing, returning and ranging over one copies it (`Prim("copy")`). A slice
  shares its array with whatever it was cut from; `append` writes into the spare capacity of its first argument if
  the items fit.
- **What Go leaves open, the evaluator leaves open.** How much room a growing `append` (or `[]byte(s)`) allocates is
  not fixed by Go. The evaluator marks such a slice, and ends a run as "open" at the first place where the answer
  would depend on it (`cap`, a reslice beyond the length, a second append while the first result is alive, a store
  that the uncertain sharing could show elsewhere). Open runs are counted and not compared.
- **Block scope.** A name declared again in an inner block is another variable: the lowering renames by go/types'
  object (`x`, `x·2`).
- **Panics that are no obligation of the shared part:** a store into a nil map (`nilmap`), `make` with a negative or
  huge size (`size`), `panic("...")` itself (`panic`). The harness compares them like the others; the checker states
  no site for them.

### Structs, pointers, nil, methods and errors

These use the shared model of records and references (`DESIGN.md` 13.1: `Record`, `Field`, `Ref`, `NonNil`).

| Go | The tree |
|---|---|
| a struct value `T{a: 1}`, `var t T` | `Record("pkg.T", fields, items)`: a new record; fields left out hold their zero value |
| `t.f`, `p.f` (p a pointer) | `Field(t, "pkg.T.f", class, kind)`, `Field(NonNil(p), ...)`: following a nil pointer is the obligation `nil` (Go panics) |
| `u := t`, `f(t)`, `return t`, `t.M()` with a value receiver, `*p` as a value | a new `Record` of the fields read, one per field, also for structs inside: **Go copies, and the tree says so** |
| `t = u` where `&t` is taken, `*p = u`, `x.inner = u` | one store per field into the record that is there, from a temporary: whoever holds a pointer to it sees the new values |
| `&t`, `&T{...}`, `new(T)` | `Ref(t)`: the same record. `t` is then a record made in this function, so the pointer is known not to be nil |
| `&x`, `new(int64)`, `*p` for a pointer to anything but a struct | `x` lives in a box, a record of the one field `*`, from its declaration on: every read and store of `x` goes through it |
| `nil`, `p == nil`, `p == q`, `p != q` | `Const(None)`, `Cmp` with `same` / `notsame`: identity |
| `x.M(a)` | a `Call` of the one unit `pkg.T.M` that go/types resolved, with the receiver first: `x` itself for a pointer receiver and a pointer `x` (no nil check: Go has none), `Ref(x)` for a pointer receiver and a variable `x`, a copy for a value receiver (of what `x` points to, with the obligation, if `x` is a pointer) |
| `strconv.Itoa(n)`, `b.Len()` on a type of another package | a `Call` of the unit by its full name (`strconv.Itoa`, `bytes.Buffer.Len`): the callee's interface, never its body, as for a call inside the package |
| `error` | an opaque reference that may be nil: compared with `nil`, assigned, passed, returned; `v, err := f()` |
| `xs = nil`, `return nil` for a slice or a map | the zero value (an empty slice of capacity 0, the nil map), which is what `var xs []T` already was |

**The alias classes** (`cls_of`), which say which stores may change which fields: the underlying type of the place,
since a Go pointer conversion keeps it. `int64` fields, `*int64` boxes and fields of a named type over `int64` are one
class (`int` and `uint` are in the class of their width); all pointers are one class; all slices one; strings, bools,
maps and errors each one. A store through one pointer drops what the checker knows of every other place of that class,
unless one of the two records was made in the function and never given away (`shared/check.py`, `State.written`).

**What `error` is not.** Nothing of an error is ever read. Refused by name: a call of `err.Error()` (a method of an
interface), `err == other` for two errors (Go compares what they hold, and that can panic), and a concrete value
stored or returned as an `error` (`return &MyErr{}`): an implicit conversion to an interface. So a function can test
and pass on an error, and get one from a call; it cannot make one except through a call into another package
(`errors.New`), and `fmt.Errorf` is variadic and so refused.

**Also lowered:** slices and arrays of pointers and of errors; `&x.f` and `x.f.M()` with a pointer receiver where the
field `f` holds a struct (the record inside the outer one is one object for as long as the outer one lives, because
every store into a struct writes field by field); an array inside a struct, read, sliced, written item by item and
copied with the struct.

**Refused by name in this part:** `&x.f` for a field that is no struct and `&xs[i]` (a pointer to a field or to an
element: it would need a box inside the record or the slice), the address of a loop variable (Go makes a new one each
turn), a pointer to an array, an array inside a struct that is assigned as a whole, by itself or with its struct
(`x.arr = a`, `*p = t`: Go writes the items in place and a slice of the array would see it; the tree has no such
store), slices, arrays and maps of structs, maps of pointers or of errors, a field or method promoted from an
embedded struct, unnamed struct types, `==` on structs, a `switch` on a pointer, conversions between pointer
types and between struct types, method values and method expressions, a struct whose address is taken as a target of
a parallel assignment, a composite literal whose keys are out of the order of the fields with a part that can fail.

**Found in what was there before, and now refused:** `t := arr[:]; arr = b` (an array assigned as a whole while a
slice of it is in use) was lowered as a new list for the name `arr`, so `t` kept the old items; Go assigns an array in
place, and `t` sees `b`'s. The random programs never assigned an array as a whole, so no run had shown it. Such an
assignment is refused if the function slices that array anywhere, and a whole-array store into an item of a slice of
arrays (`xs[i] = b`) always. No function of the fixed samples is affected (the hash comparison says so).

**Order.** A store through one local pointer (`p.f = e`, `*p = e`) runs `e` first and follows the pointer at the
store: Go's specification says so (an assignment has two phases), gc does so, and the tree does so. A store through
more than one step (`p.q.f = e`) follows `p` before `e` runs or after, and is refused if the two can fail in different
ways. gc reads a struct (`*p`, `u.in` as a value) where it stands, left to right: measured, like arithmetic.

**Not modelled, and stated:** what a cross-package callee does is unknown to the checker (its result is any value of
its type, every record that was given away may have changed); the reference evaluator cannot run such a call, so the
harness tests them only as far as the tree's shape (`REFUSED`, the `l_pkg` cases). Go's `unsafe` and cgo could make
a pointer that breaks the alias classes; both are refused inside the subset and trusted not to be used around it.

### Order

Go fixes the order of function calls, method calls, receive operations and the logical operators among themselves,
and nothing else. Which of two panics in
one statement comes first is open, and the gc compiler does not always go left to right. Found with the harness, on
go1.27.5 darwin/arm64:

| Go | inputs | gc panics with | the tree, as first lowered, said |
|---|---|---|---|
| `xs[a/b] = xs[a+5]` | `b == 0`, `a+5` out of range | divisor | index |
| `xs[5], a = 1, a/b` | `len(xs) == 3`, `b == 0` | index | divisor |
| `m[1], a = 1, a/b` | `m` nil, `b == 0` | nilmap | divisor |
| `xs[max(b, b)+(b&b)] ^= min(8/r, r)` | the index out of range, `r == 0` | divisor | index |
| `return r0 >> r2[v << c], 7 % r0` (named results) | `c` negative, `r0 == 0` | divisor | shift |

The tree is evaluated left to right, and a store checks its target last. So the lowering takes a statement only if
no other order could be told apart, and refuses the rest with a reason that ends in "Go leaves the order of
evaluation open":

- a call (and `append`, which writes) only where everything beside it is a constant, `nil`, or a local that holds a
  number, a bool, a string, a pointer or an error and whose address is not taken (no callee can change such a value);
  a call may stand inside another call, among the results of a `return`, or among the fields of a struct literal, if
  it is the only call there and the parts beside it are constants and locals (`return f(x), nil`, `g(a, f(x))`,
  `f(x).M()`, `&T{a: f(x), b: b}`): Go runs calls in the order of the text, and nothing else there can fail or change;
  "constants and locals" includes arithmetic on them that cannot panic (`a + 1`, `a*2 > b`); two calls on the two
  sides of an operator run in the order of the text; and the operands of `&&` and `||` run one after the other by
  Go's own rule, so a call in one of them is beside nothing in the others;
- an assignment through an index, a parallel assignment, and a return with named results only if everything in it
  that can fail fails in one and the same way;
- any other statement only if no part other than plain arithmetic, indexing, comparisons, `len` and `cap` can fail
  in another way than something beside it. gc was seen to work out `min` before the index check beside it; for
  `max`, `&&`, `||`, slice expressions, map reads, literals and copies the same is assumed, on the safe side.

What is left is arithmetic, indexing, comparisons, `len` and `cap`, which gc evaluates left to right. **That is
measured by the harness, not promised by Go**, and it is the weakest rule here: another compiler version may differ,
and then the harness is what would say so.

## Running it

Go is not on the PATH; `godump.py` uses `/Volumes/StorSSD/tools/go/go1.27.5/bin/go` and sets, for every Go process:
`GOCACHE=/Volumes/StorSSD/cache/go/build`, `GOPATH=/Volumes/StorSSD/cache/go/path`, `GOTOOLCHAIN=local`,
`GOFLAGS=-mod=mod`, `GOPROXY=off`, `GO111MODULE=off`, `CGO_ENABLED=0`, `GOMAXPROCS=2`, `GOTMPDIR` and `TMPDIR` under
`scratch/goport/tmp`, and `HOME=scratch/goport/home` (so that Go's telemetry counters and config stay out of the home
folder). Builds run as `taskpolicy -b go build -p 1`. All generated files are under `scratch/goport/`.

From the root of the repository:

    python3 -I goport/run.py setup          # scratch/goport/patched: HEAD + javaport's patch + goport's patch
    taskpolicy -b python3 -I goport/run.py harness [--programs 400] [--runs 12] [--seed 1]
    taskpolicy -b python3 -I goport/run.py faults  [--programs 120] [--runs 8] [--seed 2]
    taskpolicy -b python3 -I goport/run.py coverage [--sample 3000] [--seed 20261221]
    taskpolicy -b python3 -I goport/run.py crosscheck [--full]

`run.py` uses the repository's own `shared/` once it has both patches (it looks for `Wrap` and `Reslice`), and the
copy from `setup` until then. One heavy run at a time; each prints one JSON object. The numbers below were made
by these commands with their defaults, the harness with seeds 1, 2 and 3 (the script and its outputs are in
`scratch/goport/final/`, which git ignores).

## Measured

### With records and references (branch `structs`)

Measured on 2026-12-21 on go1.27.5 darwin/arm64, every run under `taskpolicy -b`, on the code of this branch as it is
committed (the harness and coverage runs on the commit before the last change to `faults.py`, which changed only what
the fault report prints; the fault run after it). The sections after this one were measured at 7fcf212, before structs
and pointers, and are kept as the "before".

**Harness** (`python3 -I goport/run.py harness --programs P --runs R --seed S`):

| | seed 7 (200 programs, 6 inputs) | seed 1 (400 programs, 12 inputs) |
|---|---|---|
| random programs kept / dropped by Go's type checker | 194 / 6 | 393 / 7 |
| random programs refused by the lowering: order of evaluation open | 10 | 25 |
| functions outside the subset refused for the stated reason (of 60) | 60 | 60 |
| runs (edge cases + random) | 1868 (764 + 1104) | 5180 (764 + 4416) |
| runs with a struct, a pointer or an error among the arguments or results | 919 | 2839 |
| **runs that exercised aliasing** (a record written through one name and read through another) | 157 | 381 |
|   within one call / across a call (a run can be both) | 67 / 99 | 203 / 224 |
| not compared: Go leaves the answer open (append's room) | 0 | 10 |
| evaluator stuck (a failure) | 0 | 0 |
| **runs compared with the Go binary** | 1868 | 5170 |
| **agree** | 1868 | 5170 |
| **disagree** | 0 | 0 |
| runs in which Go panicked on a nil pointer | 178 | 474 |
| obligations watched / failed in a run | 8380 / 752 | 33619 / 2323 |
| obligation `nil`: held / failed | 3359 / 159 | 12779 / 431 |
| functions through the shared checker (too large for it) | 483 (0) | 665 (2) |
| obligations by the helper's opinion: proved / moved / unknown / none | 1407 / 616 / 837 / 31 | 2525 / 1092 / 1407 / 39 |
| **proved, and failed in a run** | 0 | 0 |
| **failed in a run without a site** | 0 | 0 |
| failed in a run; the checker had said moved / unknown | 292 / 460 | 663 / 1648 |
| entries in the list of disagreements | 0 | 0 |
| seconds (at background priority) | 182.2 | 425.0 |

Together: **7038 runs compared, 7038 agree, 0 disagree; aliasing exercised in
538 runs.** A run counts as one that exercised aliasing when the evaluator saw a record written through
one access path and later read through another (two names in one function, or the caller's and the callee's). The
inputs are made for it: pointer arguments are drawn from a small pool per call, so two parameters often hold the same
record, and nil is among them.

**Planted faults** (`python3 -I goport/run.py faults`, the edge cases and 120 random programs with 8 inputs, seed 2):
nothing planted passes (harness and rules); **23 of 23 faults caught**, not caught: none; 315.6 s. The
18 faults from before are all still caught (shift masked, floor for trunc, int is 32 bits, unsigned as signed, slice bound against len, conversion without wrap, unbounded, constants not exact, negative index, nil map write ok, map read fails, shadow merged, array shared, range array live, tuple assign in sequence, append always copies, evaluation order ignored, string as text). The five new ones:

| Fault | Where | What it breaks | Caught by | Evidence |
|---|---|---|---|---|
| alias facts kept | shared checker | a store through a pointer loses nothing that is known of the other places it may be | harness | 0 of 1604 runs disagree, 0 stuck, 4 proved and failed, 0 failed without a site; the 4 listed: [('PROVED, and it failed', 4)]; first: ["('palias', [{'&0': [3, 4, True, None]}, '&0'], 'PROVED, and it failed', 'divisor', (145, 60, 12), ())"] |
| struct shared | golower | a struct assigned, passed or returned without the copy: two names for one record | harness | 14 of 1604 runs disagree, 0 stuck, 0 proved and failed, 0 failed without a site; the 12 listed: [('the evaluator and Go differ', 12)]; first: ["('pcopy', [{'&0': [3, 4, True, None]}], ('ok', [9, 9]), [{'id': 0, 'v': [9, 4, True, None]}], {'r': [3, 9], 'p': '', 'a': [{'id': 0, 'v': [3, 4, True, None]}]})"] |
| pointer receiver by value | golower | x.M() with a pointer receiver given a copy of x: what the method writes is lost | harness | 33 of 1589 runs disagree, 2 stuck, 0 proved and failed, 0 failed without a site; the 12 listed: [("'refused'", 4), ("('stuck'", 2), ('the evaluator and Go differ', 6)]; first: ["('mptr', [[1, 2, True, None]], ('ok', [1]), [[1, 2, True, None]], {'r': [6], 'p': '', 'a': [[1, 2, True, None]]})"] |
| nil dereference unchecked | golower | p.f and *p lowered with no obligation that p is not nil | harness | 0 of 1612 runs disagree, 0 stuck, 0 proved and failed, 154 failed without a site; the 12 listed: [('a failed obligation without a site', 9), ('lowered, and it is outside the subset', 3)]; first: ["('pfield', [None], 'a failed obligation without a site', 'nil', (143, 49, 2))"] |
| method of another type | golower | x.M() resolved to the method M of another type than x's | harness | 0 of 1461 runs disagree, 57 stuck, 0 proved and failed, 0 failed without a site; the 12 listed: [("('stuck'", 12)]; first: ["('mval', [[1, 2, True, None]], ('stuck', 'the field main.V.A of a main.T'), None)"] |

"alias facts kept" and "nil dereference unchecked" run with the checker step on: the first makes `State.written` in
`shared/check.py` a no-op (a fact about `p.f` survives a store through `q.f`), and nothing but a proved obligation
that then fails in a run can show it; the second leaves out `NonNil`, and the evaluator then meets a failed `nil`
obligation that has no site.

**Coverage on Go's standard library** (`python3 -I goport/run.py coverage`, the same sample: 3000 of 20450 functions,
seed 20261221, 278 packages):

| | before (7fcf212) | now |
|---|---|---|
| lowered | 182 of 3000 = 6.1% | **904 of 3000 = 30.1%** |
| functions lowered (of 1358) | 152 | 369 |
| methods lowered (of 1642) | 30 | 535 |
| crashes of the lowering | 0 | 0 |
| lowered functions through the checker: crashes / too large | 0 / 0 | 0 / 0 |
| obligations: proved / moved / unknown / none | 131 / 7 / 123 / 0 | 1092 / 362 / 464 / 5 |

Reasons of the "before" table that no function has any more: struct (1579), pointer (1403), pointer receiver (1382), call of a method (1377), nil (944), error value (an interface) (828), call into another package (726), select (13), builtin println (13), complex number (11), builtin clear (10), range over a string (it decodes UTF-8) (8), fallthrough (8), channels (8), builtin close (7), unsafe (6), a name that is no variable or constant (3).
Why the other 2096 are refused now (a function counts once for every different reason it has; the last
column counts the functions for which it is the only reason, for the 15 most common single reasons):

| Reason | functions | share of the sample | the only reason |
|---|---|---|---|
| interface value | 748 | 24.9% | 153 |
| a call inside a larger expression: Go leaves the order of evaluation open | 505 | 16.8% | 47 |
| package-level variable | 434 | 14.5% | 102 |
| function value | 276 | 9.2% | 41 |
| call of a variadic function | 271 | 9.0% | 30 |
| unsafe.Pointer | 252 | 8.4% | 62 |
| call of a method of an interface | 235 | 7.8% | 22 |
| a slice of structs | 191 | 6.4% | 32 |
| generics | 184 | 6.1% | 42 |
| a field or method of an embedded struct | 148 | 4.9% | 31 |
| defer | 130 | 4.3% | 22 |
| a pointer to a field or to an element | 124 | 4.1% | 33 |
| function literal | 113 | 3.8% |  |
| call of a function value | 111 | 3.7% |  |
| type assertion | 96 | 3.2% |  |
| interface value: a concrete value stored as an error | 82 | 2.7% | 19 |
| floating point | 77 | 2.6% | 32 |
| an unnamed struct type | 73 | 2.4% |  |
| type switch | 67 | 2.2% |  |
| builtin copy | 56 | 1.9% |  |
| variadic parameters | 55 | 1.8% |  |
| panic of a value that is no constant string | 52 | 1.7% |  |
| conversion to a string | 50 | 1.7% | 18 |
| conversion between types that are no integers | 46 | 1.5% |  |
| nil: a comparison of a slice, map or function with nil | 45 | 1.5% |  |
| a map of pointers | 44 | 1.5% |  |
| channel | 41 | 1.4% |  |
| map with a key that is no int, bool or string | 28 | 0.9% |  |

Unknown obligations in the lowered functions, why: a number or length that a loop changes (127); an attribute or its length (101); the result of a call (99); a length that an unknown call may change (44); a value that differs between paths (43); the value is no reference (22); nothing is known of an argument or its length, and the condition could not be moved (8); an item or slice of a container (8); a part of a value that is no list, bytes or text, or a bound that is no number (7); no sequence or map of the language itself (3).

**No hash moved.** Every function of the fixed sources (the cross-check samples and the harness programs of the
baseline at fixed seeds) lowered at 7fcf212 and on this branch, hashed over name, parameters, body, generator, shared
and given: Go 358 the same, 0 moved, 0 no longer lowered, 7 refused before and lowered now; C 335 the same; Java 8216
the same; Kotlin 166 the same. `python3 -I cli/build.py`: pinned, the sample hash unchanged. The stored index records:
16876 the same, 0 different. (`hashing.exact` of a Go or C function was never the same twice before: `Claims` printed
its address. It has a `repr` by content now; the comparison above leaves the claims out so that both sides can be
compared at all.)

**Python's results are as before** (each output compared with the same run at 7fcf212, timings aside):
`./run_tests.sh`, `--faults` (18 faults, 0 missed), `--loose` (30368 cases, 0 checks failed), the three
`--loose --faults --part=K/3` (18, 18 and 17 faults, 0 missed), `antt/check.sh --no-cache` (419 declarations admitted,
0 not), `python3 -I index/run.py test` (all passed) and `python3 -m javaport.harness --programs 100 --runs 12 --seed 5`
(the same counts, the 12 Kotlin disagreements that were there before included).

**Runs on earlier code of this branch** (not the final files): the harness at seeds 3 to 16 with 30 to 100 programs
and 6 inputs while the rules were built; every compared run agreed in the last run of each seed. They found, among
others: a store through a pointer follows the pointer after the right side has run; gc reads a struct where it
stands; and the array assignment under "Found in what was there before".

**After the merge of main (a433422) into this branch** (72528d5; only these were run again): `cli/build.py` pinned
with the same sample hash; the stored index records 16876 the same; the whole `hashing.exact` of every lowered
function, claims included, the same in two processes with different `PYTHONHASHSEED` (Go 366, C 335, Java 8216,
Kotlin 166), and the hashes with the claims left out the same as before the merge and as at 7fcf212;
`./run_tests.sh` and `./run_tests.sh --faults` (18 faults, 0 missed) as at 7fcf212; the Go harness at seed 7 with the
same counts as before the merge (1868 of 1868 agree); 23 of 23 Go faults caught; the C harness at seed 7 with 1783
runs and 0 disagreements; 15 of 15 C faults caught; the Java harness as at 7fcf212.

### Before records and references (7fcf212)

All numbers in this section were measured on the final code (the files whose SHA-256 are in
`scratch/goport/final/code.sha256`), by `scratch/goport/final/run.sh`, on go1.27.5 darwin/arm64, on 2026-12-21, every
run under `taskpolicy -b`. The cross-check was run once more after a one-line change to `crosscheck.py` that keeps
CPython from writing a `__pycache__` beside the samples. Runs on earlier code are listed apart, at the end.

### Harness: lowered tree in the reference evaluator against the Go binary

`python3 -I goport/run.py harness --seed S` (400 random programs, 12 inputs each, and the edge cases):

| | seed 1 | seed 2 | seed 3 |
|---|---|---|---|
| random programs kept (Go's type checker accepts them) | 397 | 393 | 392 |
| random programs dropped by Go's type checker | 3 | 7 | 8 |
| random programs refused by the lowering: order of evaluation open | 27 | 35 | 36 |
| functions refused that should not be | 0 | 0 | 0 |
| functions outside the subset refused for the stated reason (of 40) | 40 | 40 | 40 |
| runs (edge cases + random) | 4889 (449 + 4440) | 4745 (449 + 4296) | 4721 (449 + 4272) |
| not compared: Go leaves the answer open (append's room) | 0 | 6 | 11 |
| not compared: the evaluator ran out of fuel | 0 | 0 | 0 |
| not compared: it calls a program that the lowering refused | 0 | 0 | 0 |
| evaluator stuck (a failure) | 0 | 0 | 0 |
| **runs compared with the Go binary** | 4889 | 4739 | 4710 |
| **agree** | 4889 | 4739 | 4710 |
| **disagree** | 0 | 0 | 0 |
| runs in which Go panicked | 2436 | 2342 | 2364 |
| obligations watched in the evaluator | 24596 | 22726 | 23255 |
| obligations that failed in a run | 2187 | 2137 | 2127 |
| functions through the shared checker | 507 | 498 | 495 |
| functions too large for the checker (it says nothing) | 4 | 1 | 2 |
| checker crashes | 0 | 0 | 0 |
| obligations by the helper's opinion: proved / moved / unknown / none | 1740 / 615 / 1603 / 64 | 1721 / 581 / 1529 / 74 | 1676 / 663 / 1481 / 59 |
| **proved, and failed in a run** | 0 | 0 | 0 |
| **failed in a run without a site** | 0 | 0 | 0 |
| failed in a run; the checker had said moved / unknown | 446 / 1719 | 419 / 1706 | 410 / 1698 |
| seconds (at background priority) | 535.7 | 298.1 | 316.2 |

Together: **14338 runs compared, 14338 agree, 0 disagree.** The list of disagreements is empty in all three (it also holds wrong refusals, checker crashes, a proved obligation that failed and a failed one without a site).
Go's panics in the compared runs, by kind, over the three seeds: divisor 1851, shift 806, index 2807, slice 1037, nilmap 167, size 142, panic 332.
Obligations watched, over the three seeds: divisor failed 1844, divisor held 19096, index failed 3802, index held 24078, shift failed 805, shift held 20952.
The helper's opinion on the 11806 obligations of the lowered functions: proved 5137 (44%), moved 1859, unknown 4613, none 197. No proved obligation failed in any run.
Random programs are made to fail often (edge values, short slices), so that the panics are compared too.

### Planted faults

`python3 -I goport/run.py faults` (the edge cases and 120 random programs with 8 inputs each, seed 2, and the rule check; the checker step is off here):

- nothing planted: harness passes, rules pass;
- **18 of 18 faults caught**; not caught: none; 64.4 s.

| Fault | Where | What it breaks | Caught by | First evidence |
|---|---|---|---|---|
| shift masked | golower | the shift count masked by the width, as Java does: x << 64 is x, not 0 | harness | 180 of 1280 runs disagree, 0 stuck: `('shl32', (1, 32), ('ok', 1), [1, 32], {'r': [0], 'p': '', 'a': [1, 32]})` |
| floor for trunc | golower | / and % lowered as floordiv and floormod | harness | 27 of 1288 runs disagree, 0 stuck: `('div32', (7, -2), ('ok', -4), [7, -2], {'r': [-3], 'p': '', 'a': [7, -2]})` |
| int is 32 bits | golower | int and uint taken as 32 bits wide | harness | 46 of 1288 runs disagree, 0 stuck: `('divint', (-9223372036854775808, -1), ('ok', 0), [-9223372036854775808, -1], {'r': [-9223372036854775808], ` |
| unsigned as signed | golower | every unsigned type wrapped as a signed one | harness | 213 of 1289 runs disagree, 0 stuck: `('uadd8', (255, 1), ('ok', [0, -2, -1]), [255, 1], {'r': [0, 254, 255], 'p': '', 'a': [255, 1]})` |
| slice bound against len | evaluate | s[i:j] checked against len(s), not cap(s) | harness | 5 of 1288 runs disagree, 0 stuck: `('slice2', ([1, 2, 3], 1, 5), ('err', 'slice'), [[1, 2, 3], 1, 5], {'r': [4, 4], 'p': '', 'a': [[1, 2, 3], 1,` |
| conversion without wrap | golower | a conversion to a narrower integer type without the wrap | harness | 92 of 1288 runs disagree, 0 stuck: `('conv8', (128,), ('ok', [128, 128, 128]), [128], {'r': [-128, 128, 128], 'p': '', 'a': [128]})` |
| unbounded | golower | no wrap at all: integers as in Python | harness | 313 of 1251 runs disagree, 38 stuck: `('ushr32', (1, 9223372036854775808), ('stuck', 'a shift left by more than 4096 bits with no width around it')` |
| constants not exact | golower | a constant expression worked out again at run time, with wrapping | harness | 1 of 1288 runs disagree, 0 stuck: `('constexact', (1,), ('ok', [1, 7]), [1], {'r': [2305843009213693953, 7], 'p': '', 'a': [1]})` |
| negative index | evaluate | a negative index counted from the end, as in Python | harness | 8 of 1288 runs disagree, 0 stuck: `('index', ([1, 2, 3], -1), ('ok', 3), [[1, 2, 3], -1], {'r': None, 'p': 'index', 'a': [[1, 2, 3], -1]})` |
| nil map write ok | evaluate | a store into a nil map taken as a store into an empty one | harness | 11 of 1288 runs disagree, 0 stuck: `('nilmap', (None, 1), ('ok', 1), [None, 1], {'r': None, 'p': 'nilmap', 'a': [None, 1]})` |
| map read fails | golower | m[k] lowered as Python's m[k], which fails on a missing key | harness | 97 of 1288 runs disagree, 0 stuck: `('mapread', (None, 1), ('err', 'index'), [None, 1], {'r': [0, 0], 'p': '', 'a': [None, 1]})` |
| shadow merged | golower | a name declared again in an inner block taken as the outer variable | harness | 6 of 1288 runs disagree, 0 stuck: `('shadow', (5,), ('ok', 7), [5], {'r': [5], 'p': '', 'a': [5]})` |
| array shared | golower | an array assigned, passed or returned without the copy | harness | 4 of 1288 runs disagree, 0 stuck: `('arrcopy', ([1, 2, 3, 4],), ('ok', [9, 9, True]), [[1, 2, 3, 4]], {'r': [1, 9, False], 'p': '', 'a': [[1, 2,` |
| range array live | golower | for range over an array without the copy that Go makes first | harness | 1 of 1288 runs disagree, 0 stuck: `('rangecopy', ([1, 2, 3, 4],), ('ok', 112), [[1, 2, 3, 4]], {'r': [16], 'p': '', 'a': [[1, 2, 3, 4]]})` |
| tuple assign in sequence | golower | a, b = b, a lowered as a = b; b = a | harness | 8 of 1288 runs disagree, 0 stuck: `('r_order2', 'lowered, and it is outside the subset')` |
| append always copies | evaluate | append never writes into the spare room of its first argument | harness | 6 of 1288 runs disagree, 0 stuck: `('appendin', ([1, 2, 3],), ('ok', [2, 42, 2]), [[1, 2, 3]], {'r': [42, 42, 2], 'p': '', 'a': [[1, 42, 3]]})` |
| evaluation order ignored | golower | a statement that can fail in two ways lowered left to right, where gc does otherwise | harness | 3 of 1401 runs disagree, 0 stuck: `('r_order1', 'lowered, and it is outside the subset')` |
| string as text | golower | a string parameter given the kind text (code points), not bytes | rules | parameter kinds {'a': 'int', 'b': 'int', 'c': 'bool', 'xs': 'list', 's': 'text', 'm': 'map', 'arr': 'list', 'u': 'int'} |

### Coverage on Go's standard library

`python3 -I goport/run.py coverage` (parse and type-check only; seed 20261221):

- 375 packages of GOROOT/src (no cmd, no testdata, no package main, cgo off), 20450 functions and methods with a body;
- sample: 3000, of which the dumper gave back 3000, from 278 packages (0 with a type error);
- **lowered: 182 of 3000 = 6.1%** (152 of 1358 functions, 30 of 1642 methods);
- crashes of the lowering: 0;
- the lowered functions through the patched checker: 182 checked, 0 too large, 0 crashes; obligations: moved 7, proved 131, unknown 123;
- unknown, why: a number or length that a loop changes (46); a value that differs between paths (26); a length that an unknown call may change (25); the result of a call (24); nothing is known of an argument or its length, and the condition could not be moved (1); an item or slice of a container (1).

Why the other 2818 are refused. A function counts once for every different reason it has, so the column adds up to more than 2818; the last column counts the functions for which it is the only reason:

| Reason | functions | share of the sample | the only reason |
|---|---|---|---|
| struct | 1579 | 52.6% | 93 |
| pointer | 1403 | 46.8% | 28 |
| pointer receiver | 1382 | 46.1% | 33 |
| call of a method | 1377 | 45.9% | 18 |
| nil | 944 | 31.5% | 0 |
| a call inside a larger expression: Go leaves the order of evaluation open | 923 | 30.8% | 17 |
| error value (an interface) | 828 | 27.6% | 11 |
| call into another package | 726 | 24.2% | 45 |
| interface value | 698 | 23.3% | 13 |
| function value | 239 | 8.0% | 8 |
| unsafe.Pointer | 185 | 6.2% | 12 |
| package-level variable | 152 | 5.1% | 19 |
| defer | 130 | 4.3% | 0 |
| function literal | 109 | 3.6% | 0 |
| call of a function value | 108 | 3.6% | 0 |
| generics | 103 | 3.4% | 8 |
| type assertion | 76 | 2.5% | 0 |
| floating point | 75 | 2.5% | 19 |
| type switch | 67 | 2.2% | 0 |
| builtin copy | 56 | 1.9% | 2 |
| variadic parameters | 55 | 1.8% | 0 |
| panic of a value that is no constant string | 52 | 1.7% | 0 |

Functions refused for exactly one reason: 329 (only the 15 most common single reasons are counted in that column). Examples of lowered functions: `archive/tar.blockPadding`, `archive/zip.findSignatureInBlock`, `archive/zip.msdosModeToFileMode`, `bufio.isSpace`, `bytes.SplitN`, `bytes.TrimPrefix`, `compress/flate.hcode.zero`, `compress/flate.InternalError.Error`, `crypto.Hash.HashFunc`, `crypto/elliptic.initAll`, `crypto/internal/fips140/ecdsa.plainPersonalizationString.isPersonalizationString`, `crypto/internal/fips140/ecdsa.blockAlignedPersonalizationString.isPersonalizationString`.

### Cross-check with Python

`python3 -I goport/run.py crosscheck --full`: `samples/cross.go` and `samples/cross.py` hold the same 29 functions (the first 25 are javaport's Python samples, unchanged). 24 are meant to mean the same on the given inputs, 5 (`d_`) to differ.

| | same group (24) | different group (5) |
|---|---|---|
| outputs agree on every input (CPython against the Go binary) | 24 | 0 |
| body identical as lowered (same shape hash) | 5 | 1 |
| body identical after erasing Wrap, `op=` sugar and `-(1)` | 19 | 3 |
| refused by the Go lowering | 0 | 0 |
| result keys differ (the Language is in the key) | 24 | 5 |

Where the trees are not identical after erasing, with the share of fingerprint features (index/features.py's hashes over the checking tree) that both have, as lowered and after erasing, and the first statement that differs:

| Function | group | features shared | after erasing | Python | Go |
|---|---|---|---|---|---|
| gcd | same | 0.308 | 0.308 | `Assign([t], Op(floormod, a, b))` | `Assign([t], Op(truncmod, a, b))` |
| abs_diff | same | 0.296 | 0.364 | `Return(Choose(Cmp(a, [gt], [b]), Op(sub, a, b), Op(sub, b, a)))` | `If(Cmp(a, [gt], [b]), [Return(Op(sub, a, b))])` |
| digit_sum | same | 0.143 | 0.143 | `Assign([s], Op(add, s, Op(floormod, n, 10)))` | `Assign([s], Op(add, s, Op(truncmod, n, 10)))` |
| lower_bound | same | 0.381 | 0.625 | `Assign([mid], Op(floordiv, Op(add, lo, hi), 2))` | `Assign([mid], Op(truncdiv, Op(add, lo, hi), 2))` |
| evens | same | 0.077 | 0.077 | `Do(Method(out, append, [x]))` | `Assign([out], Prim(append, [out, x]))` |
| d_divide | different | 0.0 | 0.0 | `Return(Op(floordiv, a, b))` | `Return(Op(truncdiv, a, b))` |
| d_remainder | different | 0.0 | 0.0 | `Return(Op(floormod, a, b))` | `Return(Op(truncmod, a, b))` |

The `d_` group, whose outputs differ as they should:

| Function | exact | erased | Python outputs | Go outputs |
|---|---|---|---|---|
| d_divide | False | False | 3, -4, -4, !ZeroDivisionError | 3, -3, -3, !divisor |
| d_remainder | False | False | 1, 2, -2 | 1, -1, 1 |
| d_multiply | False | True | 12, 18446744073709551616, 18446744073709551614 | 12, 0, -2 |
| d_shift | False | True | 8, 9223372036854775808, 18446744073709551616, 1180591620717411303424, !ValueError | 8, -9223372036854775808, 0, 0, !shift |
| d_last | True | True | 1, 3, !IndexError | 1, !index, !index |

Identical as lowered: `index_of_max`, `clamp`, `max3`, `contains`, `shift_right`.
Identical only after erasing: 14 functions; as lowered they share between 0.143 and 0.882 of their features (median 0.333): a `Wrap` sits on every `+`, `-` and `*`, `s += x` is an `Aug` in Python's tree, and `-1` is spelled `-(1)` in one of them.

What differs between the two trees, and why:

1. **Width.** Go's `int` is 64 bits, so the lowering puts `Wrap(64, signed, ...)` on every `+`, `-`, `*`; Python's
   tree has none. The comparison erases it. The meaning differs only when a value leaves 64 bits: `d_multiply`,
   `d_shift`. That the erased trees are equal there, and the outputs are not, is the reason `Wrap` is a node.
2. **Division.** Go's `/` and `%` are `truncdiv` and `truncmod`, Python's `//` and `%` are `floordiv` and `floormod`.
   Not erased, because they mean different things: `gcd`, `digit_sum` and `lower_bound` agree only because their
   inputs are not negative (the gcd inputs of javaport's check that are negative are left out here); `d_divide` and
   `d_remainder` differ.
3. **No conditional expression in Go.** `abs_diff` is `if ... return` in Go and a `Choose` in Python.
4. **append.** Go's `out = append(out, x)` is the primitive `append` with an assignment; Python's `out.append(x)`
   is a method that changes the list. They are different operations (Go's gives a new slice value), so they stay
   different nodes.
5. **Same tree, other meaning.** `d_last` (`xs[i]`) is the same tree in both, and the outputs differ at `i = -1`:
   the difference is `Language.index` (`from_start` against `from_end`). The trees share a shape hash and never a
   result: the Language's name and version are in `reuse_key`, and all 29 pairs of keys differ.
6. **Spelled differently, same tree.** `for i := 0; i < len(xs); i++` lowers to the same `For` over a `range` as
   Python's `for i in range(len(xs))`, `for _, x := range xs` to the same as `for x in xs`, `m[x]++` to the same as
   `m[x] = m.get(x, 0) + 1` (after erasing), and `s[i] == c` on a Go string to the same as on Python `bytes`.

The feature overlap is low where one operator differs (0.143 for `digit_sum`): a feature is a whole subtree, so
every subtree above the differing node differs too, in all three kinds. The features say "these functions share
their small parts", not "they differ in one node".

### javaport's patch

`patch -p1 < javaport/shared-changes.patch` (the file as of 2026-12-21 06:45) on the tracked files of HEAD c5c637d:
every hunk applied at its own line, no offset, no fuzz, no reject. **No rebase was needed.** `python3 -I
goport/run.py setup` repeats this and prints "0 hunks with an offset, fuzz or failure" for both patches.

While this work ran (2026-12-21 07:21) the working tree's `shared/check.py`, `shared/tree.py`, `pyport/lang.py` and
`tests/looser.py` changed: they are now byte for byte the files of HEAD with javaport's patch. goport did not do
that. `patch -p1 --dry-run < goport/shared-changes.patch` succeeds on that working tree (7 hunks, none with an
offset or fuzz); it was not applied.

### Python's own tests

`tests/run.py --loose` ran twice, each under `taskpolicy -b python3 -I`, in copies of the repository: in
`scratch/goport/javapatched` (HEAD c5c637d with javaport's patch) and in `scratch/goport/patched` (the same with
goport's patch on top).

- with javaport's patch only: `30325 cases, 0 checks failed, 430.2 s`;
- with both patches: `30325 cases, 0 checks failed, 390.0 s`;
- the two outputs, line by line, with the timings taken out: **identical** (20 lines; every
  check's case count and every counted result, such as sites, proved, moved, failures and excused).

The two checks that need AnTT print "SKIPPED: no AnTT" in both runs. `tests/run.py --loose --faults` and the porting path (`tests/run.py` without `--loose`) were not run; the
patch touches only the checking path.

### AnTT as the judge

`python3 -I goport/run.py anttcheck programs | corpus | faults` (`anttcheck.py`, with `javaport/anttjudge.py`, which
knows no language), on 2026-12-21, `shared/` at 7fcf212 (`check.py` 24a101d9…, `prove.py` 044ab78d…), AnTT kernel
build `src-3634ee2a….bid-89b52ef3…`. Every lowered function goes through `shared/demand.py` as a Python function
does in `survey/measure.py`: each planned proof becomes theorem text, and a site is proved or moved only if AnTT's
kernel admitted every theorem it rests on. The random programs are the harness's 400 with 12 inputs (seed 1), its
edge cases and 11 probes aimed at `Wrap`, truncating division, `Reslice`, `cap` and the index from the start. The
real code is the 182 functions that lower whole of the coverage sample (3000, seed 20261221); it is never run.

| | functions | sites | proved by AnTT | moved | unknown | not tried | none | helper: proved / moved / unknown | disagreements |
|---|---|---|---|---|---|---|---|---|---|
| random programs and edge cases | 522 | 4119 | 1747 | 616 | 1608 | 84 | 64 | 1747 / 616 / 1608 | 0 |
| standard library, lowered whole | 182 | 261 | 131 | 7 | 123 | 0 | 0 | 131 / 7 / 123 | 0 |

- **No disagreement.** AnTT admitted every theorem that the flow asked for: 630 for the random programs, 81 for the
  standard library. The 84 not tried are the sites of 4 functions over the checker's budget. 906 of the 1747 proved
  sites of the random programs are trivial (no unknown in the goal), and 83 of the 131 of the standard library.
- **The safety net.** 4936 runs were compared with the Go binary and all agree. 888 sites that AnTT admitted were reached by those runs, 12049 times; none failed. 2174 obligations
  failed in the runs, all at sites that were moved or unknown.
- **A fault of the planner** (AnTT is never asked, so it is no disagreement): after a `Wrap`, the paths "does not fit"
  are kept even where the guards rule them out, and the helper finds no proof on them. 47 of the 1608 unknown sites
  of the random programs and 4 of the 123 of the standard library are unknown only on such paths, by the helper's
  own count. javaport's README has the reduced example; `if len(xs) < 5 { return len(xs[:len(xs)+1]) }` is one in Go.
- **Planted faults** (`anttcheck faults --programs 20 --runs 6 --seed 2`; nothing planted: 0 disagreements, 0
  failures). 6 of 6 caught. A fault in what the checker says of a node gives true theorems about a wrong model: AnTT
  admits them, and only the runs catch it.

  | Fault | Where | Caught by |
  |---|---|---|
  | Wrap: a value one above the range is taken to fit | `check.Run.wrap` | a run of the Go binary (`q_wrapfit`, 2^31) |
  | index from the start: `0 <= i` left out of the goal | `check.Run.index` | a run of the Go binary (3 failures, first `slicehi`) |
  | truncating `/` and `%` given the terms of floor division | `check.Run.arith` | a run of the Go binary (`q_truncrem`, -1 % 4), and AnTT refused 4 theorems |
  | Wrap: the text says `z <= hi + 1` where the planner knows `z <= hi` | `prove.theorem` | AnTT refused (2 theorems, `q_wraptop`, `q_wraptop8`) |
  | Reslice: `lo <= hi` left out of the goal | `check.Run.reslice` | a run of the Go binary (`q_reslice`, `xs[2:1]`) |
  | cap: the capacity taken to be above the length | `check.Run.capacity` | a run of the Go binary (`q_capacity`, `xs[:4]` of 3 items) |

  A first run of this (60 programs) caught 5 of 6: its probe for the capacity, `xs[:len(xs)+1]`, has a `Wrap` in it and
  is unknown with or without the fault, by the planner's fault above. The probe is now `xs[:4]` after `len(xs) == 3`.
  The 4 theorems that AnTT refused under "trunc as floor" are refused for the fault of the theorem text that
  javaport's README describes (the inner proof of `remainder-positive` lacks `and-mask`).
- **Cost.** Batching is used: the theorems of all functions are gathered and sent 300 to a run. Random programs: 3
  runs of AnTT, 3.0 s for 630 theorems, 0.006 s a function. Standard library: 1 run, 0.6 s. With a run for each
  function (`--batch 0`): 214 runs, 83.1 s, a median of 0.39 s for a function that needs one; the results of all 4119
  sites are the same in both ways. The checker is the cost, not AnTT: 1044 s for building, lowering and three passes
  of the checker over the 522 functions, at background priority.
- **`scratch/anttjvm/shared-fix.patch`** (not applied; tested in a copy of `shared/` with
  `python3 -I scratch/anttjvm/run_fixed.py goport.anttcheck ...`): with it, proved sites go from 1747 to 1762 in the
  random programs (899 reached by runs, none failed) and from 131 to 136 in the standard library, and AnTT refuses
  nothing. Its `Wrap` hunk loses proofs in java.base, so it should not be taken as it is; see the patch file.

### Runs on earlier code (not the final files)

- The first run of the edge cases alone: 444 runs, 438 agree, 2 disagree, 4 stuck in the evaluator, 1 function
  wrongly refused. Causes: the default clause of a `switch` (an empty list in the dump, not a missing one), an index
  into an untyped constant string, and the order of evaluation in `xs[a/b] = xs[a+5]` and `xs[5], a = 1, a/b`.
  The first two were bugs of the lowering; the third became the "order" rule.
- 200 random programs with 8 inputs (seed 1), several times while the order rule was built. It found the two cases
  with `min` and with named results in the table under "Order". The last such run: 1888 compared, 1888 agree.
- 400 random programs with 12 inputs, seeds 2 and 3, on code that differs from the final files in docstrings, one
  refusal message, one crash fix for `unsafe` builtins and two comparisons in the random generator: 4739 of 4739 and
  4710 of 4710 agree. Seed 1 at this size crashed the generator itself (a comparison of a marker with a number),
  which is the last of those fixes.
- Planted faults at a smaller size (40 programs, 6 inputs): 17 of 18 caught. Not caught: "constants not exact". The
  fault as first planted recomputed only the typed outer operation, which is exact anyway, so it changed nothing. It
  now works out untyped constant arithmetic as int64 at run time, and the edge case `constexact` catches it.
- Coverage on a sample of 300: one crash of the lowering (`unsafe.Sizeof` is a builtin that is no plain name),
  fixed. A run on the 3000 sample before the last wording change of one refusal reason: 182 of 3000 lowered, no crash.

### One thing that went outside `/Volumes/StorSSD`

Before `godump.py` redirected `HOME`, two manual commands (`go version`, `go build` of the dumper) ran with the real
home folder. Go's toolchain then added to its local telemetry counter files under
`~/Library/Application Support/go/telemetry/local` (a folder that existed already). These are local counters; nothing
was uploaded (`GOPROXY=off`, and Go uploads only after an opt-in). Every scripted run since sets
`HOME=scratch/goport/home`.

## What is not done

- **What is still refused around structs and pointers** (each by name; the coverage table says how often):
  interfaces other than `error` and calls of their methods, a concrete value stored as an `error`, package-level
  variables, slices, arrays and maps of structs, maps of pointers, fields and methods promoted from an embedded
  struct, unnamed struct types, `&x.f` for a field that is no struct and `&xs[i]`, pointers to arrays, a whole-array
  store into a struct field, `==` on structs, method values, variadic calls.
- **`copy`, `string(x)`, `range` over a string or a map, comparisons of a slice or a map with `nil`, `clear`, labels,
  `fallthrough`, generics, function values.** Each is refused by name.
- **A call inside a larger expression is still often refused**: it is lowered only in the shapes listed under
  "Order", where no other order of evaluation could be seen.
- **Calls into other packages are tested only as far as the tree's shape.** The lowering writes a `Call` of the unit
  that go/types resolved; the reference evaluator cannot run a callee it has no tree for, so no run compares such a
  function with the Go binary. In the checker a call is a `Call` with the result's declared type and no interface:
  nothing about its result is known beyond the kind, and every record that was given away may have changed. No
  project context (`shared` milestone B) is built for Go.
- **Nothing is known of a pointer parameter**: it may be nil and it may alias every other one of its class, so most
  `nil` obligations on parameters are moved to the caller or stay unknown.
- **Bounds of `int` parameters and of lengths, and lemmas for truncating division**: not in shared; see NOTES.md.
  They are why many obligations in real code stay unknown.
- **AnTT was not run.** "Proved" below is the helper's opinion (`shared/prove.py`), as in javaport.
- **Only one platform and one compiler:** go1.27.5, darwin/arm64, `int` of 64 bits. The 32-bit `int` path is in the
  lowering (the width is read, not assumed) and is exercised only by the planted fault.
- **No round trip back to Go source.** javaport prints Java again from its tree and reparses; goport has no printer.
  "Round trip" here is source → tree → reference evaluator against the compiled source.
- **The index (`index/`) is not fed.** `crosscheck.py` reads `index/features.py` for its feature hashes and writes
  nothing.
- **Recursion and loops are bounded in the evaluator** by fuel (300,000 steps) and a call depth of 40; a run that
  exceeds either is counted as not compared.
