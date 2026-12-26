// rattle: (prices: [text: Money], name: text) -> Money
int price(Map<String, int> prices, String name) {
  if (prices.containsKey(name)) { return prices[name]!; }
  return prices["other"] ?? 0;
}

// rattle: (prices: [text: Money], name: text) -> Money
int sure(Map<String, int> prices, String name) {
  return prices[name]!; // want
}
