#!/bin/bash
# Every check of sqlport, one after the other, single-threaded, at low priority. From anywhere:
#   sqlport/check_all.sh            about 11 minutes at this priority (the Python checks take 1.5 minutes when run
#                                   directly); --antt also runs AnTT on the proofs (needs ../rattle built)
cd "$(dirname "$0")/.." || exit 1
low=; [ -x /usr/sbin/taskpolicy ] && low="/usr/sbin/taskpolicy -b"
fail=0
$low python3 -m sqlport.harness --cases 2000 --cli || fail=1
$low python3 -m sqlport.ruletest --cases 2000 || fail=1
$low python3 -m sqlport.faults || fail=1
$low python3 -m sqlport.planner || fail=1
if [ "$1" = "--antt" ]; then sqlport/antt/check.sh --no-cache || fail=1; fi
[ $fail = 0 ] && echo "sqlport: all checks pass" || echo "sqlport: FAILED"
exit $fail
