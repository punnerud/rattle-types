use std::collections::HashMap;

// rattle: (prices: [text: Money], name: text) -> Money
fn price(prices: &HashMap<String, i64>, name: &str) -> i64 {
    if prices.contains_key(name) { return prices[name]; }
    0
}

// rattle: (prices: [text: Money], name: text) -> Money
fn sure(prices: &HashMap<String, i64>, name: &str) -> i64 {
    prices[name] // want
}
