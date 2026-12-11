"""Download + checksum-verify + convert the cord dataset (see data/README.md)."""

import sys

from ppdata.cli import main

if __name__ == "__main__":
    sys.exit(main(["download", "cord"]) or main(["convert", "cord"]))
