// rattle: (name: text) -> text
func label(_ name: String) -> String {
    return "seat " + name
}
// rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
func rate(_ total: Int, _ n: Int, _ kind: String) -> Int {
    if kind == "group" {
        return total / n // want
    }
    return total
}
