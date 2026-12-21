"""Languages as plug-ins. An adapter is a module with:

    LANGUAGE     its name
    EXTENSIONS   the file name endings it reads, lower case
    Module(data) the functions of one file's bytes (`.functions`, `.failed`, `.find(name)`, `.text()`); raises
                 SourceError if the bytes are not that language
    identity(d), findings(module, d, antt, detail), features(d)

This build holds Python only. The repository's adapters for Java, Kotlin, Go, C and SQL need those languages' own
tools (a JDK, the Go toolchain, a C compiler's parser), which one standard-library zipapp cannot carry. A file
of one of them gets the status `language not supported in this build`, never silence.
"""
from . import pyadapter

ADAPTERS = (pyadapter,)
OTHER = {".java": "java", ".kt": "kotlin", ".kts": "kotlin", ".go": "go", ".c": "c", ".h": "c", ".sql": "sql"}
UNSUPPORTED = "language not supported in this build"


def adapter_for(path):
    low = path.lower()
    return next((a for a in ADAPTERS if low.endswith(a.EXTENSIONS)), None)


def other_language(path):
    """The language of a file that an adapter of the repository reads but this build does not hold, or None."""
    low = path.lower()
    return next((lang for ext, lang in OTHER.items() if low.endswith(ext)), None)


def all_extensions():
    return tuple(e for a in ADAPTERS for e in a.EXTENSIONS) + tuple(OTHER)
