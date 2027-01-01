#!/usr/bin/env python3
"""Add an iCloud link of the shortcut to a release, and point update notices to it.

    python3 dev/set_icloud_link.py v2.0.1 https://www.icloud.com/shortcuts/0123456789abcdef0123456789abcdef

Get the link by adding the release's Tapsave.shortcut (or Tapsave-ja.shortcut, with --lang ja) to the Shortcuts app and choosing
Share > Copy iCloud Link. The script then

1. puts the link at the top of the release's "Install" section (replacing an earlier iCloud link), and
2. sets shortcut.url in update.json, so users with an older shortcut are sent to the iCloud link.

Commit and push update.json afterwards, or pass --push to do it here. --notes-only skips step 2,
for example when the release is not the newest one. Needs the GitHub CLI (gh), logged in.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
ICLOUD_RE = re.compile(r"^https://www\.icloud\.com/shortcuts/[0-9a-f]{32}/?$")
LABELS = {"en": "iCloud link", "ja": "iCloud link (Japanese)"}
SECTIONS = {"en": "## Install", "ja": "日本語版（Japanese）"}


def run(cmd: list[str], **kw) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw).stdout


def add_link(notes: str, url: str, lang: str = "en") -> str:
    """Put "- iCloud link: URL" first in the list of that language's links (pure function)."""
    label = LABELS[lang]
    line = f"- {label}: {url}\n"
    notes = re.sub(r"^- " + re.escape(label) + r": .*\n?", "", notes, flags=re.M)
    # each language's links follow its own heading: "## Install" (English), "日本語版（Japanese）" ...
    for head in (SECTIONS[lang], SECTIONS["en"]):  # without its own heading: in the English list
        m = re.search(r"^" + re.escape(head) + r".*\n(?:.*\n)*?(?=^- )", notes, re.M)
        if m:
            return notes[:m.end()] + line + notes[m.end():]
    return notes.rstrip("\n") + ("\n\n" if notes.strip() else "") + "## Install\n\n" + line


def set_update_json(url: str, path: str, lang: str = "en") -> bool:
    key = "url" if lang == "en" else f"url_{lang}"
    with open(path, encoding="utf-8") as f:
        m = json.load(f)
    if m.setdefault("shortcut", {}).get(key) == url:
        return False
    m["shortcut"][key] = url
    with open(path, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return True


def main(argv=None, runner=run) -> int:
    ap = argparse.ArgumentParser(description="Add an iCloud link of the shortcut to a GitHub release")
    ap.add_argument("tag", help="release tag, e.g. v2.0.1")
    ap.add_argument("url", help="https://www.icloud.com/shortcuts/...")
    ap.add_argument("--lang", choices=list(LABELS), default="en",
                    help="which shortcut the link is for (ja: Tapsave-ja.shortcut; sets shortcut.url_ja)")
    ap.add_argument("--notes-only", action="store_true", help="only edit the release notes")
    ap.add_argument("--push", action="store_true", help="commit and push update.json")
    a = ap.parse_args(argv)
    url = a.url.strip()
    if not ICLOUD_RE.match(url):
        print("error: expected a link like https://www.icloud.com/shortcuts/<32 hex characters>", file=sys.stderr)
        return 2
    url = url.rstrip("/")

    try:
        notes = runner(["gh", "release", "view", a.tag, "--json", "body", "--jq", ".body"])
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        print(f"error: could not read release {a.tag} with gh: {getattr(e, 'stderr', '') or e}", file=sys.stderr)
        return 1
    new = add_link(notes, url, a.lang)
    if new != notes:
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
            f.write(new)
        try:
            runner(["gh", "release", "edit", a.tag, "--notes-file", f.name])
        finally:
            os.remove(f.name)
        print(f"Added the iCloud link to the notes of {a.tag}")
    else:
        print(f"The notes of {a.tag} already have this link")

    if a.notes_only:
        return 0
    path = os.path.join(ROOT, "update.json")
    if set_update_json(url, path, a.lang):
        print("Set shortcut.url in update.json")
        if a.push:
            runner(["git", "-C", ROOT, "commit", "-m", f"Point shortcut updates to the iCloud link of {a.tag}",
                    "update.json"])
            runner(["git", "-C", ROOT, "push"])
            print("Committed and pushed update.json")
        else:
            print(f"Next: git commit -m 'iCloud link for {a.tag}' update.json && git push")
    else:
        print("update.json already points to this link")
    return 0


if __name__ == "__main__":
    sys.exit(main())
