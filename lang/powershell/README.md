# PowerShell

Say in a comment above a function what its numbers may be:

```powershell
# rattle: (total: Money, seats: Seats) -> int
function Get-Each([int]$total, [int]$seats) {
    return [math]::Truncate($total / $seats)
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

No PowerShell tools are needed for the check. In GitHub Actions: `uses: punnerud/rattle-types@main` with `full: true`.

Examples, each with mistakes put there on purpose (`want`): [`fares.ps1`](examples/fares.ps1), [`stock.ps1`](examples/stock.ps1). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In PowerShell

- `int` has 32 bits. A result that may not fit is a problem: PowerShell would turn it into a decimal number.
- `/` gives a decimal number, so a whole number is asked for: `[math]::Truncate($a / $b)` or `[math]::Floor`.
- `$xs[$i]` outside the list gives nothing and no error. Here it is a problem.
