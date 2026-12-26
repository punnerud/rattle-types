# rattle: (prices: [text: Money], name: text) -> Money
def price(prices, name)
  return prices[name] if prices.key?(name)
  prices.fetch("other", 0)
end

# rattle: (prices: [text: Money], name: text) -> Money
def sure(prices, name)
  prices[name] # want
end
