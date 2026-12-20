#!/bin/bash
# All checks, or with --faults the planted faults. One process, on the efficiency cores of a Mac, a minute or two.
# Python 3.12 or later, standard library only.
low=; [ -x /usr/sbin/taskpolicy ] && low="/usr/sbin/taskpolicy -b"
cd "$(dirname "$0")" && exec $low python3 tests/run.py "$@"
