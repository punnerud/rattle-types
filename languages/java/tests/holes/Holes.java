// One method for each way to break what is promised. The lines marked `want` must be reported, and no other line.
package holes;

import java.util.ArrayList;
import java.util.List;
import java.util.function.Function;
import java.util.function.IntFunction;
import num.Month;
import num.Natural;
import num.NonZero;
import num.Percent;
import num.Positive;

public class Holes {
    static int[] table = {1, 2, 3};
    static NonZero unset;
    static final NonZero EARLY = new NonZero(Holes.zero); // want
    static int zero;
    static {
        new Positive(Holes.zero); // want
    }
    private int divisor;
    private int[] items;

    // ---- values that are not shown to meet their condition

    static NonZero untested(int x) {
        return new NonZero(x); // want
    }

    static Natural wrongTest(int x) {
        return x > -2 ? new Natural(x) : null; // want
    }

    static Positive addOverflows(int x) {
        return x > 0 ? new Positive(x + 1) : null; // want
    }

    static Positive negateOverflows(int x) {
        return x < 0 ? new Positive(-x) : null; // want
    }

    static Natural absOfMinValue(int x) {
        return new Natural(Math.abs(x)); // want
    }

    static Natural castNarrows(int x) {
        return x >= 0 ? new Natural((short) x) : null; // want
    }

    static Percent compoundNarrows(int x) {
        byte b = 100;
        b += 100;
        return new Percent(b); // want
    }

    static Positive incrementWraps(int x) {
        if (x <= 0) return null;
        x++;
        return new Positive(x); // want
    }

    static Percent longNarrows(long x) {
        if (x < 0 || x > 100) return null;
        return new Percent((int) x + 1); // want
    }

    static Natural charIsUnsignedButShortIsNot(char c) {
        short s = (short) c;
        return new Natural(s); // want
    }

    static void inLambda() {
        Runnable r = () -> new NonZero(0); // want
    }

    static void constructorReference() {
        IntFunction<NonZero> make = NonZero::new; // want
    }

    static void anonymous() {
        Object o = new Object() { // want
            NonZero n = new NonZero(0); // want
        };
    }

    static Percent switchArm(int m, Percent p) {
        return switch (m) {
            case 0 -> p;
            default -> new Percent(m); // want
        };
    }

    static Percent loopChanges(int[] xs) {
        if (xs == null) return null;
        int s = 0;
        for (int x : xs) s += x;
        return new Percent(s); // want
    }

    // ---- null

    static int take(NonZero n) {
        return 10 / n.v();
    }

    static int nullLiteral() {
        return take(null); // want
    }

    static int nullLocal(boolean b) {
        NonZero n = null;
        if (b) n = new NonZero(1);
        return take(n); // want
    }

    static int unsetField() {
        return take(unset); // want
    }

    static int arrayElement() {
        NonZero[] all = new NonZero[2];
        return take(all[0]); // want
    }

    static int untestedResult(int x) {
        return take(NonZero.of(x)); // want
    }

    static int fieldValue() {
        return unset.v(); // want
    }

    static int ternaryNull(boolean b) {
        return take(b ? new NonZero(2) : null); // want
    }

    static int switchNull(int k) {
        return take(switch (k) { // want
            case 1 -> new NonZero(1);
            default -> null;
        });
    }

    static NonZero[] spread() {
        NonZero[] all = {new NonZero(1), null};
        int s = take(all[1]); // want
        return all;
    }

    static int generics(List<NonZero> list) {
        return list.get(0).v(); // want
    }

    static void methodReference(List<NonZero> list) {
        list.forEach(Holes::take); // want
    }

    static int nullArray(int[] xs, NonZero n) {
        return xs.length / n.v(); // want
    }

    static int nullString(String s, NonZero n) {
        return s.length() / n.v(); // want
    }

    static int unboxing(Integer boxed, NonZero n) {
        return boxed + n.v(); // want
    }

    static int unboxingArm(boolean b, Integer boxed, NonZero n) {
        int x = b ? boxed : 0; // want
        return x / n.v();
    }

    static int switchOnNull(String s, NonZero n) {
        switch (s) { // want
            case "a" -> { return 1; }
            default -> { return n.v(); }
        }
    }

    enum Colour { RED, GREEN }

    static int switchOnNullEnum(Colour c, NonZero n) {
        return switch (c) { // want
            case RED -> 1;
            case GREEN -> n.v();
        };
    }

    static void lockOnNull(Object lock, NonZero n) {
        synchronized (lock) { // want
            take(n);
        }
    }

    static int nullParameterAfterAll(int[] xs, NonZero n) {
        int s = 0;
        for (int x : xs) s += x; // want
        return s;
    }

    static final class Box {
        final int[] data = new int[3];
        int first(NonZero n) {
            return n.v(); // fine: only calls through Box reach it, and they are checked
        }
        int own() {
            return 3;
        }
    }

    static int nullReceiver(Box b, NonZero n) {
        return b.own(); // want
    }

    static class Opened extends Open { }

    static class Open {
        int get(NonZero n) {
            return n.v(); // want
        }
    }

    // ---- index, division, size

    static int index(int[] xs, Natural i) {
        if (xs == null) return 0;
        return xs[i.v()]; // want
    }

    static int offByOne(int[] xs, NonZero n) {
        if (xs == null) return 0;
        int s = 0;
        for (int i = 0; i <= xs.length - 0; i++) s = xs[i]; // want
        return s;
    }

    static int down(int[] xs, NonZero n) {
        if (xs == null) return 0;
        int s = 0;
        for (int i = xs.length - 1; i >= -1; i--) s = xs[i]; // want
        return s;
    }

    static int whileLoop(int[] xs, NonZero n) {
        if (xs == null) return 0;
        int i = 0, s = 0;
        while (i <= xs.length) s = xs[i++]; // want
        return s;
    }

    static int doWhile(int[] xs, NonZero n) {
        if (xs == null) return 0;
        int i = 0, s;
        do {
            s = xs[i++]; // want
        } while (i < xs.length);
        return s;
    }

    static int month(Month m) {
        int[] days = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
        return days[m.v()]; // want
    }

    static void storeOutside(int[] xs, NonZero n) {
        if (xs != null) xs[0] = n.v(); // want
    }

    static void storeOutOfOrder(NonZero n) {
        int[] xs = new int[2];
        int i = 1;
        xs[i] = i++; // fine: the index is read before i changes
        xs[i] = n.v(); // want
    }

    static char charAt(String s, NonZero n) {
        return s == null ? 'x' : s.charAt(0); // want
    }

    static int remainder(int x, Natural n) {
        return x % n.v(); // want
    }

    static long longDivision(long x, long y, NonZero n) {
        return x / y; // want
    }

    static int compoundDivision(int x, int y, NonZero n) {
        x /= y; // want
        return x;
    }

    static void elementDivision(int[] xs, int y, NonZero n) {
        if (xs != null && xs.length > 0) xs[0] /= y; // want
    }

    void fieldDivision(int y, NonZero n) {
        divisor %= y; // want
    }

    static int floorDiv(int x, int y, NonZero n) {
        return Math.floorDiv(x, y); // want
    }

    static int wrappedDivisor(int x, NonZero n) {
        return 100 / (n.v() + x); // want
    }

    static int overflowedDivisor(Positive p) {
        return 1 / (p.v() * 65536 * 65536); // want
    }

    static int shortCircuit(int x, NonZero n) {
        if (x != 0 | 10 / x > 1) return n.v(); // want
        return 0;
    }

    static int sideEffect(int x, NonZero n) {
        if (x == 0) return 0;
        return (x = 0) + 10 / x; // want
    }

    int fieldTestedAndReadAgain(NonZero n) {
        if (divisor != 0) return 10 / divisor; // want
        return 0;
    }

    int fieldArray(NonZero n) {
        if (items != null) return items[0]; // want
        return 0;
    }

    static int floatsAreNoNumbers(double f, int x, NonZero n) {
        if (f > 0 && f < 1) return 10 / x; // want
        return 0;
    }

    static int[] negativeSize(int n, NonZero m) {
        return new int[n]; // want
    }

    static int[][] negativeInner(int n, NonZero m) {
        if (n > 10) return null;
        return new int[2][n]; // want
    }

    static int varargs(int... xs) {
        return xs[0]; // want
    }

    static int callsVarargs(NonZero n) {
        return varargs();
    }

    // ---- throw, casts, stores

    static void thrown(NonZero n) {
        throw new IllegalStateException(); // want
    }

    static void thrownInside(Natural n) {
        if (n.v() > 3) throw new IllegalStateException(); // want
    }

    static void asserted(Natural n) {
        assert n.v() > 0; // want
    }

    static int cast(Object o, NonZero n) {
        return ((int[]) o).length; // want
    } // the cast, and nothing after it

    static int unboxCast(Object o, NonZero n) {
        return (Integer) o; // want
    }

    static void arrayStore(NonZero n) {
        Object[] all = new String[1];
        all[0] = n; // want
    }

    static void arrayStoreOfInterface(CharSequence[] all, NonZero n) {
        if (all != null && all.length > 0) all[0] = "x"; // want
    }

    static int caught(int x, NonZero n) {
        try {
            return 10 / x; // want
        } catch (ArithmeticException e) {
            return 0;
        }
    }

    static int inCatch(int x, NonZero n) {
        try {
            n.v();
        } catch (RuntimeException e) {
            return 10 / x; // want
        }
        return 0;
    }

    static int inFinally(int x, NonZero n) {
        int y = 1;
        try {
            y = 0;
        } finally {
            x = 10 / y; // want
        }
        return x;
    }

    // ---- what is not read

    static int lambda(NonZero n) {
        java.util.function.IntSupplier s = () -> n.v(); // want
        return 0;
    }

    static int library(String s, NonZero n) {
        return Integer.parseInt(s); // want
    }

    static int exact(int x, NonZero n) {
        return Math.addExact(x, n.v()); // want
    }

    static int iterator(List<String> list, NonZero n) {
        int s = 0;
        for (String x : list) s++; // want
        return s;
    }

    static void newLibraryObject(NonZero n) {
        new ArrayList<String>(); // want
    }

    static String concatenation(Object o, NonZero n) {
        return "value " + o; // want
    }

    static void resources(AutoCloseable c, NonZero n) throws Exception {
        try (c) { // want
            take(n);
        }
    }

    static int labelled(NonZero n) {
        int i = 0;
        outer:
        while (i < 10) {
            i++;
            while (true) break outer; // want
        }
        return n.v();
    }

    static int pattern(Object o, NonZero n) {
        if (o instanceof String s) return n.v(); // want
        return 0;
    }

    static int switchPattern(Object o, NonZero n) {
        return switch (o) { // want
            case Integer i -> n.v(); // want
            default -> 0;
        };
    }

    static int fallThrough(int k, NonZero n) {
        int r = 0;
        switch (k) {
            case 1: // want
                r = 1;
            case 2:
                r = 2;
                break;
            default:
                r = n.v();
        }
        return r;
    }

    static void localClass(NonZero n) {
        class Local { } // want
    }

    static <T> int generic(T t, NonZero n) { // want
        return n.v();
    }

    static int reflective(NonZero n) {
        return n.getClass().hashCode(); // want
    }

    interface Shape {
        int sides();
    }

    static int interfaceCall(Shape s, NonZero n) {
        return s.sides(); // want
    }

    static int virtualCall(Open o, NonZero n) {
        return o.get(n); // want
    }

    static int hidden(Object o, NonZero n) {
        return o.hashCode(); // want
    }

    // ---- what a covered method calls is covered

    static int calls(int x, NonZero n) {
        return helper(x) + Far.share(x) + Far.Sub.make(x) + new Far.Child(x).value;
    }

    static int helper(int x) {
        return 100 / x; // want
    }

    static int recursive(int[] xs, Natural i) {
        return walk(xs, i.v());
    }

    private static int walk(int[] xs, int i) {
        return xs == null || i >= 100 ? 0 : xs[i] + walk(xs, i + 1); // want
    }

    static int initializerRuns(NonZero n) {
        return Lazy.ONE;
    }

    static final class Lazy {
        static int ONE = 1;
        static int TWO = ONE / (ONE - 1); // want
    }

    static int constructorRuns(NonZero n) {
        return new Holder().size;
    }

    static final class Holder {
        final int size = table.length; // want
    }

    static native NonZero fromOutside(); // want

    static Function<NonZero, Integer> later = Holes::take; // want

    static int early = take(null); // want

    //rattle:safe
    static int markedSafe(int[] xs) {
        return xs[0]; // want
    }

    //rattle:type self != 0 // want
    record Twice(int v, int w) { }

    //rattle:typ self > 0 // want
    record Typo(int v) { }

    // rattle:safe // want
    static void spaced() { }

    /* rattle:safe */ // want
    static void blockComment() { }

    //rattle:type self > 0 // want
    static final class NotARecord { }
}
