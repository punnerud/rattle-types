"""Writes what one run of AnTT said, for check.sh: the verdict, the checker's version, the SHA-256 of the checked
source, and the names of its public theorems. rules.py calls a rule proved only if this record says `accepted`
for the very text of Rules.antt that is in the folder now."""
import hashlib
import json
import re
import sys

verdict, source, version = sys.argv[1:4]
text = open(source, encoding="utf-8").read()
names = re.findall(r"^pub ([a-z0-9_]+(?:-[a-z0-9_]+)+) :", text, re.M)
print(json.dumps({"verdict": verdict, "checker": version, "source": "src/Rules.antt",
                  "sha256": hashlib.sha256(text.encode()).hexdigest(), "theorems": names if verdict == "accepted" else []},
                 indent=1))
