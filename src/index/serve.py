"""A static file server on 127.0.0.1 that also answers HTTP Range requests (one range per request).

    python3 -I index/run.py serve DIR [PORT]

`python3 -m http.server` does not answer Range requests (it always sends the whole file), so a SQLite file cannot be
read page by page from it. Static hosts such as nginx or object stores do answer them. The sharded layout needs
plain GET only and is served by `python3 -m http.server -b 127.0.0.1` as it is.
"""
import functools
import io
import os
import re
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_head(self):
        rng = self.headers.get("Range")
        path = self.translate_path(self.path)
        if not rng or os.path.isdir(path):
            return super().send_head()
        m = re.fullmatch(r"bytes=(\d+)-(\d*)", rng.strip())
        try:
            f = open(path, "rb")
        except OSError:
            self.send_error(404)
            return None
        with f:
            size = os.fstat(f.fileno()).st_size
            a = int(m[1]) if m else size
            b = min(int(m[2]) if m and m[2] else size - 1, size - 1)
            if a > b:
                self.send_error(416)
                return None
            f.seek(a)
            data = f.read(b - a + 1)
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        return io.BytesIO(data)


def main(argv):
    root = argv[0] if argv else "."
    port = int(argv[1]) if len(argv) > 1 else 8731
    srv = ThreadingHTTPServer(("127.0.0.1", port), functools.partial(Handler, directory=root))
    print(f"serving {root} on http://127.0.0.1:{port}/ (Range requests answered)", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main(sys.argv[1:])
