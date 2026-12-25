# C++

Say in a comment above a function what its numbers may be:

```cpp
// rattle: (total: Money, seats: Seats) -> int
int each(int total, int seats) {
  return total / seats;
}
```

`Seats` is `1 <= self <= 500`, from the file [`rattle.types`](../rattle.types) that all languages share. So this never divides by zero, and
neither does anything it calls. A caller that may give `0` is told so before the program runs.

```sh
rattle-types            # checks everything below this folder
```

Examples, each with mistakes put there on purpose (`want`): [`fares.cpp`](examples/fares.cpp), [`stock.cpp`](examples/stock.cpp). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In C++

- Overflow of a signed number is undefined behaviour, so it is a problem. An unsigned one goes round.
- `xs[i]` of a `std::vector` outside its items is undefined behaviour, and a problem here.
- References to a list are read as the list; other pointers are not followed yet.
