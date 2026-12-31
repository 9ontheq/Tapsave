"""Per-site routing (TikTok / Instagram / X ...)

Decide the site and post type from the URL, and the order in which engines are tried.
- TikTok photo posts (slideshows) and Instagram carousels/stories -> gallery-dl first
- TikTok videos and Instagram reels -> yt-dlp first (then gallery-dl)
- Short links such as vm.tiktok.com or instagram.com/share/ are resolved first
- After those, alternative engines (pytubefix / instaloader / tikwm / direct / cobalt) are appended
"""

from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

YTDLP, GALLERY = "ytdlp", "gallery"
PYTUBE, INSTALOADER, TIKWM, DIRECT, COBALT = "pytubefix", "instaloader", "tikwm", "direct", "cobalt"
ENGINE_LABELS = {YTDLP: "yt-dlp", GALLERY: "gallery-dl", PYTUBE: "pytubefix", INSTALOADER: "instaloader",
                 TIKWM: "tikwm", DIRECT: "direct", COBALT: "cobalt"}
ENGINES = tuple(ENGINE_LABELS)

# Direct media links (handled by yt-dlp's generic extractor, or plain HTTP / ffmpeg)
DIRECT_EXT = {"mp4", "m4v", "mov", "webm", "mkv", "m3u8", "mp3", "m4a", "aac", "flac", "wav", "ogg", "opus"}

MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")

LOGIN_URLS = {
    "instagram": "https://www.instagram.com/accounts/login/",
    "tiktok": "https://www.tiktok.com/login",
    "x": "https://x.com/i/flow/login",
    "facebook": "https://www.facebook.com/login",
    "youtube": "https://accounts.google.com/ServiceLogin?service=youtube",
    "pinterest": "https://www.pinterest.com/login/",
    "reddit": "https://www.reddit.com/login/",
}
SITE_LABELS = {"instagram": "Instagram", "tiktok": "TikTok", "x": "X (Twitter)", "facebook": "Facebook",
               "youtube": "YouTube", "pinterest": "Pinterest", "reddit": "Reddit", "bluesky": "Bluesky",
               "other": "other"}

# Social sites: even with "Save video", image posts are saved as images
SNS = {"tiktok", "instagram", "x", "facebook", "pinterest", "reddit", "bluesky"}

LOGIN_REQUIRED = re.compile(
    r"log ?in|sign ?in|cookies|empty media response|AuthRequired|Authoriz|HTTP Error 40[13]|"
    r"rate.?limit|Requested content is not available|private|age.?restrict|not available in your",
    re.IGNORECASE)


@dataclass
class Route:
    url: str
    site: str = "other"
    kind: str = "unknown"            # video | images | mixed | profile | direct | unknown
    engines: list[str] = field(default_factory=lambda: [YTDLP, GALLERY])

    @property
    def label(self) -> str:
        return SITE_LABELS.get(self.site, self.site)


def site_of(host: str) -> str:
    host = host.lower().split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    table = [
        (("tiktok.com", "tiktokv.com"), "tiktok"),
        (("instagram.com", "instagr.am"), "instagram"),
        (("x.com", "twitter.com", "mobile.twitter.com", "fxtwitter.com", "vxtwitter.com"), "x"),
        (("youtube.com", "youtu.be", "m.youtube.com", "music.youtube.com"), "youtube"),
        (("facebook.com", "fb.watch", "m.facebook.com"), "facebook"),
        (("pinterest.com", "pin.it", "pinterest.jp"), "pinterest"),
        (("reddit.com", "redd.it", "old.reddit.com"), "reddit"),
        (("bsky.app",), "bluesky"),
    ]
    for hosts, name in table:
        if any(host == h or host.endswith("." + h) for h in hosts):
            return name
    return "other"


def is_short_link(url: str) -> bool:
    p = urllib.parse.urlsplit(url)
    host = p.netloc.lower()
    return (host in ("vm.tiktok.com", "vt.tiktok.com", "pin.it", "t.co", "fb.watch", "redd.it")
            or (host.endswith("tiktok.com") and p.path.startswith("/t/"))
            or (host.endswith("instagram.com") and p.path.startswith("/share/"))
            or (host.endswith("reddit.com") and "/s/" in p.path))


def is_direct_media(url: str) -> bool:
    last = urllib.parse.urlsplit(url).path.lower().rsplit("/", 1)[-1]
    return "." in last and last.rsplit(".", 1)[-1] in DIRECT_EXT


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


def resolve(url: str, max_hops: int = 5, timeout: float = 8) -> str:
    """Return where a short link redirects to. Returns the original URL on failure."""
    opener = urllib.request.build_opener(_NoRedirect)
    cur = url
    for _ in range(max_hops):
        req = urllib.request.Request(cur, headers={
            "User-Agent": MOBILE_UA, "Accept": "text/html,*/*",
            "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "none"})
        try:
            with opener.open(req, timeout=timeout):
                return cur  # 200: no more redirects
        except urllib.error.HTTPError as e:
            loc = e.headers.get("Location") if 300 <= e.code < 400 else None
            if not loc:
                return cur
            nxt = urllib.parse.urljoin(cur, loc)
            if "/accounts/login" in nxt or "/login" in urllib.parse.urlsplit(nxt).path:
                return cur  # never follow a redirect to a login page (leave it to gallery-dl)
            cur = nxt
            if not is_short_link(cur):
                return cur
        except Exception:
            return cur
    return cur


def clean_url(url: str) -> str:
    """Remove tracking parameters added to share links (igsh, is_from_webapp ...)."""
    p = urllib.parse.urlsplit(url)
    site = site_of(p.netloc)
    drop = {"instagram": {"igsh", "igshid", "utm_source", "utm_medium", "img_index"},
            "tiktok": {"is_from_webapp", "sender_device", "web_id", "_r", "_t", "u_code",
                       "preview_pb", "share_app_id", "share_item_id", "source", "utm_source",
                       "utm_medium", "utm_campaign", "lang"},
            "x": {"s", "t", "ref_src"}}.get(site)
    if not drop or not p.query:
        return url
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True) if k not in drop]
    return urllib.parse.urlunsplit(p._replace(query=urllib.parse.urlencode(q)))


def instagram_shortcode(url: str) -> str | None:
    m = re.search(r"instagram\.com/(?:[^/?#]+/)?(?:p|reels?|tv)/([\w-]+)", url)
    return m.group(1) if m else None


def route(url: str, *, resolve_short: bool = True, resolver=resolve) -> Route:
    if resolve_short and is_short_link(url):
        url = resolver(url)
    url = clean_url(url)
    p = urllib.parse.urlsplit(url)
    site, path = site_of(p.netloc), p.path
    r = Route(url=url, site=site)

    if site == "tiktok":
        if "/photo/" in path:
            r.kind, r.engines = "images", [GALLERY]
        elif "/video/" in path or is_short_link(url):
            r.kind, r.engines = "video", [YTDLP, GALLERY]
        elif re.match(r"^/@[\w.-]+/?$", path):
            r.kind, r.engines = "profile", [GALLERY, YTDLP]
    elif site == "instagram":
        if re.match(r"^/(stories|s)/", path) or "/highlights/" in path:
            r.kind, r.engines = "mixed", [GALLERY]
        elif re.match(r"^/(?:[^/]+/)?(reels?|tv)/", path):
            r.kind, r.engines = "video", [YTDLP, GALLERY]
        elif re.match(r"^/(?:[^/]+/)?p/", path):
            r.kind, r.engines = "mixed", [GALLERY, YTDLP]   # carousel (images + videos)
        elif path.startswith("/share/"):
            r.kind, r.engines = "mixed", [GALLERY]          # share link that could not be resolved
        else:
            r.kind, r.engines = "profile", [GALLERY]
    elif site == "x":
        r.kind, r.engines = "mixed", [YTDLP, GALLERY]
    elif site == "youtube":
        r.kind, r.engines = "video", [YTDLP]
    elif site in ("pinterest", "reddit", "bluesky", "facebook"):
        r.kind, r.engines = "mixed", [YTDLP, GALLERY]
    elif is_direct_media(url):
        r.kind, r.engines = "direct", [YTDLP]
    return r


def engines_for(mode: str, r: Route) -> list[str]:
    """Primary engines for the user's chosen mode and the site."""
    if mode == "gallery":
        return [GALLERY]
    if mode == "auto":
        return r.engines
    if mode == "video":
        return r.engines if r.site in SNS else [YTDLP]
    if mode == "audio":
        return [GALLERY] if r.site == "tiktok" and r.kind == "images" else [YTDLP]
    return [YTDLP]


def _importable(module: str) -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def alternates(mode: str, r: Route, alt: dict | None) -> list[str]:
    """Alternative engines tried after the primary ones (in this order)."""
    alt = alt or {}
    if not alt.get("enabled", True) or mode == "gallery":
        return []
    out = []
    if r.site == "youtube" and r.kind != "profile" and alt.get("pytubefix", True) and _importable("pytubefix"):
        out.append(PYTUBE)
    if r.site == "instagram" and instagram_shortcode(r.url) and alt.get("instaloader", True):
        out.append(INSTALOADER)
    if r.site == "tiktok" and r.kind in ("video", "images") and alt.get("tikwm", True):
        out.append(TIKWM)
    if r.kind == "direct" and alt.get("direct", True):
        out.append(DIRECT)
    if alt.get("cobalt_url"):
        out.append(COBALT)
    return out


def plan(mode: str, r: Route, alt: dict | None = None, forced: str = "") -> list[str]:
    """The full order of engines to try. A forced engine is used on its own."""
    if forced:
        return [forced]
    primary = engines_for(mode, r)
    return primary + [e for e in alternates(mode, r, alt) if e not in primary]


# Sites that rarely work without logging in (always suggest logging in after a failure)
LOGIN_USUALLY_NEEDED = {"instagram", "x"}  # X: videos work without login, many image posts do not


def login_hint(r: Route, error: str, logged_in: bool = True) -> str:
    if r.site not in LOGIN_URLS:
        return ""
    if not LOGIN_REQUIRED.search(error or "") and (logged_in or r.site not in LOGIN_USUALLY_NEEDED):
        return ""
    return (f"{r.label} may require you to log in. Use \"More -> Log in\" in the shortcut to "
            f"log in to {r.label}, then try again.")


# gallery-dl per-site settings (readable file names)
GALLERY_SITE_CONFIG = {
    "instagram": {"filename": "{username}_{post_shortcode}{num:?_//}.{extension}", "videos": True},
    "tiktok": {"filename": "{user}_{id}{num:?_//>02}.{extension}", "videos": True, "photos": True},
    "twitter": {"filename": "{author[name]}_{tweet_id}{num:?_//}.{extension}"},
}

# yt-dlp file names for social sites: captions become very long titles, so use "user_ID".
# The field that holds the user name differs per site.
_SNS_OUTTMPL = {
    "tiktok": "%(uploader,channel|tiktok)s_%(id)s.%(ext)s",
    "instagram": "%(channel,uploader|instagram)s_%(id)s.%(ext)s",
    "x": "%(uploader_id,uploader|x)s_%(id)s.%(ext)s",
}
DEFAULT_SNS_OUTTMPL = "%(uploader_id,uploader,channel|unknown)s_%(id)s.%(ext)s"


def outtmpl_for(site: str) -> str | None:
    if site not in SNS:
        return None
    return _SNS_OUTTMPL.get(site, DEFAULT_SNS_OUTTMPL)
