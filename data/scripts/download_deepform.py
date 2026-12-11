"""Download + checksum-verify + convert the deepform dataset (see data/README.md)."""

import sys

from ppdata.cli import main

if __name__ == "__main__":
    sys.exit(main(["download", "deepform"]) or main(["convert", "deepform"]))
