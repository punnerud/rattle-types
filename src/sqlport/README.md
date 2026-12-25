# sqlport: a first SQL adapter, with the planner as rewrite rules

SQL is a tree too. This folder has two layers:

1. **A query is a tree with a stable hash.** A stated subset of SQLite's `SELECT` is parsed and lowered to a small
   relational algebra. Two spellings of one query get one hash.
2. **The planner is a set of tree-to-tree rewrite rules, and each rule is a claim:** "these two trees give the same
   rows". A claim is either proved (AnTT said yes) or only tested, and says which. A plan is a chain of rule
   applications from the query's tree. It is stored under the hash of the query tree together with the hash of the
   schema, and found again only by that exact key.

SQLite is the reference implementation: Python's `sqlite3` module (SQLite 3.55.0 here) for everything, and
`/usr/bin/sqlite3` (3.51.0) as a second version on request. Python 3.12 or later, standard library only. Nothing
here edits `shared/` or any other folder; see [NOTES.md](NOTES.md).

## What is here

| File | What it does |
|---|---|
| `algebra.py` | The schema record, the expressions, the nine operators, the text and hash of a tree, column types |
| `parse.py` | SQL text to a tree: tokens, an operator-precedence parser with SQLite's precedence, name resolution, refusals by name |
| `evaluate.py` | The reference evaluator, and `admits`: which answers a tree allows (order, ties, LIMIT) |
| `tosql.py` | A tree back to SQLite SQL (also trees that no query text ever had), and the schema as `CREATE` statements |
| `gen.py` | Random schemas, data with NULLs and duplicates, random queries; the spelling of a query is drawn apart from the query |
| `harness.py` | The evaluator and the parser against SQLite: random queries, spellings, corner cases, refusals |
| `rules.py` | The rewrite rules with their side conditions, and the statuses read from AnTT's recorded run |
| `ruletest.py` | Every rule applied wherever it matches, rows before and after, in the evaluator and in SQLite |
| `faults.py`, `planted.py` | 22 planted faults (evaluator, parser, side conditions, wrong rules); each must be caught |
| `planner.py` | Cost, search, plans stored by hash, lookup that replays the chain, SQLite's `EXPLAIN QUERY PLAN` beside ours |
| `antt/src/Rules.antt` | The model and the proofs. `antt/check.sh` checks them in a copy under `scratch/sqlport/antt` |
| `antt/wrong/Wrong.antt` | Three false claims that AnTT must refuse |
| `antt/accepted.json` | What AnTT said in the last run of `antt/check.sh`, with the SHA-256 of the checked text |
| `check_all.sh` | All of the above in a row |

## The subset

```
SELECT [DISTINCT | ALL] item, ..          item: *  |  alias.*  |  expr [[AS] name]
FROM table [[AS] alias]
     { , table | [INNER | CROSS] JOIN table [ON expr] | LEFT [OUTER] JOIN table [ON expr] }
[WHERE expr] [GROUP BY expr, ..] [ORDER BY expr [ASC | DESC], ..] [LIMIT integer]

expr: integer and text literals, NULL, TRUE, FALSE, columns (name or alias.name), ( ),
      unary - +,  * / %,  + -,  < <= > >=,  = == != <>,  IS [NOT] NULL,  [NOT] IN (expr, ..),
      [NOT] BETWEEN a AND b,  NOT, AND, OR,  COUNT(*) COUNT(e) SUM(e) MIN(e) MAX(e)
```

Columns are declared `INTEGER` or `TEXT`, with or without `NOT NULL`. A table may have a primary key (one column or
several) and indexes (unique or not). Values are 64-bit integers, texts and NULL, with three-valued logic.

**Refused, each by a name** (`parse.REFUSALS`; `harness.py` has at least one example query for every name and checks
that it is refused by that name): `subquery`, `compound select`, `CTE`, `window function`, `collation`, `float`,
`literal` (hex, blob, an integer beyond 64 bits, a parameter), `function` (anything but the four aggregates with one
argument; `DISTINCT` inside one), `operator` (`||`, bit operators, `LIKE`, `GLOB`, `CASE`, `CAST`, `EXISTS`, `IS` with
anything but `NULL`, the postfix `ISNULL` / `NOTNULL` / `NOT NULL`), `join` (`NATURAL`, `USING`, `RIGHT`, `FULL`, an
`ON` that names a table to its right), `HAVING`, `OFFSET` (also a `LIMIT` that is no plain integer literal >= 0),
`ordering` (see below), `bare column`, `aggregate` (nested, or in `WHERE` / `ON` / `GROUP BY`), `affinity`,
`text as a number`, `empty IN`, `unknown column`, `ambiguous column`, `unknown table`, `identifier` (backtick and
bracket quoting; `rowid`), `syntax`.

Some of these SQLite accepts and gives a meaning that the subset does not want to carry:

- `ordering`: an integer literal as an `ORDER BY` or `GROUP BY` term is a column *position* to SQLite, so every
  constant term is refused. With `DISTINCT`, an `ORDER BY` term must be an output expression. An output alias used
  for two columns cannot be an `ORDER BY` term. `NULLS FIRST / LAST` is refused.
- `bare column`: SQLite lets an aggregate query select a column that is not grouped, and takes it from some row.
- `unknown column`: SQLite also looks for output aliases in `WHERE`, and reads an unknown name in double quotes as a
  text. Here an unknown name is always refused.
- `operator`: `a IS NULL < b` is `a IS (NULL < b)` to SQLite, because its rule is `expr IS expr`. So an operator
  that binds tighter than `=` right after `IS [NOT] NULL` is refused.

### Type affinity: what is relied on, and what is refused

The subset is built so that SQLite never converts a value. These are the rules it rests on:

1. A column declared `INTEGER` has INTEGER affinity and one declared `TEXT` has TEXT affinity. An integer stored in
   the first and a text stored in the second are kept as they are. **The data must obey the declared types**: SQLite
   does not enforce them (tables are not `STRICT`), and a text in an `INTEGER` column is outside the model.
   `harness.connect` reads every table back and fails if SQLite stored anything else than it was given.
2. A comparison (`=`, `<`, `IN`, `BETWEEN`, ..) between two integers is numeric, and between two texts it is
   `memcmp` of the UTF-8 bytes (the BINARY collation), which is the order of code points, so Python's `str` order.
   Affinity conversion happens only between a number and a text; that comparison is refused (`affinity`).
3. Arithmetic, `AND`, `OR`, `NOT`, `WHERE`, `ON` and `SUM` take integers and NULL only. A text there would be
   converted to a number; it is refused (`text as a number`).
4. A comparison gives the integer 1 or 0 (or NULL) and may be used as a number; any non-zero integer is true.
5. `NULL` fits both types. A value passing through a subquery (as `tosql.py` prints one) may lose its column's
   affinity; by rule 2 that changes nothing.

### Integers, as SQLite has them (checked, not assumed)

`harness.py` runs every pair of 18 edge values through `+ - * / %` and three comparisons, in the evaluator and in
SQLite:

- `+`, `-`, `*` and unary minus that leave 64 bits give a **REAL** in SQLite. So does `-9223372036854775808 / -1`,
  while `-9223372036854775808 % -1` is 0. Floats are outside the subset: the evaluator raises `Overflow`, and the
  check is that SQLite gave a REAL (or an error) exactly there.
- `/` truncates toward zero; `%` has the sign of the dividend; a zero divisor gives NULL for both.
- `SUM` that overflows raises an error (`integer overflow`), in the order SQLite meets the rows. The evaluator
  refuses whenever some order would overflow.
- `9223372036854775808` is a REAL literal, but `-9223372036854775808` is an integer. The parser has that one case.

A random query whose evaluation meets an overflow is counted and not compared (about 1% of the random queries; the
generator plants large values on purpose).

## The algebra

It stands **beside** `shared/tree.py`, not on it. That tree is the statements and expressions of an imperative
function, and its nodes mean Python-shaped things (`Cmp` is a chain, `Logic` returns an operand, there is no row).
DESIGN.md section 2 asks that every choice that differs has a name of its own; `=` under NULL and a bag of rows are
such choices. So no class is shared, and `shared/check.py` never sees these trees. What is shared is the form:
frozen nodes, one text per tree, SHA-256 under a format tag (as `shared/hashing.py`), exact identity by hash only
(as `index/`).

Expressions: `Lit(v)`, `Col(i)`, `Bin(op, l, r)` (add sub mul div mod), `Neg(e)`, `Cmp(op, l, r)` (eq ne lt le gt
ge), `And`, `Or`, `Not`, `IsNull(e)`, `In(e, items)`; inside an aggregate operator `Agg(fn, arg)`.

Operators, each a list of rows:

| Node | Rows |
|---|---|
| `Scan(table)` | the table |
| `IndexScan(table, index, eq, lo, hi)` | the rows whose first index columns equal `eq` and whose next index column lies in the range. Written only by the rule `index_scan`; printed with `INDEXED BY`, so SQLite fails if the index cannot serve it |
| `Filter(pred, X)` | the rows where `pred` is true (not 0, not NULL) |
| `Project(exprs, X)` | one row per row |
| `Join(kind, L, R, on)` | `inner` or `left`; columns of L, then of R; a left row without a match comes once with NULLs |
| `Aggregate(keys, aggs, X)` | columns: keys, then aggregates. No keys: exactly one row, also for no input. NULL keys are one group |
| `Sort(keys, X)` | NULL is the smallest value; rows with equal keys in any order |
| `Limit(n, X)` | the first n |
| `Distinct(X)` | NULL equals NULL |

**Columns are positions, never names**: `Col(i)` is the i-th column of the operator's input. Table aliases and
output names are not in the tree at all.

**Order.** The order of a result means something only above a `Sort`, and only through `Project` and `Limit`. A
`Sort` under anything else is forgotten. `evaluate.admits(result, rows)` says whether a list of rows is an answer
the tree allows: the same bag when there is no `Sort`; the same list when the sort keys tell all rows apart; any
order inside a run of equal keys; and for a `LIMIT`, any cut that the ties at its border allow. So "equal as lists
when ORDER BY fixes the order completely, as bags otherwise" is one test, and a `LIMIT` without a complete order is
compared exactly, not skipped.

**The schema record** (`algebra.Schema`): tables with columns (name, type, NOT NULL), primary key, indexes (name,
columns, unique). Its hash is part of every key: `key = H(schema hash, tree hash)`. Tables and indexes are sorted
by name; column order is kept (it is what `*` and the positions mean). The one column of an `INTEGER PRIMARY KEY` is
recorded as NOT NULL, because it is the rowid and SQLite never stores a NULL there.

### Normalisations

Done (`harness.py` checks each one, on fixed pairs and on random queries written three times with spelling drawn
apart from content):

- case of keywords and of names; white space and comments; a final `;`
- table alias names, output alias names, qualified or bare column names, names in double quotes
- optional words: `AS`, `INNER`, `OUTER`, `ASC`, `ALL`; `,` = `CROSS JOIN` = `JOIN` without `ON` = `JOIN .. ON TRUE`
- `==` and `=`; `!=` and `<>`; `TRUE` / `FALSE` and 1 / 0; unary `+`
- redundant parentheses; `-5`, `-(5)` and `(- 5)` are one literal
- `a BETWEEN x AND y` is `a >= x AND a <= y`; `a NOT IN (..)` is `NOT (a IN (..))`; `a IS NOT NULL` is `NOT (a IS NULL)`
- `*` and `alias.*` are the columns they stand for, and a select list that is exactly the input's columns in order
  is no `Project` at all (`SELECT a, b FROM t` = `SELECT * FROM t`)
- an `ORDER BY` term that names an output alias is that output's expression

Not done (two such queries have two hashes, and each gets its own plan):

- commuted operands (`a + 1` and `1 + a`, `a = b` and `b = a`), turned comparisons (`a > b` and `b < a`)
- the order and grouping of `AND` / `OR` chains, the order of an `IN` list, double negation
- constant arithmetic (`2 + 1` and `3`); this is the rule `const_fold`, not a normalisation
- `JOIN .. ON p` and `, .. WHERE p`; the order of the tables in `FROM`
- similarity: there is no fingerprint for SQL trees (`index/features.py` has one for Python), only the exact hash

## The rules

A rule's claim: on every database of the schema, every answer that the rewritten tree allows is an answer that the
original tree allows. For all rules but `limit_left_join` the claim also holds the other way round (`exact`).

Status `proved` means: AnTT accepted a proof of the rule **over a small model** (`antt/src/Rules.antt`: a relation
is a list, a row is any type, an expression is a function, SQL's truth values are a three-valued type, a filter
keeps a row when the predicate `holds`; joins are nested loops, and the left join pads with `missing`). Equal lists
are equal bags, so the theorems are stronger than the claims. **The step from the model to `evaluate.py` is tested,
not proved** (the same tests as for every other rule, plus a check that the evaluator's AND, OR and IN are the
model's `and3`, `or3` and `in3`). A rule is labelled `proved` only if `antt/accepted.json` says `accepted` for the
very text of `Rules.antt` that is in the folder (by SHA-256), lists every theorem the rule names, and the theorems
cover all of the rule's claim. `const_fold` names two theorems for a part of its claim and stays `tested`.

| Rule | Claim | Side conditions | Status | Theorems |
|---|---|---|---|---|
| `filter_merge` | `Filter(p, Filter(q, X)) = Filter(q AND p, X)` | none | proved | `where-where` (from `keep-keep`, `and3-true`) |
| `filter_split` | `Filter(a AND b, X) = Filter(b, Filter(a, X))` | none | proved | `where-where` |
| `filter_true` | `Filter(c, X) = X` | c is an integer literal other than 0 | proved | `keep-all` |
| `filter_through_project` | `Filter(p, Project(es, X)) = Project(es, Filter(p[es], X))` | none; `p[es]` is p with each column replaced by its expression | proved | `keep-map` |
| `push_filter_join` | `Filter(p, Join(L, R, on)) = Join(Filter(p, L), R, on)`, or `= Join(L, Filter(p, R), on)` | into L: p reads only L's columns; inner **or left** join. Into R: p reads only R's columns (at least one) and the join is **inner** | proved | `keep-join-left`, `keep-join-right`, `keep-left_join-left` |
| `push_on_join` | `Join(L, R, c AND rest) = Join(L, Filter(c, R), rest)`, or `= Join(Filter(c, L), R, rest)` | c is a conjunct of the ON that reads a column. Into R: only R's columns; inner **or left** join. Into L: only L's columns and the join is **inner** | tested | |
| `filter_into_join` | `Filter(p, Join(inner, L, R, on)) = Join(inner, L, R, on AND p)` | the join is inner | tested | |
| `left_to_inner` | `Filter(p, Join(left, L, R, on)) = Filter(p, Join(inner, L, R, on))` | p is not true when all of R's columns are NULL (`rules.when_null`, a sound approximation over five abstract values) | tested | |
| `project_merge` | `Project(es, Project(fs, X)) = Project(es[fs], X)` | none | proved | `map-map` |
| `project_identity` | `Project(#0 .. #n-1, X) = X` | the list is exactly X's columns in order | proved | `map-id` |
| `project_prune` | `Project(es, Join(L, R, on)) = Project(es', Join(Project(used, L), Project(used, R), on'))` | each side keeps the columns that `es` or `on` read (its first column if none: SQL has no empty row); applies when a side loses a column | tested | |
| `join_commute` | `Join(inner, L, R, on) = Project(L's columns then R's, Join(inner, R, L, on'))` | the join is inner | tested | |
| `join_assoc` | `Join(inner, Join(inner, A, B, p), C, q) = Join(inner, A, Join(inner, B, C, q1), p AND q2)`, and back | **both** joins are inner; q1 is the conjuncts that read only B and C | tested | |
| `const_fold` | an operator on literals is its value; `0 AND x = 0`; `c OR x = 1` for a non-zero integer literal c | in `Filter`, `Project` and `ON` only (a constant must not become an ORDER BY or GROUP BY term); not folded when the value leaves 64 bits | tested | `and3-false`, `or3-true` for the second and third part |
| `in_single` | `a IN (x) = (a = x)` | the list has one item | proved | `in3-single` |
| `distinct_key` | `Distinct(X) = X` | X has a key (`rules.keys`): a PRIMARY KEY or UNIQUE index whose columns are **all NOT NULL**, carried through Filter, Sort, Limit, Project (if its columns survive), Join (both sides' keys together; the left side's alone under `one_match`), GROUP BY (its keys) | tested | |
| `count_notnull` | `COUNT(c) = COUNT(*)` | c is a column that is never NULL in the input (`rules.notnull`) | tested | |
| `index_scan` | `Filter(p, Scan(t)) = Filter(rest, IndexScan(t, index, eq, lo, hi))` | p's conjuncts have `column = literal` for a prefix of the index's columns and/or `< <= > >=` against literals for the next column; no literal is NULL; those conjuncts leave p | tested | |
| `limit_pushdown` | `Limit(n, Project(es, X)) = Project(es, Limit(n, X))`; `Limit(n, Limit(m, X)) = Limit(min(n, m), X)` | none. Never through a Filter, DISTINCT or GROUP BY | proved | `take-map`, `take-take` |
| `limit_left_join` | `Limit(n, Join(left, L, R, on)) -> Join(left, Limit(n, L), R, on)`; `Limit(n, Sort(k, Join(left, L, R, on))) -> Sort(k, Join(left, Limit(n, Sort(k, L)), R, on))` | a **left** join; every left row meets at most one right row (`rules.one_match`: the ON equates a whole key of R with expressions of L); for the sorted form the sort keys read only L's columns. One direction only: the rewritten tree picks its rows earlier | tested | |

`rules.keys` holds a set of columns on which no two rows agree, NULL counted as equal to NULL. A PRIMARY KEY counts
only if its columns are NOT NULL: **SQLite lets a primary key that is not the rowid hold NULLs, any number of
them**, and a UNIQUE index likewise. Planting the opposite is one of the faults, and it is caught.

### Measured: the rule test

`python3 -m sqlport.ruletest --cases 2000` (seed 1), run on the final code: 11,999 queries, each on 2 databases,
41 s. Every tree reached by one application of one rule at one place, plus two random chains of up to 6
applications per query, is compared with the query's own tree: well typed, the evaluator's rows, and SQLite's rows
for the SQL printed from the rewritten tree. "Overflow": not compared, because the evaluator met an integer
overflow in the original or the rewritten tree.

| Rule | Applications | Compared | Overflow | Failed | Status |
|---|---|---|---|---|---|
| `filter_merge` | 6,705 | 6,705 | 3 | 0 | proved |
| `filter_split` | 19,877 | 19,877 | 19 | 0 | proved |
| `filter_true` | 1,944 | 1,944 | 6 | 0 | proved |
| `filter_through_project` | 5,725 | 5,725 | 13 | 0 | proved |
| `push_filter_join` | 12,069 | 12,069 | 9 | 0 | proved |
| `push_on_join` | 10,263 | 10,263 | 17 | 0 | tested |
| `filter_into_join` | 12,269 | 12,259 | 31 | 0 | tested |
| `left_to_inner` | 5,707 | 5,707 | 15 | 0 | tested |
| `project_merge` | 10,688 | 10,683 | 31 | 0 | proved |
| `project_identity` | 586 | 586 | 4 | 0 | proved |
| `project_prune` | 5,178 | 5,177 | 17 | 0 | tested |
| `join_commute` | 55,762 | 55,741 | 129 | 0 | tested |
| `join_assoc` | 2,960 | 2,960 | 6 | 0 | tested |
| `const_fold` | 20,904 | 20,904 | 48 | 0 | tested |
| `in_single` | 9,918 | 9,918 | 12 | 0 | proved |
| `distinct_key` | 4,209 | 4,209 | 23 | 0 | tested |
| `count_notnull` | 1,491 | 1,491 | 15 | 0 | tested |
| `index_scan` | 6,705 | 6,705 | 3 | 0 | tested |
| `limit_pushdown` | 15,858 | 15,858 | 26 | 0 | proved |
| `limit_left_join` | 2,662 | 2,662 | 4 | 0 | tested |

An application is one rewritten tree on one database. About half of the random queries return no row on a given
database, so many of these comparisons are of empty answers.

### Measured: the proofs

`sqlport/antt/check.sh --no-cache`, on the final text: AnTT admitted all 50 declarations of `Rules.antt` (17
definitions of the model, 1 data type each for truth values and padded rows, 31 lemmas and theorems; 16 theorems
are public and recorded in `accepted.json`), in 2 to 12 s over three runs. In a second pass it refused all 3 false claims of
`wrong/Wrong.antt` (a LIMIT below a filter; NOT as in two-valued logic, refused at NULL; a right-side filter pushed
through a left join), each with a type mismatch; the script fails if any of them is admitted. A refused attempt
does not show that a claim is false; it shows that the checker does not accept just anything.

Nine rules are `proved` in the sense above: `filter_merge`, `filter_split`, `filter_true`,
`filter_through_project`, `push_filter_join` (all three forms, the left-join case included), `project_merge`,
`project_identity`, `in_single`, `limit_pushdown`. Eleven are `tested`. No proof was attempted for the eleven; none
was tried and failed. One proof was refused on the way (a missing `unfolding` line in `keep-join-right`) and was
corrected.

## Measured: the harness

`python3 -m sqlport.harness --cases 2000 --cli` (seed 1), run on the final code, 25 s:

| Check | Result |
|---|---|
| random queries lowered | 31,973 (27 more refused: the generator sometimes writes `(- 9223372036854775808)`) |
| compared with SQLite 3.55.0, as query text and as SQL printed from the tree | 31,657, 0 mismatches; 128,863 rows |
| of those, with an order (`Sort` on top) | 13,987 |
| of those, with a LIMIT | 10,424 |
| not compared: integer overflow in the evaluator | 316 |
| compared with `/usr/bin/sqlite3` 3.51.0 (printed SQL) | 31,657, 0 mismatches |
| spelling: one query written three times | 3,994 queries, 7,618 spellings that differ as text, always one hash; 3,994 distinct trees |
| spelling: fixed pairs | 20 of 20 as stated (5 + 9 same, 6 different) |
| integer edges | 1,698 equal, 266 where the evaluator says overflow and SQLite gives a REAL or an error |
| precedence, expressions without parentheses | 5,138 equal; 862 refused, of which 592 SQLite reads (an operator after `IS NULL`) and 270 SQLite refuses too |
| names (ORDER BY aliases, aggregates over nothing, text order, comments) | 50 equal |
| refusals | 70 of 70 by the expected name, every name with an example |
| SQLite's rules for keys (a text PRIMARY KEY holds NULLs, the rowid never, a UNIQUE index does) | 3 of 3 |
| the evaluator's AND, OR, IN against the AnTT model's definitions | equal |

A case is one random schema (1 to 4 tables, 1 to 5 columns, keys, indexes), two databases (0 to 20 rows per table,
20% NULLs where allowed, repeated rows where the keys let them in) and 8 queries per database.

## Measured: the planted faults

`python3 -m sqlport.faults`, run on the final code, 25 s: with nothing planted all three checks pass at the same
size and seed; **22 of 22 faults are caught**.

- evaluator (10): `NOT NULL` is 1; a two-valued `AND`; `IN` that ignores a NULL in its list; `/` rounding down;
  `%` with the divisor's sign; `SUM` of nothing is 0; no row for an aggregate over nothing; NULLs sorted last;
  `DISTINCT` keeping every row with a NULL; a left join dropping unmatched rows
- parser (2): `=` on the level of `<`; `ORDER BY a` taken for the column when an output is named `a`
- rules and side conditions (10): a filter on the right side pushed through a LEFT join; an ON conjunct on the left
  side of a LEFT join used as a filter of the left side; join associativity across a left join; `a = a` folded to
  TRUE; a NULL dropped from an IN list (wrong under NOT); DISTINCT removed without a key; a key that may be NULL
  counted as a key; `COUNT(c)` as `COUNT(*)` for a nullable c; LIMIT pushed below a filter; an index range that
  includes an excluded bound

`NOT (a = b)` to `a <> b` is not among them: it is valid in three-valued logic.

## Plans by hash

`planner.py`:

- **cost**: rows read from tables by a nested-loop executor. A `Scan` reads its table, an `IndexScan` the rows it
  returns (at least 1), a join reads its left side once and its right side once for every left row. It is measured
  on the database at hand by running the tree in the evaluator; nothing is estimated.
- **search**: best first over rule applications, each tree once (by hash), 150 trees expanded.
- **record**: key, query tree hash, schema hash, the chain as (rule, path, alternative) steps, the result tree's
  hash, the status of every rule the chain uses, and the assumptions in the form of `shared/assume.py`
  (`rewrite` for a rule that is only tested, `model` for one proved over the model). `shared/assume.py` knows
  neither class and so grades every plan `guessed`; see NOTES.md.
- **lookup**: by the exact key only. The stored chain is never trusted: it is applied again step by step, every
  step must apply, and the end must have the recorded hash. A plan is correct whatever the data, as far as its
  rules are right; the cost only chose it, so on other data it may be slow, never wrong.

`python3 -m sqlport.planner`, run on the final code, on a schema of three tables (30, 60 and 80 rows). Every chosen
plan gives the rows of its query, in the evaluator and in SQLite. SQLite's plan is for information only; the two
cost models differ (SQLite probes the rowid and indexes inside a join, this planner's `IndexScan` takes literals
only).

| Query (shortened) | Rows read, before -> after | Steps | Our plan reads | SQLite's `EXPLAIN QUERY PLAN` |
|---|---|---|---|---|
| customers `WHERE city = 'Oslo' AND id > 5` | 30 -> 4 | 1 | customers via `customers_city` | SEARCH customers USING INDEX customers_city (city=? AND rowid>?) |
| orders JOIN customers, `city = 'Bergen' AND total > 500` | 1,860 -> 244 | 8 | orders, then per row customers via `customers_city` | SEARCH c USING INDEX customers_city; SEARCH o USING INDEX orders_cust |
| customers LEFT JOIN orders, `WHERE o.status = 'open' AND o.total < 200` | 1,830 -> 93 | 4 | orders via `orders_status_total`, then per row customers | SEARCH o USING INDEX orders_status_total (status=? AND total<?); SEARCH c USING INTEGER PRIMARY KEY |
| `SELECT DISTINCT id, name` from customers `WHERE city IN ('Tromso')` | 30 -> 2 | 2 | customers via `customers_city` | SEARCH c USING INDEX customers_city (city=?) |
| orders LEFT JOIN customers on its key, `ORDER BY total DESC LIMIT 5` | 1,860 -> 210 | 2 | orders, then per row customers | SCAN o; SEARCH c USING INTEGER PRIMARY KEY LEFT-JOIN; USE TEMP B-TREE FOR ORDER BY |
| three tables, `status = 'open' AND qty > 5` | 145,830 -> 400 | 9 | orders via `orders_status_total`, then customers, then items via `items_qty` | SEARCH i USING INDEX items_qty; SEARCH o USING INTEGER PRIMARY KEY; SEARCH c USING INTEGER PRIMARY KEY |
| orders `WHERE status = 'paid' AND total BETWEEN 100 AND 400 GROUP BY status` | 60 -> 9 | 1 | orders via `orders_status_total` | SEARCH orders USING COVERING INDEX orders_status_total (status=? AND total>? AND total<?) |

In the third query SQLite also turned the left join into an inner one (it starts from `o`), as `left_to_inner` does
here. In the fourth, `distinct_key` applies too (the DISTINCT is over a primary key), but it reads no fewer rows,
so the cost did not choose it. The lookup checks all pass: another spelling of a stored query is found; another
constant is not; the same query under a schema with one more index is not; a record whose chain was cut, one with a
step that does not apply, and one filed under another query's key are all refused; every stored plan replays.

## How to run

From the root of the repository. All of it is single-threaded; databases are in memory; the only files written are
`scratch/sqlport/plans.json`, the AnTT copy and cache under `scratch/sqlport/`, and `sqlport/antt/accepted.json`.

```sh
python3 -m sqlport.harness --cases 2000 --cli   # the evaluator and the parser against SQLite; --cli adds /usr/bin/sqlite3
python3 -m sqlport.ruletest --cases 2000        # every rule, rows before and after
python3 -m sqlport.faults                       # the planted faults
python3 -m sqlport.planner                      # plans, lookups, SQLite's plans beside ours
sqlport/antt/check.sh --no-cache                # AnTT on the proofs, in a copy; needs ../rattle built (or RATTLE=, ANTT=)
sqlport/check_all.sh --antt                     # all five, at low priority
```

The times in this file are of the commands run directly. `check_all.sh` runs them at low priority (`taskpolicy -b`),
where the last full run took about 11 minutes (harness 163 s, rule test 275 s) and gave the same counts.

`--seed S` picks other random cases for the harness and the rule test (default 1).

## What is not done

- **Proofs for eleven rules**, among them the ones a planner needs most: `join_commute`, `join_assoc`,
  `left_to_inner`, `distinct_key`, `index_scan`, `limit_left_join`. `join_commute` holds for bags and not for
  lists, so it needs a model of bags (permutations); the model here has lists only.
- **The step from the model to the evaluator** is tested. A proof would need the algebra itself as an AnTT data
  type with an evaluator, as `antt/src/Eval.antt` has for the Python core.
- **Side conditions** (`keys`, `one_match`, `notnull`, `when_null`) are code that is only tested; a wrong one makes
  a proved rule fire where its theorem does not apply. One planted fault is of this kind, and it is caught.
- **Costs are measured on one database**, not estimated from statistics. An index probe inside a join (the ON's
  column from the outer row) and a lookup by rowid or primary key are not operators here; SQLite uses both in most
  of the plans above. There is no sort or top-N cost, and a LIMIT does not stop a scan early.
- **The search** is a best-first walk with a fixed budget, not exhaustive, and commutes joins by wrapping them in
  a `Project`, which makes chains longer than they need to be.
- **The subset**: no subqueries, `HAVING`, `OFFSET`, `CASE`, text functions, floats, collations, `STRICT` or
  `WITHOUT ROWID` tables, expressions in indexes, partial indexes, descending indexes.
- **Queries that overflow** are counted, not compared: SQLite's REAL results are outside the model.
- **No fingerprint** for similar SQL trees, and plans are not in `index/`'s store; `planner.Plans` is a JSON file.
- **Other dialects**: `algebra.DIALECT` is part of every hash, and every rule above was tested against SQLite only.
- SQLite's own behaviour is the reference for what was tested: versions 3.55.0 (Python's module) and 3.51.0 (the
  command-line program, on the printed SQL of the random queries only).
