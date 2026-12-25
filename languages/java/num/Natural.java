package num;

/** 0 or more: a length, an amount. {@code of} tests a number from outside: it gives null if the number is not one. */
//rattle:type self >= 0
public record Natural(int v) {
    public static Natural of(int x) {
        return x >= 0 ? new Natural(x) : null;
    }
}
