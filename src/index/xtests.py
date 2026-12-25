"""Tests of the lookup across languages (xlang.py), with planted faults that must be caught.

    taskpolicy -b python3 -I index/run.py test          # after the tests of tests.py
    taskpolicy -b python3 -I index/run.py xtest         # these alone

They lower the adapters' own committed samples (javaport/samples/cross.py, Cross.java, cross.kt and
goport/samples/cross.go: the same 25 functions, 5 of them with a deliberately different meaning) with the adapters as
they stand, so they need the JDK, the Kotlin compiler jars and Go that the adapters need. Nothing is run but the
adapters' parsers; what they write goes to scratch/xlang/test.
"""
import dataclasses

from shared import hashing as H
from shared import tree as T

from . import coretree as C
from . import validate as V
from . import xlang as XL

FAILS = []


def ok(cond, what):
    print(("ok    " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        FAILS.append(what)


def raises(f, kind=AssertionError):
    try:
        f()
    except kind as e:
        return str(e) or True
    return False


def samples():
    """{language: {name: description}} and the trees, of the adapters' cross-check samples."""
    tools = XL.Tools(XL.WORK / "test")
    files = {"python": XL.ROOT / "javaport" / "samples" / "cross.py", "java": XL.ROOT / "javaport" / "samples" / "Cross.java",
             "kotlin": XL.ROOT / "javaport" / "samples" / "cross.kt", "go": XL.ROOT / "goport" / "samples" / "cross.go"}
    trees, ds = {}, {}
    for lang, path in files.items():
        trees[lang], refused = tools.lower(lang, path)
        L = tools.language(lang)
        ds[lang] = {k: XL.describe(f, lang, L.version, XL.rules_of(L), name=k) for k, f in trees[lang].items()}
        print(f"      {lang}: {len(trees[lang])} functions lowered from {path.name}, {len(refused)} refused")
    return trees, ds


def index_of(ds, lang, rows=True):
    keys = sorted(ds[lang])
    return XL.Index([ds[lang][k] for k in keys], valids=[XL.row(ds[lang][k]) for k in keys] if rows else ()), keys


def test_shape(trees, ds):
    same = [k for k in ds["python"] if not k.startswith("d_") and all(k in ds[l] for l in ds)]
    for a, b in (("python", "java"), ("java", "kotlin"), ("python", "kotlin"), ("python", "go"), ("java", "go")):
        raw = sum(ds[a][k]["raw"] == ds[b][k]["raw"] for k in same)
        era = sum(ds[a][k]["xshape"] == ds[b][k]["xshape"] for k in same)
        ok(era >= raw and era >= 15, f"neutral shape, {a} and {b}: {era} of {len(same)} same-meaning samples have one shape ({raw} as lowered)")
    f = trees["java"]["sum_items"]
    ok(ds["java"]["sum_items"]["hash"] == bytes.fromhex(H.exact(f)) == C.core_hash(f),
       "the hash of a record is the core-tree hash of the tree as lowered: no erasure touches it")
    ok(ds["java"]["sum_items"]["xshape"] == ds["python"]["sum_items"]["xshape"] and ds["java"]["sum_items"]["hash"] != ds["python"]["sum_items"]["hash"]
       and ds["java"]["sum_items"]["raw"] != ds["python"]["sum_items"]["raw"] and "wrap 64" in ds["java"]["sum_items"]["erased"] and "aug" in ds["python"]["sum_items"]["erased"],
       "sum_items: Python's `s += x` and Java's `s = Wrap(64, s + x)` have other hashes and one shape; the record says what was erased")
    g = dataclasses.replace(f, body=f.body + (T.Return(T.Const(0)),))
    ok(XL.the_shape(g) != XL.the_shape(f), "one more statement is another shape")
    item = T.Function("f", (("xs", None, "plain"), ("i", None, "plain")),
                      (T.Aug(T.Item(T.Name("xs", "local"), T.Name("i", "local")), "add", T.Const(1)),), False, frozenset(), {})
    ok(isinstance(XL.normalise(item)[0].body[0], T.Aug), "`xs[i] += 1` is kept as it is: only `name op= e` is read as `name = name op e`")
    kt = trees["kotlin"]["gcd"]
    ok(len(XL.normalise(kt)[0].body) == len(kt.body) - 2 and XL.the_shape(kt) == XL.the_shape(trees["java"]["gcd"]),
       "Kotlin's leading `var a = a0; var b = b0` is erased: gcd has Java's shape")
    ok(XL.merged(XL.the_shape) == [], "the shape keeps apart every built-in witness: the two divisions, < and <=, a constant, the operand order, an item")
    for name, why in (("d_multiply", "integers: unbounded here, wrap there"), ("d_last", "a negative index: from_end here, from_start there")):
        index, keys = index_of(ds, "java")
        a = XL.answer_checked(ds["python"][name], XL.ask(index, ds["python"][name]))
        top = a["candidates"][0]
        ok(keys[top["id"]] == name and top["by"] == "shape" and top["status"].startswith(XL.SIMILAR) and why in top["differs"] and not a["validations"],
           f"{name} (other meaning in Java: {why.split(':')[0]}) is offered by shape, as '{XL.SIMILAR}', and the line says: {why}")


def test_validation_exact(trees, ds):
    index, keys = index_of(ds, "python")
    a = XL.answer_checked(ds["python"]["gcd"], XL.ask(index, ds["python"]["gcd"]))
    ok(len(a["validations"]) == 1 and a["candidates"][0]["status"] == "this exact code",
       "the exact rule: Python's gcd asked in the Python index gets its row, by its full key")
    n, marked, rows = 0, 0, 0
    for lang in ("java", "kotlin", "go"):
        for k, d in ds[lang].items():
            a = XL.answer_checked(d, XL.ask(index, d))
            n += 1
            rows += len(a["validations"])
            marked += all(c["status"].startswith(XL.SIMILAR) for c in a["candidates"])
    ok(rows == 0 and marked == n, f"the exact rule: {n} Java, Kotlin and Go functions asked in the Python index (every function has a row): "
                                  f"0 validations returned, every candidate marked '{XL.SIMILAR}'")
    d = ds["java"]["sum_items"]
    a = XL.ask(index, d)
    text = XL.render(d, a)
    shaped = sorted(keys[c["id"]] for c in a["candidates"] if c["by"] == "shape")
    ok(shaped == ["sum_indexed", "sum_items"] and "validation: none for this exact code in this language" in text
       and XL.SIMILAR in text and "where to look, not a result about yours" in text,
       "the printed answer for Java's sum_items: no validation; Python's sum_items and sum_indexed (one shape: a loop over the items is read "
       "as a loop over the indexes) come first as similar, their own rows named as where to look")

    def from_candidate(index, d):                          # planted: the best candidate's validation is returned as the query's
        return [v for i in index.byshape.get(d["xshape"], ()) for v in index.validations(index.recs[i]["hash"])]
    got = from_candidate(index, d)
    ok(got and got[0]["result"] == "proved" and raises(lambda: XL.ask(index, d, lookup=from_candidate)),
       "planted fault (a cross-language candidate returned as a validation): Python's 'proved' comes back for Java's sum_items; the guard raises")
    return index, keys


def test_language_in_key(trees, ds, index, keys):
    twins = [(l, k) for l in ("kotlin", "go", "java") for k, d in ds[l].items() if k in ds["python"] and d["hash"] == ds["python"][k]["hash"]]
    print(f"      the same core-tree hash as Python's function of that name: {len(twins)} ({', '.join(f'{l} {k}' for l, k in twins[:6])})")
    if twins:
        lang, k = twins[0]
        d = ds[lang][k]
        why = f"{lang}'s {k} lowers to the very tree of Python's {k}"
    else:                                                  # no adapter names its functions as Python does: make the twin
        lang, k = "java", "gcd"
        f = dataclasses.replace(trees["java"]["gcd"], name="gcd")
        L = XL.Tools(XL.WORK / "test").language("java")
        d = XL.describe(f, "java", L.version, XL.rules_of(L), name="gcd")
        why = "Java's gcd, given Python's function name, is the very tree of Python's gcd"
    ok(d["hash"] == ds["python"][k]["hash"] and d["key"] != ds["python"][k]["key"], f"{why}: one hash, two full keys")
    a = XL.answer_checked(d, XL.ask(index, d))
    ok(not a["validations"] and a["candidates"][0]["status"] == f"{XL.SIMILAR}: the same checking tree in another language",
       "      asked in the Python index it gets no validation; Python's function is 'similar, not validated: the same checking tree in another language'")

    def blind(index, d):                                   # planted: the lookup reads by the hash and ignores the language
        return index.validations(d["hash"])
    got = blind(index, d)
    msg = raises(lambda: XL.ask(index, d, lookup=blind))
    ok(got and V.checked(d["hash"], got) == got and msg and "another language" in str(msg),
       "planted fault (a lookup that ignores the language in the full key): Python's row passes the hash guard of validate.py; "
       "the language guard raises")


def test_division(trees, ds):
    pairs = [(f"{k}: Python and {l}", trees["python"][k], trees[l][k]) for k in ("d_divide", "d_remainder") for l in ("java", "kotlin", "go")]
    ok((-7) // 2 == -4 and int(-7 / 2) == -3 and XL.merged(XL.the_shape, pairs) == [],
       "d_divide and d_remainder (floor in Python, truncating in Java, Kotlin, Go: -7 // 2 is -4 there and -3 here) keep two shapes")

    def faulty(f):                                         # planted: the shape erases truncating against floor division
        return XL.xshape(XL.normalise(f, merge_division=True)[0])
    bad = XL.merged(faulty, pairs)
    ok(len(bad) >= len(pairs) + 2, f"planted fault (a shape that erases truncating against floor division): the near miss becomes an exact match; "
                                   f"`merged` names {len(bad)} pairs ({len(pairs)} of the samples and the two built-in witnesses)")
    index, keys = index_of(ds, "java")
    d = ds["python"]["d_divide"]
    a = XL.answer_checked(d, XL.ask(index, d))
    hit = [c for c in a["candidates"] if keys[c["id"]] == "d_divide"]
    ok(hit and hit[0]["by"] == "fingerprint" and hit[0]["status"].startswith(XL.SIMILAR) and any("DIVISION DIFFERS" in w for w in hit[0]["differs"]),
       "Python's d_divide still finds Java's, by the loose fingerprint kind and never by shape, and its line says DIVISION DIFFERS")
    strict = {l: {k: XL.describe(f, l, ds[l][k]["language_version"], ds[l][k]["rules"], name=k, loose=False) for k, f in trees[l].items()} for l in ("python", "java")}
    ok(not set(strict["python"]["d_divide"]["feats"]) & set(strict["java"]["d_divide"]["feats"])
       and set(d["feats"]) & set(ds["java"]["d_divide"]["feats"]),
       "      without that kind the two share no feature at all; with it they share one that no strict feature can meet")


def main(argv=()):
    trees, ds = samples()
    test_shape(trees, ds)
    index, keys = test_validation_exact(trees, ds)
    test_language_in_key(trees, ds, index, keys)
    test_division(trees, ds)
    print(f"{len(FAILS)} failed" if FAILS else "all passed")
    return 1 if FAILS else 0
