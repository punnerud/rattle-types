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

```sh
rattle-types            # checks everything below this folder
```

Examples, each with mistakes put there on purpose (`want`): [`fares.rb`](examples/fares.rb), [`stock.rb`](examples/stock.rb). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In Ruby

- Whole numbers have no upper end. `/` and `%` round down.
- `xs[-1]` is the last item, and is allowed where the list has one. Outside the list Ruby gives `nil`; here it is a problem.
- `xs.each`, `(0...n).each`, `n.times`, `while` and the short `... if ...` are read.
