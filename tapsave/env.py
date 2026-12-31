"""Hide the differences between a-Shell and a regular Unix environment."""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys


def is_ashell() -> bool:
    if os.environ.get("TAPSAVE_ASHELL") in ("0", "1"):
        return os.environ["TAPSAVE_ASHELL"] == "1"
    return platform.machine().startswith(("iPhone", "iPad"))


# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------

def documents() -> str:
    """On a-Shell, ~/Documents is the area visible from the Files app."""
    env = os.environ.get("TAPSAVE_HOME")
    if env:
        return os.path.expanduser(env)
    docs = os.path.expanduser("~/Documents")
    return docs if os.path.isdir(docs) else os.path.expanduser("~")


def data_dir() -> str:
    """User data (config, history, output). Never replaced by updates."""
    return os.environ.get("TAPSAVE_DATA") or os.path.join(documents(), "tapsave-data")


def data_path(*parts: str) -> str:
    return os.path.join(data_dir(), *parts)


def shortcuts_dir() -> str | None:
    """a-Shell's shared folder ($SHORTCUTS, the app-group container).

    Shortcuts' a-Shell actions (Get File / Put File, and commands run in the extension) only see this
    folder, not ~/Documents. None outside a-Shell."""
    d = os.environ.get("TAPSAVE_SHORTCUTS") or (os.environ.get("SHORTCUTS") if is_ashell() else None)
    return d if d and os.path.isdir(d) else None


def outbox_dir() -> str:
    """Finished files waiting to be picked up by the shortcut (Get File). Must be in $SHORTCUTS on iOS."""
    sc = shortcuts_dir()
    return os.path.join(sc, "tapsave-outbox") if sc else data_path("outbox")


def inbox_files(max_age_sec: float = 900) -> list[str]:
    """Files the shortcut just placed in $SHORTCUTS with a-Shell's "Put File" (newest first).

    Put File copies into the top level of $SHORTCUTS and keeps the original name, so recently
    created files there are the input. Our own folders are ignored."""
    import time
    sc = shortcuts_dir()
    if not sc:
        return []
    now, out = time.time(), []
    for n in os.listdir(sc):
        p = os.path.join(sc, n)
        if n.startswith(".") or not os.path.isfile(p):
            continue
        st = os.stat(p)
        born = getattr(st, "st_birthtime", 0) or st.st_ctime
        if now - max(born, st.st_ctime) <= max_age_sec:
            out.append((max(born, st.st_ctime), p))
    return [p for _, p in sorted(out, reverse=True)]


def sync_shortcuts_mirror(install_dir: str, version: str) -> bool:
    """Copy the program into $SHORTCUTS/tapsave so the a-Shell extension can run quick commands
    (link tools) without switching apps. Returns True if copied. Only stdlib modules are needed there."""
    import shutil
    sc = shortcuts_dir()
    if not sc or os.path.realpath(install_dir).startswith(os.path.realpath(sc)):
        return False
    dest = os.path.join(sc, "tapsave")
    try:
        with open(os.path.join(dest, "VERSION"), encoding="utf-8") as f:
            if f.read().strip() == version:
                return False
    except OSError:
        pass
    tmp = dest + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    for name in ("tapsave.py", "VERSION"):
        shutil.copy2(os.path.join(install_dir, name), tmp)
    shutil.copytree(os.path.join(install_dir, "tapsave"), os.path.join(tmp, "tapsave"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.rmtree(dest, ignore_errors=True)
    os.rename(tmp, dest)
    return True


def work_root() -> str:
    return data_path("work")


def safari_cookie_file() -> str:
    return os.path.expanduser("~/Library/Cookies/Cookies.binarycookies")


# --------------------------------------------------------------------------
# JSON state files
# --------------------------------------------------------------------------

def load_json(path: str, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {} if default is None else default


def save_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# Running commands
# --------------------------------------------------------------------------

def run_command(cmd: str, timeout: float | None = None) -> int:
    """On a-Shell, passing a string to subprocess runs it as an ios_system command."""
    try:
        if is_ashell():
            return subprocess.run(cmd, timeout=timeout).returncode
        return subprocess.run(cmd, shell=True, timeout=timeout).returncode
    except Exception as e:
        print(f"[tapsave] command failed: {cmd}: {e}", file=sys.stderr)
        return 1


def run_capture(cmd: str, timeout: float | None = None) -> tuple[int, str]:
    """Run a command and return (exit code, stdout + stderr)."""
    try:
        if is_ashell():
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        else:
            r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except Exception as e:
        return 1, str(e)


def pip_install(packages: list[str], quiet: bool = True) -> int:
    q = " -q" if quiet else ""
    if is_ashell():
        return run_command(f"pip install{q} --disable-pip-version-check --upgrade " + " ".join(packages))
    args = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--upgrade"]
    if quiet:
        args.append("-q")
    try:
        return subprocess.run(args + packages).returncode
    except Exception as e:
        print(f"[tapsave] pip failed: {e}", file=sys.stderr)
        return 1


def open_url(url: str) -> bool:
    """Open a URL scheme with a-Shell's open command (used to return to the shortcut)."""
    if not is_ashell():
        print(f"[tapsave] (not on iOS, skipping open) {url[:200]}")
        return False
    return run_command("open " + url) == 0


def read_clipboard() -> str:
    try:
        if is_ashell():
            out = subprocess.run("pbpaste", capture_output=True, text=True, timeout=10)
        else:
            out = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=10)
        return out.stdout or ""
    except Exception:
        return ""


def ffmpeg_available() -> bool:
    try:
        import yt_dlp
        from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor
        with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
            return bool(FFmpegPostProcessor(ydl).available)
    except Exception:
        return False


def ffprobe_available() -> bool:
    """SponsorBlock needs ffprobe to read the video length."""
    try:
        import yt_dlp
        from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor
        with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
            return bool(FFmpegPostProcessor(ydl).probe_available)
    except Exception:
        return False


def purge_modules(prefixes: tuple[str, ...]) -> None:
    """Drop imported modules so packages upgraded by pip are re-imported in this process."""
    for name in list(sys.modules):
        if name.split(".")[0] in prefixes:
            del sys.modules[name]
    import importlib
    importlib.invalidate_caches()
