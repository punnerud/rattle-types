package num;

/** 0 to 23. {@code of} tests a number from outside: it gives null if the number is not one. */
//rattle:type 0 <= self && self <= 23
public record Hour(int v) {
    public static Hour of(int x) {
        return x >= 0 && x <= 23 ? new Hour(x) : null;
    }
}
