# Shell

Say in a comment above a function what its numbers may be:

```bash
# rattle: (total: Money, seats: Seats) -> int
each() {
  local total=$1 seats=$2
  echo $(( total / seats ))
}
```

`Seats` is `1 <= self <= 500`, from the file [`rattle.types`](../rattle.types) that all languages share. So this never divides by zero, and
neither does anything it calls. A caller that may give `0` is told so before the program runs.

## Install and run

```sh
brew install punnerud/rattle-types/rattle-types             # macOS and Linux
pipx install git+https://github.com/punnerud/rattle-types   # or this: Linux, macOS, Windows

rattle-types                  # check everything below this folder
rattle-types init             # set up this repository: rattle.types, merge check, GitHub workflow
rattle-types --full           # Rattle's proof checker judges too (Apple silicon and x86 Linux)
```

No Shell tools are needed for the check. In GitHub Actions: `uses: punnerud/rattle-types@main` with `full: true`.

Examples, each with mistakes put there on purpose (`want`): [`fares.sh`](examples/fares.sh), [`stock.sh`](examples/stock.sh). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In Shell

- Bash. `int` has 64 bits and goes round when it is full. The check follows it round, so a value that may go round does not meet a type by luck.
- The first line of a function names its arguments: `local total=$1 seats=$2`, and a list comes last: `xs=("${@:2}")`.
- The result is what the function writes with `echo`, followed by `return` or the end. Whole numbers only.
