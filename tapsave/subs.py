"""Subscriptions: automatically save new videos from channels and playlists

    tapsave sub add URL [--audio-only] [--latest 3] [--include-existing]
    tapsave sub list
    tapsave sub remove N
    tapsave sync                      (run it from a Shortcuts automation, e.g. every morning)

Each subscription keeps the newest `latest` items in view. yt-dlp's download archive
(tapsave-data/archive.txt) remembers what was saved, so every video is downloaded only once.
By default a new subscription starts "from now": the videos that already exist are marked as seen.
"""

from __future__ import annotations

import re
import time
import urllib.parse

from . import env

YT_CHANNEL = re.compile(r"^https?://(?:www\.|m\.)?youtube\.com/(@[^/?#]+|channel/[\w-]+|c/[^/?#]+|user/[^/?#]+)/?$")


class SubError(Exception):
    pass


def subs_path() -> str:
    return env.data_path("subscriptions.json")


def archive_path() -> str:
    return env.data_path("archive.txt")


def load() -> list[dict]:
    return list(env.load_json(subs_path(), {"subs": []}).get("subs") or [])


def save(subs: list[dict]) -> None:
    env.save_json(subs_path(), {"subs": subs})


def normalize(url: str) -> str:
    """A bare YouTube channel URL lists its tabs (Videos / Shorts / Live); use the Videos tab."""
    url = url.strip()
    p = urllib.parse.urlsplit(url)
    clean = urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, "", ""))
    if YT_CHANNEL.match(clean):
        return clean.rstrip("/") + "/videos"
    return url


def archive_id(entry: dict) -> str | None:
    """The line yt-dlp writes to the download archive for an entry ("youtube <id>")."""
    key = entry.get("ie_key") or entry.get("extractor_key") or entry.get("extractor")
    vid = entry.get("id")
    if not key or not vid:
        return None
    return f"{str(key).lower().split(':')[0]} {vid}"


def read_archive() -> set[str]:
    try:
        with open(archive_path(), encoding="utf-8") as f:
            return {ln.strip() for ln in f if ln.strip()}
    except OSError:
        return set()


def add_to_archive(ids: list[str]) -> int:
    known = read_archive()
    new = [i for i in ids if i and i not in known]
    if new:
        import os
        os.makedirs(env.data_dir(), exist_ok=True)
        with open(archive_path(), "a", encoding="utf-8") as f:
            f.write("".join(i + "\n" for i in new))
    return len(new)


def peek(url: str, latest: int, cookies: dict | None = None) -> tuple[str, list[dict]]:
    """(title, newest `latest` entries) without downloading."""
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": "in_playlist",
            "playlistend": latest, **(cookies or {})}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        raise SubError(f"could not read {url}: {str(e)[:200]}") from e
    if not info or info.get("_type") not in ("playlist", "multi_video"):
        raise SubError("this URL is not a channel or playlist")
    entries = [e for e in (info.get("entries") or []) if e][:latest]
    return info.get("title") or info.get("uploader") or info.get("channel") or url, entries


def add(url: str, *, mode: str = "video", latest: int = 3, from_now: bool = True,
        cookies: dict | None = None, peeker=peek) -> tuple[dict, int]:
    """Add a subscription. Returns (subscription, number of existing items marked as seen)."""
    url = normalize(url)
    subs = load()
    if any(s["url"] == url for s in subs):
        raise SubError("already subscribed")
    title, entries = peeker(url, latest, cookies)
    title = re.sub(r"\s*-\s*(Videos|Shorts|Live|Home)$", "", title)  # "Channel - Videos" -> "Channel"
    marked = add_to_archive([archive_id(e) for e in entries]) if from_now else 0
    sub = {"url": url, "name": title, "mode": mode, "latest": latest, "added": int(time.time())}
    subs.append(sub)
    save(subs)
    return sub, marked


def remove(index: int) -> dict:
    subs = load()
    if not 1 <= index <= len(subs):
        raise SubError(f"no subscription number {index} (see the list)")
    sub = subs.pop(index - 1)
    save(subs)
    return sub


def describe(subs: list[dict]) -> str:
    if not subs:
        return "No subscriptions yet. Share a channel or playlist and choose \"Subscriptions -> Subscribe\"."
    return "\n".join(f"{i}. {s['name']}  [{s['mode']}, newest {s['latest']}]\n   {s['url']}"
                     for i, s in enumerate(subs, 1))
