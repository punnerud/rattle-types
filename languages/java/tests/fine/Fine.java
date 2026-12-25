// Ordinary code that has to pass: if this stops passing, the rule has become too hard to use.
package fine;

import num.Hour;
import num.Minute;
import num.Month;
import num.Natural;
import num.NonZero;
import num.Percent;
import num.Port;
import num.Positive;
import num.Second;

public class Fine {
    static final int PAGE = 20;
    private static final String HEX = "0123456789abcdef";
    private int used;

    static int share(int total, NonZero n) {
        return total / n.v();
    }

    static int shares(int total, int people) {
        if (people == 0) return 0;
        return share(total, new NonZero(people));
    }

    static int fromOutside(int total, int people) {
        NonZero n = NonZero.of(people);
        return n == null ? 0 : share(total, n);
    }

    static Percent half(Percent p) {
        return new Percent(p.v() / 2);
    }

    static Percent clamp(int x) {
        return new Percent(Math.max(0, Math.min(100, x)));
    }

    static Percent clampByTests(int x) {
        if (x < 0) return new Percent(0);
        if (x > 100) return new Percent(100);
        return new Percent(x);
    }

    static Percent ratio(Natural part, Positive whole) {
        if (part.v() > whole.v()) return new Percent(100);
        long p = (long) part.v() * 100 / whole.v();
        return p >= 0 && p <= 100 ? new Percent((int) p) : new Percent(100);
    }

    static Natural length(int[] xs) {
        return new Natural(xs == null ? 0 : xs.length);
    }

    static Natural letters(String s) {
        if (s == null) return new Natural(0);
        return new Natural(s.length());
    }

    static int pages(Natural items) {
        return items.v() / PAGE + (items.v() % PAGE == 0 ? 0 : 1);
    }

    static int sum(int[] xs) {
        if (xs == null) return 0;
        int total = 0;
        for (int x : xs) total += x;
        return total;
    }

    static int average(int[] xs, Percent weight) {
        if (xs == null || xs.length == 0) return weight.v();
        long total = 0;
        for (int i = 0; i < xs.length; i++) total += xs[i];
        return (int) (total / xs.length) * weight.v();
    }

    static int largest(int[] xs, NonZero otherwise) {
        if (xs == null || xs.length == 0) return otherwise.v();
        int best = xs[0];
        for (int i = 1; i < xs.length; i++) {
            if (xs[i] > best) best = xs[i];
        }
        return best;
    }

    static int ends(int[] xs, Natural skip) {
        if (xs == null || xs.length == 0) return 0;
        return xs[0] + xs[xs.length - 1];
    }

    static int at(int[] xs, Natural i) {
        return xs != null && i.v() < xs.length ? xs[i.v()] : 0;
    }

    static int countDown(int[] xs, NonZero n) {
        int s = 0;
        if (xs == null) return s;
        for (int i = xs.length - 1; i >= 0; i--) s += xs[i] / n.v();
        return s;
    }

    static int scan(int[] xs, NonZero n) {
        if (xs == null) return 0;
        int i = 0;
        while (i < xs.length && xs[i] != n.v()) i++;
        return i;
    }

    static int drain(int[] xs, Positive n) {
        if (xs == null) return 0;
        int i = 0, s = 0;
        while (i < xs.length) {
            s += xs[i];
            i++;
        }
        return s / n.v();
    }

    static int once(int[] xs, NonZero n) {
        if (xs == null || xs.length == 0) return 0;
        int i = 0, last;
        do {
            last = xs[i];
            i++;
        } while (i < xs.length);
        return last / n.v();
    }

    static int skipping(int[] xs, NonZero n) {
        int s = 0;
        if (xs == null) return s;
        for (int i = 0; i < xs.length; i++) {
            int x = xs[i];              // an item of an array is read anew each time, so keep the one that is tested
            if (x < 0) continue;
            if (x == 0) break;
            s += n.v() / x;
        }
        return s;
    }

    static int grid(int[][] g, NonZero n) {
        if (g == null) return 0;
        int s = 0;
        for (int[] row : g) {
            if (row == null) continue;
            for (int x : row) s += x % n.v();
        }
        return s;
    }

    static int[] squares(Positive n) {
        if (n.v() > 1000) return new int[0];
        int[] out = new int[n.v()];
        for (int i = 0; i < out.length; i++) out[i] = i * i;
        out[0] = 1;
        return out;
    }

    static int days(Month m) {
        int[] days = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
        return days[m.v() - 1];
    }

    static int seconds(Hour h, Minute m, Second s) {
        return h.v() * 3600 + m.v() * 60 + s.v();
    }

    static Hour nextHour(Hour h) {
        return new Hour((h.v() + 1) % 24);
    }

    static Month nextMonth(Month m) {
        return m.v() == 12 ? new Month(1) : new Month(m.v() + 1);
    }

    static String kind(Port p) {
        if (p.v() < 1024) return "system";
        return "user";
    }

    static char digit(int x) {
        return HEX_DIGITS(x & 15);
    }

    private static char HEX_DIGITS(int i) {
        String hex = HEX;
        return hex != null && i >= 0 && i < hex.length() ? hex.charAt(i) : '?';
    }

    static int code(int k, NonZero n) {
        return switch (k) {
            case 0 -> n.v();
            case 1, 2 -> 100 / n.v();
            default -> k > 2 ? 100 / k : -1;
        };
    }

    static int grade(int score, Positive step) {
        int g;
        switch (score / step.v()) {
            case 0:
            case 1:
                g = 1;
                break;
            case 2:
                g = 2;
                break;
            default:
                g = 3;
        }
        return g;
    }

    enum Unit { BYTES, BLOCKS }

    static int size(Unit u, Natural n) {
        if (u == null) return 0;
        return switch (u) {
            case BYTES -> n.v();
            case BLOCKS -> n.v() / 512;
        };
    }

    static boolean same(String a, String b, NonZero n) {
        return a != null && b != null && a.equals(b) && n.v() != 1;
    }

    static int vowels(String s, NonZero n) {
        if (s == null) return 0;
        int c = 0;
        for (int i = 0; i < s.length(); i++) {
            char x = s.charAt(i);
            if (x == 'a' || x == 'e') c++;
        }
        return c / n.v();
    }

    static String describe(Percent p) {
        return "at " + p.v() + " %";
    }

    static int guarded(int x, NonZero n) {
        if (x < 0 || x > 3) return 0;
        switch (x) {
            case 0, 1, 2, 3 -> {
                return x * n.v();
            }
            default -> throw new IllegalStateException();
        }
    }

    static int twice(int x, NonZero n) {
        synchronized (Fine.class) {
            try {
                return x / n.v();
            } finally {
                x++;
            }
        }
    }

    void use(Positive n) {
        used += n.v();
        this.used /= n.v();
    }

    int remembered(NonZero n) {
        int d = used;
        return d > 0 ? n.v() / d : 0;
    }

    static final class Range {
        final int low, high;

        Range(int low, int high) {
            this.low = Math.min(low, high);
            this.high = Math.max(low, high);
        }

        int width() {
            return high - low;
        }

        int split(Positive parts) {
            return width() / parts.v();
        }
    }

    static int ranges(Positive n) {
        Range r = new Range(0, 100);
        return r.split(n) + Math.floorMod(r.width(), n.v());
    }

    record Page(int[] rows, Natural number) {}

    static int first(Page p) {
        if (p == null) return 0;
        int[] rows = p.rows();
        Natural number = p.number();
        if (rows == null || number == null || number.v() >= rows.length) return 0;
        return rows[number.v()];
    }

    static int across(int x) {
        return Helpers.inverse(x) + Helpers.sum(1, 2, 3) + seconds(new Hour(1), new Minute(2), new Second(3));
    }

    static int ready(int x) {
        Month m = Month.of(x);
        Port p = Port.of(x);
        Percent pc = Percent.of(x);
        Hour h = Hour.of(x);
        Minute mi = Minute.of(x);
        Second s = Second.of(x);
        Natural n = Natural.of(x);
        Positive po = Positive.of(x);
        if (m == null || p == null || pc == null || h == null || mi == null || s == null || n == null || po == null) return 0;
        return days(m) + p.v() + half(pc).v();
    }

    //rattle:trust the number is positive by the database's CHECK (n > 0)
    static Positive fromRow(int n) {
        return new Positive(n);
    }

    //rattle:safe
    static int plain(int a, int b) {
        return b == 0 ? 0 : a / b;
    }

    // ---- loops that a program has

    //rattle:safe
    static int bs(int[] a, int key) {
        if (a == null) return -1;
        int lo = 0, hi = a.length - 1;
        while (lo <= hi) {
            int m = lo + (hi - lo) / 2;
            if (m < 0 || m >= a.length) break;
            if (a[m] < key) lo = m + 1;
            else if (a[m] > key) hi = m - 1;
            else return m;
        }
        return -1;
    }
    //rattle:safe
    static int matrix(int[][] g) {
        int s = 0;
        if (g == null) return 0;
        for (int i = 0; i < g.length; i++) {
            int[] row = g[i];
            for (int j = 0; row != null && j < row.length; j++) s += row[j];
        }
        return s;
    }
    //rattle:safe
    static void rev(int[] a) {
        if (a == null) return;
        for (int i = 0, j = a.length - 1; i < j; i++, j--) { int t = a[i]; a[i] = a[j]; a[j] = t; }
    }
    //rattle:safe
    static void sort(int[] a) {
        if (a == null) return;
        for (int i = 1; i < a.length; i++) {
            int k = a[i], j = i - 1;
            while (j >= 0 && a[j] > k) { a[j + 1] = a[j]; j--; }
            a[j + 1] = k;
        }
    }
    //rattle:safe
    static int count(String s, char c) {
        if (s == null) return 0;
        int n = 0;
        for (int i = 0; i < s.length(); ++i) if (s.charAt(i) == c) ++n;
        return n;
    }
    //rattle:safe
    static int parse(String s) {
        if (s == null || s.isEmpty()) return -1;
        int v = 0, i = s.charAt(0) == '-' ? 1 : 0;
        for (; i < s.length(); i++) {
            char d = s.charAt(i);
            if (d < '0' || d > '9') return -1;
            v = v * 10 + (d - '0');
        }
        return v;
    }

    //rattle:safe
    static long shifts(long x, int y) {
        int z = y << 3;
        z >>>= y;
        return (x << y) + (x >>> 32) + (1L << 40) + z;
    }
}
