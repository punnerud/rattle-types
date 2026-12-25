// rattle: (xs: [Money], i: i64) -> i64
pub fn at(xs: []const i64, i: i64) i64 {
    if (i < 0 or i >= @as(i64, @intCast(xs.len))) {
        return -1;
    }
    return xs[@as(usize, @intCast(i))];
}

// rattle: (xs: [Money]) -> i64
pub fn best(xs: []const i64) i64 {
    var most: i64 = 0;
    for (xs) |x| {
        if (x > most) {
            most = x;
        }
    }
    return most;
}

// rattle: (xs: [Money]) -> i64
pub fn capped(xs: []const i64) i64 {
    var sum: i64 = 0;
    var i: usize = 0;
    while (i < xs.len) : (i += 1) {
        if (sum <= 1000000) {
            sum += xs[i];
        }
    }
    return sum;
}

// rattle: (xs: [Money]) -> i64
pub fn last(xs: []const i64) i64 {
    return xs[xs.len - 1]; // want
}

// rattle: (sum: Money, xs: [Money]) -> i64
pub fn mean(sum: i64, xs: []const i64) i64 {
    return @divTrunc(sum, @as(i64, @intCast(xs.len))); // want
}
