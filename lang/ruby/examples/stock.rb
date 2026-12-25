# rattle: (xs: [Money], i: int) -> int
def at(xs, i)
  if i < 0 || i >= xs.length
    return -1
  end
  xs[i]
end

# rattle: (xs: [Money]) -> int
def best(xs)
  most = 0
  xs.each do |x|
    most = x if x > most
  end
  most
end

# rattle: (xs: [Money]) -> int
def capped(xs)
  sum = 0
  (0...xs.length).each do |i|
    sum += xs[i] if sum <= 1000000
  end
  sum
end

# rattle: (xs: [Money]) -> int
def last(xs)
  xs[xs.length - 1] # want
end

# rattle: (sum: Money, xs: [Money]) -> int
def mean(sum, xs)
  sum / xs.length # want
end
