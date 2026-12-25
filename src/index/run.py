"""Entry point that works under `python3 -I` (which leaves the current directory out of sys.path):

    python3 -I index/run.py build   SRC_ROOT OUT_DIR [...]
    python3 -I index/run.py update  OUT_DIR SRC_ROOT PATH [--remove]     # one file, only the shards that change
    python3 -I index/run.py verify  INDEX FILE NAME                      # the standalone client check (verify.py)
    python3 -I index/run.py query   FILE NAME [--index DIR_OR_URL] [--sqlite]
    python3 -I index/run.py serve   DIR [PORT]        # 127.0.0.1 only, with Range requests
    python3 -I index/run.py measure [...]
    python3 -I index/run.py test                                         # tests.py, then xtests.py (xtest: the second alone)
    python3 -I index/run.py xlang   corpus | measure | borrow | all | query KEY FROM TO    # across languages (xlang.py)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

if __name__ == "__main__":
    cmd, args = (sys.argv[1], sys.argv[2:]) if len(sys.argv) > 1 else ("", [])
    if cmd == "build":
        from index.build import main
    elif cmd == "update":
        from index.build import main_update as main
    elif cmd == "verify":
        from index.verify import main
    elif cmd == "query":
        from index.query import main
    elif cmd == "serve":
        from index.serve import main
    elif cmd == "measure":
        from index.measure import main
    elif cmd == "test":
        from index import tests, xtests

        def main(args):
            return tests.main(args) | xtests.main(args)
    elif cmd == "xtest":
        from index.xtests import main
    elif cmd == "xlang":
        from index.xlang import main
    else:
        sys.exit(__doc__)
    sys.exit(main(args))
