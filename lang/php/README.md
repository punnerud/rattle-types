# PHP

Say in a comment above a function what its numbers may be:

```php
// rattle: (total: Money, seats: Seats) -> int
function each_(int $total, int $seats): int {
    return intdiv($total, $seats);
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

No PHP tools are needed for the check. In GitHub Actions: `uses: punnerud/rattle-types@main` with `full: true`.

Examples, each with mistakes put there on purpose (`want`): [`fares.php`](examples/fares.php), [`stock.php`](examples/stock.php). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In PHP

- `int` has 64 bits. A result that may not fit is a problem: PHP would turn it into a decimal number.
- Whole division is `intdiv(a, b)`; `%` takes its sign from the left side.
- A key that is not there is a problem and not a warning.
