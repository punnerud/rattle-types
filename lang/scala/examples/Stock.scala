object Stock {
  // rattle: (xs: [Money], i: int) -> int
  def at(xs: Array[Int], i: Int): Int = {
    if (i < 0 || i >= xs.length) { return -1 }
    xs(i)
  }

  // rattle: (xs: [Money]) -> int
  def best(xs: Array[Int]): Int = {
    var most = 0
    for (x <- xs) {
      if (x > most) { most = x }
    }
    most
  }

  // rattle: (xs: [Money]) -> int
  def capped(xs: Array[Int]): Int = {
    var sum = 0
    for (i <- 0 until xs.length) {
      if (sum <= 1000000) { sum += xs(i) }
    }
    sum
  }

  // rattle: (xs: [Money]) -> int
  def last(xs: Array[Int]): Int = {
    xs(xs.length - 1) // want
  }

  // rattle: (sum: Money, xs: [Money]) -> int
  def mean(sum: Int, xs: Array[Int]): Int = {
    sum / xs.length // want
  }
}
