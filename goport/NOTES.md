# Notes for the coordinator: the change to `shared/` that Go needs

`goport/shared-changes.patch` changes `shared/tree.py` and `shared/check.py`, and nothing else. It comes **after**
`javaport/shared-changes.patch` and holds only what Go needs beyond it. Apply both at the root of the repository:

    patch -p1 < javaport/shared-changes.patch
    patch -p1 < goport/shared-changes.patch

`python3 -I goport/run.py setup` does exactly that in a copy (`scratch/goport/patched`: the tracked files of HEAD, then
the two patches) and prints every hunk that needed an offset or fuzz. All of goport runs against that copy until the
patches are in the repository itself; then `goport/run.py` uses the repository's own `shared/`.

javaport's patch, as it was on 2026-12-21 06:45, applies to HEAD c5c637d as it is: no rebase was needed (see the
README for what `patch` printed).

## What Go takes from javaport's patch, unchanged

`Wrap(bits, signed, e)`, `Language.ints = "wrap"`, `index = "from_start"`, `bool_is_int = False`, `division = "trunc"`,
`truncdiv` and `truncmod`. Go uses `Wrap` with `signed=False` for its unsigned types and with 8, 16, 32 and 64 bits.
Go does **not** use `errors[kind] = None`: every one of the three obligations can fail in Go.

The one place where Go differs from Java inside what the patch already has is the shift. Java masks the count, so
its adapter writes `bitand(n, 31)` and there is no obligation. Go does not mask: the adapter writes the plain
`shl` (inside a `Wrap`) and `ashr`, whose obligation (the count is not negative) is the one Python has. An oversized
count then gives 0 or -1 by the unbounded meaning of the operator, with no rule of its own. Nothing in shared had to
change for this.

## What goport's patch adds, and why

| Change | Why | Python, Java, Kotlin affected? |
|---|---|---|
| `tree.Reslice(seq, lo, hi, max)`, a new node | Go's `s[lo:hi]` and `s[lo:hi:max]`. It is not `Cut`: a `Cut` is Python's slice, which clamps its bounds and never fails, and gives a copy. A Go slice expression fails unless `0 <= lo <= hi <= max <= cap(s)`, and its result shares the storage. DESIGN §2: a choice that differs between languages has a name of its own | no: no other adapter writes one |
| `Run.reslice`: what a `Reslice` means to the checker | one obligation of kind `index` with the goals `0 <= lo`, `lo <= hi`, and for a list `hi <= cap` (or `hi <= max`, `max <= cap`), for bytes and text `hi <= len`. The result is a new value of the same kind, `hi - lo` long. A bound that is left out is 0, the length, and the capacity, and states no goal that would be true by itself. A sequence of another kind or a bound that is no number is a stuck site, as for `Item` | no |
| `"cap"` joins `tree.PRIMS`; `Run.capacity` | `cap(s)`, and the upper limit of a `Reslice` of a list. The checker knows one thing of a capacity: it is a number, new at every use, that is not below the length. So `s[:len(s)]` and `s[i:j]` with `j <= len(s)` are proved, and `s[:n]` beyond the length is unknown, never proved | no |
| `"append"` joins `tree.PRIMS` | Go's `append(s, x, ...)` and `append(s, t...)` (the spread is a `Star`). It is not the method `list.append`: it gives a new slice value and leaves the length of `s` as it was. The checker gives a new list whose length is the length of `s` plus the items (a `Star` adds the length of what it spreads), and lets the added values escape. That the result may share storage with `s` is not modelled, as for every other list in shared: items are not followed | no |
| `check.show` names a `Reslice` | messages | no |

Together 54 lines added and 2 lines edited (a patch of 111 lines). No existing line changes its meaning: the two
edited lines are the tuple `PRIMS` and the list of primitives that do not send their operands through `operator()`,
and each only gains the two new names.

## What it does not do (next steps)

- **Bounds of parameters and lengths**, exactly as javaport's notes say for Java: a Go `int` parameter lies in
  `[-2^63, 2^63)` and a length is never negative and fits an `int`. Shared knows the second for lengths only. So
  `xs[i+1]` after `i+1 < len(xs)` has the open path "`i + 1` wrapped". The harness shows what that costs: see the
  share of obligations that the helper calls proved in the README.
- **Lemmas for truncdiv and truncmod**, as in javaport's notes. `(lo + hi) / 2` is a fresh number.
- **The capacity is new at every use.** `cap(s)` twice in a row gives two unrelated numbers, so `s[:cap(s)]` is
  unknown. Sound, but weak; a capacity kept per value (as the length is) would prove it. Not in the patch, because it
  would touch the store's values, which Python shares.
- **Sharing after append and reslice.** The checker does not need it for the three obligations, since it does not
  follow items. A later obligation about item values would.
- **Kinds of panic that are no obligation**: a store into a nil map, `make` with a negative size, and `panic(...)`
  itself. The lowering writes them as `Raise` with a named constant (or, for the nil map, leaves them to the
  reference evaluator), so the checker sees a plain raise and states no site. `OBLIGATIONS` is unchanged.
- **AnTT.** As in javaport: "proved" in every number of goport is the helper's opinion (`shared/prove.py` Planner),
  which is more than AnTT accepts. No AnTT run was made for a tree with a `Reslice`, `cap` or `append` in it, and
  `shared/prove.py` was not changed: it sees the new goals as it sees any other `index` goal.

## How it was tested

Everything ran in `scratch/goport/`: `javapatched` is HEAD with javaport's patch, `patched` is that with goport's.

- **Go through the patched checker:** `goport/harness.py` lowers edge cases and random Go programs, checks each tree
  with the patched shared and runs it in the reference evaluator with every obligation watched; the same run is held
  against a real Go binary. No obligation that the helper calls proved may fail, and no obligation may fail that has
  no site. The numbers are in the README.
- **Real code:** `goport/coverage.py` sends every lowered function of a sample of Go's standard library through the
  patched checker and counts crashes (README).
- **Python unchanged:** `tests/run.py --loose` ran in both copies. Both pass all 30,325 cases with 0 checks failed,
  and the two outputs are the same line for line once the timings are taken out (case counts and every counted
  result). The outputs are `scratch/goport/final/python-loose-javapatched.txt` and `python-loose-patched.txt`. The
  two checks that need AnTT were skipped in both ("SKIPPED: no AnTT"). `--faults` was not run.

## Records and references (structs, pointers, nil), added later

This is no patch any more: the nodes are in `shared/tree.py` and their meaning in `shared/check.py`, described in
`DESIGN.md` 13.1. What follows is what Go needed of them, and what the shared part does not do.

| In `shared/` | What Go uses it for |
|---|---|
| `Record`, `Field`, `Ref`, `NonNil` (new nodes; no older node changed) | structs, boxes of variables whose address is taken, `p.f`, `*p`, `&x`, `new` |
| the obligation kind `nil` (`tree.OBLIGATIONS`, and `tree.LATER`: a kind that a language may leave out of its errors) | Go's "invalid memory address or nil pointer dereference". Python, Java and Kotlin do not name it, and `Language.check` accepts that |
| a value of kind `ref` in the checker: a record's number and its address (0 for nil only) | `p == nil`, `p != q`, a path on which a pointer was tested |
| `State.written`: the aliasing rule, and `State.forget` keeping the fields of a record that was never given away | two pointers to one struct; a local struct that survives a call |
| `Run.join` and `Run.differ`: a reference joined with another is given away | `r := q; if c { r = p }; r.a = 0` |

**What the checker does not know, on the safe side:**

- A struct that arrives as a parameter or as a call's result is a reference that others may hold, and that may be
  nil for all the checker knows. No obligation is stated on a struct value itself, so this costs no false alarm, only
  facts: after `f(t T)` writes `t.a = 1` and calls anything, `t.a` is unknown again. A struct whose address the
  function takes is copied into a record of its own at its declaration (and a parameter at entry), so a pointer to it
  is known not to be nil.
- Two references made in the function are never known to be different records by their addresses alone (`p != q`
  is a test with two outcomes), only by the rule above.
- A struct inside a struct, once the outer one is made, counts as given away: its fields lose their facts at any
  store of their class through another pointer.
- The alias classes are coarse: all pointers one class, all slices one class.
- Nothing is known of what a method or function of another package does: its result is any value of its type.

**Found on the way, not Go's:** `shared.hashing.exact` of a whole `Function` printed the adapter's `claims` object,
and goport's and cport's `Claims` had no `repr`, so the exact hash of a Go or C function held a memory address and
changed from run to run. Both classes now print by content. The shape hash and the reuse key never held it.
