# SQL

Not a check of your queries. [`sqlport/`](../../src/sqlport/README.md) reads a subset of SQLite's `SELECT` into a tree with a stable
hash, and treats a query planner's rewrites as claims: "these two trees give the same rows". Each is proved with Rattle's proof
checker or only tested, and says which. `rtcheck check` does not read `.sql` files.
