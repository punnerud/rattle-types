// rattle: (name: text) -> text
String label(String name) {
  return "seat " + name;
}
// rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
int rate(int total, int n, String kind) {
  if (kind == "group") {
    return total ~/ n; // want
  }
  return total;
}
