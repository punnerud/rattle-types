# SQL

Say in a comment above a function what its numbers may be:

```sql
-- rattle: (total: Money, seats: Seats) -> int
create function each(total int, seats int) returns int language sql immutable
return total / seats;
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

No SQL tools are needed for the check. In GitHub Actions: `uses: punnerud/rattle-types@main` with `full: true`.

Examples, each with mistakes put there on purpose (`want`): [`fares.sql`](examples/fares.sql), [`stock.sql`](examples/stock.sql). How to install, and what a rattle
line can say: [the front page](../../README.md).

## MySQL, MariaDB and SQLite

The tool sees from the text of a file which SQL it is. To say it yourself: `-- rattle:dialect mysql` (or `sqlite`, `postgresql`).

| | What is read | Division by 0 | Too large a number |
|---|---|---|---|
| PostgreSQL | `create function ... language sql return ...` | an error | an error |
| [PL/pgSQL](examples/plpgsql.sql) | `create function ... as $$ declare ... begin ... end; $$ language plpgsql` with `:=`, `if`/`elsif`, `while`, `for i in a..b`, `exit`, `continue` | an error | an error |
| [MySQL, MariaDB](examples/mysql.sql) | `create function` with `return`, or `begin ... end` with `declare`, `set`, `if`, `while` | `NULL`, without a word | an error, or cut to fit |
| [SQLite](examples/sqlite.sql) | `-- name: f` above a `select` with `:name` parameters | `NULL`, without a word | becomes a fraction, without a word |

All of these are problems to the tool. In MySQL write `DIV`: `/` gives a rounded decimal and is refused. In SQLite the types of the
parameters are trusted: binding a text or a fraction to one is not seen. Tables and their columns are not read.

PL/pgSQL is read for whole numbers and booleans. `raise exception`, `select ... into`, arrays and `exception` blocks are not, and are named
if you use them. Random functions are run in a real PostgreSQL, and in Python after translation, and have to give the same numbers
([`tests_sql.py`](../../src/cli/tests_sql.py)).

```sql
-- rattle: (total: Money, seats: Seats) -> int
-- name: each_seat
select :total / :seats;
```

## In SQL

- PostgreSQL's `create function ... language sql immutable return ...`. `int` has 32 bits. A result that may not fit is a problem: the query would fail.
- `case`, `least`, `greatest`, `cardinality` and items of arrays are read. Arrays start at 1; outside, SQL gives `NULL`, and here that is a problem.
- Queries over tables are not checked. The rules of query plans are, in [`src/sqlport/`](../../src/sqlport/README.md).
