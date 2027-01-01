#!/usr/bin/env python3
"""Generate the Tapsave shortcut

    python3 shortcuts/build_shortcut.py            write src/Tapsave.plist
    python3 shortcuts/build_shortcut.py --check    fail if src/Tapsave.plist is out of date

src/Tapsave.plist is the shortcut's source, kept in the repository. To install it, rename it to
Tapsave.shortcut and sign it (see "Build the shortcut" in the README).

How the generated shortcut works:
  1. If the input is "tapsave-result:...", it is a result from a-Shell: save the files and stop
  2. If the input is "tapsave-sync" (from an automation), sync the subscriptions
  3. Otherwise pick an action from the menu, then run tapsave.py in a-Shell (which comes back to step 1).
     If Tapsave is not installed yet, the same command runs bootstrap.py instead.
"""

from __future__ import annotations

import argparse
import os
import plistlib
import sys
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from tapsave import DEFAULT_BRANCH, DEFAULT_REPO, __version__  # noqa: E402
from tapsave.i18n import LANGS, SHORTCUT_NAMES, tr_line  # noqa: E402
from tapsave.sites import LOGIN_URLS  # noqa: E402

# The shortcut is built once per language. Its name is how a-Shell calls it back.
NAMES = SHORTCUT_NAMES
ICON_GLYPH = 59692       # circled down arrow
ICON_COLOR = 463140863   # blue

OBJ = "￼"
ASHELL = {"BundleIdentifier": "AsheKube.app.a-Shell", "Name": "a-Shell", "TeamIdentifier": "VG8Z23C8YL"}
EXEC = "AsheKube.app.a-Shell.ExecuteCommandIntent"
GETFILE = "AsheKube.app.a-Shell.GetFileIntent"
PUTFILE = "AsheKube.app.a-Shell.PutFileIntent"
# "Execute Long Command" (a-Shell 2.4.2+, iOS 27+): runs in the background with progress shown by Shortcuts.
# It is an App Intents action, which shortcut files describe with an AppIntentDescriptor.
LONG = "AsheKube.app.a-Shell.ExecuteLongCommandIntent"
LONG_DESCRIPTOR = {"TeamIdentifier": "VG8Z23C8YL", "BundleIdentifier": "AsheKube.app.a-Shell", "Name": "a-Shell",
                   "AppIntentIdentifier": "ExecuteLongCommandIntent"}
LONG_MIN_IOS, LONG_MIN_ASHELL = 27, (2, 4, 2)
# Decides between the two ways of running, in the a-Shell extension. $APPVERSION may be empty there; then the
# iOS version alone decides (a-Shell is kept up to date by the App Store).
LONG_CHECK = ("awk -v a=$APPVERSION -v i={ios} 'BEGIN{{n=split(a,x,\".\");split(i,y,\".\");"
              "v=x[1]*10000+x[2]*100+x[3];"
              "print ((y[1]+0>={min_ios}) && (n<2 || v>={min_ashell})) ? \"TAPSAVE_LONG\" : \"TAPSAVE_APP\"}}'")

# WFCondition values
IS, IS_NOT, CONTAINS, HAS_VALUE, NO_VALUE = 4, 5, 99, 100, 101


def utf16_len(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def as_text(ref: dict) -> dict:
    """Use a variable as text.

    A dictionary value (from key()) is already text, and must keep its "DictionaryKey" aggrandizement:
    replacing it would compare the whole dictionary instead of the value."""
    if ref.get("Aggrandizements"):
        return ref
    return dict(ref, Aggrandizements=[{"Type": "WFCoercionVariableAggrandizement",
                                       "CoercionItemClass": "WFStringContentItem"}])


def key(ref: dict, k: str) -> dict:
    """Reference to a dictionary value (e.g. status of res)"""
    return dict(ref, Aggrandizements=[{"Type": "WFDictionaryValueVariableAggrandizement", "DictionaryKey": k}])


def var(name: str) -> dict:
    return {"Type": "Variable", "VariableName": name}


INPUT = {"Type": "ExtensionInput"}
CLIPBOARD = {"Type": "Clipboard"}
REPEAT_ITEM = var("Repeat Item")


class Builder:
    def __init__(self, lang: str = "en"):
        self.lang = lang
        self.missing: list[str] = []  # texts without a translation (tests require none)
        self.actions: list[dict] = []
        self._n = 0
        self.stack: list[tuple[str, str]] = []
        self.defined: set[str] = {"Repeat Item"}

    def _uuid(self) -> str:
        """Deterministic UUIDs, so building twice gives the same file (src/Tapsave.plist stays diffable)."""
        self._n += 1
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"tapsave-shortcut/{self._n}")).upper()

    @property
    def lang_arg(self) -> str:
        """Added to every Tapsave command so messages come back in the shortcut's language."""
        return "" if self.lang == "en" else f" --lang {self.lang}"

    # -------------------------------------------------- translation
    def t(self, text):
        """Translate a text the user sees (menu items, prompts, alerts). Tuples are translated part by part."""
        if isinstance(text, (tuple, list)) and not isinstance(text, str):
            return type(text)(self.t(p) if isinstance(p, str) else p for p in text)
        if self.lang == "en" or not isinstance(text, str) or not any(c.isalpha() for c in text) \
                or text in NAMES.values():
            return text
        out = tr_line(text, self.lang)
        if out is None:
            self.missing.append(text)
            return text
        return out

    # -------------------------------------------------- values
    @staticmethod
    def tok(*parts) -> dict:
        """Text made of strings and variable references (WFTextTokenString)"""
        s, att = "", {}
        for p in parts:
            if isinstance(p, dict):
                att[f"{{{utf16_len(s)}, 1}}"] = p
                s += OBJ
            else:
                s += str(p)
        return {"Value": {"string": s, "attachmentsByRange": att}, "WFSerializationType": "WFTextTokenString"}

    def att(self, ref: dict) -> dict:
        """An action input. A dictionary value is first taken out with Get Dictionary Value."""
        return {"Value": self.value_of(ref), "WFSerializationType": "WFTextTokenAttachment"}

    def value_of(self, ref: dict) -> dict:
        """Turn `key(var, "k")` into the output of a Get Dictionary Value action.

        Shortcuts rejects action inputs and If conditions that use a dictionary key directly ("Choose a
        value for each parameter of this action"); working shortcuts always use Get Dictionary Value first.
        Dictionary keys are only used directly inside text (tok())."""
        aggs = ref.get("Aggrandizements") or []
        keys = [a["DictionaryKey"] for a in aggs if a.get("DictionaryKey")]
        if not keys:
            return ref
        base = {k: v for k, v in ref.items() if k != "Aggrandizements"}
        out = base
        for k in keys:
            out = self.add("getvalueforkey", {"WFInput": {"Value": out, "WFSerializationType": "WFTextTokenAttachment"},
                                              "WFDictionaryKey": k, "WFGetDictionaryValueType": "Value"},
                           "Dictionary Value")
        return out

    # -------------------------------------------------- basics
    def add(self, ident: str, params: dict | None = None, out: str | None = None) -> dict:
        u = self._uuid()
        p = dict(params or {})
        p["UUID"] = u
        if not ident.startswith("AsheKube"):
            ident = "is.workflow.actions." + ident
        self.actions.append({"WFWorkflowActionIdentifier": ident, "WFWorkflowActionParameters": p})
        return {"Type": "ActionOutput", "OutputUUID": u, "OutputName": out or "Output"}

    def comment(self, text: str):
        self.add("comment", {"WFCommentActionText": text})

    def text(self, *parts) -> dict:
        return self.add("gettext", {"WFTextActionText": self.tok(*parts)}, "Text")

    def setvar(self, name: str, ref: dict):
        self.defined.add(name)
        self.add("setvariable", {"WFVariableName": name, "WFInput": self.att(ref)})

    def settext(self, name: str, *parts):
        self.setvar(name, self.text(*parts))

    # -------------------------------------------------- control flow
    def if_(self, ref: dict, cond: int, string: str | None = None):
        if any(a.get("DictionaryKey") for a in ref.get("Aggrandizements") or []):
            ref = as_text(self.value_of(ref))  # compare the value as text, like the Shortcuts editor does
        g = self._uuid()
        self.stack.append(("if", g))
        p = {"GroupingIdentifier": g, "WFControlFlowMode": 0, "WFCondition": cond,
             "WFInput": {"Type": "Variable", "Variable": self.att(ref)}}
        if string is not None:
            p["WFConditionalActionString"] = string
        self.add("conditional", p)

    def else_(self):
        kind, g = self.stack[-1]
        assert kind == "if"
        self.add("conditional", {"GroupingIdentifier": g, "WFControlFlowMode": 1})

    def end_if(self):
        kind, g = self.stack.pop()
        assert kind == "if"
        self.add("conditional", {"GroupingIdentifier": g, "WFControlFlowMode": 2})

    def menu(self, prompt, items: list[str]):
        g = self._uuid()
        self.stack.append(("menu", g))
        prompt = self.t(prompt)
        pr = self.tok(*prompt) if isinstance(prompt, (list, tuple)) else prompt
        self.add("choosefrommenu", {"GroupingIdentifier": g, "WFControlFlowMode": 0,
                                    "WFMenuItems": [self.t(i) for i in items], "WFMenuPrompt": pr})

    def case(self, title: str):
        kind, g = self.stack[-1]
        assert kind == "menu"
        self.add("choosefrommenu", {"GroupingIdentifier": g, "WFControlFlowMode": 1,
                                    "WFMenuItemTitle": self.t(title)})

    def end_menu(self):
        kind, g = self.stack.pop()
        assert kind == "menu"
        self.add("choosefrommenu", {"GroupingIdentifier": g, "WFControlFlowMode": 2})

    def repeat_each(self, ref: dict):
        g = self._uuid()
        self.stack.append(("repeat", g))
        self.add("repeat.each", {"GroupingIdentifier": g, "WFControlFlowMode": 0, "WFInput": self.att(ref)})

    def end_repeat(self):
        kind, g = self.stack.pop()
        assert kind == "repeat"
        self.add("repeat.each", {"GroupingIdentifier": g, "WFControlFlowMode": 2})

    # -------------------------------------------------- actions
    def ashell(self, command: dict | str, window: str = "open") -> dict:
        cmd = command if isinstance(command, dict) else self.tok(command)
        return self.add(EXEC, {"command": cmd, "openWindow": window, "keepGoing": False,
                               "ShowWhenRun": False}, "output")

    def alert(self, title, message):
        title, message = self.t(title), self.t(message)
        self.add("alert", {"WFAlertActionTitle": self.tok(*title) if isinstance(title, tuple) else title,
                           "WFAlertActionMessage": self.tok(*message) if isinstance(message, tuple) else self.tok(message),
                           "WFAlertActionCancelButtonShown": False})

    def ask(self, prompt: str, default: str = "") -> dict:
        return self.add("ask", {"WFAskActionPrompt": self.t(prompt), "WFAskActionDefaultAnswer": default,
                                "WFInputType": "Text"}, "Provided Input")

    def exit(self):
        self.add("exit")


INSTALLED = "$HOME/Documents/tapsave/tapsave.py"


def pick_media(b: "Builder", what: str) -> None:
    """Variable "media": the shared files, or let the user pick from Photos (when a URL or nothing was shared)."""
    def select():
        b.setvar("media", b.add("selectphoto", {"WFSelectMultiplePhotos": True}, "Photos"))
    b.if_(as_text(INPUT), NO_VALUE)
    select()
    b.else_()
    b.if_(var("inputText"), CONTAINS, "http")
    select()
    b.else_()
    b.setvar("media", INPUT)
    b.end_if()
    b.end_if()
    b.comment(f"media = the {what} to process")


RINGTONE_HINT = ("Choose the part to use, up to 30 seconds (a longer part is cut to its first 30 seconds). "
                 "Play it to check, then tap Done.")
RINGTONE_HOWTO = ("In the next screen tap Share, then \"Use as Ringtone\" (iOS 26 or later).\n\n"
                  "Older iOS: Save to Files, open the file in GarageBand, then Share > Ringtone.")


def trim_each(b: "Builder", src: dict, out: str) -> None:
    """Variable `out`: each item of `src` trimmed in Shortcuts' own trimmer (Trim Media), which can be played
    while choosing the part."""
    b.repeat_each(src)
    t = b.add("trimvideo", {"WFInputMedia": b.att(REPEAT_ITEM)}, "Trimmed Media")
    b.add("appendvariable", {"WFVariableName": out, "WFInput": b.att(t)})
    b.defined.add(out)
    b.end_repeat()


def pick_media_or_file(b: "Builder", what: str) -> None:
    """Like pick_media, but also offers an audio file from the Files app."""
    def select():
        b.menu("Make a ringtone from", ["A video in Photos", "An audio file in Files"])
        b.case("A video in Photos")
        b.setvar("media", b.add("selectphoto", {"WFSelectMultiplePhotos": False}, "Photos"))
        b.case("An audio file in Files")
        b.setvar("media", b.add("documentpicker.open", {"WFShowFilePicker": True, "SelectMultiple": False},
                                "File"))
        b.end_menu()
    b.if_(as_text(INPUT), NO_VALUE)
    select()
    b.else_()
    b.if_(var("inputText"), CONTAINS, "http")
    select()
    b.else_()
    b.setvar("media", INPUT)
    b.end_if()
    b.end_if()
    b.comment(f"media = the {what} to process")


def decode_result(b: "Builder", ref: dict, name: str) -> None:
    """tapsave-result:<base64url JSON> text -> dictionary variable `name`."""
    r = b.add("text.replace", {"WFInput": b.tok(as_text(ref)), "WFReplaceTextRegularExpression": True,
                               "WFReplaceTextFind": r"^[\s\S]*?tapsave-result:|\s+$", "WFReplaceTextReplace": ""},
              "Updated Text")
    r = b.add("text.replace", {"WFInput": b.tok(r), "WFReplaceTextFind": "-", "WFReplaceTextReplace": "+"},
              "Updated Text")
    r = b.add("text.replace", {"WFInput": b.tok(r), "WFReplaceTextFind": "_", "WFReplaceTextReplace": "/"},
              "Updated Text")
    r = b.add("base64encode", {"WFEncodeMode": "Decode", "WFInput": b.att(r)}, "Base64 Encoded")
    b.setvar(name, b.add("detect.dictionary", {"WFInput": b.att(r)}, "Dictionary"))


VIDEO_QUALITIES = [("1080p (recommended)", "-q 1080"), ("4K (2160p)", "-q 2160"), ("1440p", "-q 1440"),
                   ("720p", "-q 720"), ("480p", "-q 480"), ("360p", "-q 360"),
                   ("Best available (may not play in Photos)", "-q best --any-codec")]


def item_save_video(b: "Builder", tapsave_rel: str) -> None:
    b.menu("Resolution (the closest one available is saved)", [n for n, _ in VIDEO_QUALITIES])
    for n, q in VIDEO_QUALITIES:
        b.case(n)
        b.settext("args", f"video {q}")
    b.end_menu()


def item_video_options(b: "Builder", tapsave_rel: str) -> None:
    b.menu("Resolution (the closest one available is saved)", [n for n, _ in VIDEO_QUALITIES])
    for label, q in VIDEO_QUALITIES:
        b.case(label)
        b.settext("q", q)
    b.end_menu()
    b.menu("Frame rate", ["No preference", "Prefer 60fps", "30fps or lower"])
    b.case("No preference")
    b.settext("fps", "")
    b.case("Prefer 60fps")
    b.settext("fps", " --fps 60")
    b.case("30fps or lower")
    b.settext("fps", " --fps 30")
    b.end_menu()
    b.menu("Options", ["Save as is", "Clip a section", "Remove sponsor segments", "Embed subtitles"])
    b.case("Save as is")
    b.settext("opt", "")
    b.case("Clip a section")
    sec = b.ask("Section to keep (e.g. 1:00-2:30; separate several with commas; no spaces)", "0:00-1:00")
    b.settext("opt", " --section ", sec)
    b.case("Remove sponsor segments")
    b.settext("opt", " --sponsorblock")
    b.case("Embed subtitles")
    b.settext("opt", " --subs")
    b.end_menu()
    b.settext("args", "video ", var("q"), var("fps"), var("opt"))


def item_save_audio(b: "Builder", tapsave_rel: str) -> None:
    b.menu("Audio format", ["m4a (recommended)", "mp3", "Original format", "Clip a section (m4a)",
                            "🔔 Make a ringtone"])
    b.case("m4a (recommended)")
    b.settext("args", "audio -a m4a")
    b.case("mp3")
    b.settext("args", "audio -a mp3")
    b.case("Original format")
    b.settext("args", "audio -a best")
    b.case("Clip a section (m4a)")
    sec = b.ask("Section to keep (e.g. 1:00-2:30)", "0:00-1:00")
    b.settext("args", "audio -a m4a --section ", sec)
    b.case("🔔 Make a ringtone")
    b.settext("args", "audio -a m4a --for-ringtone")
    b.end_menu()


def item_social(b: "Builder", tapsave_rel: str) -> None:
    b.settext("args", "auto")


def item_playlist(b: "Builder", tapsave_rel: str) -> None:
    b.menu("Save the playlist as", ["Video", "Audio (m4a)", "Audio (mp3)", "Video, choose a range"])
    b.case("Video")
    b.settext("args", "video --playlist")
    b.case("Audio (m4a)")
    b.settext("args", "audio --playlist")
    b.case("Audio (mp3)")
    b.settext("args", "audio --playlist -a mp3")
    b.case("Video, choose a range")
    rng = b.ask("Range (e.g. 1-10,15; no spaces)", "1-10")
    b.settext("args", "video --playlist --items ", rng)
    b.end_menu()


def item_subscriptions(b: "Builder", tapsave_rel: str) -> None:
    b.menu("Subscriptions (new uploads are saved automatically)",
           ["🔄 Sync now", "➕ Subscribe to the shared channel (video)",
            "🎧 Subscribe to the shared channel (audio)", "📋 List", "➖ Unsubscribe"])
    b.case("🔄 Sync now")
    b.settext("args", "sync")
    b.case("➕ Subscribe to the shared channel (video)")
    b.settext("args", "sub add")
    b.case("🎧 Subscribe to the shared channel (audio)")
    b.settext("args", "sub add --audio-only")
    b.case("📋 List")
    b.settext("args", "sub list")
    b.case("➖ Unsubscribe")
    num = b.ask("Number to remove (see the list)", "1")
    b.settext("args", "sub remove ", num)
    b.end_menu()


def item_thumbnail(b: "Builder", tapsave_rel: str) -> None:
    b.settext("args", "thumb")


def item_convert(b: "Builder", tapsave_rel: str) -> None:
    ops = [("📉 Compress to 25 MB (LINE, Discord, mail)", "compress --target-mb 25"),
           ("📉 Compress to 10 MB", "compress --target-mb 10"),
           ("🎞 Make a GIF", None),
           ("✂️ Trim (with preview)", None),
           ("✂️ Trim by time (no quality loss)", None),
           ("🔔 Make a ringtone", "ringtone"),
           ("🎵 Extract audio (m4a)", "audio -a m4a"),
           ("🎵 Extract audio (mp3)", "audio -a mp3"),
           ("🔄 Convert to H.264 (plays everywhere)", "h264"),
           ("🛡 Remove location from videos", "strip")]
    b.settext("how", "")
    b.menu("Convert videos and audio from Photos / Files", [n for n, _ in ops])
    for n, op in ops:
        b.case(n)
        if n.startswith("🎞"):
            sec = b.ask("Part to turn into a GIF (short is better, e.g. 0:05-0:12)", "0:00-0:08")
            b.settext("op", "gif --section ", sec)
        elif n == "✂️ Trim (with preview)":
            b.settext("how", "preview")
        elif n.startswith("✂️"):
            sec = b.ask("Part to keep (e.g. 0:10-1:30)", "0:00-0:30")
            b.settext("op", "trim --section ", sec)
        elif op == "ringtone":
            b.settext("how", "ringtone")
            b.settext("op", op)
        else:
            b.settext("op", op)
    b.end_menu()

    b.comment("TRIM WITH PREVIEW: done by Shortcuts itself (Trim Media), no a-Shell needed")
    b.if_(var("how"), IS, "preview")
    pick_media(b, "videos")
    trim_each(b, var("media"), "trimmed")
    b.menu("Save the trimmed media", ["Save to Photos", "Share / Save to Files"])
    b.case("Save to Photos")
    b.add("savetocameraroll", {"WFInput": b.att(var("trimmed"))})
    b.case("Share / Save to Files")
    b.add("share", {"WFInput": b.att(var("trimmed"))})
    b.end_menu()
    b.exit()
    b.end_if()

    b.if_(var("how"), IS, "ringtone")
    pick_media_or_file(b, "video or audio")
    b.alert("Make a ringtone", RINGTONE_HINT)
    trim_each(b, var("media"), "trimmedRing")
    b.setvar("media", var("trimmedRing"))
    b.else_()
    pick_media(b, "videos")
    b.end_if()
    b.comment("Put File copies the files into a-Shell's shared folder ($SHORTCUTS), where tapsave picks them up")
    b.add(PUTFILE, {"file": b.att(var("media")), "overwrite": True, "ShowWhenRun": False})
    b.settext("args", "convert ", var("op"), " --inbox")


def item_clean_photos(b: "Builder", tapsave_rel: str) -> None:
    b.comment("Done by Shortcuts itself: converting without metadata drops GPS location, camera details etc.")
    pick_media(b, "photos")
    clean = b.add("image.convert", {"WFInput": b.att(var("media")), "WFImageFormat": "JPEG",
                                    "WFImagePreserveMetadata": False, "WFImageCompressionQuality": 0.9},
                  "Converted Image")
    b.setvar("cleanPhotos", clean)
    b.menu("Location and camera data removed", ["Share", "Save copies to Photos"])
    b.case("Share")
    b.add("share", {"WFInput": b.att(var("cleanPhotos"))})
    b.case("Save copies to Photos")
    b.add("savetocameraroll", {"WFInput": b.att(var("cleanPhotos"))})
    b.end_menu()
    b.exit()


def item_link_tools(b: "Builder", tapsave_rel: str) -> None:
    b.menu("Link tools", ["✂️ Shorten URL", "🧹 Remove tracking", "🔍 Expand short link", "🔳 QR code",
                          "🔳 Shorten + QR code"])
    for n, a, quick in [("✂️ Shorten URL", "short", "1"), ("🧹 Remove tracking", "clean", "1"),
                        ("🔍 Expand short link", "expand", "1"), ("🔳 QR code", "qr", "0"),
                        ("🔳 Shorten + QR code", "qr --short", "0")]:
        b.case(n)
        b.settext("args", a)
        b.settext("quick", quick)
    b.end_menu()
    b.if_(var("quick"), IS, "1")
    # Quick path: run inside the a-Shell extension (no app switch) and read the result from its output
    b.setvar("b64", b.add("base64encode", {"WFEncodeMode": "Encode", "WFBase64LineBreakMode": "None",
                                           "WFInput": b.att(var("inputText"))}, "Base64 Encoded"))
    out = b.ashell(b.tok(tapsave_rel, " ", var("args"), b.lang_arg + " --emit --no-update --b64=", var("b64")),
                   "close")
    b.if_(as_text(out), CONTAINS, "tapsave-result:")
    decode_result(b, out, "lres")
    b.if_(as_text(key(var("lres"), "clipboard")), HAS_VALUE)
    b.add("setclipboard", {"WFInput": b.att(as_text(key(var("lres"), "clipboard")))})
    b.end_if()
    b.alert((key(var("lres"), "title"),), (key(var("lres"), "message"),))
    b.exit()
    b.end_if()
    b.end_if()
    # Otherwise (QR codes, or the extension failed) run it in the a-Shell app like the other commands


def item_more(b: "Builder", tapsave_rel: str) -> None:
    b.menu("More", ["🔍 Video info", "🖼 Save as images (gallery-dl)", "🔁 Try another engine",
                    "↻ Resume last download", "⬆️ Update", "🕘 History", "🩺 Diagnostics",
                    "🔑 Log in (Safari cookies)", "🧪 Test saving (Photos and Files)", "🧽 Delete temporary files",
                    "🛠 Run setup again"])
    b.case("🔍 Video info")
    b.settext("args", "info")
    b.case("🖼 Save as images (gallery-dl)")
    b.settext("args", "gallery")
    b.case("🔁 Try another engine")
    engines = [("instaloader (Instagram)", "auto --engine instaloader"),
               ("tikwm (TikTok)", "auto --engine tikwm"),
               ("tikwm: music only (TikTok)", "audio -a best --engine tikwm"),
               ("Direct link (.mp4 / .m3u8 / .mp3)", "video --engine direct"),
               ("cobalt: video", "video --engine cobalt"),
               ("cobalt: audio", "audio -a m4a --engine cobalt")]
    b.menu("Use when yt-dlp cannot save it", [n for n, _ in engines] + ["Set the cobalt server"])
    for n, a in engines:
        b.case(n)
        b.settext("args", a)
    b.case("Set the cobalt server")
    cob = b.ask("cobalt API URL (your own server etc.; the official api.cobalt.tools does not work)", "https://")
    b.settext("args", "config alt.cobalt_url ", cob)
    b.end_menu()
    b.case("↻ Resume last download")
    b.settext("args", "resume")
    b.case("⬆️ Update")
    b.settext("args", "update")
    b.case("🕘 History")
    b.settext("args", "history -n 15")
    b.case("🩺 Diagnostics")
    b.settext("args", "doctor")
    b.case("🔑 Log in (Safari cookies)")
    logins = [("Instagram", LOGIN_URLS["instagram"]), ("TikTok", LOGIN_URLS["tiktok"]),
              ("X (Twitter)", LOGIN_URLS["x"]), ("YouTube", LOGIN_URLS["youtube"]),
              ("Facebook", LOGIN_URLS["facebook"])]
    b.menu("Site to log in to (afterwards swipe from the left edge back to a-Shell and run the shortcut again)",
           [n for n, _ in logins] + ["Other (enter a URL)"])
    for n, u in logins:
        b.case(n)
        b.settext("loginURL", u)
    b.case("Other (enter a URL)")
    b.setvar("loginURL", b.ask("URL of the site to log in to", "https://"))
    b.end_menu()
    b.add("openapp", {"WFAppIdentifier": ASHELL["BundleIdentifier"], "WFSelectedApp": ASHELL})
    b.add("delay", {"WFDelayTime": 1})
    b.ashell(b.tok("internalbrowser ", var("loginURL")), "open")
    b.exit()
    b.case("🧪 Test saving (Photos and Files)")
    b.settext("args", "selftest")
    b.case("🧽 Delete temporary files")
    b.settext("args", "cleanup")
    b.case("🛠 Run setup again")
    b.settext("args", "setup")
    b.end_menu()

ITEMS = {
    "🎬 Save video": item_save_video,
    "🎚 Video (quality & options)": item_video_options,
    "🎵 Save audio": item_save_audio,
    "📱 Social (TikTok, Instagram, X)": item_social,
    "📃 Playlist": item_playlist,
    "📺 Subscriptions": item_subscriptions,
    "🖼 Save thumbnail": item_thumbnail,
    "🎞 Convert my videos": item_convert,
    "🛡 Share photos without location": item_clean_photos,
    "🔗 Link tools": item_link_tools,
    "⚙️ More": item_more,
}


def show_menu(b: "Builder", title, labels: list[str], tapsave_rel: str, extra: dict | None = None) -> None:
    """A menu that only records the choice in the variable "pick" (or runs a small function from `extra`).

    The items' actions are emitted once, by dispatch(), so several menus can offer the same item
    without copying its actions."""
    b.menu(title, labels)
    for label in labels:
        b.case(label)
        fn = (extra or {}).get(label)
        if fn:
            fn(b, tapsave_rel)
        else:
            b.settext("pick", label)
    b.end_menu()


def dispatch(b: "Builder", tapsave_rel: str) -> None:
    b.comment("Run the chosen item")
    for label, fn in ITEMS.items():
        b.if_(var("pick"), IS, label)
        fn(b, tapsave_rel)
        b.end_if()


FULL_MENU = list(ITEMS)


def main_menu(b: "Builder", tapsave_rel: str, name: str = "Tapsave") -> None:
    b.comment("MAIN MENU (everything)")
    show_menu(b, name, FULL_MENU, tapsave_rel)


def _set(value: str, name: str):
    return lambda b, tapsave_rel: b.settext(name, value)


ALL = "☰ All options"
# In the menu for a shared post, the Social item says what it does (it saves the video, or the photos of a
# slideshow / carousel)
SOCIAL_SAVE = "🎬 Save video / photos"
# Short menus for what was shared. Each entry: (kind, title, items); ALL opens the full menu.
CONTEXT_MENUS = [
    ("youtube", "YouTube", ["🎬 Save video", "🎵 Save audio", "🖼 Save thumbnail", "🎚 Video (quality & options)",
                            "🔗 Link tools", ALL]),
    ("ytlist", "YouTube channel / playlist", ["📃 Playlist", "➕ Subscribe (video)", "🎧 Subscribe (audio)",
                                              "🎬 Save only this video", "🔗 Link tools", ALL]),
    ("social", "Social media post", [SOCIAL_SAVE, "🎞 Save as GIF", "🎵 Save audio", "🖼 Save thumbnail",
                                          "🔗 Link tools", ALL]),
    ("web", "Web page", ["🎬 Save video", "🎵 Save audio", "🖼 Save images", "🖼 Save thumbnail", "🔗 Link tools", ALL]),
    ("files", "Shared files", ["🎞 Convert my videos", "🛡 Share photos without location", ALL]),
]
CONTEXT_EXTRA = {
    ALL: _set("1", "showFull"),
    "➕ Subscribe (video)": _set("sub add", "args"),
    "🎧 Subscribe (audio)": _set("sub add --audio-only", "args"),
    "🎬 Save only this video": _set("video", "args"),
    "🖼 Save images": _set("gallery", "args"),
    SOCIAL_SAVE: _set("auto", "args"),
    "🎞 Save as GIF": _set("video --as-gif", "args"),  # X / Twitter GIFs are MP4s; a-Shell turns them into GIFs
}
# Substrings of the shared text that decide the kind; later rules win
KIND_RULES = [
    ("youtu", "youtube"),
    ("list=", "ytlist"), ("/@", "ytlist"), ("/channel/", "ytlist"), ("/playlist", "ytlist"), ("/c/", "ytlist"),
    ("tiktok.com", "social"), ("instagram.com", "social"), ("/x.com/", "social"), ("twitter.com", "social"),
    ("facebook.com", "social"), ("fb.watch", "social"), ("reddit.com", "social"), ("pinterest.", "social"),
    ("pin.it", "social"), ("bsky.app", "social"), ("threads.net", "social"),
]


def kind_of(text: str, has_input: bool) -> str:
    """What context_menu() decides, in Python (used by the tests; keep in sync with context_menu)."""
    low = text.lower()  # Shortcuts' "contains" ignores case
    if "http" not in low:
        return "files" if has_input else "none"
    kind = "web"
    for needle, k in KIND_RULES:
        if k == "ytlist":
            if kind == "youtube" and needle in low:
                kind = k
        elif needle in low:
            kind = k
    return kind


def context_menu(b: "Builder", tapsave_rel: str, name: str) -> None:
    """Show a short menu that fits the shared link or files, then the full menu if asked for."""
    b.comment("CONTEXT MENU: pick a short menu from what was shared")
    b.settext("kind", "none")
    b.settext("showFull", "0")
    b.settext("pick", "")
    b.if_(var("inputText"), CONTAINS, "http")
    b.settext("kind", "web")
    for needle, kind in KIND_RULES:
        if kind == "ytlist":  # only YouTube links can be channels or playlists here
            b.if_(var("kind"), IS, "youtube")
            b.if_(var("inputText"), CONTAINS, needle)
            b.settext("kind", kind)
            b.end_if()
            b.end_if()
        else:
            b.if_(var("inputText"), CONTAINS, needle)
            b.settext("kind", kind)
            b.end_if()
    b.else_()
    b.if_(as_text(INPUT), HAS_VALUE)
    b.settext("kind", "files")
    b.end_if()
    b.end_if()
    for kind, title, items in CONTEXT_MENUS:
        b.if_(var("kind"), IS, kind)
        show_menu(b, title, items, tapsave_rel, CONTEXT_EXTRA)
        b.end_if()
    b.if_(var("kind"), IS, "none")
    b.settext("showFull", "1")
    b.end_if()
    b.if_(var("showFull"), IS, "1")
    main_menu(b, tapsave_rel, name)
    b.end_if()
    dispatch(b, tapsave_rel)


def handle_result(b: "Builder", src: dict, name: str) -> None:
    """Save the files of a tapsave-result:<base64url JSON> text and show the outcome, then stop.

    Used for results sent back by a-Shell (shortcut input) and for the output of Execute Long Command."""
    r = b.add("text.replace", {"WFInput": b.tok(as_text(src)), "WFReplaceTextRegularExpression": True,
                               "WFReplaceTextFind": r"^[\s\S]*?tapsave-result:|\s+$", "WFReplaceTextReplace": ""},
              "Updated Text")
    r = b.add("text.replace", {"WFInput": b.tok(r), "WFReplaceTextFind": "-", "WFReplaceTextReplace": "+"},
              "Updated Text")
    r = b.add("text.replace", {"WFInput": b.tok(r), "WFReplaceTextFind": "_", "WFReplaceTextReplace": "/"},
              "Updated Text")
    r = b.add("base64encode", {"WFEncodeMode": "Decode", "WFInput": b.att(r)}, "Base64 Encoded")
    r = b.add("detect.dictionary", {"WFInput": b.att(r)}, "Dictionary")
    b.setvar("res", r)
    res = var("res")
    debug = as_text(key(res, "debug"))  # set by `tapsave selftest`: show each step
    b.if_(debug, HAS_VALUE)
    b.alert("Test 1 of 3: result received", ("Status: ", key(res, "status"), ", files to save follow."))
    b.end_if()

    b.if_(as_text(key(res, "status")), IS, "error")
    b.alert(("Error: ", key(res, "title")), (key(res, "message"),))
    b.else_()
    files = b.add("getvalueforkey", {"WFInput": b.att(res), "WFDictionaryKey": "files",
                                     "WFGetDictionaryValueType": "Value"}, "Dictionary Value")
    b.repeat_each(files)
    # Files too big to pass to Shortcuts stay in a-Shell's folder in the Files app (save = "kept")
    b.if_(as_text(key(REPEAT_ITEM, "save")), IS_NOT, "kept")
    # "as a copy" (copyFile): without it, Get File crashes Shortcuts on iOS 27.2 with "There was a problem
    # running the shortcut" (https://github.com/holzschu/a-shell/issues/1138)
    f = b.add(GETFILE, {"fileName": b.tok(key(REPEAT_ITEM, "path")), "errorIfNotFound": True,
                        "copyFile": True, "ShowWhenRun": False}, "File")
    # "as a copy" names the file after the whole path we asked for; give it its real name back, which also
    # lets Shortcuts recognise it as a video / image by its extension
    f = b.add("setitemname", {"WFInput": b.att(f), "WFName": b.tok(key(REPEAT_ITEM, "name")),
                              "WFDontIncludeFileExtension": False}, "Renamed Item")
    b.setvar("file", f)
    b.if_(debug, HAS_VALUE)
    b.alert("Test 2 of 3: got the file from a-Shell", ("Name: ", key(REPEAT_ITEM, "name"), "\nSaving to: ",
                                                        key(REPEAT_ITEM, "save")))
    b.end_if()
    b.if_(as_text(key(REPEAT_ITEM, "save")), IS, "ringtone-trim")
    # Downloaded for a ringtone: choose the part here, then a-Shell makes the ringtone (convert ringtone),
    # which comes back to this shortcut as a new result
    b.alert("Make a ringtone", RINGTONE_HINT)
    t = b.add("trimvideo", {"WFInputMedia": b.att(var("file"))}, "Trimmed Media")
    t = b.add("setitemname", {"WFInput": b.att(t), "WFName": b.tok(key(REPEAT_ITEM, "name")),
                              "WFDontIncludeFileExtension": False}, "Renamed Item")
    b.add(PUTFILE, {"file": b.att(t), "overwrite": True, "ShowWhenRun": False})
    b.add("openapp", {"WFAppIdentifier": ASHELL["BundleIdentifier"], "WFSelectedApp": ASHELL})
    b.add("delay", {"WFDelayTime": 1})
    b.ashell(b.tok(f"dash -c 'clear; python3 {INSTALLED} convert ringtone --inbox{b.lang_arg} --shortcut ",
                   var("scName"),
                   " --sc-version ", var("scVersion"), " && clear'"), "open")
    b.exit()
    b.else_()
    b.if_(as_text(key(REPEAT_ITEM, "save")), IS, "photos")
    b.add("savetocameraroll", {"WFInput": b.att(var("file"))})
    b.else_()
    b.if_(as_text(key(REPEAT_ITEM, "save")), IS, "share")
    b.add("previewdocument", {"WFInput": b.att(var("file"))})
    b.else_()
    b.if_(as_text(key(REPEAT_ITEM, "save")), IS, "ringtone")
    b.alert("Set as ringtone", RINGTONE_HOWTO)
    b.add("share", {"WFInput": b.att(var("file"))})
    b.else_()
    b.add("documentpicker.save", {"WFInput": b.att(var("file")), "WFAskWhereToSave": True})
    b.end_if()
    b.end_if()
    b.end_if()
    b.end_if()
    b.if_(debug, HAS_VALUE)
    b.alert("Test 3 of 3: saved", ("Saved ", key(REPEAT_ITEM, "name"), " without errors."))
    b.end_if()
    b.end_if()
    b.end_repeat()
    b.if_(as_text(key(res, "clipboard")), HAS_VALUE)
    b.add("setclipboard", {"WFInput": b.att(as_text(key(res, "clipboard")))})
    b.end_if()
    b.if_(as_text(key(res, "status")), IS, "info")
    b.alert((key(res, "title"),), (key(res, "message"),))
    b.else_()
    # No title: iOS already shows the shortcut's name above the notification
    b.add("notification", {
                           "WFNotificationActionBody": b.tok(b.t("Saved: "), key(res, "title")),
                           "WFNotificationActionSound": False})
    b.if_(as_text(key(res, "message")), HAS_VALUE)
    b.alert("Note", (key(res, "message"),))
    b.end_if()
    b.end_if()
    b.end_if()

    # updating the shortcut itself
    upd = key(res, "shortcut_update")
    b.setvar("scUpdate", upd)
    b.if_(as_text(key(var("scUpdate"), "url")), HAS_VALUE)
    b.menu(("Shortcut version ", key(var("scUpdate"), "version"), " is available"), ["Update now", "Later"])
    b.case("Update now")
    b.add("openurl", {"WFInput": b.att(key(var("scUpdate"), "url"))})
    b.case("Later")
    b.end_menu()
    b.end_if()
    b.exit()


def build(name: str, repo: str, branch: str, version: str, lang: str = "en") -> dict:
    b = Builder(lang)
    # the copy in $SHORTCUTS, which the a-Shell extension can see (used for quick link tools)
    tapsave_rel = "python3 tapsave/tapsave.py"

    b.comment(f"{name} {version}\nShortcut for Tapsave (https://github.com/{repo}).\n"
              f"Keep the name \"{name}\": a-Shell calls this shortcut back by name.")
    b.settext("scVersion", version)
    b.settext("scName", name)

    # ---------------- input (share sheet or clipboard)
    b.if_(as_text(INPUT), HAS_VALUE)
    b.setvar("inputText", as_text(INPUT))
    b.else_()
    b.setvar("inputText", as_text(CLIPBOARD))
    b.end_if()

    # ---------------- result from a-Shell
    # ---------------- result from a-Shell: handled at the end (one copy of the handler for both paths)
    b.comment("RESULT: a-Shell calls back with tapsave-result:<base64url JSON>; it is handled at the end")
    b.settext("resultText", "")
    b.if_(var("inputText"), CONTAINS, "tapsave-result:")
    b.setvar("resultText", var("inputText"))
    b.else_()

    # ---------------- automation: running the shortcut with the text "tapsave-sync" syncs subscriptions
    b.comment("AUTOMATION: Shortcuts automation -> Run Shortcut \"%s\" with input text tapsave-sync" % name)
    b.if_(var("inputText"), CONTAINS, "tapsave-sync")
    b.settext("args", "sync")
    b.else_()
    context_menu(b, tapsave_rel, name)
    b.end_if()

    # ---------------- run (installs Tapsave first if it is missing)
    b.comment("RUN: the shared text is passed as Base64 (safe from & and ' in URLs). "
              "If Tapsave is not installed yet, bootstrap.py installs it instead.")
    enc = b.add("base64encode", {"WFEncodeMode": "Encode", "WFBase64LineBreakMode": "None",
                                 "WFInput": b.att(var("inputText"))}, "Base64 Encoded")
    b.setvar("b64", enc)
    boot = f"https://raw.githubusercontent.com/{repo}/{branch}/bootstrap.py"
    b.setvar("cmd", b.text(
        # clear before, and after a successful run (on errors the screen stays, so the message can be read)
        f"dash -c 'clear; if [ -f {INSTALLED} ]; then python3 {INSTALLED} ", var("args"), " --b64=", var("b64"),
        " --shortcut ", var("scName"), " --sc-version ", var("scVersion"), b.lang_arg + " && clear",
        f"; elif curl -fsSL {boot} -o $HOME/Documents/boot.py; then python3 $HOME/Documents/boot.py {repo} {branch}"
        + b.lang_arg + " --shortcut ", var("scName"),
        "; else echo; echo " + b.t("Could not download Tapsave from {}.").replace("{}", f"https://github.com/{repo}")
        + " " + b.t("Check the connection, and that the repository exists and is public.") + "; fi'"))
    # Background path (iOS 27+): Execute Long Command shows the progress in Shortcuts, a-Shell stays closed,
    # and the result comes back as the action's output. Falls back to opening a-Shell when unavailable.
    b.comment("BACKGROUND: use Execute Long Command when iOS and a-Shell support it")
    ios = b.add("getdevicedetails", {"WFDeviceDetail": "System Version"}, "System Version")
    a, mid = LONG_CHECK.split("{ios}")
    mid = mid.format(min_ios=LONG_MIN_IOS, min_ashell=LONG_MIN_ASHELL[0] * 10000 + LONG_MIN_ASHELL[1] * 100
                     + LONG_MIN_ASHELL[2])
    chk = b.ashell(b.tok(a, ios, mid), "close")
    b.if_(as_text(chk), CONTAINS, "TAPSAVE_LONG")
    long_cmd = b.text(f"dash -c 'if [ -f {INSTALLED} ]; then python3 {INSTALLED} ", var("args"), " --b64=", var("b64"),
                      " --sc-version ", var("scVersion"), b.lang_arg + " --progress; else echo TAPSAVE_NOT_INSTALLED; fi'")
    out = b.add(LONG, {"AppIntentDescriptor": dict(LONG_DESCRIPTOR), "command": b.tok(long_cmd),
                       "keepGoing": True}, "Output")
    b.setvar("longOut", out)
    b.if_(as_text(var("longOut")), CONTAINS, "tapsave-result:")
    b.setvar("resultText", var("longOut"))
    b.end_if()
    b.end_if()

    # App path: open a-Shell and run there; Tapsave calls this shortcut back with the result
    b.if_(var("resultText"), CONTAINS, "tapsave-result:")
    b.else_()
    b.add("openapp", {"WFAppIdentifier": ASHELL["BundleIdentifier"], "WFSelectedApp": ASHELL})
    b.add("delay", {"WFDelayTime": 1})
    b.ashell(b.tok(var("cmd")), "open")
    b.exit()
    b.end_if()
    b.end_if()  # not a result

    b.comment("RESULT HANDLER: save the files and show the outcome")
    b.if_(var("resultText"), CONTAINS, "tapsave-result:")
    handle_result(b, var("resultText"), name)
    b.end_if()

    assert not b.stack, b.stack
    return {
        "WFWorkflowActions": b.actions,
        "WFWorkflowClientVersion": "2607.0.2",
        "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowMinimumClientVersionString": "900",
        # Icon: a circled down arrow on blue (Shortcuts glyph and color numbers)
        "WFWorkflowIcon": {"WFWorkflowIconStartColor": ICON_COLOR, "WFWorkflowIconGlyphNumber": ICON_GLYPH},
        "WFWorkflowImportQuestions": [],
        "WFWorkflowInputContentItemClasses": ["WFURLContentItem", "WFStringContentItem",
                                              "WFSafariWebPageContentItem", "WFGenericFileContentItem",
                                              "WFAVAssetContentItem", "WFImageContentItem",
                                              "WFPhotoMediaContentItem"],
        "WFWorkflowOutputContentItemClasses": [],
        "WFWorkflowTypes": ["ActionExtension"],
        "WFWorkflowHasShortcutInputVariables": True,
        "WFWorkflowHasOutputFallback": False,
        "WFQuickActionSurfaces": [],
    }


ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SRC = os.path.join(ROOT, "src")


def shortcut_version() -> str:
    """The shortcut has its own version (shortcut.version in update.json), separate from the program's,
    so that releasing a new program version does not ask users to reinstall the shortcut."""
    import json
    with open(os.path.join(ROOT, "update.json"), encoding="utf-8") as f:
        return json.load(f)["shortcut"]["version"]


def render(wf: dict) -> bytes:
    return plistlib.dumps(wf, fmt=plistlib.FMT_XML, sort_keys=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Generate src/<name>.plist, the shortcut's source, for each language")
    ap.add_argument("--lang", choices=list(LANGS), action="append",
                    help="only this language (repeatable; default: all: " + ", ".join(LANGS) + ")")
    ap.add_argument("--name", help="shortcut name (only with one --lang; default: " +
                    ", ".join(f"{k}: {v}" for k, v in NAMES.items()) + ")")
    ap.add_argument("--repo", default=DEFAULT_REPO)
    ap.add_argument("--branch", default=DEFAULT_BRANCH)
    ap.add_argument("--version", default=None, help="shortcut version (default: shortcut.version in update.json)")
    ap.add_argument("--out", default=SRC, help="output folder (default: src/)")
    ap.add_argument("--check", action="store_true", help="only check that the files are up to date")
    a = ap.parse_args(argv)
    langs = a.lang or list(LANGS)
    if a.name and len(langs) != 1:
        ap.error("--name needs exactly one --lang")
    rc = 0
    for lang in langs:
        name = a.name or NAMES[lang]
        wf = build(name, a.repo, a.branch, a.version or shortcut_version(), lang)
        data = render(wf)
        path = os.path.abspath(os.path.join(a.out, f"{name}.plist"))
        if a.check:
            try:
                with open(path, "rb") as f:
                    same = f.read() == data
            except OSError:
                same = False
            print(f"{path}: {'up to date' if same else 'OUT OF DATE, run shortcuts/build_shortcut.py'}")
            rc = rc or (0 if same else 1)
            continue
        os.makedirs(a.out, exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        print(f"Wrote {path} ({len(wf['WFWorkflowActions'])} actions)")
    return rc


if __name__ == "__main__":
    sys.exit(main())
