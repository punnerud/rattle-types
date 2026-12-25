# Two made-up applications

`ferry/` sells tickets for a ferry line that does not exist, `bakery/` plans the day of a bakery that does not either. They are
written as such code usually is: SQLite, JSON and requests at the edge, arithmetic in the middle.

- The arithmetic has Rattle types and is covered in full: `ferry/fares.py`, `bakery/recipes.py`.
- The edge is marked `# rattle:weak`: `ferry/desk.py`, `bakery/orders.py`.
- Mistakes were put in on purpose. Each stands on a line that ends in `# want`, and must be an error; no other line may have one.

```sh
rtcheck types languages/python/examples
```

`cli/tests_python_types.py` checks that, and then runs both: six of the eight mistakes do crash (the other two give a number a type that it does not have), and every line that crashes had an error or a warning.
