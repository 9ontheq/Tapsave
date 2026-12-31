"""Translations

The English text in the code is the key. tr() looks a text up line by line in the catalog of the current
language; a line that is not in the catalog stays in English (messages from yt-dlp and the like).

Catalog keys may contain {} for a part that changes ("Unsubscribed from {}"), or {t} for a part that is
translated too ("Saving {t}"). The translation uses the parts in the same order, or {0}, {1} ... for
another order.

Languages: English (the code) and Japanese (catalog_ja.py). The shortcut is built once per language
(shortcuts/build_shortcut.py), and it passes --lang to the program.
"""

from __future__ import annotations

import os
import re

LANGS = ("en", "ja")
LANG = "en"
# One shortcut per language; its name is how a-Shell calls it back, and the release file name
SHORTCUT_NAMES = {"en": "Tapsave", "ja": "Tapsave-ja"}

_compiled: dict[str, tuple[dict, list]] = {}


def catalog(lang: str) -> dict[str, str]:
    if lang == "ja":
        from .catalog_ja import JA
        return JA
    return {}


def _tables(lang: str) -> tuple[dict, list]:
    if lang not in _compiled:
        exact, templates = {}, []
        for k, v in catalog(lang).items():
            if "{}" in k or "{t}" in k:
                bits = re.split(r"(\{t?\})", k)
                rx = re.compile("^" + "".join("(.+?)" if b in ("{}", "{t}") else re.escape(b) for b in bits)
                                + "$", re.S)
                marks = [b == "{t}" for b in bits if b in ("{}", "{t}")]
                templates.append((len(k), rx, v, marks))
            else:
                exact[k] = v
        templates.sort(key=lambda t: -t[0])  # the most specific template first
        _compiled[lang] = (exact, [(rx, v, marks) for _, rx, v, marks in templates])
    return _compiled[lang]


def set_lang(lang: str | None) -> str:
    global LANG
    LANG = lang if lang in LANGS else "en"
    return LANG


def detect(cfg_lang: str | None = None) -> str:
    """--lang (given by the shortcut) wins; then the lang setting; then the LANG environment variable."""
    if cfg_lang in LANGS:
        return cfg_lang
    env = os.environ.get("LC_ALL") or os.environ.get("LANG") or ""
    return "ja" if env.lower().startswith("ja") else "en"


def tr_line(text: str, lang: str | None = None) -> str | None:
    """The translation of one line, or None when the catalog does not have it."""
    exact, templates = _tables(lang or LANG)
    if text in exact:
        return exact[text]
    for rx, v, marks in templates:
        m = rx.match(text)
        if m:
            args = [tr(g, lang) if t else g for g, t in zip(m.groups(), marks)]
            return v.format(*args)
    return None


def tr(text, lang: str | None = None):
    """Translate a text. Lines are translated one by one, keeping their indentation."""
    lang = lang or LANG
    if lang == "en" or not isinstance(text, str) or not text:
        return text
    t = tr_line(text, lang)
    if t is not None:
        return t
    if "\n" not in text:
        lead = text[:len(text) - len(text.lstrip())]
        core = text.strip()
        if core and core != text:
            t = tr_line(core, lang)
            if t is not None:
                return lead + t + text[len(lead) + len(core):]
        return text
    return "\n".join(tr(line, lang) for line in text.split("\n"))


def shortcut_url(sc: dict, lang: str | None = None) -> str:
    """Where the shortcut of a language is downloaded (update.json: shortcut.url, shortcut.url_<lang>).

    Without url_<lang>, a link to a release file is changed to that language's file."""
    lang = lang or LANG
    url = sc.get("url", "")
    if lang == "en" or not url:
        return url
    if sc.get(f"url_{lang}"):
        return sc[f"url_{lang}"]
    en = "/" + SHORTCUT_NAMES["en"] + ".shortcut"
    if url.endswith(en):
        return url[:-len(en)] + "/" + SHORTCUT_NAMES[lang] + ".shortcut"
    # an iCloud link of the English shortcut: send users to the latest release's file instead
    from . import DEFAULT_REPO
    return f"https://github.com/{DEFAULT_REPO}/releases/latest/download/{SHORTCUT_NAMES[lang]}.shortcut"


_ = tr
