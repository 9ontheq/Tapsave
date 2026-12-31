"""Alternative engines (used when yt-dlp / gallery-dl fail, or when chosen explicitly)

- pytubefix:   pure-Python YouTube library, a separate implementation from yt-dlp. The ANDROID_VR / IOS
               clients need no JavaScript runtime, so it runs on a-Shell. YouTube's PO-token checks
               make it fail (HTTP 403) on some videos, so treat it as a backup.
- instaloader: pure-Python Instagram library (posts, carousels, reels). Reuses the Safari cookies
               from "More -> Log in" when they exist.
- tikwm:       the tikwm.com public API for TikTok (videos without watermark, photo posts, music).
               The URL is sent to tikwm.com; turn it off with alt.tikwm = false.
- direct:      direct media links (.mp4 / .mp3 / .m3u8 ...): plain HTTP, or ffmpeg for HLS.
- cobalt:      a cobalt (https://github.com/imputnet/cobalt) API instance. The official api.cobalt.tools
               requires Turnstile and cannot be used by tools, so it is only used when alt.cobalt_url
               points to your own instance (or one that gave you an API key).

None of them support section clipping, SponsorBlock or subtitles (yt-dlp only).
Every downloader returns (files, {path: vcodec}, title) and raises AltFailed on failure.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from . import env

USER_AGENT = "tapsave"
BROWSER_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
              "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")

# pytubefix clients. ANDROID_VR / IOS need no signature deciphering (JS), so they work on a-Shell
DEFAULT_PYTUBE_CLIENTS = ["ANDROID_VR", "IOS", "WEB"]

COBALT_QUALITIES = [4320, 2160, 1440, 1080, 720, 480, 360, 240, 144]
# cobalt audioFormat values: best | mp3 | ogg | wav | opus
COBALT_AUDIO = {"m4a": "best", "best": "best", "mp3": "mp3", "opus": "opus", "wav": "wav", "flac": "best"}

MEDIA_EXT = {"mp4", "m4v", "mov", "webm", "mkv", "jpg", "jpeg", "png", "webp", "heic", "gif",
             "mp3", "m4a", "aac", "flac", "wav", "ogg", "opus"}


class AltFailed(Exception):
    pass


# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------

def safe_name(name: str, limit: int = 90) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", name or "").strip(" .")
    return name[:limit] or "download"


def _ssl_context():
    import ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _ctx_for(url: str):
    return _ssl_context() if url.startswith("https:") else None


def _open(url_or_req, timeout: float = 30, opener=None):
    req = url_or_req
    if isinstance(req, str):
        req = urllib.request.Request(req, headers={"User-Agent": USER_AGENT})
    if opener:
        return opener(req)
    return urllib.request.urlopen(req, timeout=timeout, context=_ctx_for(req.full_url))


def fetch_to(url: str, path: str, headers: dict | None = None, label: str = "",
             opener=None, timeout: float = 30) -> str:
    """Save a URL to a file, showing progress. Returns the Content-Disposition file name (or "")."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".part"
    with _open(req, timeout, opener) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        cd = r.headers.get("Content-Disposition") or ""
        done, last = 0, 0.0
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            now = time.time()
            if now - last > 0.5:
                last = now
                pct = f"{done / total * 100:5.1f}%" if total else f"{done / 1e6:6.1f}MB"
                sys.stdout.write(f"\r⬇ {pct}  {label[:28]}   ")
                sys.stdout.flush()
    os.replace(tmp, path)
    sys.stdout.write("\r✔ Downloaded" + " " * 36 + "\n")
    m = re.search(r"filename\*=UTF-8''([^;]+)|filename=\"?([^\";]+)\"?", cd)
    return urllib.parse.unquote(m.group(1) or m.group(2)) if m else ""


def ffmpeg(args: str) -> bool:
    """On a-Shell, ffmpeg is also run as an ios_system command."""
    return env.run_command("ffmpeg -nostdin -y -loglevel error " + args) == 0


def mux(video: str, audio: str, out: str) -> None:
    if not ffmpeg(f'-i "{video}" -i "{audio}" -map 0:v:0 -map 1:a:0 -c copy -movflags +faststart "{out}"') \
            or not os.path.exists(out):
        raise AltFailed("ffmpeg could not merge the video and audio")
    for p in (video, audio):
        try:
            os.remove(p)
        except OSError:
            pass


def convert_audio(path: str, fmt: str, has_ffmpeg: bool) -> str:
    """Convert to the requested audio format (left as is without ffmpeg or when not needed).
    Audio-only .mp4 files are renamed to .m4a."""
    if path.lower().endswith(".mp4"):
        new = path[:-4] + ".m4a"
        os.replace(path, new)
        path = new
    ext = path.rsplit(".", 1)[-1].lower()
    want = ext if fmt == "best" else fmt
    if want == ext or not has_ffmpeg:
        return path
    out = path.rsplit(".", 1)[0] + "." + want
    codec = {"mp3": "-c:a libmp3lame -q:a 2", "opus": "-c:a libopus -b:a 128k", "flac": "-c:a flac",
             "wav": "-c:a pcm_s16le", "m4a": "-c:a aac -b:a 192k"}.get(want)
    if codec and ffmpeg(f'-i "{path}" -vn {codec} "{out}"') and os.path.exists(out):
        os.remove(path)
        return out
    print("ℹ Audio conversion failed; keeping the original format", file=sys.stderr)
    return path


def embed_cover(path: str, image: bytes, title: str = "", artist: str = "") -> None:
    """Embed cover art and tags into m4a / mp3 (mutagen). Errors are ignored."""
    try:
        if path.endswith(".m4a"):
            from mutagen.mp4 import MP4, MP4Cover
            m = MP4(path)
            m["covr"] = [MP4Cover(image, imageformat=MP4Cover.FORMAT_JPEG)]
            if title:
                m["\xa9nam"] = [title]
            if artist:
                m["\xa9ART"] = [artist]
            m.save()
        elif path.endswith(".mp3"):
            from mutagen.id3 import APIC, ID3, TIT2, TPE1
            try:
                t = ID3(path)
            except Exception:
                t = ID3()
            t.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=image))
            if title:
                t.add(TIT2(encoding=3, text=title))
            if artist:
                t.add(TPE1(encoding=3, text=artist))
            t.save(path)
    except Exception as e:
        print(f"ℹ Could not embed cover art: {e}", file=sys.stderr)


def select_items(n: int, spec: str) -> list[int]:
    """'1-10,15' -> 0-based indexes (out-of-range items are dropped). Empty = all."""
    if not spec:
        return list(range(n))
    out: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        a, dash, b = part.partition("-")
        lo = int(a) if a else 1
        hi = (int(b) if b else n) if dash else lo
        out += [i - 1 for i in range(lo, hi + 1) if 1 <= i <= n and i - 1 not in out]
    return out


def unsupported_notice(req) -> None:
    skipped = [name for on, name in ((req.sections, "section clipping"), (req.sponsorblock, "SponsorBlock"),
                                     (req.subs, "subtitles")) if on]
    if skipped:
        print(f"ℹ {', '.join(skipped)} not available with this engine (saving the whole file)")


def _ext_of(url: str, default: str) -> str:
    last = urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1]
    ext = last.rsplit(".", 1)[-1].lower() if "." in last else ""
    return ext if ext in MEDIA_EXT else default


# --------------------------------------------------------------------------
# pytubefix (YouTube)
# --------------------------------------------------------------------------

def pick_streams(streams: list, mode: str, quality: str, compat: bool, fps: int, has_ffmpeg: bool):
    """Choose (video, audio) from pytubefix streams. Pure function; only reads attributes.

    Returns: audio mode -> (None, audio) / with ffmpeg -> (video_only, audio) / without -> (progressive, None)
    """
    def height(s):
        try:
            return int((s.resolution or "0p").rstrip("p"))
        except ValueError:
            return 0

    def is_compat_v(s):
        return (getattr(s, "video_codec", "") or "").startswith(("avc1", "hvc1", "hev1"))

    def is_compat_a(s):
        return (getattr(s, "audio_codec", "") or "").startswith("mp4a")

    audios = [s for s in streams if s.includes_audio_track and not s.includes_video_track]
    audios.sort(key=lambda s: (is_compat_a(s) if (compat or mode == "audio") else 0, s.abr_kbps), reverse=True)
    if mode == "audio":
        if not audios:
            raise AltFailed("no audio stream found")
        return None, audios[0]

    limit = 10 ** 6 if quality in ("", "best") else int(quality)

    def vkey(s):
        h = height(s)
        return (h <= limit, is_compat_v(s) if compat else 0, h if h <= limit else -h,
                (s.fps == fps) if fps else 0, s.fps or 0, s.bitrate or 0)

    if has_ffmpeg:
        videos = [s for s in streams if s.includes_video_track and not s.includes_audio_track]
        if videos and audios:
            return max(videos, key=vkey), audios[0]
    prog = [s for s in streams if s.includes_video_track and s.includes_audio_track]
    if not prog:
        raise AltFailed("no video stream found")
    return max(prog, key=vkey), None


def _abr(s) -> int:
    try:
        return int((s.abr or "0").rstrip("kbps"))
    except ValueError:
        return 0


def _pytube_video(req, url: str, workdir: str, has_ffmpeg: bool, clients: list[str]):
    from pytubefix import YouTube

    errors = []
    for client in clients:
        try:
            yt = YouTube(url, client=client, on_progress_callback=_pytube_progress)
            streams = list(yt.streams)
            for s in streams:  # helper attribute for pick_streams
                s.abr_kbps = _abr(s)
            video, audio = pick_streams(streams, req.mode, req.quality, req.compat, req.fps, has_ffmpeg)
            title = yt.title or yt.video_id
            break
        except AltFailed:
            raise
        except Exception as e:
            errors.append(f"{client}: {type(e).__name__}: {str(e)[:120]}")
            print(f"ℹ pytubefix ({client}) failed: {type(e).__name__}", file=sys.stderr)
    else:
        raise AltFailed("pytubefix: " + " / ".join(errors))

    base = safe_name(title)
    os.makedirs(workdir, exist_ok=True)
    print(f"⬇ Downloading with pytubefix ({client}): {title[:40]}")
    if req.mode == "audio":
        path = audio.download(output_path=workdir, filename=f"{base}.{audio.subtype}")
        path = convert_audio(path, req.audio_format, has_ffmpeg)
        if req.thumbnail:
            try:
                with _open(yt.thumbnail_url, 15) as r:
                    embed_cover(path, r.read(), title, yt.author or "")
            except Exception:
                pass
        return [path], {}, title
    if audio is None:
        path = video.download(output_path=workdir, filename=f"{base}.{video.subtype}")
        return [path], {os.path.abspath(path): video.video_codec}, title
    vtmp = video.download(output_path=workdir, filename=f".v.{video.subtype}")
    atmp = audio.download(output_path=workdir, filename=f".a.{audio.subtype}")
    out = os.path.join(workdir, f"{base}.mp4")
    print("⚙ Merging…")
    mux(vtmp, atmp, out)
    return [out], {os.path.abspath(out): video.video_codec}, title


def _pytube_progress(stream, chunk, remaining):
    total = getattr(stream, "filesize", 0) or 0
    if total:
        sys.stdout.write(f"\r⬇ {(total - remaining) / total * 100:5.1f}%  {stream.mime_type}   ")
        sys.stdout.flush()


def pytube_download(req, url: str, workdir: str, has_ffmpeg: bool, clients: list[str] | None = None):
    try:
        import pytubefix  # noqa: F401
    except ImportError as e:
        raise AltFailed("pytubefix is not installed (run \"More -> Update\")") from e
    unsupported_notice(req)
    clients = clients or DEFAULT_PYTUBE_CLIENTS
    if req.playlist and "list=" in url:
        from pytubefix import Playlist
        try:
            pl = Playlist(url)
            urls = list(pl.video_urls)
            ptitle = pl.title or "playlist"
        except Exception as e:
            raise AltFailed(f"pytubefix: could not read the playlist: {e}") from e
        files, codecs = [], {}
        for k, i in enumerate(select_items(len(urls), req.items)):
            print(f"\n[{k + 1}] {urls[i]}")
            try:
                f, c, _ = _pytube_video(req, urls[i], workdir, has_ffmpeg, clients)
            except AltFailed as e:
                print(f"✖ {e}", file=sys.stderr)
                continue
            for p in f:  # prefix the playlist position
                new = os.path.join(os.path.dirname(p), f"{i + 1:03d} {os.path.basename(p)}")
                os.replace(p, new)
                files.append(new)
                if os.path.abspath(p) in c:
                    codecs[os.path.abspath(new)] = c[os.path.abspath(p)]
        if not files:
            raise AltFailed("pytubefix: no videos could be downloaded")
        return files, codecs, ptitle
    return _pytube_video(req, url, workdir, has_ffmpeg, clients)


# --------------------------------------------------------------------------
# instaloader (Instagram)
# --------------------------------------------------------------------------

def safari_cookies(domain: str) -> list:
    """Cookies for a domain from a-Shell's Safari cookie store (via yt-dlp's reader). [] if none."""
    if not (env.is_ashell() and os.path.exists(env.safari_cookie_file())):
        return []
    try:
        from yt_dlp.cookies import extract_cookies_from_browser
        jar = extract_cookies_from_browser("safari")
        return [c for c in jar if c.domain.lstrip(".").endswith(domain)]
    except Exception as e:
        print(f"ℹ Could not read Safari cookies: {e}", file=sys.stderr)
        return []


def instaloader_download(req, url: str, workdir: str, has_ffmpeg: bool, cookies=None):
    try:
        import instaloader
    except ImportError as e:
        raise AltFailed("instaloader is not installed (run \"More -> Update\")") from e
    from .sites import instagram_shortcode
    sc = instagram_shortcode(url)
    if not sc:
        raise AltFailed("instaloader: only post / reel URLs are supported")
    unsupported_notice(req)
    os.makedirs(workdir, exist_ok=True)
    L = instaloader.Instaloader(
        dirname_pattern=workdir, filename_pattern="{owner_username}_{shortcode}", quiet=True,
        download_video_thumbnails=False, download_geotags=False, download_comments=False,
        save_metadata=False, compress_json=False, post_metadata_txt_pattern="",
        user_agent=BROWSER_UA)
    jar = safari_cookies("instagram.com") if cookies is None else cookies
    if jar:
        for c in jar:
            L.context._session.cookies.set(c.name, c.value, domain=c.domain, path=c.path)
        try:
            user = L.test_login()
            if user:
                L.context.username = user
                print(f"ℹ instaloader: using the Safari login ({user})")
        except Exception:
            pass
    print(f"⬇ Downloading with instaloader: {sc}")
    try:
        post = instaloader.Post.from_shortcode(L.context, sc)
        if req.mode == "audio" and not post.is_video:
            raise AltFailed("instaloader: this post has no video")
        L.download_post(post, target=sc)
    except AltFailed:
        raise
    except Exception as e:
        raise AltFailed(f"instaloader: {type(e).__name__}: {str(e)[:200]}") from e
    files = sorted(os.path.abspath(os.path.join(workdir, n)) for n in os.listdir(workdir)
                   if n.rsplit(".", 1)[-1].lower() in MEDIA_EXT)
    if req.mode == "audio":
        files = [f for f in files if f.endswith(".mp4")]
        if not has_ffmpeg:
            raise AltFailed("instaloader: extracting audio needs ffmpeg")
        out = []
        for f in files:
            a = f[:-4] + ".m4a"
            if ffmpeg(f'-i "{f}" -vn -c:a copy "{a}"') and os.path.exists(a):
                os.remove(f)
                out.append(convert_audio(a, req.audio_format, has_ffmpeg))
        files = out
    if not files:
        raise AltFailed("instaloader: no files were downloaded")
    title = (post.caption or "").strip().split("\n")[0][:60] or f"{post.owner_username} {sc}"
    return files, {}, title


# --------------------------------------------------------------------------
# tikwm (TikTok)
# --------------------------------------------------------------------------

def tikwm_info(url: str, api: str = "https://www.tikwm.com/api/", opener=None) -> dict:
    q = urllib.parse.urlencode({"url": url, "hd": 1})
    req = urllib.request.Request(f"{api}?{q}", headers={"User-Agent": BROWSER_UA, "Accept": "application/json"})
    try:
        with _open(req, 30, opener) as r:
            res = json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise AltFailed(f"tikwm: could not reach the API: {e}") from e
    if res.get("code") != 0 or not res.get("data"):
        raise AltFailed(f"tikwm: {res.get('msg') or 'no data'}")
    return res["data"]


def tikwm_plan(data: dict, mode: str, with_music: bool, base: str = "https://www.tikwm.com") -> list[tuple[str, str]]:
    """[(url, file name)] to download for a tikwm result. Pure function."""
    def absu(u):
        return urllib.parse.urljoin(base, u) if u else u

    user = safe_name(((data.get("author") or {}).get("unique_id")) or "tiktok", 40)
    stem = f"{user}_{data.get('id') or 'video'}"
    music = absu(data.get("music") or (data.get("music_info") or {}).get("play"))
    if mode == "audio":
        if not music:
            raise AltFailed("tikwm: no music in this post")
        return [(music, f"{stem}.mp3")]
    images = data.get("images") or []
    if images:
        out = [(absu(u), f"{stem}_{i:02d}.{_ext_of(u, 'jpg')}") for i, u in enumerate(images, 1)]
        if with_music and music:
            out.append((music, f"{stem}.mp3"))
        return out
    video = absu(data.get("hdplay") or data.get("play"))
    if not video:
        raise AltFailed("tikwm: no video URL in the response")
    return [(video, f"{stem}.mp4")]


def tikwm_download(req, url: str, workdir: str, has_ffmpeg: bool, api: str = "", opener=None, fetch=None):
    api = api or "https://www.tikwm.com/api/"
    base = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(api))
    print(f"⬇ Asking tikwm ({urllib.parse.urlsplit(api).netloc})…")
    data = tikwm_info(url, api, opener)
    fetch = fetch or (lambda u, p, label: fetch_to(u, p, {"User-Agent": BROWSER_UA}, label, opener))
    os.makedirs(workdir, exist_ok=True)
    files = []
    for u, name in tikwm_plan(data, req.mode, req.tiktok_photo_audio, base):
        path = os.path.join(workdir, name)
        fetch(u, path, name)
        files.append(os.path.abspath(path))
    if req.mode == "audio" and req.audio_format not in ("m4a", "best", "mp3"):
        files = [convert_audio(f, req.audio_format, has_ffmpeg) for f in files]
    return files, {}, (data.get("title") or "")[:60]


# --------------------------------------------------------------------------
# direct (direct media links)
# --------------------------------------------------------------------------

def direct_download(req, url: str, workdir: str, has_ffmpeg: bool, opener=None, fetch=None):
    last = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1]) or "download"
    stem, _, ext = last.rpartition(".")
    stem, ext = safe_name(stem or last, 80), ext.lower()
    os.makedirs(workdir, exist_ok=True)
    if ext == "m3u8":
        if not has_ffmpeg:
            raise AltFailed("direct: HLS (.m3u8) needs ffmpeg")
        out = os.path.join(workdir, f"{stem}.{'m4a' if req.mode == 'audio' else 'mp4'}")
        args = "-vn -c:a copy" if req.mode == "audio" else "-c copy -bsf:a aac_adtstoasc"
        print("⬇ Downloading the HLS stream with ffmpeg…")
        if not ffmpeg(f'-i "{url}" {args} "{out}"') or not os.path.exists(out):
            raise AltFailed("direct: ffmpeg could not download the stream")
        return [os.path.abspath(out)], {}, stem
    path = os.path.join(workdir, f"{stem}.{ext}")
    print("⬇ Downloading the file directly…")
    try:
        (fetch or (lambda u, p, label: fetch_to(u, p, {"User-Agent": BROWSER_UA}, label, opener)))(url, path, last)
    except (urllib.error.URLError, OSError) as e:
        raise AltFailed(f"direct: {e}") from e
    if req.mode == "audio" and ext in ("mp4", "m4v", "mov", "webm", "mkv"):
        if not has_ffmpeg:
            raise AltFailed("direct: extracting audio needs ffmpeg")
        a = os.path.join(workdir, f"{stem}.m4a")
        if not ffmpeg(f'-i "{path}" -vn -c:a copy "{a}"'):
            ffmpeg(f'-i "{path}" -vn -c:a aac -b:a 192k "{a}"')
        if not os.path.exists(a):
            raise AltFailed("direct: could not extract the audio")
        os.remove(path)
        path = convert_audio(a, req.audio_format, has_ffmpeg)
    return [os.path.abspath(path)], {}, stem


# --------------------------------------------------------------------------
# cobalt
# --------------------------------------------------------------------------

def cobalt_quality(q: str) -> str:
    if q in ("", "best"):
        return "max"
    want = int(q)
    for c in COBALT_QUALITIES:
        if c <= want:
            return str(c)
    return "144"


def cobalt_body(req, url: str) -> dict:
    return {
        "url": url,
        "downloadMode": "audio" if req.mode == "audio" else "auto",
        "videoQuality": cobalt_quality(req.quality),
        "audioFormat": COBALT_AUDIO.get(req.audio_format, "best"),
        "youtubeVideoCodec": "h264" if req.compat else "vp9",
        "filenameStyle": "basic",
        "tiktokFullAudio": True,
        "localProcessing": "disabled",
    }


def cobalt_headers(api_key: str) -> dict:
    h = {"Accept": "application/json", "Content-Type": "application/json", "User-Agent": USER_AGENT}
    if api_key:
        h["Authorization"] = api_key if " " in api_key else f"Api-Key {api_key}"
    return h


def _post_json(endpoint: str, body: dict, headers: dict, opener=None, timeout: float = 30) -> dict:
    req = urllib.request.Request(endpoint, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with _open(req, timeout, opener) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:  # cobalt returns errors as JSON too
        try:
            return json.loads(e.read().decode("utf-8"))
        except Exception:
            raise AltFailed(f"cobalt: HTTP Error {e.code}") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise AltFailed(f"cobalt: could not connect: {e}") from e


def cobalt_request(instance: str, api_key: str, req, url: str, opener=None) -> dict:
    endpoint = instance.rstrip("/") + "/"
    body = cobalt_body(req, url)
    res = _post_json(endpoint, body, cobalt_headers(api_key), opener)
    code = ((res.get("error") or {}).get("code") or "") if res.get("status") == "error" else ""
    if "invalid_body" in code:  # older instances reject newer fields
        for k in ("localProcessing", "tiktokFullAudio"):
            body.pop(k, None)
        res = _post_json(endpoint, body, cobalt_headers(api_key), opener)
    return res


COBALT_ERRORS = {
    "auth": "this instance needs an API key (config alt.cobalt_api_key)",
    "content.video.unavailable": "the video does not exist or is private",
    "content.too_long": "too long for cobalt",
    "content.post.private": "the post is private",
    "content.post.age": "the post is age-restricted",
    "service.unsupported": "cobalt does not support this site",
    "link.unsupported": "cobalt does not support this URL",
    "rate_exceeded": "too many requests; wait a little and try again",
    "fetch.fail": "cobalt could not fetch it from the site",
}


def cobalt_error(code: str) -> str:
    for k, v in COBALT_ERRORS.items():
        if k in code:
            return f"cobalt: {v} ({code})"
    return f"cobalt: {code or 'unknown error'}"


def cobalt_download(req, url: str, workdir: str, has_ffmpeg: bool, instance: str, api_key: str = "",
                    opener=None, fetch=None):
    if not instance:
        raise AltFailed("cobalt: no instance configured (config alt.cobalt_url)")
    unsupported_notice(req)
    fetch = fetch or (lambda u, p, label: fetch_to(u, p, label=label, opener=opener))
    print(f"⬇ Asking cobalt ({urllib.parse.urlsplit(instance).netloc})…")
    res = cobalt_request(instance, api_key, req, url, opener)
    st = res.get("status")
    os.makedirs(workdir, exist_ok=True)
    files: list[str] = []

    def get(u: str, name: str) -> str:
        path = os.path.join(workdir, safe_name(name, 120))
        fetch(u, path, name)
        return path

    if st == "error":
        raise AltFailed(cobalt_error((res.get("error") or {}).get("code", "")))
    if st in ("tunnel", "redirect", "stream"):
        files.append(get(res["url"], res.get("filename") or "cobalt.mp4"))
    elif st == "picker":
        items = res.get("picker") or []
        if req.mode != "audio":
            for i, it in enumerate(items, 1):
                ext = "mp4" if it.get("type") in ("video", "gif") else "jpg"
                files.append(get(it["url"], f"cobalt_{i:02d}.{ext}"))
        if res.get("audio") and (req.mode == "audio" or req.tiktok_photo_audio or not items):
            files.append(get(res["audio"], res.get("audioFilename") or "cobalt_audio.mp3"))
    elif st == "local-processing":
        tunnels = res.get("tunnel") or []
        name = ((res.get("output") or {}).get("filename")) or "cobalt.mp4"
        typ = res.get("type")
        if typ == "merge" and len(tunnels) >= 2:
            if not has_ffmpeg:
                raise AltFailed("cobalt: merging needs ffmpeg")
            v = get(tunnels[0], ".cv.tmp")
            a = get(tunnels[1], ".ca.tmp")
            out = os.path.join(workdir, safe_name(name, 120))
            mux(v, a, out)
            files.append(out)
        elif tunnels:
            files.append(get(tunnels[0], name))
        else:
            raise AltFailed(f"cobalt: unsupported response ({typ})")
    else:
        raise AltFailed(f"cobalt: unsupported response ({st})")

    if req.mode == "audio":
        files = [convert_audio(f, req.audio_format, has_ffmpeg) for f in files]
    files = [os.path.abspath(f) for f in files if os.path.exists(f)]
    if not files:
        raise AltFailed("cobalt: no files were downloaded")
    return files, {}, os.path.splitext(os.path.basename(files[0]))[0]


def cobalt_check(instance: str, opener=None) -> str:
    """Describe the instance (GET /) for `doctor`."""
    if not instance:
        return "not configured"
    try:
        req = urllib.request.Request(instance.rstrip("/") + "/", headers={"Accept": "application/json",
                                                                           "User-Agent": USER_AGENT})
        with _open(req, 8, opener) as r:
            info = json.loads(r.read().decode("utf-8")).get("cobalt") or {}
        extra = " (requires Turnstile; probably unusable)" if info.get("turnstileSitekey") else ""
        return f"{urllib.parse.urlsplit(instance).netloc} v{info.get('version', '?')}{extra}"
    except Exception as e:
        return f"cannot reach {instance} ({type(e).__name__})"
