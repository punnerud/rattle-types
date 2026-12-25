# Lua

Say in a comment above a function what its numbers may be:

```lua
-- rattle: (total: Money, seats: Seats) -> int
function M.each(total, seats)
  return total // seats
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

No Lua tools are needed for the check. In GitHub Actions: `uses: punnerud/rattle-types@main` with `full: true`.

Examples, each with mistakes put there on purpose (`want`): [`fares.lua`](examples/fares.lua), [`stock.lua`](examples/stock.lua). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In Lua

- `int` has 64 bits and goes round when it is full. The check follows it round, so a value that may go round does not meet a type by luck.
- `//` and `%` round down. Lists start at 1, and `#xs` is the length.
- `ipairs(xs)` and `for i = 1, #xs` are read. `xs[i]` outside the list gives `nil`; here it is a problem.
