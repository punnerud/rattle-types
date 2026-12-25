// Every way to break the promise that the tests know of: `rtcheck types` must report exactly the lines marked `want`
// (`want above`: the line over the mark).
package holes

import rattle.num.*
import rattle.num.Month as Moon // want

//rattle:type self != 0
@JvmInline
value class Odd(val v: Int) {
    fun less() = 100 / (v - 1) // want
    val share: Int get() = 100 % (v + 1) // want
    companion object {
        fun of(x: Int) = Odd(x) // want
    }
}

//rattle:type self > 0
@JvmInline // want above: a value class with a condition and an init block
value class Started(val v: Int) {
    init { check(v > 0) } // want: and the condition above
}

//rattle:typ self > 0 // want
class Plain(val v: Int)

//rattle:type self > 0 // want
data class NoValueClass(val v: Int)

//rattle:type self > 0 // want
typealias Count = Int

typealias Divisor = NonZero // want

//rattle:safe please // want
fun notSafe(x: Int) = x

// ---- values that are made
fun literal() = NonZero(0) // want
fun untested(x: Int) = NonZero(x) // want
fun sum(x: Positive, y: Positive) = Positive(x.v + y.v) // want
fun product(a: NonZero, b: NonZero) = NonZero(a.v * b.v) // want
fun minus(a: Natural) = Natural(-a.v) // want
fun absolute(x: Int) = Natural(kotlin.math.abs(x)) // want
fun halved(x: Int) = if (x != 0) NonZero(x / 2) else null // want
fun unsigned(x: Int) = if (x != 0) NonZero(x ushr 1) else null // want
fun narrowed(x: Int) = if (x != 0) NonZero(x.toByte().toInt()) else null // want
fun longToInt(x: Long) = if (x > 0) Positive(x.toInt()) else null // want
fun negated(x: Int) = if (x <= 0) Natural(x / -1) else null // want
fun remainder(x: Int) = if (x != 0) NonZero(x % 2) else null // want
fun offByOne(x: Int) = if (x >= 0 && x <= 101) Percent(x) else null // want
fun notEnough(x: Int) = if (x != 0) Positive(x) else null // want
fun changed(x: Int): NonZero? {
    var y = x
    if (y == 0) return null
    y -= 1
    return NonZero(y) // want
}
fun looped(n: Natural) {
    var i = 10
    for (k in 0 until n.v) {
        Positive(i) // want
        i -= 1
    }
}
fun shadowed(x: Int): Int {
    val y = 1
    if (x > 0) {
        val y = 0
        return NonZero(y).v // want
    }
    return NonZero(y).v
}
fun byDefault(n: NonZero = NonZero(0)) = n // want
fun elvis(x: Int?) = NonZero(x ?: 0) // want
fun branches(x: Int) = NonZero(if (x > 0) x else 0) // want
val atTheTop = Percent(101) // want
class Holds { val p = Percent(200) } // want
enum class Level(val p: Percent) { LOW(Percent(-1)) } // want
fun inLambda(xs: List<Int>) = xs.map { Positive(it) } // want
fun referenced(xs: List<Int>) = xs.map(::Percent) // want
fun throughLet(x: Int) = x.let { NonZero(it) } // want
fun qualified(x: Int) = rattle.num.NonZero(x) // want
fun lambdaAssigns(x: Int): NonZero? { // want
    var y = x
    if (y == 0) return null
    run { y = 0 }
    return NonZero(y) // want
}
fun breaks(x: Int): NonZero { // want
    var y = x
    while (y == 0) {
        run { break }
    }
    return NonZero(y) // want
}
fun printsAndMakes(x: Int) {
    println(x)
    Positive(x) // want
}

// ---- exceptions in a covered function
fun divides(n: NonZero, x: Int) = n.v / x // want
fun modulo(n: NonZero, x: Int) = n.v % x // want
fun floors(n: NonZero, x: Int) = n.v.floorDiv(x) // want
fun index(xs: IntArray, n: Natural) = xs[n.v] // want
fun negative(xs: IntArray, n: NonZero) = if (n.v < xs.size) xs[n.v] else 0 // want
fun inclusive(xs: IntArray, n: NonZero): Int { var s = n.v; for (i in 0..xs.size) s += xs[i]; return s } // want
fun below(xs: IntArray, n: NonZero): Int { var s = n.v; for (i in xs.size - 1 downTo -1) s += xs[i]; return s } // want
fun last(xs: IntArray, n: NonZero) = xs[xs.lastIndex] + n.v // want
fun firstOf(xs: List<NonZero>) = xs.first() // want
fun character(s: String, n: Natural) = s[n.v] // want
fun stores(xs: IntArray, n: Natural) { xs[n.v] = 1 } // want
fun sized(n: NonZero) = IntArray(n.v) // want
fun sizedLocal(n: NonZero): Int { val t = IntArray(n.v); return t.size } // want
fun bounds(p: Percent, lo: Int) = p.v.coerceIn(lo, 10) // want
fun forced(n: NonZero?) = n!!.v // want
fun forcedCall(x: Int) = toNonZero(x)!! // want
fun thrown(n: NonZero) { if (n.v > 5) throw IllegalStateException("big") } // want
fun required(n: NonZero) { require(n.v > 0) } // want
fun checked(n: NonZero) { check(n.v > 0) { "no" } } // want
fun errors(n: NonZero): Int = if (n.v > 0) 1 else error("no") // want
fun todo(n: NonZero): Int = TODO() // want
fun cast(x: Any, n: NonZero) = x as Int // want
fun castToType(x: Any) = x as NonZero // want
fun parsed(n: NonZero, s: String) = s.toInt() // want
fun library(n: NonZero) = java.util.Objects.requireNonNull(n) // want
fun unknown(n: NonZero) = launch(n) // want
fun stepped(n: Positive, k: Int): Int { var s = n.v; for (i in 0 until 10 step k) s += i; return s } // want
fun staleGlobal(n: NonZero): Int {
    if (divisor != 0) {
        reset()
        return n.v / divisor // want
    }
    return 0
}
var divisor = 1
fun reset() { divisor = 0 }
class Box(var x: Int, val y: Int)
fun staleField(b: Box, n: NonZero) = if (b.x != 0) n.v / b.x else 0 // want
fun calledOne(total: Int, x: Int) = total / x // want
fun calls(n: NonZero) = calledOne(n.v, 0)
fun wrongWhen(n: Natural): Int { val d = when { n.v > 0 -> 1; else -> 0 }; return n.v / d } // want
fun noElse(b: Boolean, n: NonZero): Int { var d = 0; when { b -> d = 1 }; return n.v / d } // want
fun caught(n: NonZero) = try { n.v } catch (e: Exception) { 0 } // want
fun lambda(n: NonZero, xs: List<Int>) = xs.map { it / n.v } // want
fun localFunction(n: NonZero): Int { // want
    fun f(x: Int) = n.v / x
    return f(0)
}
fun anonymous(n: NonZero) = object { val x = n.v } // want
fun labelled(n: NonZero) { outer@ while (true) { break@outer } } // want
fun destructured(n: NonZero) { val (a, b) = Pair(n, 1) } // want
fun <T> generic(x: T, n: NonZero) = x // want
fun adds(xs: MutableList<NonZero>, n: NonZero) { xs.add(n) } // want
fun floating(n: NonZero) = n.v * 1.5 // want
fun extensionOnUnknown(n: NonZero) = n.v.hole() // want
fun extensionWrongType(n: NonZero) = "a".onInts() // want
fun Int.onInts() = this

class Money(val cents: Int) {
    operator fun plus(o: Money) = Money(cents + o.cents)
    operator fun invoke() = 1
}
fun operators(a: Money, n: NonZero) = a + a // want
fun invoked(a: Money, n: NonZero) = a() // want
data class Pairing(val a: Int)
fun equals(a: Pairing, n: NonZero) = a == a // want
fun template(a: Pairing, n: NonZero) = "$a ${n.v}" // want
//rattle:type self > 0
@JvmInline
value class Loud(val v: Int) { override fun toString() = "${100 / (v - 1)}" } // want
fun shout(l: Loud) = "$l" // want

open class Base { open fun f(x: Int) = 1 }
fun openCall(b: Base, n: NonZero) = b.f(n.v) // want
interface Shape { fun area(x: Int): Int }
fun interfaceCall(s: Shape, n: NonZero) = s.area(n.v) // want
fun over(a: Int) = a
fun over(a: Long) = 0
fun overloaded(n: NonZero) = over(n.v) // want
fun higher(f: (Int) -> Int, n: NonZero) = f(n.v) // want

class Slow { val half: Int get() = 100 / 0 } // want
fun getter(s: Slow, n: NonZero) = s.half + n.v
class Lazy { val x by lazy { 1 / 0 } }
fun delegated(l: Lazy, n: NonZero) = l.x // want
class Loaded(val n: Int) { val d = 10 / n }
fun constructs(n: NonZero) = Loaded(n.v) // want
object Config { val ratio = 10 / "".length }
fun readsObject(n: NonZero) = Config.ratio + n.v // want
class Factory { companion object { val cache = intArrayOf(1)[3]; fun make(n: NonZero) = n.v } } // want
fun readsCompanion(n: NonZero) = Factory.make(n) // want

//rattle:safe
fun safe(xs: IntArray) = xs[0] // want

open class Parent { open fun peek() {}; init { peek() } }
class Child(val n: NonZero) : Parent() // want
class Early { init { look(this) }
    val n: NonZero = NonZero(1) // want
}
fun look(e: Early) {}

@JvmName("shareFromJava") // want
fun javaShare(total: Int, n: NonZero) = total / n.v

val handedOut = listOf<NonZero>() // want
fun inferredCarrier() = 1 / 0 + handedOut.size // want
fun twoSteps(n: NonZero): Int { var s = n.v; for (i in 0 until 10 step 3 step 1) s += 1; return s } // want
fun generated(a: Pairing, n: NonZero) = a.copy() // want
class Tally { fun countOneBits() = 1; }
fun coerceAtMost(x: Int) = x
fun Int.onNumber(n: NonZero) = coerceAtMost(n.v) // want
