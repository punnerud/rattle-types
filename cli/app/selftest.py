"""`self-test`: a fixed sample with known results, so that a user on a new platform can see that the tool works
there. The sample's hashes must equal the constants that the build baked in (and that cli/sample/expected.json
pins): that is the check that Windows, Linux and macOS compute the same hashes.
"""
import hashlib
import json
import os

from . import info, languages, report, source


def sample_result(data, adapter):
    """{function: hashes and the local words of its sites} of the sample, and nothing that may differ by platform."""
    m = adapter.Module(data)
    out = {}
    for d in m.functions:
        got = adapter.findings(m, d)
        out[d["qualname"]] = {"hash": d["hash"].hex(), "shape": d["shape"].hex(), "anchor": d["anchor"].hex(), "unit": d["unit"],
                              "sites": [[s["kind"], s["line"], s["status"], s["grade"], s["text"]] for s in (got or {"sites": []})["sites"]]}
    return out


def digest(result):
    return hashlib.sha256(json.dumps(result, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


class _SaysLF:
    """A git that stores every file with LF, for the test of the CR LF rule without a repository."""

    def stored_hash(self, path):
        return source.blob_hash(self.raw.replace(b"\r\n", b"\n"))


def run():
    a = languages.ADAPTERS[0]
    built = info.build_info()
    data = info.data("sample/sample.py")
    expected = json.loads(info.data("sample/expected.json"))
    checks = []

    def check(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), **({"detail": detail} if detail and not ok else {})})

    got = sample_result(data, a)
    mine = digest(got)
    wrong = sorted(k for k in set(got) | set(expected["functions"]) if got.get(k) != expected["functions"].get(k))
    pinned = built.get("pinned", True) is not False
    if pinned:
        check("the sample's hashes and findings are the pinned ones", not wrong, f"differ: {', '.join(wrong[:6])}")
    else:
        checks.append({"name": "SKIPPED: this build was made with --accept-hash-drift, so its hashes are NOT the pinned ones "
                               "and an index built before the change will not know its functions", "ok": True})
    check("the sample hash equals the constant baked in at build time", mine == (built.get("sample_sha256") or expected["sample_sha256"]),
          f"computed {mine}, expected {built.get('sample_sha256') or expected['sample_sha256']}")
    core = lambda r: {k: (v["hash"], v["shape"]) for k, v in r.items()}
    anchors = lambda r: {k: v["anchor"] for k, v in r.items()}
    crlf = data.replace(b"\n", b"\r\n")
    kept = sample_result(crlf, a)
    check("a CR LF copy has the same core-tree hashes", core(kept) == core(got))
    check("a CR LF copy that is kept as it is has other anchors", all(anchors(kept)[k] != v for k, v in anchors(got).items()))
    fake = _SaysLF()
    fake.raw = crlf
    form, eol, _ = source.blob_form(crlf, "sample.py", fake)
    check("a CR LF copy that git stores with LF is hashed with LF: the same anchors", eol == "crlf-normalised" and sample_result(form, a) == got)
    form, eol, _ = source.blob_form(crlf, "sample.py", None)
    check("a CR LF copy that git does not know is kept and says so", eol == "crlf-kept" and form == crlf)
    bom = sample_result(b"\xef\xbb\xbf" + data, a)
    check("a copy with a byte order mark has the same hashes and anchors", core(bom) == core(got) and anchors(bom) == anchors(got))
    latin = b"# -*- coding: latin-1 -*-\n" + data.decode("utf-8").encode("latin-1")
    cookie = sample_result(latin, a)
    check("a latin-1 copy with a PEP 263 cookie has the same core-tree hashes", core(cookie) == core(got))
    check("the latin-1 copy's sites show the same text", [s[4] for s in cookie["label"]["sites"]] == [s[4] for s in got["label"]["sites"]])
    out = report.to_bytes({"text": "grøn ✓", "name": "\udc80"})
    check("JSON output is UTF-8 with LF, whatever the console", json.loads(out.decode("utf-8"))["text"] == "grøn ✓" and b"\r" not in out)
    check("paths are printed with forward slashes", source.shown(os.path.join("a", "b.py")) == "a/b.py")
    doc = {"schema": info.SCHEMA, "tool": built, "command": "self-test", "ok": all(c["ok"] for c in checks), "pinned": pinned,
           "sample_sha256": mine, "expected_sha256": built.get("sample_sha256") or expected["sample_sha256"], "checks": checks}
    return doc
