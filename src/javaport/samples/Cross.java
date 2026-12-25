// Cross-check samples in Java: the same functions as cross.py and cross.kt. See cross.py.
class Cross {
    static long sum_items(int[] xs) { long s = 0; for (int x : xs) s += x; return s; }
    static long sum_indexed(int[] xs) { long s = 0; for (int i = 0; i < xs.length; i++) s += xs[i]; return s; }
    static int index_of_max(int[] xs) {
        int best = 0;
        for (int i = 1; i < xs.length; i++) if (xs[i] > xs[best]) best = i;
        return best;
    }
    static int clamp(int x, int lo, int hi) { if (x < lo) return lo; if (x > hi) return hi; return x; }
    static int linear_search(int[] xs, int t) {
        for (int i = 0; i < xs.length; i++) if (xs[i] == t) return i;
        return -1;
    }
    static int gcd(int a, int b) { while (b != 0) { int t = Math.floorMod(a, b); a = b; b = t; } return a; }
    static int count_positive(int[] xs) { int c = 0; for (int x : xs) if (x > 0) c += 1; return c; }
    static int reverse_in_place(int[] xs) {
        int i = 0;
        int j = xs.length - 1;
        while (i < j) { int t = xs[i]; xs[i] = xs[j]; xs[j] = t; i += 1; j -= 1; }
        return xs.length;
    }
    static boolean is_sorted(int[] xs) { for (int i = 1; i < xs.length; i++) if (xs[i - 1] > xs[i]) return false; return true; }
    static long dot(int[] xs, int[] ys) { long s = 0; for (int i = 0; i < xs.length; i++) s += (long) xs[i] * ys[i]; return s; }
    static long fib(int n) { long a = 0; long b = 1; for (int i = 0; i < n; i++) { long t = a + b; a = b; b = t; } return a; }
    static boolean power_of_two(int n) { return n > 0 && (n & (n - 1)) == 0; }
    static int abs_diff(int a, int b) { return a > b ? a - b : b - a; }
    static int digit_sum(int n) { int s = 0; while (n > 0) { s += n % 10; n /= 10; } return s; }
    static int max3(int a, int b, int c) { return Math.max(a, Math.max(b, c)); }
    static int lower_bound(int[] xs, int t) {
        int lo = 0;
        int hi = xs.length;
        while (lo < hi) { int mid = Math.floorDiv(lo + hi, 2); if (xs[mid] < t) lo = mid + 1; else hi = mid; }
        return lo;
    }
    static boolean contains(int[] xs, int t) { for (int x : xs) if (x == t) return true; return false; }
    static int sign(int x) { if (x > 0) return 1; if (x < 0) return -1; return 0; }
    static long sum_range(int lo, int hi) { long s = 0; for (int i = lo; i < hi; i++) s += i; return s; }
    static int xor_all(int[] xs) { int x = 0; for (int v : xs) x ^= v; return x; }
    static int d_divide(int a, int b) { return a / b; }
    static int d_remainder(int a, int b) { return a % b; }
    static int d_multiply(int a, int b) { return a * b; }
    static int d_shift(int n) { return 1 << n; }
    static int d_last(int[] xs, int i) { return xs[i]; }
}
