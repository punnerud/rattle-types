-- PL/pgSQL, the language inside PostgreSQL. The types are those of rattle.types, as in every language.

-- rattle: (total: Money, percent: Percent) -> Money
CREATE FUNCTION discount(total integer, percent integer) RETURNS integer AS $$
DECLARE
  off integer := 0;
BEGIN
  IF percent >= 50 THEN
    off := 50;
  ELSIF percent > 0 THEN
    off := percent;
  END IF;
  RETURN total - total * off / 100;
END;
$$ LANGUAGE plpgsql;

-- rattle: (total: Money, people: 0 <= self <= 500) -> int
CREATE FUNCTION share_of(total integer, people integer) RETURNS integer AS $$
BEGIN
  IF people = 0 THEN
    RETURN 0;
  END IF;
  RETURN total / people;
END;
$$ LANGUAGE plpgsql;

-- rattle: (total: Money, people: int) -> int
CREATE FUNCTION split_bill(total integer, people integer) RETURNS integer AS $$
BEGIN
  RETURN total / people;                                         -- want
END;
$$ LANGUAGE plpgsql;

-- rattle: (total: int) -> int
CREATE FUNCTION doubled(total integer) RETURNS integer AS $$
DECLARE
  twice integer;
BEGIN
  twice := total * 2;                                            -- want
  RETURN twice;
END;
$$ LANGUAGE plpgsql;
