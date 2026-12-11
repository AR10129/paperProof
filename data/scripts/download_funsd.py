"""Download + checksum-verify + convert the funsd dataset (see data/README.md)."""

import sys

from ppdata.cli import main

if __name__ == "__main__":
    sys.exit(main(["download", "funsd"]) or main(["convert", "funsd"]))
