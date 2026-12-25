"""A tiny planner, and plans kept by hash.

    python3 -m sqlport.planner            # a demonstration on one schema, with SQLite's own plans beside ours

  cost     rows read from tables by a nested-loop executor: a Scan reads its table, an IndexScan the rows it returns
           (at least 1), a join reads its left side once and its right side once for every left row. Measured on the
           database at hand by running the tree in the evaluator; nothing is estimated
  search   best first over rule applications (rules.py), each tree once (by hash), until `budget` trees were expanded
  record   (key, query tree hash, schema hash, chain of (rule, path, alternative), result tree hash, the rules the
           chain uses with the status of each: a plan is as trustworthy as its least trusted rule)
  lookup   by key only: the hash of the schema with the hash of the query tree, both exact. A stored chain is never
           trusted: it is applied again, step by step, and must apply and end in the recorded result hash

A plan is correct whatever the data: the cost only chooses between chains of rules. So a stored plan may be slow on
other data, never wrong (as far as its rules are right).
"""
import heapq
import json
import pathlib
import random
import sys

from .algebra import Column, Index, IndexScan, Join, Scan, children, key, schema, schema_hash, table, tree_hash
from .evaluate import admits, run
from .harness import connect, sqlite_rows
from .parse import lower
from .rules import RULES, applications, apply
from .tosql import sql as to_sql

SCRATCH = pathlib.Path(__file__).resolve().parent.parent / "scratch" / "sqlport"


class Cost:
    def __init__(self, db, sch):
        self.db, self.sch, self.memo, self.costs = db, sch, {}, {}

    def rows(self, n):
        return len(run(n, self.db, self.sch, self.memo).rows)

    def of(self, n):
        if n not in self.costs:
            if isinstance(n, Scan):
                c = len(self.db[n.table])
            elif isinstance(n, IndexScan):
                c = max(1, self.rows(n))
            elif isinstance(n, Join):
                c = self.of(n.left) + self.rows(n.left) * self.of(n.right)
            else:
                c = self.of(n.child)
            self.costs[n] = c
        return self.costs[n]


def search(tree, sch, db, budget=150):
    """(best tree, chain, cost of the query's tree, cost of the best, trees seen)."""
    cost = Cost(db, sch)
    start = cost.of(tree)
    seen = {tree_hash(tree)}
    best = (start, 0, tree, ())
    heap, tick = [(start, 0, 0, tree, ())], 0
    while heap and budget > 0:
        c, steps, _, cur, chain = heapq.heappop(heap)
        budget -= 1
        for name, path, k, new in applications(cur, sch):
            h = tree_hash(new)
            if h in seen:
                continue
            seen.add(h)
            tick += 1
            item = (cost.of(new), steps + 1, tick, new, chain + ((name, path, k),))
            heapq.heappush(heap, item)
            if item[:2] < best[:2]:
                best = (item[0], item[1], new, item[4])
    return best[2], best[3], start, best[0], len(seen)


def replay(tree, sch, chain):
    """The tree after the chain, or None if a step does not apply."""
    for step in chain:
        tree = apply(tree, sch, (step[0], tuple(step[1]), step[2]))
        if tree is None:
            return None
    return tree


class Plans:
    """Stored plans: {key: record}."""

    def __init__(self, path=None):
        self.path, self.plans = path, {}
        if path and pathlib.Path(path).exists():
            self.plans = json.loads(pathlib.Path(path).read_text())

    def save(self):
        pathlib.Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(self.path).write_text(json.dumps(self.plans, indent=1, sort_keys=True))

    def record(self, sch, tree, chain, result, costs=None):
        used = sorted({s[0] for s in chain})
        rec = {"query": tree_hash(tree), "schema": schema_hash(sch), "chain": [[s[0], list(s[1]), s[2]] for s in chain],
               "result": tree_hash(result), "rules": {n: RULES[n].status for n in used}, "costs": costs,
               "assumes": assumptions(used), "grade": grade(assumptions(used))}
        self.plans[key(sch, tree)] = rec
        return rec

    def lookup(self, sch, tree):
        """(the planned tree, the record) on an exact match whose chain still applies; else (None, why)."""
        rec = self.plans.get(key(sch, tree))
        if rec is None:
            return None, "no plan under this key"
        if rec["query"] != tree_hash(tree) or rec["schema"] != schema_hash(sch):
            return None, "the record is filed under a key that is not its own"
        out = replay(tree, sch, rec["chain"])
        if out is None:
            return None, "a step of the stored chain does not apply"
        if tree_hash(out) != rec["result"]:
            return None, "the stored chain ends in another tree than recorded"
        return out, rec


def assumptions(rules):
    """What a chain rests on, as (class, text) pairs in the form of shared/assume.py. The two classes are sqlport's
    own: `rewrite` for a rule that was only tested, `model` for a rule proved over the AnTT model (the step from
    the model to the evaluator is tested). shared/assume.py knows neither, so it grades both as guessed."""
    return [["model" if RULES[n].status == "proved" else "rewrite",
             f"{n}: " + ("the AnTT model is what the evaluator does" if RULES[n].status == "proved" else "tested, not proved")]
            for n in rules]


def grade(assumes):
    from shared.assume import grade as shared_grade
    return shared_grade([tuple(a) for a in assumes])


def scans(n):
    """The tables a tree reads, in the order a nested-loop executor would: `t` for a scan, `t via index`."""
    if isinstance(n, Scan):
        return [n.table]
    if isinstance(n, IndexScan):
        return [f"{n.table} via {n.index}"]
    return [s for c in children(n) for s in scans(c)]


def demo_schema():
    return schema([
        table("customers", [Column("id", "int", True), Column("name", "text", True), Column("city", "text", False)],
              pk=("id",), indexes=[Index("customers_city", ("city",), False)]),
        table("orders", [Column("id", "int", True), Column("cust", "int", True), Column("total", "int", False),
                         Column("status", "text", True)], pk=("id",),
              indexes=[Index("orders_cust", ("cust",), False), Index("orders_status_total", ("status", "total"), False)]),
        table("items", [Column("order_id", "int", True), Column("product", "text", True), Column("qty", "int", False)],
              pk=("order_id", "product"), indexes=[Index("items_qty", ("qty",), False)]),
    ])


def demo_data(seed=3):
    r = random.Random(seed)
    cities = ["Oslo", "Bergen", "Tromso", "Bodo", None]
    customers = [(i, f"c{i}", r.choice(cities)) for i in range(1, 31)]
    orders = [(i, r.randint(1, 30), r.choice([None, r.randint(1, 900)]) if r.random() < 0.1 else r.randint(1, 900),
               r.choice(["open", "paid", "paid", "sent"])) for i in range(1, 61)]
    items = sorted({(r.randint(1, 60), r.choice("abcdefgh")): r.choice([None, 1, 2, 3, 5, 8]) for _ in range(90)}.items())
    return {"customers": customers, "orders": orders, "items": [(o, p, q) for (o, p), q in items]}


QUERIES = [
    "SELECT name FROM customers WHERE city = 'Oslo' AND id > 5",
    "SELECT o.id, c.name FROM orders o JOIN customers c ON o.cust = c.id WHERE c.city = 'Bergen' AND o.total > 500",
    "SELECT c.name, o.total FROM customers c LEFT JOIN orders o ON o.cust = c.id WHERE o.status = 'open' AND o.total < 200",
    "SELECT DISTINCT c.id, c.name FROM customers c WHERE c.city IN ('Tromso')",
    "SELECT o.id, c.name FROM orders o LEFT JOIN customers c ON c.id = o.cust ORDER BY o.total DESC LIMIT 5",
    "SELECT c.name, i.product FROM customers c, orders o, items i WHERE o.cust = c.id AND i.order_id = o.id "
    "AND o.status = 'open' AND i.qty > 5",
    "SELECT status, COUNT(id), SUM(total) FROM orders WHERE status = 'paid' AND total BETWEEN 100 AND 400 GROUP BY status",
]


def main(argv):
    sch, db = demo_schema(), demo_data()
    conn = connect(sch, db)
    conn.execute("ANALYZE")
    store = Plans(SCRATCH / "plans.json")
    store.plans = {}
    ok = True
    print(f"schema {schema_hash(sch)[:16]}, rows: " + ", ".join(f"{t} {len(rows)}" for t, rows in db.items()))
    for text in QUERIES:
        tree, _ = lower(text, sch)
        best, chain, before, after, seen = search(tree, sch, db)
        store.record(sch, tree, chain, best, [before, after])
        base = run(tree, db, sch)
        same = admits(base, run(best, db, sch).rows)
        got = sqlite_rows(conn, to_sql(best, sch))
        same = same and not isinstance(got, tuple) and admits(base, got)
        ok = ok and same
        print(f"\n{text}\n  key {key(sch, tree)[:16]}  cost {before} -> {after} rows read, {len(chain)} steps, {seen} trees seen;"
              f" rows {'as the query' if same else 'DIFFER'} ({len(base.rows)})")
        print("  chain: " + (", ".join(f"{n}@{'.'.join(map(str, p)) or 'root'}" + (f"#{k}" if k else "") for n, p, k in chain) or "none"))
        print("  rests on: " + (", ".join(f"{n} ({RULES[n].status})" for n in sorted({s[0] for s in chain})) or "nothing")
              + f"; grade by shared/assume.py: {store.plans[key(sch, tree)]['grade']}")
        print("  reads: " + ", then for each row ".join(scans(best)))
        print("  SQLite's plan for the query text: " + "; ".join(r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + text)))
    store.save()
    # lookups
    again = Plans(SCRATCH / "plans.json")
    checks = []
    t0, _ = lower(QUERIES[1], sch)
    t1, _ = lower("select  O.ID, cu.Name\nfrom orders as O inner join customers as cu on ((O.cust = cu.id)) "
                  "where cu.city == 'Bergen' and (O.total > 500);", sch)
    checks.append(("another spelling of a stored query is found", tree_hash(t0) == tree_hash(t1) and again.lookup(sch, t1)[0] is not None))
    t2, _ = lower(QUERIES[1].replace("500", "501"), sch)
    checks.append(("another constant is another query: not found", again.lookup(sch, t2)[0] is None))
    sch2 = schema(list(sch.tables[:-1]) + [table("orders", sch.table("orders").columns, pk=("id",),
                                                indexes=list(sch.table("orders").indexes) + [Index("orders_total", ("total",), False)])])
    checks.append(("the same query under a schema with one more index: not found", again.lookup(sch2, lower(QUERIES[1], sch2)[0])[0] is None))
    k = key(sch, t0)
    forged = Plans()
    forged.plans = {k: dict(again.plans[k], chain=again.plans[k]["chain"][:-1])}
    checks.append(("a record whose chain was cut is refused", forged.lookup(sch, t0)[0] is None))
    forged.plans = {k: dict(again.plans[k], chain=[["distinct_key", [], 0]] + again.plans[k]["chain"])}
    checks.append(("a record with a step that does not apply is refused", forged.lookup(sch, t0)[0] is None))
    forged.plans = {k: again.plans[key(sch, lower(QUERIES[0], sch)[0])]}
    checks.append(("a record filed under another query's key is refused", forged.lookup(sch, t0)[0] is None))
    checks.append(("every stored plan is found again and replays", all(again.lookup(sch, lower(q, sch)[0])[0] is not None for q in QUERIES)))
    print()
    for what, good in checks:
        print(f"  {'ok    ' if good else 'FAILED'} {what}")
        ok = ok and good
    print("planner: " + ("all checks pass" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
