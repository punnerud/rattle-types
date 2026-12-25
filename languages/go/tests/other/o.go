// Package other is called by package cover.
package other

import "github.com/punnerud/rattle-types/languages/go/num"

// Bare promises nothing.
func Bare(x int) int { return 10 / x }

// Typed has a Rattle type, so its own build covers all of it.
func Typed(n num.NonZero) int { return 10 / int(n) }

//rattle:safe
func Safe(x int) int { return x + 1 }

//rattle:trust x comes from a table without zeros
func Trusted(x int) int { return 10 / x }
