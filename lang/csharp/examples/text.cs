class Text {
// rattle: (name: text) -> text
static string label(string name) {
    return "seat " + name;
}
// rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
static int rate(int total, int n, string kind) {
    if (kind == "group") {
        return total / n; // want
    }
    return total;
}
}
