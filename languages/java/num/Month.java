package num;

/** 1 to 12. {@code of} tests a number from outside: it gives null if the number is not one. */
//rattle:type 1 <= self && self <= 12
public record Month(int v) {
    public static Month of(int x) {
        return x >= 1 && x <= 12 ? new Month(x) : null;
    }
}
