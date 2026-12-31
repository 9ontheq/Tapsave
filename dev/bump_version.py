#!/usr/bin/env python3
"""Release helper: update VERSION and update.json (devices auto-update after you push).

    python3 dev/bump_version.py 2.0.1 "What changed"
    python3 dev/bump_version.py 2.1.0 "What changed" --shortcut 2.1.0   (also rebuilds src/Tapsave.plist and src/Tapsave-ja.plist)
"""
import argparse
import json
import os

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

ap = argparse.ArgumentParser()
ap.add_argument("version")
ap.add_argument("notes")
ap.add_argument("--shortcut", help="new shortcut version (only when the shortcut itself was rebuilt)")
ap.add_argument("--shortcut-url", help="where the signed shortcut can be downloaded "
                "(default: the Tapsave.shortcut asset of the latest GitHub release)")
ap.add_argument("--shortcut-notes", default="")
a = ap.parse_args()

with open(os.path.join(ROOT, "VERSION"), "w") as f:
    f.write(a.version + "\n")
path = os.path.join(ROOT, "update.json")
with open(path, encoding="utf-8") as f:
    m = json.load(f)
m["version"], m["notes"] = a.version, a.notes
if a.shortcut:
    m.setdefault("shortcut", {})["version"] = a.shortcut
    m["shortcut"]["notes"] = a.shortcut_notes
    # An iCloud link belongs to one version of the shortcut. Until dev/set_icloud_link.py adds the new
    # one, send users to the download URL of the latest release.
    repo = "9ontheq/Tapsave"
    try:
        import sys
        sys.path.insert(0, ROOT)
        from tapsave import DEFAULT_REPO as repo  # noqa: F811
    except ImportError:
        pass
    m["shortcut"]["url"] = f"https://github.com/{repo}/releases/latest/download/Tapsave.shortcut"
    for k in [k for k in m["shortcut"] if k.startswith("url_")]:  # per-language iCloud links (url_ja)
        del m["shortcut"][k]
if a.shortcut_url:
    m.setdefault("shortcut", {})["url"] = a.shortcut_url
with open(path, "w", encoding="utf-8") as f:
    json.dump(m, f, ensure_ascii=False, indent=2)
    f.write("\n")
print(json.dumps(m, ensure_ascii=False, indent=2))
if a.shortcut:  # the shortcut's version is built into src/Tapsave.plist
    import subprocess
    import sys
    subprocess.run([sys.executable, os.path.join(ROOT, "shortcuts", "build_shortcut.py")], check=True)
print("Next: git commit -am 'v{0}' && git push && git tag v{0} && git push origin v{0}".format(a.version))
