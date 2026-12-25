# Perl

Say in a comment above a function what its numbers may be:

```perl
# rattle: (total: Money, seats: Seats) -> int
sub each_seat {
    my ($total, $seats) = @_;
    return int($total / $seats);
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

No Perl tools are needed for the check. In GitHub Actions: `uses: punnerud/rattle-types@main` with `full: true`.

Examples, each with mistakes put there on purpose (`want`): [`fares.pl`](examples/fares.pl), [`stock.pl`](examples/stock.pl). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In Perl

- Numbers are exact up to 2^53. A result that may be larger is a problem, because the language would round it without a word.
- The first line of a function names its arguments: `my ($base, $off) = @_;`. A list is a reference: `$xs->[$i]`, `scalar(@$xs)`.
- `int(a / b)` cuts towards 0; `%` rounds down.
