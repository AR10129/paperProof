"""Download + checksum-verify + convert the kleister_nda dataset (see data/README.md)."""

import sys

from ppdata.cli import main

if __name__ == "__main__":
    sys.exit(main(["download", "kleister_nda"]) or main(["convert", "kleister_nda"]))
