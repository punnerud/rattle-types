// rattle: (name: text) -> text
function label(name: string): string {
    return "seat " + name;
}
// rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
function rate(total: number, n: number, kind: string): number {
    if (kind === "group") {
        return Math.trunc(total / n); // want
    }
    return total;
}
