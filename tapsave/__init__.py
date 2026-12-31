"""Tapsave: a media downloader for iOS Shortcuts + a-Shell"""

import os

INSTALL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Where auto-updates come from (can be overridden with update.repo in config.json)
DEFAULT_REPO = "9ontheq/Tapsave"
DEFAULT_BRANCH = "master"


def _read_version() -> str:
    try:
        with open(os.path.join(INSTALL_DIR, "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "0.0.0"


__version__ = _read_version()
