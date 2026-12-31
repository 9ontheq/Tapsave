"""Downloading with yt-dlp / gallery-dl, plus the fallback chain to the alternative engines"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.parse
from dataclasses import asdict, dataclass, field

from . import env, sites

URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&()*+,;=%]+", re.IGNORECASE)
TRAILING_PUNCT = ".,;:!?)]}>\u3001\u3002\uff09"  # also CJK comma, full stop and closing paren

VIDEO_EXT = {"mp4", "mov", "m4v"}
IMAGE_EXT = {"jpg", "jpeg", "png", "gif", "heic", "webp"}
AUDIO_EXT = {"m4a", "mp3", "aac", "opus", "ogg", "flac", "wav"}
COMPAT_VCODEC = ("avc", "h264", "hvc1", "hev1", "hevc", "h265", "bytevc1")

# Video / audio codecs the Photos app can play (yt-dlp format filters)
CV = "[vcodec~='^(avc|h264|hvc1|hev1|hevc|h265|bytevc1)']"
CA = "[acodec~='^(mp4a|aac)']"

# yt-dlp errors that should be handed to gallery-dl (image-only posts, unsupported sites)
FALLBACK_TO_GALLERY = re.compile(
    r"Unsupported URL|No video (could be found|formats found)|There's no video|"
    r"no video in this|does not have a video|No media found|\[generic\]", re.IGNORECASE)
# Errors an upgrade will not fix (no retry)
NON_RETRYABLE = re.compile(
    r"Private video|members-only|Sign in to confirm your age|This video is unavailable|"
    r"HTTP Error 404|Video unavailable|copyright|has been removed|login required|"
    r"Unsupported URL|No video|\[generic\]|empty media response|--cookies|log ?in|"
    r"HTTP Error 401|Unauthorized", re.IGNORECASE)


# --------------------------------------------------------------------------
# Parsing input
# --------------------------------------------------------------------------

def extract_urls(text: str) -> list[str]:
    """Pull URLs out of shared text (title + URL etc.) in order, without duplicates."""
    seen, out = set(), []
    for m in URL_RE.finditer(text or ""):
        u = m.group(0).rstrip(TRAILING_PUNCT)
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def strip_playlist(url: str) -> str:
    """Remove list= and friends from a YouTube watch URL."""
    p = urllib.parse.urlsplit(url)
    if not p.netloc.endswith("youtube.com") or p.path != "/watch":
        return url
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if k in ("v", "t")]
    return urllib.parse.urlunsplit(p._replace(query=urllib.parse.urlencode(q)))


def looks_like_image(url: str) -> bool:
    path = urllib.parse.urlsplit(url).path.lower()
    return path.rsplit(".", 1)[-1] in IMAGE_EXT if "." in path else False


def parse_sections(text: str | None) -> list[tuple[float, float]]:
    """'1:00-2:30,5:00-' → [(60, 150), (300, inf)]"""
    if not text:
        return []
    out = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" not in part:
            raise ValueError(f"invalid section: {part} (example: 1:00-2:30)")
        a, b = part.split("-", 1)
        start = _parse_time(a) if a.strip() else 0.0
        end = _parse_time(b) if b.strip() else float("inf")
        if end <= start:
            raise ValueError(f"section ends before it starts: {part}")
        out.append((start, end))
    return out


def _parse_time(s: str) -> float:
    s = s.strip()
    if not re.fullmatch(r"\d+(:\d{1,2}){0,2}(\.\d+)?", s):
        raise ValueError(f"invalid time: {s}")
    sec = 0.0
    for p in s.split(":"):
        sec = sec * 60 + float(p)
    return sec


# --------------------------------------------------------------------------
# Request
# --------------------------------------------------------------------------

@dataclass
class Request:
    mode: str                      # video | audio | gallery | auto
    urls: list[str]
    quality: str = "1080"
    fps: int = 0
    compat: bool = True
    audio_format: str = "m4a"
    thumbnail: bool = True
    subs: bool = False
    subs_langs: list[str] = field(default_factory=lambda: ["ja", "en"])
    sponsorblock: bool = False
    sb_categories: list[str] = field(default_factory=list)
    sections: str = ""
    playlist: bool = False
    items: str = ""                # playlist / gallery range "1-10,15"
    cookies: str = "auto"
    save_video: str = "photos"
    save_audio: str = "files"
    save_image: str = "photos"
    zip_over: int = 15             # zip playlists above this many files
    image_zip_over: int = 60       # zip image posts above this (kept high so they go to Photos)
    tiktok_photo_audio: bool = False  # also save the music of TikTok photo posts
    engine: str = ""                  # force one engine (see sites.ENGINES)
    alt: dict = field(default_factory=dict)  # the "alt" config section (alternative engines)
    archive: str = ""                 # yt-dlp download archive (subscriptions: skip what was saved)
    name_tmpl: str = ""               # yt-dlp output template override

    def request_id(self) -> str:
        return hashlib.sha1(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()[:12]


def cookie_opts(setting: str) -> dict:
    if not setting or setting == "none":
        return {}
    if setting in ("auto", "safari"):
        if setting == "safari" or (env.is_ashell() and os.path.exists(env.safari_cookie_file())):
            return {"cookiesfrombrowser": ("safari",)}
        return {}
    return {"cookiefile": os.path.expanduser(setting)}


# --------------------------------------------------------------------------
# yt-dlp options (pure functions)
# --------------------------------------------------------------------------

def video_format(compat: bool, ffmpeg: bool) -> str:
    if ffmpeg:
        if compat:
            return f"bv*{CV}+ba{CA}/bv*{CV}+ba/b{CV}/bv*+ba/b"
        return "bv*+ba/b"
    return f"b{CV}/b" if compat else "b"


def format_sort(quality: str, fps: int) -> list[str]:
    s = []
    if quality and quality != "best":
        s.append(f"res:{int(quality)}")
    if fps:
        s.append(f"fps:{int(fps)}")
    return s


def audio_format(codec: str, ffmpeg: bool) -> str:
    if not ffmpeg:
        return "ba[ext=m4a]/ba[ext=mp4]/ba/b"
    if codec in ("m4a", "best"):
        return f"ba{CA}/ba/b"
    return "ba/b"


def build_ytdlp_opts(req: Request, workdir: str, ffmpeg: bool, site: str = "other", ffprobe: bool = True) -> dict:
    audio = req.mode == "audio"
    opts: dict = {
        "paths": {"home": workdir, "temp": os.path.join(workdir, ".tmp")},
        "outtmpl": sites.outtmpl_for(site) or "%(title).90B.%(ext)s",
        "noplaylist": not req.playlist,
        "trim_file_name": 120,
        "continuedl": True,
        "retries": 5,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 3,
        "quiet": True,
        "no_warnings": False,
        "noprogress": True,
        "color": "never",
        "postprocessors": [],
    }
    if req.playlist:
        opts["outtmpl"] = "%(playlist_index)03d %(title).80B.%(ext)s"
        if req.items:
            opts["playlist_items"] = req.items
    if req.name_tmpl:
        opts["outtmpl"] = req.name_tmpl
    if req.archive:
        opts["download_archive"] = req.archive
    opts.update(cookie_opts(req.cookies))
    pps = opts["postprocessors"]

    if req.sponsorblock and ffmpeg and not ffprobe:
        print("ℹ SponsorBlock needs ffprobe, which was not found; saving the whole video")
    if req.sponsorblock and ffmpeg and ffprobe:
        cats = req.sb_categories or ["sponsor"]
        pps.append({"key": "SponsorBlock", "categories": cats, "when": "after_filter"})
        pps.append({"key": "ModifyChapters", "remove_sponsor_segments": cats})

    if req.sections and ffmpeg:
        from yt_dlp.utils import download_range_func
        opts["download_ranges"] = download_range_func(None, parse_sections(req.sections))
        opts["force_keyframes_at_cuts"] = False  # avoid re-encoding (slow on iPhone)

    if audio:
        opts["format"] = audio_format(req.audio_format, ffmpeg)
        if ffmpeg:
            pq = "192" if req.audio_format == "mp3" else "0"
            pps.append({"key": "FFmpegExtractAudio", "preferredcodec": req.audio_format,
                        "preferredquality": pq})
    else:
        opts["format"] = video_format(req.compat, ffmpeg)
        fs = format_sort(req.quality, req.fps)
        if fs:
            opts["format_sort"] = fs
        if ffmpeg:
            opts["merge_output_format"] = "mp4"
            if req.subs:
                opts.update(writesubtitles=True, subtitleslangs=req.subs_langs,
                            subtitlesformat="srt/vtt/best")
                pps.append({"key": "FFmpegEmbedSubtitle", "already_have_subtitle": False})

    if ffmpeg:
        pps.append({"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": True})
        thumb_ok = audio and req.thumbnail and req.audio_format in ("m4a", "mp3", "flac", "opus", "best")
        if thumb_ok:
            opts["writethumbnail"] = True
            pps.append({"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"})
            pps.append({"key": "EmbedThumbnail", "already_have_thumbnail": False})
    return opts


# --------------------------------------------------------------------------
# Where each file is saved
# --------------------------------------------------------------------------

def classify(path: str, req: Request, vcodec: str | None = None) -> str:
    ext = path.rsplit(".", 1)[-1].lower()
    if ext in VIDEO_EXT:
        if vcodec and vcodec != "none" and not vcodec.lower().startswith(COMPAT_VCODEC):
            return "files"  # VP9/AV1 etc. cannot go into Photos
        return req.save_video
    if ext in IMAGE_EXT:
        return req.save_image
    if ext in AUDIO_EXT:
        return req.save_audio
    return "files"


# --------------------------------------------------------------------------
# Progress output
# --------------------------------------------------------------------------

class Progress:
    def __init__(self):
        self.last = 0.0

    def hook(self, d: dict) -> None:
        st = d.get("status")
        if st == "downloading":
            now = time.time()
            if now - self.last < 0.5:
                return
            self.last = now
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            done = d.get("downloaded_bytes") or 0
            pct = f"{done / total * 100:5.1f}%" if total else f"{done / 1e6:6.1f}MB"
            spd = d.get("speed")
            spd_s = f"{spd / 1e6:5.1f}MB/s" if spd else "   --   "
            eta = d.get("eta")
            eta_s = f"ETA {int(eta) // 60}:{int(eta) % 60:02d}" if eta is not None else ""
            name = os.path.basename(d.get("filename") or "")[:28]
            sys.stdout.write(f"\r⬇ {pct} {spd_s} {eta_s}  {name}   ")
            sys.stdout.flush()
        elif st == "finished":
            sys.stdout.write("\r✔ Downloaded" + " " * 44 + "\n")
            sys.stdout.flush()

    def pp_hook(self, d: dict) -> None:
        if d.get("status") == "started":
            names = {"Merger": "Merging", "FFmpegExtractAudio": "Extracting audio",
                     "EmbedThumbnail": "Embedding cover art", "ModifyChapters": "Removing sponsor segments",
                     "FFmpegMetadata": "Writing metadata", "FFmpegEmbedSubtitle": "Embedding subtitles"}
            label = names.get(d.get("postprocessor"))
            if label:
                print(f"⚙ {label}…")


# --------------------------------------------------------------------------
# Running
# --------------------------------------------------------------------------

class DownloadFailed(Exception):
    pass


def _collect_vcodecs(info: dict, out: dict) -> None:
    if not info:
        return
    for e in info.get("entries") or []:
        _collect_vcodecs(e, out)
    for rd in info.get("requested_downloads") or []:
        fp = rd.get("filepath") or rd.get("_filename")
        if fp:
            out[os.path.abspath(fp)] = rd.get("vcodec") or info.get("vcodec")


def ytdlp_download(req: Request, url: str, workdir: str, ffmpeg: bool,
                   site: str = "other") -> tuple[list[str], dict, str]:
    """Download one URL and return (files, {path: vcodec}, title)."""
    import yt_dlp

    opts = build_ytdlp_opts(req, workdir, ffmpeg, site, ffprobe=not req.sponsorblock or env.ffprobe_available())
    prog = Progress()
    files: list[str] = []
    opts["progress_hooks"] = [prog.hook]
    opts["postprocessor_hooks"] = [prog.pp_hook]
    opts["post_hooks"] = [lambda p: files.append(os.path.abspath(p))]
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except yt_dlp.utils.DownloadError as e:
        raise DownloadFailed(str(e)) from e
    if not info:
        raise DownloadFailed("could not get any information")
    codecs: dict = {}
    _collect_vcodecs(info, codecs)
    files = [f for f in dict.fromkeys(files) if os.path.exists(f)]
    return files, codecs, info.get("title") or ""


class _LogCapture:
    """gallery-dl reports errors through logging, not exceptions; capture warnings and above."""

    def __init__(self):
        import logging
        self.logging = logging
        self.lines: list[str] = []
        self.handler = logging.Handler(logging.WARNING)
        self.handler.emit = self._emit

    def _emit(self, record):
        try:
            msg = f"[{record.name}] {record.getMessage()}"
        except Exception:
            return
        self.lines.append(msg)
        print("⚠ " + msg[:200], file=sys.stderr)

    def __enter__(self):
        self.logging.getLogger().addHandler(self.handler)
        return self

    def __exit__(self, *exc):
        self.logging.getLogger().removeHandler(self.handler)


def gallery_config(req: Request, workdir: str, audio_only: bool = False) -> dict:
    """gallery-dl configuration (pure function), as {(path tuple): {key: value}}."""
    conf: dict = {
        (): {"base-directory": workdir},
        ("extractor",): {"base-directory": workdir, "directory": [], "skip": True},
    }
    ex = conf[("extractor",)]
    if req.items:
        ex["image-range"] = req.items
    ck = cookie_opts(req.cookies)
    if "cookiesfrombrowser" in ck:
        ex["cookies"] = ["safari"]
    elif "cookiefile" in ck:
        ex["cookies"] = ck["cookiefile"]
    for cat, values in sites.GALLERY_SITE_CONFIG.items():
        conf[("extractor", cat)] = dict(values)
    tk = conf[("extractor", "tiktok")]
    tk["audio"] = bool(req.tiktok_photo_audio or audio_only)
    if audio_only:
        tk["photos"] = False
        tk["videos"] = False
    return conf


def gallery_download(req: Request, url: str, workdir: str, audio_only: bool = False) -> tuple[list[str], str]:
    from gallery_dl import config as gconf, exception as gexc, job

    os.makedirs(workdir, exist_ok=True)
    before = set(_walk(workdir))
    gconf.clear()
    for path, values in gallery_config(req, workdir, audio_only).items():
        for k, v in values.items():
            gconf.set(path, k, v)
    print("⬇ Downloading with gallery-dl…")
    try:
        j = job.DownloadJob(url)
    except gexc.NoExtractorError as e:
        raise DownloadFailed(f"unsupported URL: {url}") from e
    with _LogCapture() as log:
        try:
            status = j.run()
        except Exception as e:  # auth errors etc. sometimes arrive as exceptions
            raise DownloadFailed(f"{type(e).__name__}: {e}") from e
    files = [p for p in _walk(workdir) if p not in before and not p.endswith(".part")]
    if not files:
        detail = "\n".join(log.lines[-3:])
        raise DownloadFailed(f"no images or videos found (gallery-dl status={status})"
                             + (f"\n{detail}" if detail else ""))
    print(f"✔ {len(files)} files")
    title = ""
    try:
        kw = getattr(j, "kwdict", None) or {}
        title = kw.get("title") or kw.get("description") or ""
    except Exception:
        pass
    return sorted(files), str(title)[:60]


def _walk(d: str) -> list[str]:
    out = []
    for root, dirs, names in os.walk(d):
        dirs[:] = [x for x in dirs if not x.startswith(".")]
        out += [os.path.abspath(os.path.join(root, n)) for n in names if not n.startswith(".")]
    return out


def prepare_workdir(req: Request) -> str:
    """Keep the work folder of the same request (for resuming) and delete the others."""
    root = env.work_root()
    os.makedirs(root, exist_ok=True)
    rid = req.request_id()
    for name in os.listdir(root):
        if name != rid:
            shutil.rmtree(os.path.join(root, name), ignore_errors=True)
    wd = os.path.join(root, rid)
    os.makedirs(wd, exist_ok=True)
    return wd


def reset_outbox() -> str:
    ob = env.outbox_dir()
    shutil.rmtree(ob, ignore_errors=True)
    os.makedirs(ob, exist_ok=True)
    return ob


def unique_path(d: str, name: str) -> str:
    base, ext = os.path.splitext(name)
    p, i = os.path.join(d, name), 2
    while os.path.exists(p):
        p = os.path.join(d, f"{base} ({i}){ext}")
        i += 1
    return p


def zip_files(files: list[str], dest_dir: str, title: str) -> str:
    import zipfile
    safe = re.sub(r'[\\/:*?"<>|]+', "_", title or "download").strip() or "download"
    path = unique_path(dest_dir, safe[:80] + ".zip")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:  # video / images do not compress
        for f in files:
            z.write(f, os.path.basename(f))
    return path


def _run_engine(req: Request, r: "sites.Route", eng: str, sub: str, ffmpeg: bool, on_retryable):
    from . import alt
    a = req.alt or {}
    try:
        if eng == sites.YTDLP:
            files, codecs, title = _ytdlp_with_retry(req, r.url, sub, ffmpeg, on_retryable, r.site)
        elif eng == sites.GALLERY:
            files, title = gallery_download(req, r.url, sub, audio_only=req.mode == "audio")
            codecs = {}
        elif eng == sites.PYTUBE:
            files, codecs, title = alt.pytube_download(req, r.url, sub, ffmpeg, a.get("pytubefix_clients"))
        elif eng == sites.INSTALOADER:
            files, codecs, title = alt.instaloader_download(req, r.url, sub, ffmpeg)
        elif eng == sites.TIKWM:
            files, codecs, title = alt.tikwm_download(req, r.url, sub, ffmpeg, a.get("tikwm_api", ""))
        elif eng == sites.DIRECT:
            files, codecs, title = alt.direct_download(req, r.url, sub, ffmpeg)
        elif eng == sites.COBALT:
            files, codecs, title = alt.cobalt_download(req, r.url, sub, ffmpeg, a.get("cobalt_url", ""),
                                                       a.get("cobalt_api_key", ""))
        else:
            raise DownloadFailed(f"unknown engine: {eng}")
    except alt.AltFailed as e:
        raise DownloadFailed(str(e)) from e
    except DownloadFailed:
        raise
    except Exception as e:  # unexpected errors in alternative engines also count as a failure
        if eng in (sites.YTDLP, sites.GALLERY):
            raise
        raise DownloadFailed(f"{sites.ENGINE_LABELS[eng]}: {type(e).__name__}: {e}") from e
    return [(f, classify(f, req, codecs.get(f))) for f in files], title


KIND_LABELS = {"video": "video", "images": "images", "mixed": "post", "profile": "account",
               "direct": "direct link"}


def download_one(req: Request, r: "sites.Route", workdir: str, ffmpeg: bool, on_retryable=None):
    """Try the engines for one URL in order. Returns (results, title)."""
    if req.mode == "auto" and looks_like_image(r.url) and not req.engine:
        engines = [sites.GALLERY] + sites.alternates(req.mode, r, req.alt)
    else:
        engines = sites.plan(req.mode, r, req.alt, req.engine)
    if r.site != "other" or len(engines) > 1:
        print(f"ℹ {r.label} ({KIND_LABELS.get(r.kind, 'unknown')})"
              f" -> {' -> '.join(sites.ENGINE_LABELS.get(e, e) for e in engines)}")
    failures: list[tuple[str, str]] = []
    skip_gallery = False
    for i, eng in enumerate(engines):
        if eng == sites.GALLERY and skip_gallery:
            continue
        try:
            return _run_engine(req, r, eng, os.path.join(workdir, eng), ffmpeg, on_retryable)
        except DownloadFailed as e:
            failures.append((eng, str(e)))
            # On unknown sites, only hand over to gallery-dl for "no video here" type errors
            if r.site == "other" and eng == sites.YTDLP and not FALLBACK_TO_GALLERY.search(str(e)):
                skip_gallery = True
            rest = [x for x in engines[i + 1:] if not (x == sites.GALLERY and skip_gallery)]
            if rest:
                print(f"ℹ {sites.ENGINE_LABELS.get(eng, eng)} failed; trying "
                      f"{sites.ENGINE_LABELS.get(rest[0], rest[0])}")
    assert failures
    raise DownloadFailed(combine_failures(r, failures, bool(cookie_opts(req.cookies))))


def combine_failures(r: "sites.Route", failures: list[tuple[str, str]], logged_in: bool) -> str:
    """Merge the failures of every engine, with the first (primary) engine's error first."""
    if len(failures) == 1:
        msg = failures[0][1]
    else:
        msg = "\n".join(f"[{sites.ENGINE_LABELS.get(e, e)}] {_short_error(m)[:160]}" for e, m in failures)
    # Decide on the login hint from the primary engine (a 403 from a fallback is not a login problem)
    hint = sites.login_hint(r, failures[0][1], logged_in)
    return msg + (f"\n\n💡 {hint}" if hint else "")


def run(req: Request, *, ffmpeg: bool, on_retryable=None, resolver=None, keep_outbox: bool = False) -> dict:
    """Run a request and return {files: [(path, save)], title, errors}.

    on_retryable: called when yt-dlp fails; if it returns True (e.g. after upgrading the
                  dependencies) yt-dlp is retried once.
    """
    workdir = prepare_workdir(req)
    results: list[tuple[str, str]] = []
    errors: list[str] = []
    titles: list[str] = []

    for n, url in enumerate(req.urls):
        url = url if req.playlist else strip_playlist(url)
        print(f"\n▶ {url}")
        r = sites.route(url, resolver=resolver or sites.resolve)
        if r.url != url:
            print(f"  → {r.url}")
        try:
            got, title = download_one(req, r, os.path.join(workdir, f"{n:02d}"), ffmpeg, on_retryable)
            results += got
            titles.append(title)
        except DownloadFailed as e:
            print(f"\n✖ Failed: {e}", file=sys.stderr)
            errors.append(f"{url}\n{_short_error(str(e))}")

    if not results:
        return {"files": [], "title": "", "errors": errors, "workdir": workdir}

    outbox = env.outbox_dir() if keep_outbox else reset_outbox()
    os.makedirs(outbox, exist_ok=True)
    final: list[tuple[str, str]] = []
    for path, save in results:
        dst = unique_path(outbox, os.path.basename(path))
        shutil.move(path, dst)
        final.append((dst, save))

    title = titles[0] if len(titles) == 1 else f"{len(titles)} items"
    limit = req.zip_over if req.playlist else req.image_zip_over
    if limit and len(final) > limit:
        z = zip_files([p for p, _ in final], outbox, title)
        for p, _ in final:
            os.remove(p)
        final = [(z, "files")]

    shutil.rmtree(workdir, ignore_errors=True)
    return {"files": final, "title": title, "errors": errors, "workdir": None}


def _ytdlp_with_retry(req, url, workdir, ffmpeg, on_retryable, site="other"):
    try:
        return ytdlp_download(req, url, workdir, ffmpeg, site)
    except DownloadFailed as e:
        msg = str(e)
        if on_retryable and not NON_RETRYABLE.search(msg) and on_retryable(msg):
            print("↻ Retrying after the upgrade")
            return ytdlp_download(req, url, workdir, ffmpeg, site)
        raise


def _short_error(msg: str) -> str:
    msg = msg.replace("ERROR: ", "").strip()
    head, sep, hint = msg.partition("\n\n💡 ")
    head = re.sub(r"\s*See\s+https?://\S+.*", "", head, flags=re.S)  # drop yt-dlp's long help text
    return head[:600] + (sep + hint if sep else "")


def info(url: str, playlist: bool = False, cookies: str = "auto") -> str:
    import yt_dlp
    opts = {"quiet": True, "noplaylist": not playlist, "skip_download": True,
            "extract_flat": "in_playlist" if playlist else False}
    opts.update(cookie_opts(cookies))
    with yt_dlp.YoutubeDL(opts) as ydl:
        i = ydl.extract_info(url, download=False)
    lines = [f"Title: {i.get('title')}",
             f"Uploader: {i.get('uploader') or i.get('channel') or '-'}"]
    if i.get("duration"):
        d = int(i["duration"])
        lines.append(f"Length: {d // 3600}:{d % 3600 // 60:02d}:{d % 60:02d}" if d >= 3600
                     else f"Length: {d // 60}:{d % 60:02d}")
    if i.get("entries") is not None:
        lines.append(f"Items: {len(list(i['entries']))}")
    heights = sorted({f.get("height") for f in i.get("formats") or [] if f.get("height")}, reverse=True)
    if heights:
        lines.append("Qualities: " + ", ".join(f"{h}p" for h in heights[:8]))
    lines.append(f"Site: {i.get('extractor_key')}  ID: {i.get('id')}")
    return "\n".join(lines)
