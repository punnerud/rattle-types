object Maps {
  // rattle: (prices: [text: Money], name: text) -> Money
  def price(prices: Map[String, Int], name: String): Int = {
    if (prices.contains(name)) prices(name) else prices.getOrElse("other", 0)
  }

  // rattle: (prices: [text: Money], name: text) -> Money
  def sure(prices: Map[String, Int], name: String): Int = {
    prices(name) // want
  }
}
