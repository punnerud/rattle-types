// Ready integer types that carry a condition. `rtcheck types` shows, for every place where a value of one is made, that the
// condition holds; plain Kotlin sees value classes of one Int, and nothing is added at run time.
//
// Nothing here is special: a type of your own is made the same way, in your own file. Put this file among your sources, and
// among the paths that `rtcheck types` reads.
//
// Each `to` function tests a number that comes from outside, and gives null if it does not fit.
package rattle.num

/** Any Int but 0: what a divisor has to be. */
//rattle:type self != 0
@JvmInline
value class NonZero(val v: Int)

/** 1 or more: a count that there is at least one of, a page size. */
//rattle:type self > 0
@JvmInline
value class Positive(val v: Int)

/** 0 or more: a length, an amount. */
//rattle:type self >= 0
@JvmInline
value class Natural(val v: Int)

/** A whole number from 0 to 100. */
//rattle:type 0 <= self && self <= 100
@JvmInline
value class Percent(val v: Int)

/** A TCP or UDP port that can be named. */
//rattle:type 1 <= self && self <= 65535
@JvmInline
value class Port(val v: Int)

//rattle:type 1 <= self && self <= 12
@JvmInline
value class Month(val v: Int)

//rattle:type 0 <= self && self <= 23
@JvmInline
value class Hour(val v: Int)

//rattle:type 0 <= self && self <= 59
@JvmInline
value class Minute(val v: Int)

//rattle:type 0 <= self && self <= 59
@JvmInline
value class Second(val v: Int)

fun toNonZero(x: Int): NonZero? = if (x != 0) NonZero(x) else null

fun toPositive(x: Int): Positive? = if (x > 0) Positive(x) else null

fun toNatural(x: Int): Natural? = if (x >= 0) Natural(x) else null

fun toPercent(x: Int): Percent? = if (x in 0..100) Percent(x) else null

fun toPort(x: Int): Port? = if (x in 1..65535) Port(x) else null

fun toMonth(x: Int): Month? = if (x in 1..12) Month(x) else null

fun toHour(x: Int): Hour? = if (x in 0..23) Hour(x) else null

fun toMinute(x: Int): Minute? = if (x in 0..59) Minute(x) else null

fun toSecond(x: Int): Second? = if (x in 0..59) Second(x) else null
