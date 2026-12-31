"""Small extras: thumbnails and QR codes

- thumbnail: the largest thumbnail of a video / post (yt-dlp metadata; YouTube falls back to
             i.ytimg.com; other pages to their og:image). WebP is converted to JPEG for Photos.
- qr:        a QR code PNG for a URL or any text (segno, pure Python). `--short` shortens URLs first.
"""

from __future__ import annotations

import os
import re
import urllib.parse
import urllib.request

from . import alt, env

YOUTUBE_ID = re.compile(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/|embed/)|youtu\.be/)([\w-]{11})")


class ExtraFailed(Exception):
    pass


def youtube_thumbnail_urls(url: str) -> list[str]:
    m = YOUTUBE_ID.search(url)
    if not m:
        return []
    vid = m.group(1)
    return [f"https://i.ytimg.com/vi/{vid}/{n}.jpg" for n in ("maxresdefault", "sddefault", "hqdefault")]


def best_thumbnail(info: dict) -> str | None:
    """Pick the largest thumbnail from yt-dlp metadata. Pure function."""
    thumbs = [t for t in info.get("thumbnails") or [] if t.get("url")]
    if not thumbs:
        return info.get("thumbnail")

    def score(t):
        return ((t.get("width") or 0) * (t.get("height") or 0), t.get("preference") or -100)
    return max(thumbs, key=score)["url"]


def og_image(html: str) -> str | None:
    for pat in (r'<meta[^>]+property=["\']og:image(?::secure_url)?["\'][^>]+content=["\']([^"\']+)',
                r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
                r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)'):
        m = re.search(pat, html, re.IGNORECASE)
        if m:
            return m.group(1).replace("&amp;", "&")
    return None


def thumbnail(url: str, out_dir: str, cookies: dict | None = None, has_ffmpeg: bool = True) -> tuple[str, str]:
    """Save the thumbnail. Returns (path, title)."""
    candidates, title = [], ""
    stem = alt.safe_name(urllib.parse.urlsplit(url).netloc.removeprefix("www.") or "thumbnail", 60)
    try:
        import yt_dlp
        opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True,
                **(cookies or {})}
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        if info.get("_type") == "playlist" and info.get("entries"):
            info = next(iter(info["entries"])) or info
        title = info.get("title") or ""
        stem = alt.safe_name(f"{info.get('uploader') or info.get('channel') or ''} {title}".strip()
                             or info.get("id") or "thumbnail", 80)
        if info.get("extractor_key") == "Youtube":
            candidates += youtube_thumbnail_urls(info.get("webpage_url") or url)
        best = best_thumbnail(info)
        if best:
            candidates.append(best)
    except Exception as e:
        print(f"ℹ yt-dlp could not read the page ({type(e).__name__}); trying other ways")
    candidates += youtube_thumbnail_urls(url)
    if not candidates:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": alt.BROWSER_UA})
            with alt._open(req, 15) as r:
                img = og_image(r.read(500_000).decode("utf-8", "replace"))
            if img:
                candidates.append(urllib.parse.urljoin(url, img))
        except Exception:
            pass
    if not candidates:
        raise ExtraFailed("no thumbnail found for this URL")

    os.makedirs(out_dir, exist_ok=True)
    errors = []
    for c in dict.fromkeys(candidates):
        ext = alt._ext_of(c, "jpg")
        path = os.path.join(out_dir, f"{stem}.{ext}")
        try:
            alt.fetch_to(c, path, {"User-Agent": alt.BROWSER_UA}, "thumbnail")
        except Exception as e:
            errors.append(f"{type(e).__name__}")
            continue
        if os.path.getsize(path) < 2000:  # YouTube's "no maxres" placeholder is tiny
            os.remove(path)
            continue
        if ext in ("webp", "png") and has_ffmpeg:
            jpg = os.path.join(out_dir, f"{stem}.jpg")
            if env.run_command(f'ffmpeg -nostdin -y -loglevel error -i "{path}" -q:v 2 "{jpg}"') == 0 \
                    and os.path.exists(jpg):
                os.remove(path)
                path = jpg
        return path, title or stem
    raise ExtraFailed("could not download the thumbnail (" + ", ".join(errors or ["too small"]) + ")")


def qr_png(text: str, path: str, scale: int = 12) -> str:
    try:
        import segno
    except ImportError as e:
        raise ExtraFailed("segno is not installed (run \"More -> Update\")") from e
    if not text:
        raise ExtraFailed("nothing to encode")
    qr = segno.make(text, error="m", micro=False)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    qr.save(path, kind="png", scale=scale, border=4)
    return path
