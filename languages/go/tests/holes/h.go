//go:build rattle_holes

// Every line that is marked `want` makes a value that its type does not allow, or that nobody can show to be allowed.
// cli/tests_go.py asks for an error at each of them and at no other line.
package holes

import "github.com/punnerud/rattle-types/languages/go/num"

type Row struct{ N num.NonZero }
type Pair struct {
	A int
	R Row
}

const none = 0
const Bad num.NonZero = 0 // want

func constName() num.NonZero                        { return none }                 // want
func reslice(xs []num.NonZero, n int) []num.NonZero { return xs[:n] }               // want
func newOne() *num.NonZero                          { return new(num.NonZero) }     // want
func newRow() *Row                                  { return &Row{} }               // want
func nested() Pair                                  { return Pair{A: 1} }           // want
func arr() [3]num.NonZero                           { return [3]num.NonZero{1, 2} } // want
func named(x int) (n num.NonZero, err error) { // want
	n = 1
	return
}
func app(xs []num.NonZero, x int) []num.NonZero { return append(xs, num.NonZero(x)) } // want
func appc(xs []num.NonZero) []num.NonZero       { return append(xs, 0) }              // want
func viaPtr(p *num.NonZero)                     { *p = 0 }                            // want
func viaField(r *Row, x int)                    { r.N = num.NonZero(x) }              // want
func conv(p *int) *num.NonZero                  { return (*num.NonZero)(p) }          // want
func dec(n num.NonZero) num.NonZero {
	n-- // want
	return n
}
func plus(n num.NonZero, k num.NonZero) num.NonZero {
	n += k // want
	return n
}
func lit() func() num.NonZero                       { return func() num.NonZero { return 0 } } // want
func got(m map[int]num.NonZero) (num.NonZero, bool) { v, ok := m[1]; return v, ok }            // want
func recv(c chan num.NonZero) num.NonZero           { return <-c }                             // want
func small(p num.Percent) num.Percent               { return 50 + p*2 }                        // want
func loop() (t int) {
	for p := num.Percent(0); p <= 100; p++ { // want
		t += int(p)
	}
	return
}
func assert(x any) num.NonZero { v, _ := x.(num.NonZero); return v } // want
func clr(xs []num.NonZero)     { clear(xs) }                         // want
func swap(x int) num.NonZero {
	if x > 0 {
		x = -x
	}
	return num.NonZero(x) // want
}

var table = map[string]num.Percent{"a": 5, "b": 101} // want
var arrv [2]num.NonZero                              // want

func elided() []*Row { return []*Row{{}} } // want
