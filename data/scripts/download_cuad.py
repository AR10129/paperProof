"""Download + checksum-verify + convert the cuad dataset (see data/README.md)."""

import sys

from ppdata.cli import main

if __name__ == "__main__":
    sys.exit(main(["download", "cuad"]) or main(["convert", "cuad"]))
