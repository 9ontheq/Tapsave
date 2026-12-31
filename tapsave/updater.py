"""Auto-update from GitHub

- Tapsave itself: read update.json from the repository; if it lists a newer version, download the
  tarball (codeload.github.com) and swap the whole install folder.
  The previous version is kept in tapsave.bak and can be restored with `tapsave update --rollback`.
- Dependencies: upgrade yt-dlp and friends with pip at a fixed interval.
- Shortcut: if shortcut.version in update.json is newer than the running shortcut, put its URL in
  the result JSON so the shortcut can offer "Update now".
"""

from __future__ import annotations

import io
import os
import shutil
import ssl
import sys
import tarfile
import tempfile
import time
import urllib.request

from . import INSTALL_DIR, __version__, env

# Needed for Tapsave to work at all
DEPS_REQUIRED = ["yt-dlp", "gallery-dl", "mutagen", "certifi"]
# Extra features; a failure here only disables that feature
DEPS_OPTIONAL = ["yt-dlp-ejs", "yt-dlp-apple-webkit-jsi", "instaloader", "segno"]
DEPS = DEPS_REQUIRED + DEPS_OPTIONAL
# The WebKit plugin is only needed on iOS. pytubefix is not installed: since version 10 it needs
# Node.js and aiohttp, which a-Shell cannot install. It is still used when installed by hand elsewhere.
DEPS_NON_IOS = [p for p in DEPS if p != "yt-dlp-apple-webkit-jsi"]
MODULES = ("yt_dlp", "yt_dlp_plugins", "gallery_dl", "pytubefix", "instaloader", "segno", "mutagen")

USER_AGENT = "tapsave-updater"


def state_path() -> str:
    return env.data_path("state", "update.json")


def parse_version(v: str) -> tuple:
    parts = []
    for p in str(v).strip().lstrip("v").split("."):
        num = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(num) if num else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def is_newer(remote: str, local: str) -> bool:
    return parse_version(remote) > parse_version(local)


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

def _ssl_context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def http_get(url: str, timeout: float = 10) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as r:
        return r.read()


def manifest_url(repo: str, branch: str) -> str:
    # Add a query to dodge the cache (raw.githubusercontent caches for a few minutes)
    return f"https://raw.githubusercontent.com/{repo}/{branch}/update.json?t={int(time.time() // 60)}"


def tarball_url(repo: str, ref: str) -> str:
    return f"https://codeload.github.com/{repo}/tar.gz/{ref}"


# --------------------------------------------------------------------------
# Checking
# --------------------------------------------------------------------------

def fetch_manifest(cfg: dict) -> dict:
    import json
    u = cfg["update"]
    return json.loads(http_get(manifest_url(u["repo"], u["branch"])).decode("utf-8"))


def check(cfg: dict, force: bool = False) -> dict:
    """Fetch update.json and return the state. Uses the cache within the interval; never raises on network errors."""
    st = env.load_json(state_path())
    hours = cfg["update"].get("check_hours", 24)
    if not force and (not hours or time.time() - st.get("checked_at", 0) < hours * 3600):
        return st
    try:
        m = fetch_manifest(cfg)
        st.update(checked_at=time.time(), manifest=m, error=None)
    except Exception as e:
        st.update(checked_at=time.time(), error=str(e))
    env.save_json(state_path(), st)
    return st


def code_update_available(st: dict) -> str | None:
    v = (st.get("manifest") or {}).get("version")
    return v if v and is_newer(v, __version__) else None


def shortcut_update(st: dict, shortcut_version: str | None) -> dict | None:
    sc = (st.get("manifest") or {}).get("shortcut") or {}
    if not shortcut_version or not sc.get("url") or not sc.get("version"):
        return None
    if is_newer(sc["version"], shortcut_version):
        return {"version": sc["version"], "url": sc["url"], "notes": sc.get("notes", "")}
    return None


# --------------------------------------------------------------------------
# Applying
# --------------------------------------------------------------------------

def _safe_extract(data: bytes, dest: str) -> str:
    """Extract the tarball and return its top directory. Rejects path traversal and links."""
    dest_real = os.path.realpath(dest)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
        members = []
        for m in tf.getmembers():
            if m.issym() or m.islnk() or m.isdev():
                continue
            target = os.path.realpath(os.path.join(dest, m.name))
            if not target.startswith(dest_real + os.sep):
                raise RuntimeError(f"archive contains an unsafe path: {m.name}")
            members.append(m)
        kw = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}
        for m in members:
            tf.extract(m, dest, set_attrs=False, **kw)
    tops = [d for d in os.listdir(dest) if os.path.isdir(os.path.join(dest, d))]
    if len(tops) != 1:
        raise RuntimeError("unexpected archive layout")
    return os.path.join(dest, tops[0])


def apply_code_update(cfg: dict, manifest: dict, install_dir: str = INSTALL_DIR,
                      fetch=None) -> str:
    """Download the new version and swap install_dir. Returns the new version number."""
    if os.path.isdir(os.path.join(install_dir, ".git")):
        raise RuntimeError("install folder is a git checkout; update it with `lg2 pull`")
    u = cfg["update"]
    ref = manifest.get("ref") or f"refs/heads/{u['branch']}"
    data = (fetch or http_get)(tarball_url(u["repo"], ref), timeout=60)

    parent = os.path.dirname(os.path.abspath(install_dir))
    staging = tempfile.mkdtemp(prefix=".tapsave-update-", dir=parent)
    try:
        top = _safe_extract(data, staging)
        for required in ("tapsave.py", "VERSION", os.path.join("tapsave", "cli.py")):
            if not os.path.exists(os.path.join(top, required)):
                raise RuntimeError(f"downloaded version is missing {required}")
        with open(os.path.join(top, "VERSION"), encoding="utf-8") as f:
            new_version = f.read().strip()

        backup = install_dir.rstrip(os.sep) + ".bak"
        shutil.rmtree(backup, ignore_errors=True)
        os.rename(install_dir, backup)
        try:
            os.rename(top, install_dir)
        except Exception:
            os.rename(backup, install_dir)  # put the old version back on failure
            raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    st = env.load_json(state_path())
    st.update(applied_at=time.time(), applied_version=new_version, previous_version=__version__)
    env.save_json(state_path(), st)
    return new_version


def rollback(install_dir: str = INSTALL_DIR) -> None:
    backup = install_dir.rstrip(os.sep) + ".bak"
    if not os.path.isdir(backup):
        raise RuntimeError("no backup (tapsave.bak) found")
    broken = install_dir.rstrip(os.sep) + ".broken"
    shutil.rmtree(broken, ignore_errors=True)
    os.rename(install_dir, broken)
    os.rename(backup, install_dir)
    shutil.rmtree(broken, ignore_errors=True)


# --------------------------------------------------------------------------
# Dependencies
# --------------------------------------------------------------------------

def deps_list() -> list[str]:
    return DEPS if env.is_ashell() else DEPS_NON_IOS


def install_deps(quiet: bool = True, installer=None) -> list[str]:
    """pip install --upgrade all dependencies. Returns the packages that failed.

    pip installs nothing when one package fails, so after a failure each package is tried on its own."""
    pip = installer or (lambda pkgs: env.pip_install(pkgs, quiet=quiet))
    pkgs = deps_list()
    if pip(pkgs) == 0:
        return []
    print("[tapsave] pip failed; installing the packages one by one to find the problem", file=sys.stderr)
    return [p for p in pkgs if pip([p]) != 0]


def describe_failures(failed: list[str]) -> tuple[bool, str]:
    """(fatal, message) for packages that could not be installed."""
    if not failed:
        return False, ""
    required = [p for p in failed if p in DEPS_REQUIRED]
    msg = "Could not install: " + ", ".join(failed) + "."
    if required:
        return True, msg + " Tapsave needs these. Check the connection and run setup again."
    return False, msg + " The related features are unavailable; everything else works."


def update_deps(force: bool = False, cfg: dict | None = None) -> bool:
    """Upgrade dependencies with pip if the interval has passed. Returns True if an upgrade ran."""
    st = env.load_json(state_path())
    hours = (cfg or {}).get("update", {}).get("deps_hours", 72)
    if not force and (not hours or time.time() - st.get("deps_at", 0) < hours * 3600):
        return False
    print("[tapsave] upgrading yt-dlp and other dependencies...")
    failed = install_deps()
    st["deps_at"] = time.time()
    st["deps_failed"] = failed
    st.pop("deps_rc", None)
    env.save_json(state_path(), st)
    env.purge_modules(MODULES)
    return True


def recently_updated_deps(within_sec: float = 3600) -> bool:
    return time.time() - env.load_json(state_path()).get("deps_at", 0) < within_sec


def auto(cfg: dict, shortcut_version: str | None = None) -> dict:
    """Called at the start of each command. Returns a dict of results; never raises."""
    info: dict = {}
    try:
        st = check(cfg)
        newer = code_update_available(st)
        if newer:
            if cfg["update"].get("auto_apply", True):
                try:
                    applied = apply_code_update(cfg, st["manifest"])
                    info["code_updated"] = applied
                    print(f"[tapsave] updated Tapsave {__version__} -> {applied} (takes effect next run)")
                except Exception as e:
                    info["code_update_error"] = str(e)
                    print(f"[tapsave] auto-update failed: {e}", file=sys.stderr)
            else:
                info["code_update_available"] = newer
        sc = shortcut_update(st, shortcut_version)
        if sc:
            info["shortcut_update"] = sc
    except Exception as e:  # a failed update must never block the actual work
        info["code_update_error"] = str(e)
    try:
        if update_deps(cfg=cfg):
            info["deps_updated"] = True
    except Exception as e:
        info["deps_update_error"] = str(e)
    return info
