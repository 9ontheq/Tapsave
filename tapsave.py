#!/usr/bin/env python3
"""Tapsave entry point: python3 ~/Documents/tapsave/tapsave.py <command> ..."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tapsave.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
