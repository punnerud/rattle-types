// rattle: (xs: [Money], i: int) -> int
pub fn at(xs: &[i64], i: i64) -> i64 {
    if i < 0 || i >= xs.len() as i64 { return -1; }
    xs[i as usize]
}

// rattle: (xs: [Money]) -> int
pub fn best(xs: &[i64]) -> i64 {
    let mut most: i64 = 0;
    for i in 0..xs.len() {
        if xs[i] > most { most = xs[i]; }
    }
    most
}

// rattle: (xs: [Money]) -> int
pub fn capped(xs: &[i64]) -> i64 {
    let mut sum: i64 = 0;
    let mut i: usize = 0;
    while i < xs.len() {
        if sum <= 1000000 { sum += xs[i]; }
        i += 1;
    }
    sum
}

// rattle: (xs: [Money]) -> int
pub fn last(xs: &[i64]) -> i64 {
    xs[xs.len() - 1] // want
}

// rattle: (sum: Money, xs: [Money]) -> int
pub fn mean(sum: i64, xs: &[i64]) -> i64 {
    sum / xs.len() as i64 // want
}
