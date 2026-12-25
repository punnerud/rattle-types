module stock
  implicit none
contains

  ! rattle: (xs: [Money], i: int) -> int
  integer function at(xs, i)
    integer, intent(in) :: xs(:)
    integer, intent(in) :: i
    if (i < 1 .or. i > size(xs)) then
      at = -1
    else
      at = xs(i)
    end if
  end function

  ! rattle: (xs: [Money]) -> int
  integer function best(xs)
    integer, intent(in) :: xs(:)
    integer :: i
    best = 0
    do i = 1, size(xs)
      if (xs(i) > best) then
        best = xs(i)
      end if
    end do
  end function

  ! rattle: (xs: [Money]) -> int
  integer function capped(xs)
    integer, intent(in) :: xs(:)
    integer :: i
    capped = 0
    do i = 1, size(xs)
      if (capped <= 1000000) then
        capped = capped + xs(i)
      end if
    end do
  end function

  ! rattle: (xs: [Money]) -> int
  integer function last(xs)
    integer, intent(in) :: xs(:)
    last = xs(size(xs)) ! want
  end function

  ! rattle: (total: Money, xs: [Money]) -> int
  integer function mean(total, xs)
    integer, intent(in) :: total, xs(:)
    mean = total / size(xs) ! want
  end function
end module
