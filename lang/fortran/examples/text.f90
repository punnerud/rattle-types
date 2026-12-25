! rattle: (name: text) -> text
function label(name) result(out)
  character(len=*), intent(in) :: name
  character(len=64) :: out
  out = "seat " // name
end function
! rattle: (total: 0 <= self <= 1000, n: int, sort: text) -> int
integer function rate(total, n, sort)
  integer, intent(in) :: total, n
  character(len=*), intent(in) :: sort
  if (sort == "group") then
    rate = total / n ! want
    return
  end if
  rate = total
end function
