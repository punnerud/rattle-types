# Maps

A map, dictionary or hash table is written `[text: Money]` or `[int: Money]` in the line. A value is read only where its key is there:

```python
# rattle: (prices: [text: Money], name: text) -> Money
def price(prices, name):
    if name in prices:
        return prices[name]            # shown: the key is there
    return prices.get("other", 0)      # a value for when it is not
```

Without the test, `prices[name]` is a problem: "the key may not be there". That holds also where the language gives null, nil or undefined and no error.

| Language | Is it there | Its value | Or something else |
|---|---|---|---|
| Python | `k in m` | `m[k]` | `m.get(k, 0)` |
| JavaScript, TypeScript | `m.has(k)` on a `Map` | `m.get(k)`, `m.get(k)!` | `m.get(k) ?? 0` |
| Java | `m.containsKey(k)` | `m.get(k)` | `m.getOrDefault(k, 0)` |
| Kotlin | `k in m`, `m[k] != null` | `m.getValue(k)`, `m[k]!!` | `m[k] ?: 0` |
| C# | `m.ContainsKey(k)` | `m[k]` | `m.GetValueOrDefault(k, 0)` |
| C++ | `m.contains(k)` | `m.at(k)` | |
| Go | | | `m[k]`, which is 0 without the key |
| Ruby | `m.key?(k)` | `m[k]`, `m.fetch(k)` | `m.fetch(k, 0)` |
| PHP | `isset($m[$k])` | `$m[$k]` | `$m[$k] ?? 0` |
| Swift | `m[k] != nil` | `m[k]!` | `m[k] ?? 0` |
| Rust | `m.contains_key(k)` | `m[k]` | |
| Scala | `m.contains(k)` | `m(k)` | `m.getOrElse(k, 0)` |
| Dart | `m.containsKey(k)` | `m[k]!` | `m[k] ?? 0` |
| Julia | `haskey(m, k)` | `m[k]` | `get(m, k, 0)` |
| PowerShell | `$m.ContainsKey($k)` | `$m[$k]` | |

- A map is only a parameter, and is only read: no storing, no removing, no loop over it, no second name for it. It may be handed on to a checked function.
- C++'s `m[k]` is refused, for it puts a 0 into the map. So is a plain JavaScript object used as a map.
- Java: two values from a map are objects, and `==` between them asks whether they are the same object. That is refused, and so are variables of type `Integer`.
- The line promises that the values are what it says. A null that a Java map holds is not seen.
- Not translated to other languages yet.
