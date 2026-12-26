// rattle: (prices: [text: Money], name: text) -> Money
function price(prices, name) {
  if (prices.has(name)) { return prices.get(name); }
  return prices.get("other") ?? 0;
}

// rattle: (prices: [text: Money], name: text) -> Money
function sure(prices, name) {
  return prices.get(name); // want
}
