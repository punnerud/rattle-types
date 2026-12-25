# rattle: (price: 0 <= self <= 1000, off: 0 <= self <= 100, vip: bool) -> 0 <= self <= 1000
def fare(price, off, vip):
    if vip and price > 100:
        return price - min(off * 2, 100)
    return max(price - off, 0)
