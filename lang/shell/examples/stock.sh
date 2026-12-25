#!/usr/bin/env bash
# rattle: (i: int, xs: [Money]) -> int
at() {
  local i=$1 xs=("${@:2}")
  if (( i < 0 || i >= ${#xs[@]} )); then
    echo -1
    return
  fi
  echo "${xs[i]}"
}

# rattle: (xs: [Money]) -> int
best() {
  local xs=("${@:1}")
  local most=0
  for x in "${xs[@]}"; do
    if (( x > most )); then
      most=$x
    fi
  done
  echo "$most"
}

# rattle: (xs: [Money]) -> int
capped() {
  local xs=("${@:1}")
  local sum=0
  for (( i = 0; i < ${#xs[@]}; i++ )); do
    if (( sum <= 1000000 )); then
      (( sum += xs[i] ))
    fi
  done
  echo "$sum"
}

# rattle: (xs: [Money]) -> int
last() {
  local xs=("${@:1}")
  echo $(( xs[${#xs[@]} - 1] )) # want
}

# rattle: (sum: Money, xs: [Money]) -> int
mean() {
  local sum=$1 xs=("${@:2}")
  echo $(( sum / ${#xs[@]} )) # want
}
