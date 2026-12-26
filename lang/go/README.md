# Go

<!-- shared -->
## Install and run

```sh
brew install punnerud/rattle-types/rattle-types             # macOS and Linux
pipx install git+https://github.com/punnerud/rattle-types   # or this: Linux, macOS, Windows

rattle-types                  # check everything below this folder
rattle-types init             # set up this repository: rattle.types, merge check, GitHub workflow
rattle-types --full           # Rattle's proof checker judges too (Apple silicon and x86 Linux)
```

No Go tools are needed for the check. In GitHub Actions: `uses: punnerud/rattle-types@main` with `full: true`.

There are two ways, and they can stand in the same project.

**The comment that is the same in all languages** (`rattle-types`, see [the front page](../../README.md)):

```go
// rattle: (total: Money, seats: Seats) -> int
func each(total, seats int) int {
	return total / seats
}
```

**The older way in Go's own types** (`rtcheck`, one file built from `src/cli`). It reads more of the language, and is the rest of this page.
<!-- /shared -->

Write the condition above an ordinary Go type:

```go
//rattle:type self != 0
type NonZero int

func Share(total int, n NonZero) int {
	return total / int(n) // cannot divide by zero
}
```

`go build` then stops where a value might break it:

```
shop/a.go:12:9: not shown to be a NonZero: NonZero needs self != 0. It is one only if x != 0. Either it can happen, or the checker cannot see why not: test the value first, or say a wider range in the line
```

To plain Go the line is a comment and `NonZero` an `int`. The compiled program is the same, and nothing is added at run time.

## Turn it on

Needs Go and Python 3.12 or later. In your module:

```sh
eval "$(rtcheck go setup)"      # sets GOFLAGS in this shell: from now on plain go build, go test and go run check the types
rtcheck go build ./...          # or for one command only
```

The first build in a new set-up compiles Go's standard library again (Go keeps the results apart). After that, a package that
has not changed is not checked again. Add `--antt PATH --rattle DIR` after `rtcheck go` to have
Rattle's proof checker judge every proof; without it the answers are those of rattle-types' own prover.

## What is guaranteed

**A function that has a Rattle type is covered as a whole, and so is everything it calls.** It "has" one if such a type is in
its signature or is named in its body. In it, and in whatever it calls:

- no index or slice out of range, no division by zero, no negative shift, no nil pointer followed, no store into a nil map;
- no `panic` that can be reached;
- every call goes to a function that is covered too: in the same package this follows by itself; in another package the function
  must have a Rattle type in its signature or be marked `//rattle:safe`; for the standard library there is a list of functions
  that never panic (`STD` in `cli/app/gobuild.py`), which is trusted and not proved;
- code that the checker cannot read is an error.

In **every** function, covered or not, a value of a Rattle type that is made must meet its condition: conversions, constants,
arithmetic, and Go's zero values (`var n NonZero`, `make([]NonZero, 3)`, a struct literal without the field, a missing map key).

A condition must hold for the function by itself: test a plain parameter first, or give it a Rattle type.

**Not covered:** running out of memory or stack, loops without end, data races, and whether the result is the one you meant.
Reflection, decoding (`encoding/json`) and `unsafe` in code without Rattle types can still make a value that nobody has tested:
decode into an `int` and convert it. Rattle types of packages built with `-trimpath` elsewhere are not seen.

## The way out

```go
//rattle:trust the column has CHECK (n <> 0)
func fromRow(x int) num.NonZero { return num.NonZero(x) }
```

Nothing in this function is checked. The reason is required, and `grep -rn rattle:trust` finds them all. Printing needs one today,
because functions with `...` parameters are not read yet. Also not read yet: closures, generics, channels, interfaces, floating
point and package-level variables. A function without Rattle types may use all of them freely.

## Ready types

`num/` is an ordinary Go package with `NonZero`, `Positive`, `Natural`, `Percent`, `Port`, `Month`, `Hour`, `Minute` and
`Second`, and a function for each that tests a number from outside: `n, ok := num.ToNonZero(x)`.

## Types of your own

The ready types use nothing that you cannot use yourself. A condition compares `self` with constants, joined by `&&`:

```go
const Seats = 40

//rattle:type 1 <= self && self <= Seats
type Seat int
```

It works on every integer type. A constant from another package must be exported. A condition that is not understood is an error.
Mark a function that has no such type and is to be covered anyway with `//rattle:safe`.

## Two branches

```sh
rtcheck merge-check main my-branch other-branch
```

says whether two changes collide, also where git merges them without a word: one branch lowers a limit while the other writes a
value above it, one weakens a type while the other divides by it, one adds a `panic` below a function that the other covers.
What was checked on a branch holds in the merge if its text and everything it reads are the same there; the rest is checked again.
That rule is [proved in Rattle](../../src/mergekernel/README.md).
"No conflict" speaks of the types and of what is covered. Where a change is read by code without a Rattle type, the report says
that it cannot tell. Test files and files for other platforms are not read.

## How it is tested

`python3 -I src/cli/tests_go.py`: every line marked `want` in `tests/holes` and `tests/cover` must be an error and no other line may
be; `tests/fine` must build; 300 random functions, where no accepted one may give a forbidden value or panic in 20,000 calls;
and 13 pairs of branches with known answers. The adapter itself is `goport/`.
