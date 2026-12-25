"""Kotlin source to its PSI tree as JSON, with one JVM for a whole batch of files (jvm/KtDump.java).

The parser is the PSI of kotlin-compiler 2.5.0, an internal API, so the version is pinned and recorded in every result.
Files are parsed only, never compiled or run.

    python3 -m javaport.ktdump FILE...        # prints one JSON line per file
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KOTLIN = Path("/Volumes/StorSSD/tools/kotlin/2.5.0/libexec")
LIB = KOTLIN / "lib"
CLASSES = ROOT / "scratch" / "javaport" / "classes" / "kt"
SOURCE = Path(__file__).resolve().parent / "jvm" / "KtDump.java"
TMP = "/Volumes/StorSSD/cache/jvm-tmp"
HOME = ROOT / "scratch" / "javaport" / "kt" / "home"       # the compiler must not write to the user's home folder
LOW = ["/usr/sbin/taskpolicy", "-b"] if os.path.exists("/usr/sbin/taskpolicy") else []
JARS = [LIB / n for n in ("kotlin-compiler.jar", "kotlin-stdlib.jar", "kotlin-reflect.jar", "kotlinx-coroutines-core-jvm.jar",
                          "annotations-13.0.jar")]


def java_home():
    return subprocess.run(["/usr/libexec/java_home", "-v", "21"], capture_output=True, text=True, check=True).stdout.strip()


def classpath():
    return os.pathsep.join(map(str, [CLASSES, *[j for j in JARS if j.exists()]]))


def env():
    e = dict(os.environ, JAVA_HOME=java_home())
    e.pop("JAVA_TOOL_OPTIONS", None)
    return e


def build():
    """Compile KtDump once; again only when its source is newer than the class file."""
    out = CLASSES / "KtDump.class"
    if out.exists() and out.stat().st_mtime >= SOURCE.stat().st_mtime:
        return
    CLASSES.mkdir(parents=True, exist_ok=True)
    subprocess.run([*LOW, f"{java_home()}/bin/javac", f"-J-Djava.io.tmpdir={TMP}", "-J-XX:ActiveProcessorCount=2",
                    "-J-Xmx1g", "-nowarn", "-cp", classpath(), "-d", str(CLASSES), str(SOURCE)], check=True, env=env())


def command():
    HOME.mkdir(parents=True, exist_ok=True)
    return [*LOW, f"{java_home()}/bin/java", "-Xmx2g", "-XX:ActiveProcessorCount=2", f"-Djava.io.tmpdir={TMP}",
            f"-Duser.home={HOME}", f"-Didea.home.path={HOME}", "-Didea.io.use.nio2=true", "-Djava.awt.headless=true",
            "-cp", classpath(), "KtDump"]


def dump(paths):
    """(header, iterator of per-file results) for these files, in their order. One JVM for all."""
    build()
    p = subprocess.Popen(command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env(),
                         cwd=str(HOME), text=True, encoding="utf-8")
    out, err = p.communicate("".join(f"{os.path.abspath(x)}\n" for x in paths))
    lines = out.splitlines()
    if p.returncode != 0 or not lines:
        raise RuntimeError(f"KtDump failed ({p.returncode}): {err[-2000:]}")
    return json.loads(lines[0]), [json.loads(x) for x in lines[1:]]


def strip(node):
    """The tree without the newline flags: what the round trip and the hashes compare."""
    if "c" in node:
        return {"t": node["t"], "c": [strip(c) for c in node["c"]]}
    return {"t": node["t"], "x": node["x"]}


if __name__ == "__main__":
    head, rows = dump(sys.argv[1:])
    print(json.dumps(head))
    for r in rows:
        print(json.dumps(r))
