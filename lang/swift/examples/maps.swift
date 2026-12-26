// rattle: (prices: [text: Money], name: text) -> Money
func price(_ prices: [String: Int], _ name: String) -> Int {
    if prices[name] != nil { return prices[name]! }
    return prices["other"] ?? 0
}

// rattle: (prices: [text: Money], name: text) -> Money
func sure(_ prices: [String: Int], _ name: String) -> Int {
    return prices[name]! // want
}
