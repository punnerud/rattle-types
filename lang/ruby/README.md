# Ruby

Say in a comment above a function what its numbers may be:

```ruby
# rattle: (total: Money, seats: Seats) -> int
def each(total, seats)
  total / seats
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

No Ruby tools are needed for the check. In GitHub Actions: `uses: punnerud/rattle-types@main` with `full: true`.

Examples, each with mistakes put there on purpose (`want`): [`fares.rb`](examples/fares.rb), [`stock.rb`](examples/stock.rb). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In Ruby

- Whole numbers have no upper end. `/` and `%` round down.
- `xs[-1]` is the last item, and is allowed where the list has one. Outside the list Ruby gives `nil`; here it is a problem.
- `xs.each`, `(0...n).each`, `n.times`, `while` and the short `... if ...` are read.
