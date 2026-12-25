"""rattle-types, installed. The code lies in `_code`, laid out as in src/ of the repository."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.join(HERE, "_code") if os.path.isdir(os.path.join(HERE, "_code")) else os.path.dirname(HERE)      # or a checkout


def main():
    sys.path[:0] = [CODE, os.path.join(CODE, "cli")]
    os.environ["RATTLE_TYPES_MODULE"] = "rattle_types"
    from anyport.cli import main as run
    return run()
