"""Running the JVM side: compiling the dumpers once, and one long-lived JVM per batch of files.

Nothing is written to the home folder: class files go to scratch/javaport/classes, the JVM's temporary files to
/Volumes/StorSSD/cache/jvm-tmp. Every JVM runs at low priority (taskpolicy -b), with a capped heap and two cores.
"""
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
SCRATCH = ROOT / "scratch" / "javaport"
CLASSES = SCRATCH / "classes"
TMP = "/Volumes/StorSSD/cache/jvm-tmp"
JDK27 = "/opt/homebrew/opt/openjdk"
LOW = ["/usr/sbin/taskpolicy", "-b"] if os.path.exists("/usr/sbin/taskpolicy") else []
FLAGS = ["-Xmx2g", "-XX:ActiveProcessorCount=2", f"-Djava.io.tmpdir={TMP}", "-Xss16m",
         "--add-exports", "jdk.compiler/com.sun.tools.javac.tree=ALL-UNNAMED",
         "--add-exports", "jdk.compiler/com.sun.tools.javac.code=ALL-UNNAMED"]


def jdk21():
    return subprocess.run(["/usr/libexec/java_home", "-v", "21"], capture_output=True, text=True, check=True).stdout.strip()


def jdk(version):
    return jdk21() if version == 21 else JDK27


def env(home):
    e = dict(os.environ, JAVA_HOME=home)
    e.pop("JAVA_TOOL_OPTIONS", None)
    return e


def compile_java(sources, out, classpath=None, home=None):
    """javac 21 for the class files, so that both JVMs can load them. Skipped when the classes are newer."""
    out = Path(out)
    stamp = out / ".stamp"
    newest = max(Path(s).stat().st_mtime for s in sources)
    if stamp.exists() and stamp.stat().st_mtime >= newest:
        return out
    out.mkdir(parents=True, exist_ok=True)
    home = home or jdk21()
    cmd = [*LOW, f"{home}/bin/javac", f"-J-Djava.io.tmpdir={TMP}", "-J-XX:ActiveProcessorCount=2",
           "-encoding", "UTF-8", "-d", str(out)]
    if classpath:
        cmd += ["-cp", classpath]
    subprocess.run(cmd + [str(s) for s in sources], check=True, env=env(home))
    stamp.touch()
    return out


def dump_java(paths, version=21, source=None, pos=True):
    """The javac tree of each file, as (header, iterator of records). One JVM for all of them."""
    classes = compile_java([HERE / "jvm" / "TreeDump.java"], CLASSES / "dump")
    home = jdk(version)
    cmd = [*LOW, f"{home}/bin/java", *FLAGS, "-cp", str(classes), "TreeDump"]
    if source:
        cmd += ["-source", str(source)]
    if not pos:
        cmd += ["-nopos"]
    return records(cmd, paths, env(home))


def records(cmd, paths, environment):
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=environment, text=True, encoding="utf-8")
    import threading

    def feed():
        for x in paths:
            p.stdin.write(str(x) + "\n")
        p.stdin.close()
    threading.Thread(target=feed, daemon=True).start()
    header = json.loads(p.stdout.readline())

    def it():
        for line in p.stdout:
            yield json.loads(line)
        if p.wait() != 0:
            raise RuntimeError(f"{cmd[2]} ended with {p.returncode}")
    return header, it()
