// rattle: (prices: [text: Money], name: text) -> Money
export function price(prices: Map<string, number>, name: string): number {
  if (prices.has(name)) { return prices.get(name)!; }
  return prices.get("other") ?? 0;
}

// rattle: (prices: [text: Money], name: text) -> Money
export function sure(prices: Map<string, number>, name: string): number {
  return prices.get(name)!; // want
}
