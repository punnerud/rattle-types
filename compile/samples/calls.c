int square(int x) {
    return x * x;
}

int sum_squares(int n, const int xs[static n]) {
    int s = 0;
    for (int i = 0; i < n; i++) {
        int q = square(xs[i]);
        s += q;
    }
    return s;
}

int safe_mod(int a, int b) {
    return a % b;
}

int gcd_steps(int a, int b) {
    int k = 0;
    while (b != 0) {
        int t = safe_mod(a, b);
        a = b;
        b = t;
        k++;
    }
    int q = square(a);
    return k + q;
}
