#include <string.h>
// rattle: (name: text) -> text
const char *label(const char *name) {
    return name;
}
// rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
int rate(int total, int n, const char *kind) {
    if (strcmp(kind, "group") == 0) {
        return total / n; // want
    }
    return total;
}
