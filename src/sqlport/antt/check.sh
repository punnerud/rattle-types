#!/bin/bash
# Check sqlport's AnTT proofs in a COPY under scratch/sqlport/antt, so that neither this folder nor the main AnTT
# project (antt/) is written to. One thread, at low priority. Needs a built checkout of Rattle beside the
# repository (../rattle), or RATTLE=/path/to/rattle; ANTT=/path/to/antt names another checker.
#   sqlport/antt/check.sh            check everything afresh and record what was accepted (accepted.json)
set -e
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
rattle="${RATTLE:-$(cd "$root/../../rattle" && pwd)}"
antt="${ANTT:-$rattle/rattle/build/cargo-mac/release/antt}"
work="$root/scratch/sqlport/antt"
rm -rf "$work"
mkdir -p "$work"
cp -R "$here/src" "$work/src"
printf '{"name": "sqlport", "mounts": {"std": "%s/antt/lib", "native": "%s/antt/lib/native"}, "native-extensions": ["nat"]}\n' \
    "$rattle" "$rattle" > "$work/antt-project.json"
export ANTT_CACHE_DIR="$root/scratch/sqlport/antt-cache"
low=; [ -x /usr/sbin/taskpolicy ] && low="/usr/sbin/taskpolicy -b"
cd "$work"
if $low "$antt" check -j 1 "$@" src > "$work/out.txt" 2>&1; then verdict=accepted; else verdict=refused; fi
cat "$work/out.txt"
# second pass: the false claims of wrong/Wrong.antt must ALL be refused
cp "$here/wrong/Wrong.antt" "$work/src/Wrong.antt"
echo "pub mod Wrong" >> "$work/src/Lib.antt"
$low "$antt" check -j 1 "$@" src > "$work/wrong.txt" 2>&1 || true
grep "Wrong.antt:.*declaration" "$work/wrong.txt" || true
claims=$(grep -c '^[a-z-]* : .*≡\|^    → .*≡' "$here/wrong/Wrong.antt")
if ! grep -q "Wrong.antt: 3 declaration(s) admitted, 3 rejected" "$work/wrong.txt"; then
    echo "AnTT did not refuse exactly the 3 false claims: see $work/wrong.txt"; verdict=refused
fi
rm "$work/src/Wrong.antt"
python3 "$here/record.py" "$verdict" "$here/src/Rules.antt" "$("$antt" --version 2>/dev/null | head -1)" > "$here/accepted.json"
echo "AnTT: $verdict (recorded in sqlport/antt/accepted.json)"
[ "$verdict" = accepted ]
