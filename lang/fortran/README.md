# Fortran

Say in a comment above a function what its numbers may be:

```fortran
! rattle: (total: Money, seats: Seats) -> int
integer function each(total, seats)
  integer, intent(in) :: total, seats
  each = total / seats
end function
```

`Seats` is `1 <= self <= 500`, from the file [`rattle.types`](../rattle.types) that all languages share. So this never divides by zero, and
neither does anything it calls. A caller that may give `0` is told so before the program runs.

```sh
rattle-types            # checks everything below this folder
```

Examples, each with mistakes put there on purpose (`want`): [`fares.f90`](examples/fares.f90), [`stock.f90`](examples/stock.f90). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In Fortran

- `int` has 32 bits. A result that may not fit is a problem: what happens then is up to the compiler.
- `mod` cuts towards 0, `modulo` rounds down. Lists start at 1.
- Functions with `result(...)` or their own name as the result, `do i = a, b`, `do while` and `if` are read.
