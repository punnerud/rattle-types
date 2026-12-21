"""Run the tool from the checkout, without building it:  python3 -I cli/dev.py check FILE --json

For work on the tool only. Its `version` says `built: false`; the tool hash is worked out from the files.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
sys.path[:0] = [HERE, os.path.dirname(HERE)]

if __name__ == "__main__":
    from app.main import main
    sys.exit(main())
