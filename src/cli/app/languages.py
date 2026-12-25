"""Languages as plug-ins. An adapter is a module with:

    LANGUAGE     its name
    EXTENSIONS   the file name endings it reads, lower case
    Module(data) the functions of one file's bytes (`.functions`, `.failed`, `.find(name)`, `.text()`); raises
                 SourceError if the bytes are not that language
    identity(d), findings(module, d, antt, detail), features(d)

Python is read by the interpreter that runs the tool (pyadapter.py). Go, Java, Kotlin and C are read with those
languages' own tools, which must be on the machine (native.py says which, and what is said without them). SQL has an adapter
in the repository that is not in this build: such a file gets the status `language not supported in this build`,
never silence. So does a C header by itself.
"""
from . import native, pyadapter

ADAPTERS = (pyadapter, *native.ADAPTERS)
OTHER = {".h": "c", ".sql": "sql"}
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


def module(adapter, data, path):
    """One parsed file. Python needs its bytes only; the others also its name, and C its folder."""
    return adapter.Module(data) if adapter is pyadapter else adapter.Module(data, path)


def prepare(items):
    """Read ahead the files whose tool starts slowly, many at a time. items: as main.analyse takes them."""
    for a in native.ADAPTERS:
        todo = [(d, it["path"]) for it in items if adapter_for(it["path"]) is a for d in (it["data"], it.get("old")) if d]
        if todo:
            a.prepare(todo)
