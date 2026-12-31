"""Configuration: built-in defaults + tapsave-data/config.json (editable from the Files app)"""

from __future__ import annotations

import copy

from . import DEFAULT_BRANCH, DEFAULT_REPO, env

DEFAULTS: dict = {
    # Name of the shortcut that receives results (the shortcut also passes --shortcut)
    "shortcut_name": "Tapsave",
    "video": {
        "quality": "1080",        # maximum height, or "best"
        "fps": 0,                 # 0 = no preference, 30, 60
        "compat": True,           # prefer H.264/HEVC + AAC, which the Photos app can play
        "subs": False,            # embed subtitles (subs_langs)
        "subs_langs": ["ja", "en"],
        "sponsorblock": False,    # cut sponsor segments (YouTube)
        "save": "photos",         # photos | files | share
    },
    "audio": {
        "format": "m4a",          # m4a | mp3 | opus | flac | wav | best
        "thumbnail": True,        # embed cover art
        "save": "files",
    },
    "image": {
        "save": "photos",
        "zip_over": 60,           # zip image posts with more files than this (kept high for Photos)
    },
    "sns": {
        "tiktok_photo_audio": False,  # also save the background music of TikTok photo posts
    },
    # Alternative engines, tried in order when yt-dlp / gallery-dl fail
    "alt": {
        "enabled": True,          # false = never use alternative engines automatically
        "pytubefix": True,        # YouTube: retry with pytubefix
        "pytubefix_clients": ["ANDROID_VR", "IOS", "WEB"],
        "instaloader": True,      # Instagram posts/reels: retry with instaloader
        "tikwm": True,            # TikTok: retry via the tikwm.com API (sends the URL to tikwm.com)
        "tikwm_api": "https://www.tikwm.com/api/",
        "direct": True,           # direct media links (.mp4/.m3u8/.mp3 ...): plain HTTP / ffmpeg
        "cobalt_url": "",         # URL of a cobalt API instance, e.g. https://cobalt.example.com
        "cobalt_api_key": "",     # API key, if the instance requires one
    },
    # Link tools (short / expand / clean)
    "links": {
        "services": ["isgd", "dagd", "vgd", "ulvis"],  # shorteners, tried in this order
        "clean_before_shorten": True,  # remove tracking parameters before shortening
    },
    # Subscriptions (tapsave sub / sync)
    "subs": {
        "latest": 3,              # watch the newest N items of each channel / playlist
    },
    "playlist": {
        "zip_over": 15,           # zip playlists with more files than this (0 = never)
    },
    "sponsorblock_categories": ["sponsor", "selfpromo", "interaction", "intro", "outro"],
    "lang": "",                   # en | ja (empty: the language the shortcut asks for, or LANG)
    "cookies": "auto",            # auto | safari | none | path to cookies.txt
    "keep_copy": False,           # also keep a copy in tapsave-data/library
    "big_file_mb": 800,           # bigger files stay in Files > a-Shell > Tapsave (iOS 27.2 Get File limit)
    "return_on_error": True,      # return to the shortcut and show the error when something fails
    "update": {
        "repo": DEFAULT_REPO,
        "branch": DEFAULT_BRANCH,
        "check_hours": 24,        # how often to check for a new Tapsave version (0 = never)
        "auto_apply": True,       # apply new versions automatically
        "deps_hours": 72,         # how often to upgrade yt-dlp etc. (0 = never)
        "retry_after_deps_update": True,  # on failure, upgrade yt-dlp and retry once
    },
}


def config_path() -> str:
    return env.data_path("config.json")


def deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load() -> dict:
    return deep_merge(DEFAULTS, env.load_json(config_path()))


def parse_value(text: str):
    low = text.lower()
    if low in ("true", "on", "yes"):
        return True
    if low in ("false", "off", "no"):
        return False
    if text.lstrip("-").isdigit() and not (len(text) > 1 and text.startswith("0")):
        return int(text)
    if "," in text:
        return [s.strip() for s in text.split(",") if s.strip()]
    return text


def set_value(key: str, value: str) -> dict:
    """Change one setting by dotted key, e.g. `video.quality 720`."""
    user = env.load_json(config_path())
    node = user
    parts = key.split(".")
    ref = DEFAULTS
    for p in parts[:-1]:
        node = node.setdefault(p, {})
        ref = ref.get(p, {}) if isinstance(ref, dict) else {}
    if parts[-1] not in ref:
        raise KeyError(key)
    v = parse_value(value)
    # Keep string settings as strings (e.g. video.quality "720")
    if isinstance(ref[parts[-1]], str) and not isinstance(v, str):
        v = value
    node[parts[-1]] = v
    env.save_json(config_path(), user)
    return load()
