#!/bin/bash
# Check the AnTT part: antt/check.sh [FILE] (default: all of src). One thread, on the efficiency cores.
# --no-cache checks everything afresh, the library modules too.
cd "$(dirname "$0")"
export ANTT_CACHE_DIR="${ANTT_CACHE_DIR:-$(cd .. && pwd)/scratch/antt-cache}"
# A checkout of Rattle beside this repository, or the checker that $ANTT names.
antt="${ANTT:-../../../rattle/rattle/build/cargo-mac/release/antt}"
case "${!#}" in -*|"$0") set -- "$@" src ;; esac      # no file named
low=; [ -x /usr/sbin/taskpolicy ] && low="/usr/sbin/taskpolicy -b"
exec $low "$antt" check -j 1 "$@"
