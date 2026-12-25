      * rattle: (base: Money, cut_off: Percent) -> Money
       IDENTIFICATION DIVISION.
       PROGRAM-ID. FARE.
       DATA DIVISION.
       LINKAGE SECTION.
       01 BASE PIC S9(9) COMP-5.
       01 CUT-OFF PIC S9(9) COMP-5.
       01 PRICE PIC S9(9) COMP-5.
       PROCEDURE DIVISION USING BASE CUT-OFF PRICE.
           COMPUTE PRICE = BASE * (100 - CUT-OFF) / 100.
           GOBACK.
       END PROGRAM FARE.

      * rattle: (total: Money, seats: Seats) -> int
       IDENTIFICATION DIVISION.
       PROGRAM-ID. EACH.
       DATA DIVISION.
       LINKAGE SECTION.
       01 TOTAL PIC S9(9) COMP-5.
       01 SEATS PIC S9(9) COMP-5.
       01 PART PIC S9(9) COMP-5.
       PROCEDURE DIVISION USING TOTAL SEATS PART.
           DIVIDE TOTAL BY SEATS GIVING PART.
           GOBACK.
       END PROGRAM EACH.

      * rattle: (sold: Count, seats: Seats) -> Percent
       IDENTIFICATION DIVISION.
       PROGRAM-ID. FILL.
       DATA DIVISION.
       LINKAGE SECTION.
       01 SOLD PIC S9(9) COMP-5.
       01 SEATS PIC S9(9) COMP-5.
       01 FULL PIC S9(9) COMP-5.
       PROCEDURE DIVISION USING SOLD SEATS FULL.
           IF SOLD >= SEATS
             MOVE 100 TO FULL
           ELSE
             COMPUTE FULL = FUNCTION MIN(
                 FUNCTION INTEGER-PART(SOLD * 100 / SEATS), 100)
           END-IF.
           GOBACK.
       END PROGRAM FILL.

      * rattle: (start_at: Hour, hours: Count) -> Hour
       IDENTIFICATION DIVISION.
       PROGRAM-ID. ARRIVAL.
       DATA DIVISION.
       LINKAGE SECTION.
       01 START-AT PIC S9(9) COMP-5.
       01 HOURS PIC S9(9) COMP-5.
       01 LANDS PIC S9(9) COMP-5.
       PROCEDURE DIVISION USING START-AT HOURS LANDS.
           COMPUTE LANDS = FUNCTION MOD(START-AT + HOURS, 24).
           GOBACK.
       END PROGRAM ARRIVAL.

      * rattle: (base: Money, people: int) -> int
       IDENTIFICATION DIVISION.
       PROGRAM-ID. SHARE.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 CUT-OFF PIC S9(9) COMP-5.
       01 PRICE PIC S9(9) COMP-5.
       LINKAGE SECTION.
       01 BASE PIC S9(9) COMP-5.
       01 PEOPLE PIC S9(9) COMP-5.
       01 PART PIC S9(9) COMP-5.
       PROCEDURE DIVISION USING BASE PEOPLE PART.
           IF PEOPLE > 500
             MOVE 0 TO PART
             GOBACK
           END-IF.
           MOVE 50 TO CUT-OFF.
           CALL "FARE" USING BASE CUT-OFF PRICE.
           CALL "EACH" USING PRICE PEOPLE PART. *> want
           GOBACK.
       END PROGRAM SHARE.

      * rattle: (total: Money, people: int) -> int
       IDENTIFICATION DIVISION.
       PROGRAM-ID. SPLIT.
       DATA DIVISION.
       LINKAGE SECTION.
       01 TOTAL PIC S9(9) COMP-5.
       01 PEOPLE PIC S9(9) COMP-5.
       01 PART PIC S9(9) COMP-5.
       PROCEDURE DIVISION USING TOTAL PEOPLE PART.
           DIVIDE TOTAL BY PEOPLE GIVING PART. *> want
           GOBACK.
       END PROGRAM SPLIT.
