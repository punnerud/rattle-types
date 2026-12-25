      * rattle: (n: Count, xs: [Money; n], i: int) -> int
       IDENTIFICATION DIVISION.
       PROGRAM-ID. PICK.
       DATA DIVISION.
       LINKAGE SECTION.
       01 N PIC S9(9) COMP-5.
       01 XS.
          05 PRICE PIC S9(9) COMP-5 OCCURS 100 TIMES.
       01 I PIC S9(9) COMP-5.
       01 PART PIC S9(9) COMP-5.
       PROCEDURE DIVISION USING N XS I PART.
           IF I < 1 OR I > N
             MOVE -1 TO PART
           ELSE
             MOVE PRICE(I) TO PART
           END-IF.
           GOBACK.
       END PROGRAM PICK.

      * rattle: (n: Count, xs: [Money; n]) -> int
       IDENTIFICATION DIVISION.
       PROGRAM-ID. BEST.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 I PIC S9(9) COMP-5.
       LINKAGE SECTION.
       01 N PIC S9(9) COMP-5.
       01 XS.
          05 PRICE PIC S9(9) COMP-5 OCCURS 100 TIMES.
       01 MOST PIC S9(9) COMP-5.
       PROCEDURE DIVISION USING N XS MOST.
           MOVE 0 TO MOST.
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > N
             IF PRICE(I) > MOST
               MOVE PRICE(I) TO MOST
             END-IF
           END-PERFORM.
           GOBACK.
       END PROGRAM BEST.

      * rattle: (n: Count, xs: [Money; n]) -> int
       IDENTIFICATION DIVISION.
       PROGRAM-ID. CAPPED.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 I PIC S9(9) COMP-5.
       LINKAGE SECTION.
       01 N PIC S9(9) COMP-5.
       01 XS.
          05 PRICE PIC S9(9) COMP-5 OCCURS 100 TIMES.
       01 TOTAL PIC S9(9) COMP-5.
       PROCEDURE DIVISION USING N XS TOTAL.
           MOVE 0 TO TOTAL.
           PERFORM VARYING I FROM 1 BY 1 UNTIL I > N
             IF TOTAL <= 1000000
               ADD PRICE(I) TO TOTAL
             END-IF
           END-PERFORM.
           GOBACK.
       END PROGRAM CAPPED.

      * rattle: (n: Count, xs: [Money; n]) -> int
       IDENTIFICATION DIVISION.
       PROGRAM-ID. FINAL-ONE.
       DATA DIVISION.
       LINKAGE SECTION.
       01 N PIC S9(9) COMP-5.
       01 XS.
          05 PRICE PIC S9(9) COMP-5 OCCURS 100 TIMES.
       01 PART PIC S9(9) COMP-5.
       PROCEDURE DIVISION USING N XS PART.
           MOVE PRICE(N) TO PART. *> want
           GOBACK.
       END PROGRAM FINAL-ONE.

      * rattle: (total: Money, n: Count, xs: [Money; n]) -> int
       IDENTIFICATION DIVISION.
       PROGRAM-ID. MEAN.
       DATA DIVISION.
       LINKAGE SECTION.
       01 TOTAL PIC S9(9) COMP-5.
       01 N PIC S9(9) COMP-5.
       01 XS.
          05 PRICE PIC S9(9) COMP-5 OCCURS 100 TIMES.
       01 PART PIC S9(9) COMP-5.
       PROCEDURE DIVISION USING TOTAL N XS PART.
           DIVIDE TOTAL BY N GIVING PART. *> want
           GOBACK.
       END PROGRAM MEAN.
