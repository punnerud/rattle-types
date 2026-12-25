// Package fine is ordinary code that has to build: an error here is a false alarm.
package fine

import (
	"errors"

	"github.com/punnerud/rattle-types/languages/go/num"
)

//rattle:type self > 0
type Count int

type Row struct {
	Name string
	N    num.NonZero
	P    num.Percent
}

var table = map[string]num.Percent{"a": 5, "b": 100}
var row = Row{Name: "x", N: 3}

const Default Count = 10

func field(r Row, t int) int { return t / int(r.N) }
func pfield(r *Row, t int) int {
	if r == nil {
		return 0
	}
	return t / int(r.N)
}
func item(xs []num.NonZero) int {
	t := 0
	for _, x := range xs {
		t += 100 / int(x)
	}
	return t
}
func again(n num.NonZero) num.NonZero     { return num.NonZero(n) }
func part(xs []num.NonZero) []num.NonZero { return xs[:len(xs)] }
func empty() []num.NonZero                { return make([]num.NonZero, 0) }
func half(p num.Percent) num.Percent      { return p/2 + 50 }
func rest(p num.Percent) num.Percent      { return 100 - p }
func mid(p, q num.Percent) num.Percent    { return (p + q) / 2 }
func next(c Count) Count {
	if c < 1000 {
		c++
	}
	return c
}
func parse(x int) (num.NonZero, error) {
	if x == 0 {
		return 1, errors.New("zero")
	}
	return num.NonZero(x), nil
}
func clamp(x int) num.Percent {
	return num.Percent(min(max(x, 0), 100))
}
func loop() (t int) {
	for p := num.Percent(0); p < 100; p++ {
		t += int(p)
	}
	return
}
func pick(p num.Percent) string {
	switch p {
	case 0:
		return "none"
	case 100:
		return "all"
	}
	return "some"
}

// decode reads a value that the database keeps in range.
//
//rattle:trust the column has a CHECK (n <> 0)
func decode(x int) num.NonZero { return num.NonZero(x) }

func use(x int) int {
	n, err := parse(x)
	if err != nil {
		return 0
	}
	return 10/int(n) + int(table["a"]) + int(row.P) + field(row, 1)
}
