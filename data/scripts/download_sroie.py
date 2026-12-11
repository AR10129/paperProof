"""Download + checksum-verify + convert the sroie dataset (see data/README.md)."""

import sys

from ppdata.cli import main

if __name__ == "__main__":
    sys.exit(main(["download", "sroie"]) or main(["convert", "sroie"]))
