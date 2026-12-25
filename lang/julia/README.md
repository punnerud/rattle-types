# Julia

Say in a comment above a function what its numbers may be:

```julia
# rattle: (total: Money, seats: Seats) -> int
function each(total::Int, seats::Int)
    total ÷ seats
end
```

`Seats` is `1 <= self <= 500`, from the file [`rattle.types`](../rattle.types) that all languages share. So this never divides by zero, and
neither does anything it calls. A caller that may give `0` is told so before the program runs.

```sh
rattle-types            # checks everything below this folder
```

Examples, each with mistakes put there on purpose (`want`): [`fares.jl`](examples/fares.jl), [`stock.jl`](examples/stock.jl). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In Julia

- `int` has 64 bits and goes round when it is full. The check follows it round, so a value that may go round does not meet a type by luck.
- `÷`, `div` and `%` cut towards 0, `fld` and `mod` round down. The least number divided by -1 stops the program, and is a problem.
- Parameters need `::Int`, and lists `::Vector{Int}`. An `AbstractVector` may start anywhere, so it is refused.
- The last expression is the result. `for x in xs`, `1:n` and `eachindex(xs)` are read.
