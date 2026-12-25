# MATLAB

Say in a comment above a function what its numbers may be:

```matlab
% rattle: (total: Money, seats: Seats) -> int
function r = each(total, seats)
  r = floor(total / seats);
end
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

No MATLAB tools are needed for the check. In GitHub Actions: `uses: punnerud/rattle-types@main` with `full: true`.

Examples, each with mistakes put there on purpose (`want`): [`fares.m`](examples/fares.m), [`stock.m`](examples/stock.m). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In MATLAB

- MATLAB and Octave. Numbers are exact up to 2^52 here, one bit less than they are, since `mod` goes by way of a larger product.
- Whole numbers come from `floor(a / b)` or `fix(a / b)`. Lists start at 1.
- `.m` is Objective-C's ending too. A file without `#import`, `@interface` and `//` counts as MATLAB.
