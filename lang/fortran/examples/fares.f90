module fares
  implicit none
contains

  ! rattle: (base: Money, off: Percent) -> Money
  integer function fare(base, off)
    integer, intent(in) :: base, off
    fare = base * (100 - off) / 100
  end function

  ! rattle: (total: Money, seats: Seats) -> int
  integer function each(total, seats)
    integer, intent(in) :: total, seats
    each = total / seats
  end function

  ! rattle: (sold: Count, seats: Seats) -> Percent
  integer function fill(sold, seats)
    integer, intent(in) :: sold, seats
    if (sold >= seats) then
      fill = 100
      return
    end if
    fill = min(sold * 100 / seats, 100)
  end function

  ! rattle: (start: Hour, hours: Count) -> Hour
  integer function arrival(start, hours)
    integer, intent(in) :: start, hours
    arrival = mod(start + hours, 24)
  end function

  ! rattle: (base: Money, people: int) -> int
  integer function share(base, people)
    integer, intent(in) :: base, people
    if (people > 500) then
      share = 0
    else
      share = each(fare(base, 50), people) ! want
    end if
  end function

  ! rattle: (total: Money, people: int) -> int
  integer function split(total, people)
    integer, intent(in) :: total, people
    split = total / people ! want
  end function
end module
