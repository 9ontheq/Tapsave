"""Link tools: shorten, expand and clean URLs

- shorten: free shorteners that need no API key, tried in order (is.gd -> da.gd -> v.gd -> ulvis.net).
           TinyURL is not used: links from its free API now open a "deprecated" preview page.
           Tracking parameters are removed first (configurable), so short links do not carry them.
- expand:  follow a short link's redirects and show every hop and the final URL (without opening it).
- clean:   remove tracking parameters (utm_*, fbclid, si, igsh ...) and shorten Amazon product URLs.

The resulting link is put in the result's "clipboard" field; the shortcut copies it.
"""

from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request

from . import sites

USER_AGENT = "tapsave"

# name -> (label, request URL template). Each returns the short URL as plain text.
SERVICES = {
    "isgd": ("is.gd", "https://is.gd/create.php?format=simple&url={url}"),
    "dagd": ("da.gd", "https://da.gd/s?url={url}"),
    "vgd": ("v.gd", "https://v.gd/create.php?format=simple&url={url}"),
    "ulvis": ("ulvis.net", "https://ulvis.net/api.php?url={url}"),
}
DEFAULT_SERVICES = ["isgd", "dagd", "vgd", "ulvis"]

# Tracking parameters removed from every site
GENERIC_TRACKING = re.compile(
    r"^(utm_[a-z_]+|fbclid|gclid|gclsrc|dclid|gbraid|wbraid|msclkid|yclid|twclid|ttclid|li_fat_id|"
    r"mc_[ce]id|_hsenc|_hsmi|mkt_tok|oly_[a-z_]+|vero_[a-z_]+|rb_clickid|s_cid|igsh|igshid|"
    r"ref_src|ref_url|spm|scm|share_source|share_medium|from_share|xmt|_branch_match_id)$",
    re.IGNORECASE)
# Extra parameters per host (host suffix -> parameter names)
SITE_TRACKING = {
    "youtube.com": {"si", "feature", "pp", "embeds_referring_euri", "source_ve_path"},
    "youtu.be": {"si", "feature"},
    "spotify.com": {"si", "context", "nd"},
    "music.apple.com": {"uo", "app", "ls"},
    "x.com": {"s", "t"},
    "twitter.com": {"s", "t"},
    "tiktok.com": {"is_from_webapp", "sender_device", "web_id", "_r", "_t", "u_code", "preview_pb",
                   "share_app_id", "share_item_id", "source", "lang", "is_copy_url", "checksum", "tt_from",
                   "share_link_id", "timestamp", "user_id", "sec_uid", "social_share_type", "sec_user_id"},
    "instagram.com": {"img_index"},
    "reddit.com": {"share_id", "utm_name", "rdt"},
    "facebook.com": {"mibextid", "rdid", "sfnsn", "__tn__", "__cft__[0]"},
    "amazon.co.jp": {"ref", "ref_", "pd_rd_w", "pd_rd_wg", "pd_rd_r", "pd_rd_i", "pf_rd_p", "pf_rd_r",
                     "content-id", "psc", "th", "linkCode", "tag", "camp", "creative", "qid", "sr", "keywords",
                     "crid", "sprefix", "dib", "dib_tag"},
}
SITE_TRACKING["amazon.com"] = SITE_TRACKING["amazon.co.jp"]

_AMAZON_ASIN = re.compile(r"/(?:dp|gp/product|gp/aw/d|exec/obidos/ASIN)/([A-Z0-9]{10})(?:[/?]|$)")


class LinkError(Exception):
    pass


def _host_rules(host: str) -> set[str]:
    host = host.lower().split(":")[0]
    out: set[str] = set()
    for suffix, names in SITE_TRACKING.items():
        if host == suffix or host.endswith("." + suffix):
            out |= names
    return out


def clean(url: str) -> str:
    """Remove tracking parameters; Amazon product pages become /dp/ASIN."""
    p = urllib.parse.urlsplit(url.strip())
    if p.scheme not in ("http", "https"):
        return url
    host = p.netloc.lower()
    if re.search(r"(^|\.)amazon\.(co\.jp|com|co\.uk|de|fr|it|es|ca|com\.au|in)$", host.split(":")[0]):
        m = _AMAZON_ASIN.search(p.path)
        if m:
            return urllib.parse.urlunsplit((p.scheme, p.netloc, f"/dp/{m.group(1)}", "", ""))
    extra = _host_rules(host)
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)
         if not GENERIC_TRACKING.match(k) and k not in extra]
    # Fragments used only for tracking (e.g. #:~:text= is kept; #ref=... style is dropped)
    frag = "" if re.match(r"^(ref|utm_|xtor)", p.fragment or "") else p.fragment
    return urllib.parse.urlunsplit(p._replace(query=urllib.parse.urlencode(q, doseq=True), fragment=frag))


def _open(req, timeout: float, opener):
    if opener:
        return opener(req)
    import ssl
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        ctx = ssl.create_default_context()
    return urllib.request.urlopen(req, timeout=timeout, context=ctx)


def _valid_short(text: str) -> bool:
    return bool(re.fullmatch(r"https?://[^\s/]+/\S+", text)) and len(text) < 80


def shorten(url: str, services: list[str] | None = None, opener=None, timeout: float = 10) -> tuple[str, str]:
    """Return (short URL, service label). Tries the services in order."""
    if not re.match(r"https?://", url):
        raise LinkError(f"not a web URL: {url}")
    errors = []
    for name in services or DEFAULT_SERVICES:
        if name not in SERVICES:
            errors.append(f"{name}: unknown service")
            continue
        label, tmpl = SERVICES[name]
        req = urllib.request.Request(tmpl.format(url=urllib.parse.quote(url, safe="")),
                                     headers={"User-Agent": USER_AGENT})
        try:
            with _open(req, timeout, opener) as r:
                text = r.read(2048).decode("utf-8", "replace").strip()
        except urllib.error.HTTPError as e:
            errors.append(f"{label}: HTTP {e.code}")
            continue
        except Exception as e:
            errors.append(f"{label}: {type(e).__name__}")
            continue
        if _valid_short(text):
            return text, label
        errors.append(f"{label}: {text[:80] or 'empty response'}")
    raise LinkError("every shortener failed: " + "; ".join(errors))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


def expand(url: str, max_hops: int = 10, timeout: float = 10, opener=None) -> list[str]:
    """Follow redirects without downloading the page. Returns [url, hop1, ..., final]."""
    if opener is None:
        no_redirect = urllib.request.build_opener(_NoRedirect)

        def opener(req):  # noqa: F811
            return no_redirect.open(req, timeout=timeout)
    chain = [url]
    cur = url
    for _ in range(max_hops):
        req = urllib.request.Request(cur, headers={"User-Agent": sites.MOBILE_UA, "Accept": "text/html,*/*"})
        try:
            with opener(req):
                return chain  # 2xx: final destination
        except urllib.error.HTTPError as e:
            loc = e.headers.get("Location") if 300 <= e.code < 400 else None
            if not loc:
                return chain
            cur = urllib.parse.urljoin(cur, loc)
            if cur in chain:
                return chain  # redirect loop
            chain.append(cur)
        except Exception as e:
            if len(chain) == 1:
                raise LinkError(f"could not open {url}: {type(e).__name__}: {e}") from e
            return chain
    return chain
