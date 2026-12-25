# Object Pascal

Say in a comment above a function what its numbers may be:

```pascal
// rattle: (total: Money, seats: Seats) -> int
function Each(total, seats: Integer): Integer;
begin
  Result := total div seats;
end;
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

No Object Pascal tools are needed for the check. In GitHub Actions: `uses: punnerud/rattle-types@main` with `full: true`.

Examples, each with mistakes put there on purpose (`want`): [`fares.pas`](examples/fares.pas), [`stock.pas`](examples/stock.pas). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In Object Pascal

- Free Pascal and Delphi. `int` has 32 bits. A result that may not fit is a problem: what happens then depends on a switch of the compiler.
- `div` and `mod` cut towards 0. `Length(xs)` and `High(xs)` are read.
- The rattle line stands above the function in the `implementation` part.
