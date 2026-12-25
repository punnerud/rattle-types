# R

Say in a comment above a function what its numbers may be:

```r
# rattle: (total: Money, seats: Seats) -> int
each <- function(total, seats) {
  total %/% seats
}
```

`Seats` is `1 <= self <= 500`, from the file [`rattle.types`](../rattle.types) that all languages share. So this never divides by zero, and
neither does anything it calls. A caller that may give `0` is told so before the program runs.

```sh
rattle-types            # checks everything below this folder
```

Examples, each with mistakes put there on purpose (`want`): [`fares.R`](examples/fares.R), [`stock.R`](examples/stock.R). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In R

- `int` has 32 bits. A result that may not fit is a problem: R would give `NA`. The lowest number of 32 bits is `NA` in R and counts as not fitting.
- `%/%` and `%%` round down, and **bind tighter than `*`**: `a * b %/% c` is `a * (b %/% c)`. The check knows, and has found that mistake in our own example.
- Lists start at 1. `1:n` counts down when `n` is 0, so it is refused: write `seq_len(n)` or `seq_along(xs)`.
