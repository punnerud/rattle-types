// Ordinary code that uses types with conditions: all of it must pass `rtcheck types`.
package shop

import rattle.num.*
import kotlin.math.abs

const val SEATS = 40

//rattle:type 1 <= self && self <= SEATS
@JvmInline
value class Seat(val v: Int)

//rattle:type self >= 0
@JvmInline
value class Cents(val v: Long) {
    val whole get() = v / 100
    fun half(): Cents = Cents(v / 2)
    companion object {
        fun of(x: Long): Cents? = if (x >= 0) Cents(x) else null
    }
}

//rattle:type -128 <= self <= 0
@JvmInline
value class Debt(val v: Byte)

fun share(total: Int, n: NonZero): Int = total / n.v

fun perHead(total: Int, people: Int): Int {
    if (people == 0) return 0
    return share(total, NonZero(people))
}

fun perPage(total: Int, size: Positive): Int = (total + size.v - 1) / size.v

fun rest(total: Int, size: Positive) = total % size.v

fun clampPercent(x: Int): Percent {
    if (x < 0) return Percent(0)
    if (x > 100) return Percent(100)
    return Percent(x)
}

fun clampAgain(x: Int) = Percent(x.coerceIn(0, 100))

fun twice(x: Int): Percent = Percent(minOf(maxOf(x, 0), 100))

fun remaining(p: Percent): Percent = Percent(100 - p.v)

fun halfOf(p: Percent): Percent = Percent(p.v / 2)

fun monthName(m: Month): String {
    val names = listOf("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
    return names[m.v - 1]
}

fun seatOf(n: Int): Seat? = if (n in 1..SEATS) Seat(n) else null

fun take(taken: BooleanArray, s: Seat): Boolean {
    if (taken.size < SEATS) return false
    if (taken[s.v - 1]) return false
    taken[s.v - 1] = true
    return true
}

fun nextSeat(s: Seat): Seat = Seat(s.v % SEATS + 1)

fun average(xs: IntArray): Int {
    var sum = 0
    for (x in xs) sum += x
    if (xs.isEmpty()) return 0
    return sum / xs.size
}

fun sumAt(xs: List<Int>, i: Int, j: Int): Int {
    var out = 0
    if (i >= 0 && i < xs.size) out += xs[i]
    if (j in xs.indices) out += xs[j]
    return out
}

fun total(xs: IntArray): Int {
    var out = 0
    for (i in xs.indices) {
        out += xs[i]
    }
    for (i in 0 until xs.size) out += xs[i]
    for (i in xs.size - 1 downTo 0) out += xs[i]
    for (i in 0..xs.lastIndex step 2) out += xs[i]
    var k = 0
    while (k < xs.size) {
        out += xs[k]
        k++
    }
    return out
}

fun sumShares(xs: List<NonZero>, total: Int): Int {
    var out = 0
    for (n in xs) out += share(total, n)
    for (i in xs.indices) out += total / xs[i].v
    if (xs.isNotEmpty()) out += total / xs[0].v + total / xs.first().v + total / xs.last().v
    return out
}

fun orOne(n: NonZero?): Int {
    if (n == null) return 1
    return 100 / n.v
}

fun orZero(n: NonZero?) = if (n != null) 100 / n.v else 0

fun fromOutside(x: Int, total: Int): Int {
    val n = toNonZero(x) ?: return 0
    return total / n.v
}

fun fromOutsideOr(x: Int, total: Int): Int {
    val n = toNonZero(x) ?: NonZero(1)
    val m = toPositive(x)
    if (m != null) return total / m.v
    return share(total, n)
}

fun fromText(s: String?): Percent {
    val x = s?.toIntOrNull() ?: return Percent(0)
    return toPercent(x) ?: Percent(100)
}

fun sign(n: NonZero): Int = when {
    n.v > 0 -> 1
    else -> -1
}

fun kind(h: Hour): String = when (h.v) {
    in 0..5 -> "night"
    in 6..11 -> "morning"
    12 -> "noon"
    else -> "later"
}

fun later(h: Hour, plus: Natural): Hour = Hour((h.v + plus.v % 24) % 24)

fun minutes(h: Hour, m: Minute): Natural = Natural(h.v * 60 + m.v)

enum class Way { UP, DOWN }

fun step(p: Percent, w: Way): Percent {
    val n = when (w) {
        Way.UP -> p.v + 1
        Way.DOWN -> p.v - 1
    }
    return toPercent(n) ?: p
}

data class Order(val count: Positive, val each: Cents, val note: String = "none")

fun value(o: Order): Long {
    val n = o.count.v
    require(n > 0) { "checked by the type" }
    return o.each.v * n / 1
}

fun unit(o: Order): Long = o.each.v / o.count.v

fun order(count: Int, cents: Long): Order? {
    val c = Cents.of(cents) ?: return null
    if (count <= 0) return null
    return Order(Positive(count), c, note = "new")
}

fun Seat.next() = nextSeat(this)

fun Seat.row() = (v - 1) / 4

fun NonZero.inverse(x: Int): Int = x / this.v

fun walk(s: Seat): Int = s.next().row() + NonZero(s.v).inverse(s.v)

object Limits {
    const val WIDTH = 80
    val margin = Natural(4)
    fun inner(cols: Positive): Int = (WIDTH - 2 * margin.v) / cols.v
}

fun columns(c: Positive) = Limits.inner(c)

fun buckets(n: Positive, key: Int): Int {
    val table = IntArray(n.v)
    val at = key.mod(n.v)
    table[at] += 1
    return table[at]
}

fun floorBuckets(n: Positive, key: Int): Int {
    val table = IntArray(n.v)
    return table[Math.floorMod(key, n.v)] + table[0] + table[n.v - 1]
}

fun bits(x: Int, by: Natural, p: Percent): Int = (x shl by.v) + (x ushr p.v) + (x shr 3) + (x and 255)

fun narrowed(x: Long, p: Percent): Int = x.toInt() / (p.v + 1) + abs(x.toInt()) % 7

fun countDown(start: Natural): Int {
    var x = start.v
    var n = 0
    do {
        n += 1
        x -= 1
    } while (x > 0)
    return n
}

fun label(p: Percent): String = "$p percent, ${p.v}%"

fun report(total: Int, n: NonZero) {
    println("share: ${share(total, n)}")
}

fun debt(d: Debt): Int = -d.v

fun chars(s: String): Int {
    var digits = 0
    for (c in s) if (c in '0'..'9') digits += c.code - '0'.code
    if (s.length > 0 && s[0] == '-') return -digits
    return digits
}

//rattle:safe
fun safeHead(xs: IntArray, otherwise: Int) = if (xs.size > 0) xs[0] else otherwise

//rattle:trust the column has CHECK (n <> 0)
fun fromRow(row: Map<String, Int>): NonZero = NonZero(row["n"]!!)

fun main() {
    println(share(100, NonZero(5)))
    println(orOne(toNonZero(0)))
}

// Code that has no such type is not covered and may do what it likes.
fun free(xs: List<Int>, m: Map<Int, Int>): Int = xs[3] / m[1]!! + xs.map { it * 2 }.sum()
