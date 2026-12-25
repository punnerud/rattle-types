// rattle: (name: text) -> text
function label(name) {
    return "seat " + name;
}
// rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
function rate(total, n, kind) {
    if (kind === "group") {
        return Math.trunc(total / n); // want
    }
    return total;
}
