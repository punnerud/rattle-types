#!/usr/bin/env bash
# rattle: (base: Money, off: Percent) -> Money
fare() {
  local base=$1 off=$2
  echo $(( base * (100 - off) / 100 ))
}

# rattle: (total: Money, seats: Seats) -> int
each() {
  local total=$1 seats=$2
  echo $(( total / seats ))
}

# rattle: (sold: Count, seats: Seats) -> Percent
fill() {
  local sold=$1 seats=$2
  if (( sold >= seats )); then
    echo 100
    return
  fi
  local p=$(( sold * 100 / seats ))
  if (( p <= 100 )); then
    echo "$p"
    return
  fi
  echo 100
}

# rattle: (start: Hour, hours: Count) -> Hour
arrival() {
  local start=$1 hours=$2
  echo $(( (start + hours) % 24 ))
}

# rattle: (base: Money, people: int) -> int
share() {
  local base=$1 people=$2
  if (( people > 500 )); then
    echo 0
    return
  fi
  local half=$(fare "$base" 50)
  echo "$(each "$half" "$people")" # want
}

# rattle: (total: Money, people: int) -> int
split() {
  local total=$1 people=$2
  echo $(( total / people )) # want
}
