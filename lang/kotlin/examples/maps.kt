// rattle: (prices: [text: Money], name: text) -> Money
fun price(prices: Map<String, Int>, name: String): Int {
    if (name in prices) { return prices.getValue(name) }
    return prices["other"] ?: 0
}

// rattle: (prices: [text: Money], name: text) -> Money
fun sure(prices: Map<String, Int>, name: String): Int {
    return prices[name]!! // want
}
