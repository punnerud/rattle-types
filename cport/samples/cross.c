/* Cross-check samples: the functions of javaport/samples/cross.py (and Cross.java), in C.

   A list is an array with its length as a parameter before it: `int n, const int xs[static n]`. That declaration
   is the claim "at least n items", and n <= 0 is undefined behaviour in C, so an empty list cannot be passed.
   C has no for-each and no max(), so those functions are written with an index and with ?:.
   Sums are long, as in Cross.java. The d_ group differs from Python in meaning, as in Java, and in C each
   difference is undefined behaviour and not another value. */

long sum_items(int n, const int xs[static n]) { long s = 0; for (int i = 0; i < n; i++) s += xs[i]; return s; }

long sum_indexed(int n, const int xs[static n]) { long s = 0; for (int i = 0; i < n; i++) s += xs[i]; return s; }

int index_of_max(int n, const int xs[static n]) {
    int best = 0;
    for (int i = 1; i < n; i++) if (xs[i] > xs[best]) best = i;
    return best;
}

int clamp(int x, int lo, int hi) { if (x < lo) return lo; if (x > hi) return hi; return x; }

int linear_search(int n, const int xs[static n], int t) {
    for (int i = 0; i < n; i++) if (xs[i] == t) return i;
    return -1;
}

int gcd(int a, int b) { while (b != 0) { int t = a % b; a = b; b = t; } return a; }

int count_positive(int n, const int xs[static n]) { int c = 0; for (int i = 0; i < n; i++) if (xs[i] > 0) c += 1; return c; }

int reverse_in_place(int n, int xs[static n]) {
    int i = 0;
    int j = n - 1;
    while (i < j) { int t = xs[i]; xs[i] = xs[j]; xs[j] = t; i += 1; j -= 1; }
    return n;
}

_Bool is_sorted(int n, const int xs[static n]) { for (int i = 1; i < n; i++) if (xs[i - 1] > xs[i]) return 0; return 1; }

long dot(int n, const int xs[static n], const int ys[static n]) {
    long s = 0;
    for (int i = 0; i < n; i++) s += (long) xs[i] * ys[i];
    return s;
}

long fib(int n) { long a = 0; long b = 1; for (int i = 0; i < n; i++) { long t = a + b; a = b; b = t; } return a; }

_Bool power_of_two(int n) { return n > 0 && (n & (n - 1)) == 0; }

int abs_diff(int a, int b) { return a > b ? a - b : b - a; }

int digit_sum(int n) { int s = 0; while (n > 0) { s += n % 10; n /= 10; } return s; }

int max3(int a, int b, int c) { int m = b > c ? b : c; return a > m ? a : m; }

int lower_bound(int n, const int xs[static n], int t) {
    int lo = 0;
    int hi = n;
    while (lo < hi) { int mid = (lo + hi) / 2; if (xs[mid] < t) lo = mid + 1; else hi = mid; }
    return lo;
}

_Bool contains(int n, const int xs[static n], int t) { for (int i = 0; i < n; i++) if (xs[i] == t) return 1; return 0; }

int sign(int x) { if (x > 0) return 1; if (x < 0) return -1; return 0; }

long sum_range(int lo, int hi) { long s = 0; for (int i = lo; i < hi; i++) s += i; return s; }

int xor_all(int n, const int xs[static n]) { int x = 0; for (int i = 0; i < n; i++) x ^= xs[i]; return x; }

int d_divide(int a, int b) { return a / b; }

int d_remainder(int a, int b) { return a % b; }

int d_multiply(int a, int b) { return a * b; }

int d_shift(int n) { return 1 << n; }

int d_last(int n, const int xs[static n], int i) { return xs[i]; }
