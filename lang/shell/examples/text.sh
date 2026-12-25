# rattle: (name: text) -> text
label() {
  local name=$1
  echo "seat $name"
}
# rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
rate() {
  local total=$1 n=$2 kind=$3
  if [[ $kind == "group" ]]; then
    echo $(( total / n )) # want
    return
  fi
  echo "$total"
}
