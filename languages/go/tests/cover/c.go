//go:build rattle_holes

// Functions with Rattle types, and what they call. Every line that is marked `want` can end in a panic, or is something
// that the checker cannot follow. cli/tests_go.py asks for an error at each of them and at no other line.
package cover

import (
	"errors"
	"fmt"
	"strconv"
	"strings"

	"github.com/punnerud/rattle-types/languages/go/num"
	"github.com/punnerud/rattle-types/languages/go/tests/other"
)

type Node struct {
	Next *Node
	V    int
}

func index(xs []int, i int, n num.NonZero) int { return xs[i] / int(n) } // want
func divide(a, b int, n num.NonZero) int       { return a/b + int(n) }   // want
func pointer(p *Node, n num.NonZero) int       { return p.V + int(n) }   // want
func slice(xs []int, n num.Natural) []int      { return xs[int(n):] }    // want
func shift(x, by int, n num.NonZero) int       { return x<<by + int(n) } // want
func gives(n num.NonZero) int {
	if n > 5 {
		panic("too large") // want
	}
	return int(n)
}
func store(m map[string]int, n num.NonZero) { m["a"] = int(n) }              // want
func size(n int, p num.Percent) []int       { return make([]int, n+int(p)) } // want

func calls(n num.NonZero, x int) int { return below(x) + int(n) }
func below(x int) int                { return deeper(x) + 1 }
func deeper(x int) int               { return 100 / x } // want
func (p *Node) value() int           { return p.V }     // want
func method(p *Node, n num.NonZero) int {
	return p.value() + int(n)
}
func bare(n num.NonZero, x int) int         { return other.Bare(x) + int(n) } // want
func repeat(n num.NonZero, x int) string    { return strings.Repeat("a", x) } // want
func prints(n num.NonZero)                  { fmt.Println(int(n)) }           // want
func value(f func() int, n num.NonZero) int { return f() + int(n) }           // want
func body(x int) int { // it has the type inside only
	if m, ok := num.ToPercent(x); ok && num.Percent(1) < m {
		return 100 / x // want
	}
	return 100 / (x - 1) // want
}

// ---- what is fine

func safeIndex(xs []int, i int, n num.NonZero) int {
	if i < 0 || i >= len(xs) {
		return 0
	}
	return xs[i] / int(n)
}
func never(p num.Percent) int {
	if p > 100 {
		panic("cannot be")
	}
	return int(p)
}
func room(p num.Percent) []int { return make([]int, int(p)) }
func fresh(n num.NonZero) map[string]int {
	m := map[string]int{}
	m["a"] = int(n)
	return m
}
func across(n num.NonZero) int  { return other.Typed(n) }
func across2(n num.NonZero) int { return other.Safe(int(n)) }
func across3(n num.NonZero) int { return other.Trusted(int(n)) }
func std(n num.NonZero, s string) (string, error) {
	if s == "" {
		return "", errors.New("empty")
	}
	return strconv.Itoa(int(n)), nil
}
func walk(p *Node, n num.NonZero) int {
	t := 0
	for p != nil {
		t += p.V / int(n)
		p = p.Next
	}
	return t
}

//rattle:trust printing does not end in a panic here
func show(n num.NonZero)  { fmt.Println(int(n)) }
func shows(n num.NonZero) { show(n) }

// Nothing here has a Rattle type, so nothing is asked of it.
func plain(xs []int, i int) int { return xs[i] / i }
