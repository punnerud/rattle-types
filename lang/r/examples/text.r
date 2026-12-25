# rattle: (name: text) -> text
label <- function(name) {
  paste0("seat ", name)
}
# rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
rate <- function(total, n, kind) {
  if (kind == "group") {
    return(total %/% n) # want
  }
  total
}
