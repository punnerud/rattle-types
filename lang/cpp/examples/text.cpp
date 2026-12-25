#include <string>
// rattle: (name: text) -> text
std::string label(const std::string &name) {
    return "seat " + name;
}
// rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
int rate(int total, int n, const std::string &kind) {
    if (kind == "group") {
        return total / n; // want
    }
    return total;
}
