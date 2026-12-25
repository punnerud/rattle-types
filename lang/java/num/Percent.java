package num;

/** A whole number from 0 to 100. {@code of} tests a number from outside: it gives null if the number is not one. */
//rattle:type 0 <= self && self <= 100
public record Percent(int v) {
    public static Percent of(int x) {
        return x >= 0 && x <= 100 ? new Percent(x) : null;
    }
}
