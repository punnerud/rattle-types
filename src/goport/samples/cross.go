// Cross-check samples in Go: the same functions as cross.py, written as a Go programmer would. See cross.py.
package main

func sum_items(xs []int) int {
	s := 0
	for _, x := range xs {
		s += x
	}
	return s
}

func sum_indexed(xs []int) int {
	s := 0
	for i := 0; i < len(xs); i++ {
		s += xs[i]
	}
	return s
}

func index_of_max(xs []int) int {
	best := 0
	for i := 1; i < len(xs); i++ {
		if xs[i] > xs[best] {
			best = i
		}
	}
	return best
}

func clamp(x int, lo int, hi int) int {
	if x < lo {
		return lo
	}
	if x > hi {
		return hi
	}
	return x
}

func linear_search(xs []int, t int) int {
	for i := 0; i < len(xs); i++ {
		if xs[i] == t {
			return i
		}
	}
	return -1
}

func gcd(a int, b int) int {
	for b != 0 {
		t := a % b
		a = b
		b = t
	}
	return a
}

func count_positive(xs []int) int {
	c := 0
	for _, x := range xs {
		if x > 0 {
			c += 1
		}
	}
	return c
}

func reverse_in_place(xs []int) int {
	i := 0
	j := len(xs) - 1
	for i < j {
		t := xs[i]
		xs[i] = xs[j]
		xs[j] = t
		i += 1
		j -= 1
	}
	return len(xs)
}

func is_sorted(xs []int) bool {
	for i := 1; i < len(xs); i++ {
		if xs[i-1] > xs[i] {
			return false
		}
	}
	return true
}

func dot(xs []int, ys []int) int {
	s := 0
	for i := 0; i < len(xs); i++ {
		s += xs[i] * ys[i]
	}
	return s
}

func fib(n int) int {
	a := 0
	b := 1
	for i := 0; i < n; i++ {
		t := a + b
		a = b
		b = t
	}
	return a
}

func power_of_two(n int) bool {
	return n > 0 && (n&(n-1)) == 0
}

func abs_diff(a int, b int) int {
	if a > b {
		return a - b
	}
	return b - a
}

func digit_sum(n int) int {
	s := 0
	for n > 0 {
		s += n % 10
		n /= 10
	}
	return s
}

func max3(a int, b int, c int) int {
	return max(a, max(b, c))
}

func lower_bound(xs []int, t int) int {
	lo := 0
	hi := len(xs)
	for lo < hi {
		mid := (lo + hi) / 2
		if xs[mid] < t {
			lo = mid + 1
		} else {
			hi = mid
		}
	}
	return lo
}

func contains(xs []int, t int) bool {
	for _, x := range xs {
		if x == t {
			return true
		}
	}
	return false
}

func sign(x int) int {
	if x > 0 {
		return 1
	}
	if x < 0 {
		return -1
	}
	return 0
}

func sum_range(lo int, hi int) int {
	s := 0
	for i := lo; i < hi; i++ {
		s += i
	}
	return s
}

func xor_all(xs []int) int {
	x := 0
	for _, v := range xs {
		x ^= v
	}
	return x
}

func d_divide(a int, b int) int { return a / b }

func d_remainder(a int, b int) int { return a % b }

func d_multiply(a int, b int) int { return a * b }

func d_shift(n int) int { return 1 << n }

func d_last(xs []int, i int) int { return xs[i] }

func shift_right(a int, n int) int { return a >> n }

func evens(xs []int) []int {
	out := []int{}
	for _, x := range xs {
		if x%2 == 0 {
			out = append(out, x)
		}
	}
	return out
}

func count_byte(s string, c byte) int {
	n := 0
	for i := 0; i < len(s); i++ {
		if s[i] == c {
			n += 1
		}
	}
	return n
}

func tally(xs []int) int {
	m := map[int]int{}
	for _, x := range xs {
		m[x]++
	}
	return len(m)
}
