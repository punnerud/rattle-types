# mergekernel: does what was checked on two branches still hold in their merge?

A small decision kernel in plain Rattle, proved with `rattle-prove` on an arm64 Mac.

`rtcheck merge-check` uses it for Go if `RTCHECK_MERGE_KERNEL` is the path of the built program. Without it, the same rule in
Python (`verdicts` in `cli/app/gomerge.py`) decides, so nobody needs Rattle to use the tool. With it, both must give the same
answer; a kernel that is missing, fails or disagrees makes the result `not checked`.

## What it decides

There are `n` items (declarations). For each, the caller gives its own text and its interface on side A, on side B
and in the merge, as ids (equal ids mean equal contents; id 0 as an own text means "absent"). It also gives, for
each side, which item reads which item's interface.

What was checked about item `r` on side S **holds in the merge** if `r`'s own text is the same as on S, and every
interface that `r` reads on S is the same as on S. Item `r` is **settled** if it is absent from the merge, or holds
on A, or holds on B.

| Function (`crate/src/lib.rt`) | Answer |
|---|---|
| `holds_in` | whether item `r` holds on one side |
| `verdict` | 1 gone, 2 as on A, 3 as on B (and not as on A), 0 neither |
| `settled` | whether every item is settled |
| `all_below` | whether all ids are below a bound (the program's range check) |

## What is proved

For any `n` and any number of edges. The words are defined in `crate/specs/Lib.antt`.

```
all_below   ensures { result ≡ true → specs.Below ids.now bound }

holds_in    requires shape { specs.SideShaped own_s.now own_m.now face_s.now face_m.now reader.now read.now }
            requires item { r < length own_m.now }
            ensures sound { result ≡ true → specs.HoldsIn own_s.now own_m.now face_s.now face_m.now reader.now read.now r }
            ensures complete { specs.HoldsIn own_s.now own_m.now face_s.now face_m.now reader.now read.now r → result ≡ true }

verdict     requires shape { specs.Shaped <the ten slices> }
            requires item { r < length own_m.now }
            ensures exact { specs.VerdictIs result
                (specs.Gone own_m.now r)
                (specs.HoldsIn own_a.now own_m.now face_a.now face_m.now a_reader.now a_read.now r)
                (specs.HoldsIn own_b.now own_m.now face_b.now face_m.now b_reader.now b_read.now r) }

settled     requires shape { specs.Shaped <the ten slices> }
            ensures sound { result ≡ true → (r : ℕ) → r < length own_m.now → specs.Settled <the ten slices> r }
            ensures complete { ((r : ℕ) → r < length own_m.now → specs.Settled <the ten slices> r) → result ≡ true }
```

`<the ten slices>` stands for `own_a.now own_b.now own_m.now face_a.now face_b.now face_m.now a_reader.now
a_read.now b_reader.now b_read.now`; the source writes them out.

So both directions hold: "neither" and "not settled" are no false alarms, with respect to these definitions.
The kernel crate is `#![total]`: these four functions don't panic and they end. Running out of stack or heap is
outside any Rattle contract. `requires`: the six item slices have the same length `n`, each side's two edge slices
have the same length, every `read` id is below `n`, and `r < n`.

No axioms, no holes, no `proved = False`. There is no hand-written proof step: `proofs/Lib.antt` is one rule set
(Rattle's `auto` and `with_elements`, and the library lemma `at_bound`), and `proofs/Invariants.antt` has the loop
invariants and measures.

The program (`crate/cli`) is proved too, but only to be safe code that meets the kernel's `requires`: it has no
functional contract. It is `#[unconfined]` (it reads and prints) and may abort, for example if memory runs out.

## What is not proved or is trusted

- **Parsing and printing.** Nothing says that the numbers the kernel gets are the ones in the input, or that the
  digits printed are the ones it returned. The test below checks that.
- **The caller's ids and edges.** That equal ids mean equal contents, that id 0 means absent, and that the edges
  are all the reads there are. A missing edge can turn "neither" into "as on A".
- **The specification.** `HoldsIn` and `Settled` in `specs/Lib.antt` are what is meant; read them.
- **This Mac's machine code.** The driver printed, for this build:
  `mergecli: the verdict holds; wrote the MIR that it verified to .../proved/mergekernel.mir` and
  `mergecli: wrote .../proved/mergekernel, compiled for aarch64-macos by the baseline generator from the sources
  that the verdict holds for`. So the verdict covers the MIR, not the executable. The arm64 generator, the
  linker, clang and the runtime's C half (`shim.c`, `threads.c`) are tested, not proved.
- **Parts of the standard library** that its own build files list as unproved: core `any-outline-unproved`,
  `mem-unproved`, `object-unproved`, `slice-disjoint-unproved`; alloc `alloc-unproved`, `object-unproved`,
  `vec-unproved`; std `error-unproved`, `object-unproved`, `rc-object-counts-unproved`, `string-unproved`,
  `sync-arc-object-counts-unproved`. The program uses `Vec` and printing; the kernel only reads slices and needs
  only core. Also trusted: what `docs/THREAT_MODEL.md` of Rattle lists (the AnTT checker, Rattle's front end and so on).

## The program's input

Decimal numbers below 2^32, separated by blanks, tabs or newlines, at most 16 MiB:

```
n  a_edges  b_edges
own_a[n]  own_b[n]  own_m[n]
face_a[n] face_b[n] face_m[n]
a_reader[a_edges]  a_read[a_edges]
b_reader[b_edges]  b_read[b_edges]
```

(Line breaks are free.) Every `read` and `reader` id must be below `n`; the kernel only needs that of `read`, the
program refuses both. Output: one verdict digit per item on one line (an empty line if `n` is 0), then `settled`
or `not settled`. Refused input: exit status 2, a message on stderr, nothing on stdout.

```
$ printf '2 1 0  1 2  1 2  1 2  5 5  5 5  5 5  0 1' | mergekernel
22
settled
```

`settled` and the printing loop go through all edges for every item, so the time grows as items times edges.

## How to run it

```
python3 -I mergekernel/prove.py prove     # proves kernel and program, writes the program
python3 -I mergekernel/prove.py faults    # each planted fault must be refused (names can be given)
python3 -I mergekernel/prove.py build     # without proofs, for a quick try
python3 -I mergekernel/prove.py test      # the program against a naive Python model
```

Paths and thread count can be changed with `MK_*` variables (see the top of `prove.py`). Everything it writes goes
below `scratch/mergekernel/`, some 7 GB with the cache (`MK_OUT` moves it). Steps run under `nice -n 10` with 2 threads. The compiler is the
installed `rattle-macos 2026.12.23.3`, with the source tree in its `libexec/rattle`.

## Measured (this Mac, 25 December 2026, 2 threads, shared machine)

| What | Time |
|---|---|
| First proof with an empty cache: checked logic and core (that run was then stopped) | 38 min (logic 205 s, core 2,048 s) |
| ... then the rest of the library, the two crates and the verdict | 32 min (1,899 s; std's theorem alone 900 s) |
| `prove` again, library cached | 4 min (238 s) |
| Kernel crate alone, core cached (`--prove-only`) | about 1 min |
| `faults`, six faults | 47 to 141 s each |
| `build` (no proofs) | 8 to 27 s |
| `test`, 5,500 inputs | 17 to 51 s |

## Controls

| Fault | Refused at |
|---|---|
| `own-not-compared`: the own comparison removed | `holds_in`, clause `sound` |
| `edge-loop-one-short`: the edge loop ends one early | `holds_in`, clause `sound` |
| `false-alarm`: item 0's interface always counts as changed | `holds_in`, clause `complete` |
| `b-faces-for-a`: B's interfaces compared for side A | `verdict`, clause `exact` |
| `neither-counts-as-settled`: `settled` tests for code 1, not 0 | `settled`, clause `complete` and the loop invariant |
| `main-skips-a-range-check`: the program does not check `a_read` | `main`, the kernel's `requires shape` |

A refusal means that the prover could not prove the goal, at the `theorem` step; the script does not count a
compile error as a refusal.

Test: 4,000 random valid inputs (codes seen: 0: 5,157, 1: 4,503, 2: 13,022, 3: 4,572; 2,090 settled, 1,910 not)
and 1,500 malformed ones of 12 kinds, 0 differences.
