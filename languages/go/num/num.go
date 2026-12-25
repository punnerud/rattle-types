// Package num has ready integer types that carry a condition. `go build` with Rattle types shows, for every place where a
// value of one is made, that the condition holds; plain Go sees ordinary integers.
//
// Nothing here is special: a type of your own is made the same way, in your own package.
package num

// NonZero is any integer but 0: what a divisor has to be.
//
//rattle:type self != 0
type NonZero int

// Positive is 1 or more: a count that there is at least one of, a page size.
//
//rattle:type self > 0
type Positive int

// Natural is 0 or more: a length, an amount.
//
//rattle:type self >= 0
type Natural int

// Percent is a whole number from 0 to 100.
//
//rattle:type 0 <= self && self <= 100
type Percent int

// Port is a TCP or UDP port that can be named.
//
//rattle:type 1 <= self && self <= 65535
type Port int

// Month is 1 to 12, Hour 0 to 23, Minute and Second 0 to 59.
//
//rattle:type 1 <= self && self <= 12
type Month int

//rattle:type 0 <= self && self <= 23
type Hour int

//rattle:type 0 <= self && self <= 59
type Minute int

//rattle:type 0 <= self && self <= 59
type Second int

// The To functions test a number that comes from outside. If the answer is false, the value is only a stand-in.

func ToNonZero(x int) (NonZero, bool) {
	if x == 0 {
		return 1, false
	}
	return NonZero(x), true
}

func ToPositive(x int) (Positive, bool) {
	if x < 1 {
		return 1, false
	}
	return Positive(x), true
}

func ToNatural(x int) (Natural, bool) {
	if x < 0 {
		return 0, false
	}
	return Natural(x), true
}

func ToPercent(x int) (Percent, bool) {
	if x < 0 || x > 100 {
		return 0, false
	}
	return Percent(x), true
}

func ToPort(x int) (Port, bool) {
	if x < 1 || x > 65535 {
		return 1, false
	}
	return Port(x), true
}

func ToMonth(x int) (Month, bool) {
	if x < 1 || x > 12 {
		return 1, false
	}
	return Month(x), true
}

func ToHour(x int) (Hour, bool) {
	if x < 0 || x > 23 {
		return 0, false
	}
	return Hour(x), true
}

func ToMinute(x int) (Minute, bool) {
	if x < 0 || x > 59 {
		return 0, false
	}
	return Minute(x), true
}

func ToSecond(x int) (Second, bool) {
	if x < 0 || x > 59 {
		return 0, false
	}
	return Second(x), true
}
