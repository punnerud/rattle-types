// A file whose first values run code: a covered function in it can throw before it starts.
package holes

import rattle.num.*

private val width = "".length

fun inBadFile(total: Int, n: NonZero) = total / n.v // want

val early = peek() // peek runs before `late` has its value
fun peek() = 0 // want: its file may throw while it is set up
val late: Positive = Positive(2) // want

val fromElsewhere = Percent(peek() + 101) // want
