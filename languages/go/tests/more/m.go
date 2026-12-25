//go:build rattle_holes

// Package more holds one function for each further way in which Go code can end in a panic, or can do what the checker
// does not follow. Every function below a line `want` must have an error, and no other function may have one.
package more

import "github.com/punnerud/rattle-types/languages/go/num"

type In struct{ A int }
type Out struct {
	*In
	B int
}
type I interface{ F() int }

var table = []int{1, 2, 3}
var zero int

// want
func strIndex(s string, i int, n num.NonZero) byte { return s[i] }

// want
func divAssign(a, b int, n num.NonZero) int { a /= b; return a }

// want
func modAssign(a, b int, n num.NonZero) int { a %= b; return a }

// want
func shAssign(a, b int, n num.NonZero) int { a <<= b; return a }

// want
func arr(a [4]int, i int, n num.NonZero) int { return a[i] }

// want
func arrp(a *[4]int, n num.NonZero) int { return a[1] }

// want
func setIndex(a []int, i int, n num.NonZero) { a[i] = 1 }

// want
func incIndex(a []int, i int, n num.NonZero) { a[i]++ }

// want
func star(p *int, n num.NonZero) int { return *p }

// want
func starSet(p *int, n num.NonZero) { *p = 1 }

// want
func embedded(o Out, n num.NonZero) int { return o.A }

// want
func assert(x any, n num.NonZero) int { return x.(int) }

// want
func iface(x I, n num.NonZero) int { return x.F() }

// want
func toArr(xs []int, n num.NonZero) [2]int { return [2]int(xs) }

// want
func three(xs []int, i int, n num.NonZero) []int { return xs[0:1:i] }

// want
func global(i int, n num.NonZero) int { return table[i] }

// want
func globalDiv(a int, n num.NonZero) int { return a / zero }

// want
func globalOK(n num.NonZero) int {
	if zero != 0 {
		bump()
		return 1 / zero
	}
	return 0
}

// want
func bump() { zero = 0 }

// want
func goes(n num.NonZero, x int) { go boom(x) }

// want
func defers(n num.NonZero, x int) { defer boom(x) }

// want
func boom(x int) int { return 1 / x }

// want
func closure(n num.NonZero, x int) int { f := func() int { return 1 / x }; return f() }

// want
func mval(p *P, n num.NonZero) int { f := p.get; return f() }

type P struct{ v []int }

// want
func (p *P) get() int { return p.v[0] }

// want
func mapStruct(o struct{ m map[int]int }, n num.NonZero) { o.m[1]++ }

// want
func mapIface(m map[any]int, k any, n num.NonZero) int { return m[k] }

// want
func cmpIface(a, b any, n num.NonZero) bool { return a == b }

// want
func send(c chan int, n num.NonZero) { close(c) }

// want
func fresh2(b bool, n num.NonZero) {
	var m map[int]int
	if b {
		m = map[int]int{}
	}
	m[1] = 1
}

// want
func generic(n num.NonZero, xs []int) int { return first(xs) }

// want
func first[T any](xs []T) T { return xs[0] }

// want
func loop(xs []int, n num.NonZero) int {
	t := 0
	for i := 0; i <= len(xs); i++ {
		t += xs[i]
	}
	return t
}

// want
func alias(xs [][]int, n num.NonZero) int {
	if len(xs) > 0 && len(xs[0]) > 0 {
		xs[0] = nil
		return xs[0][0]
	}
	return 0
}

// want
func dead(n num.NonZero, x int) int {
	for {
		if x == 3 {
			break
		}
		x++
	}
	return 10 / (x - 3)
}

// want
func shadow(n num.NonZero, x int) int {
	if x != 0 {
		x := 0
		return 1 / x
	}
	return 1
}

// want
func local(x int) int { type T struct{ n num.NonZero }; return 1 / x }

var bad = boot(0)

// want
func boot(x int) num.NonZero {
	if x > 0 {
		return num.NonZero(1 / x)
	}
	return num.NonZero(1 / (x + 0))
}
