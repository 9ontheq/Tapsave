#!/usr/bin/env python3
"""Tapsave first-time installer (for a-Shell; works standalone)

In a-Shell:
    curl -sL https://raw.githubusercontent.com/9ontheq/Tapsave/master/bootstrap.py -o boot.py && python3 boot.py

Arguments:  python3 boot.py [owner/repo] [branch] [--shortcut NAME] [--lang en|ja]
Downloads the latest tarball from GitHub, extracts it to ~/Documents/tapsave and installs the
dependencies. An existing install is replaced (the old one is moved to tapsave.bak).
"""

import io
import os
import platform
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

REPO = "9ontheq/Tapsave"
BRANCH = "master"


def main(argv):
    opts = {}
    for name in ("--shortcut", "--lang"):
        if name in argv and argv.index(name) + 1 < len(argv):
            i = argv.index(name)
            opts[name] = argv[i + 1]
            argv = argv[:i] + argv[i + 2:]
    shortcut = opts.get("--shortcut")
    repo = argv[0] if len(argv) > 0 else REPO
    branch = argv[1] if len(argv) > 1 else BRANCH

    docs = os.path.expanduser("~/Documents")
    if not os.path.isdir(docs):
        docs = os.path.expanduser("~")
    dest = os.path.join(docs, "tapsave")

    url = f"https://codeload.github.com/{repo}/tar.gz/refs/heads/{branch}"
    print(f"== Downloading Tapsave: {repo}@{branch}")
    req = urllib.request.Request(url, headers={"User-Agent": "tapsave-bootstrap"})
    with urllib.request.urlopen(req, timeout=60, context=ssl.create_default_context()) as r:
        data = r.read()

    staging = tempfile.mkdtemp(prefix=".tapsave-boot-", dir=docs)
    try:
        real = os.path.realpath(staging)
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
            for m in tf.getmembers():
                if m.issym() or m.islnk() or m.isdev():
                    continue
                if not os.path.realpath(os.path.join(staging, m.name)).startswith(real + os.sep):
                    raise SystemExit(f"unsafe archive member: {m.name}")
                tf.extract(m, staging, set_attrs=False)
        tops = [d for d in os.listdir(staging) if os.path.isdir(os.path.join(staging, d))]
        top = os.path.join(staging, tops[0])
        if not os.path.exists(os.path.join(top, "tapsave.py")):
            raise SystemExit("the download does not contain tapsave.py")
        if os.path.exists(dest):
            shutil.rmtree(dest + ".bak", ignore_errors=True)
            os.rename(dest, dest + ".bak")
        os.rename(top, dest)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    print(f"== Extracted to {dest}")

    # Install the dependencies (tapsave setup). On a-Shell commands are passed as a string
    cmd = f"python3 {dest}/tapsave.py setup"
    if shortcut:
        cmd += f" --shortcut {shortcut}"
    if opts.get("--lang") in ("en", "ja"):
        cmd += f" --lang {opts['--lang']}"
    on_ios = platform.machine().startswith(("iPhone", "iPad"))
    rc = subprocess.run(cmd, shell=not on_ios).returncode
    try:
        os.remove(os.path.abspath(sys.argv[0]))  # remove boot.py itself
    except OSError:
        pass
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
