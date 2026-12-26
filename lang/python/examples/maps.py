# rattle: (prices: [text: Money], name: text) -> Money
def price(prices: dict[str, int], name: str) -> int:
    if name in prices:
        return prices[name]
    return prices.get("other", 0)


# rattle: (prices: [text: Money], name: text) -> Money
def sure(prices: dict[str, int], name: str) -> int:
    return prices[name]  # want
