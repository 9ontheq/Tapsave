"""The tapsave command

  python3 ~/Documents/tapsave/tapsave.py <command> [URL / text] [options]

The shortcut calls it with --shortcut <name> and --b64 <shared text in Base64>.
When done, the result is sent back to the shortcut (see shortcut.py).
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import os
import platform
import re
import sys
import time
import traceback

from . import INSTALL_DIR, __version__, alt, config, convert, env, extras, i18n, links, media, shortcut, sites, subs, ui, updater

DOWNLOAD_CMDS = ("video", "audio", "gallery", "auto")
LINK_CMDS = ("short", "expand", "clean")
TOOL_CMDS = ("convert", "thumb", "qr", "sub", "sync", "selftest")
RESUME_HINT = "Use \"More -> Resume last download\" to try again."


# --------------------------------------------------------------------------
# Arguments
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    ap = _Parser(prog="tapsave", description="Downloader for iOS Shortcuts + a-Shell")
    ap.add_argument("command", choices=list(DOWNLOAD_CMDS) + list(LINK_CMDS) + list(TOOL_CMDS) + [
        "info", "resume", "update", "doctor", "history", "config", "cleanup", "setup", "version"])
    ap.add_argument("text", nargs="*", help="URL(s), or any text that contains URLs")
    g = ap.add_argument_group("input")
    g.add_argument("--b64", help="shared text in Base64 (used by the shortcut; safe for any symbols)")
    g.add_argument("--clip", action="store_true", help="also read URLs from the clipboard")
    g = ap.add_argument_group("video")
    g.add_argument("-q", "--quality", help="maximum height (2160/1440/1080/720/480/360) or best")
    g.add_argument("--fps", type=int, help="preferred frame rate (30/60)")
    g.add_argument("--any-codec", action="store_true", help="do not prefer Photos-compatible codecs")
    g.add_argument("--subs", action="store_true", help="embed subtitles")
    g.add_argument("--sponsorblock", action="store_true", help="cut sponsor segments (YouTube)")
    g.add_argument("--section", help="sections to keep, e.g. 1:00-2:30,5:00-")
    g = ap.add_argument_group("audio")
    g.add_argument("-a", "--audio-format", choices=["m4a", "mp3", "opus", "flac", "wav", "best"])
    g.add_argument("--no-thumbnail", action="store_true", help="do not embed cover art")
    g.add_argument("--for-ringtone", action="store_true",
                   help="hand the audio to the shortcut to trim, then make a ringtone (convert ringtone)")
    g.add_argument("--as-gif", action="store_true",
                   help="turn downloaded videos into animated GIFs (X/Twitter GIFs are delivered as MP4)")
    g = ap.add_argument_group("common")
    g.add_argument("--playlist", action="store_true", help="download the whole playlist")
    g.add_argument("--items", help="range, e.g. 1-10,15 (playlists / galleries)")
    g.add_argument("--cookies", help="auto | safari | none | path to cookies.txt")
    g.add_argument("--save", choices=["photos", "files", "share"], help="force where files are saved")
    g.add_argument("--engine", choices=list(sites.ENGINES),
                   help="use only this engine (default: chosen per site, alternatives on failure)")
    g.add_argument("--no-update", action="store_true", help="skip the automatic update this time")
    g = ap.add_argument_group("link tools (short / expand / clean)")
    g.add_argument("--service", choices=list(links.SERVICES), help="short: use this shortener first")
    g.add_argument("--keep-tracking", action="store_true", help="short: do not remove tracking parameters")
    g = ap.add_argument_group("convert (files on the iPhone)")
    g.add_argument("--inbox", action="store_true", help="convert the files the shortcut just put in $SHORTCUTS")
    g.add_argument("--target-mb", type=float, help="compress: target size in MB (default 25)")
    g.add_argument("--gif-width", type=int, default=480, help="gif: width in pixels")
    g = ap.add_argument_group("qr / subscriptions")
    g.add_argument("--short", action="store_true", help="qr: shorten URLs first")
    g.add_argument("--latest", type=int, help="sub add: how many of the newest items to watch")
    g.add_argument("--audio-only", action="store_true", help="sub add: save new items as audio")
    g.add_argument("--include-existing", action="store_true",
                   help="sub add: also save the newest existing items on the next sync")
    g = ap.add_argument_group("shortcut integration")
    g.add_argument("--shortcut", help="name of the shortcut that receives the result")
    g.add_argument("--sc-version", help="version of the calling shortcut (for update notices)")
    g.add_argument("--lang", choices=list(i18n.LANGS), help="language of messages (default: lang setting or LANG)")
    g.add_argument("--emit", action="store_true",
                   help="print the result payload to stdout (when run inside the a-Shell extension)")
    g.add_argument("--progress", action="store_true",
                   help="report progress with a-Shell's progress command (Execute Long Command); implies --emit")
    g = ap.add_argument_group("update / history / config")
    g.add_argument("--force", action="store_true", help="update: ignore the interval")
    g.add_argument("--rollback", action="store_true", help="update: go back to the previous version")
    g.add_argument("--deps", action="store_true", help="update: also upgrade yt-dlp etc.")
    g.add_argument("-n", type=int, default=10, help="history: number of entries")
    return ap


def gather_text(args) -> str:
    parts = list(args.text)
    if args.b64:
        try:
            parts.append(base64.b64decode(args.b64.strip() + "===").decode("utf-8", "replace"))
        except (binascii.Error, ValueError):
            parts.append(args.b64)
    text = " ".join(parts)
    # From the shortcut (--b64) the clipboard is already included when nothing was shared. Reading it
    # again here would make iOS ask "Allow Paste" on every run.
    if args.clip or (args.b64 is None and not media.extract_urls(text)):
        text += " " + env.read_clipboard()
    return text


def make_request(args, cfg: dict, urls: list[str]) -> media.Request:
    v, a = cfg["video"], cfg["audio"]
    req = media.Request(
        mode=args.command,
        urls=urls,
        quality=str(args.quality or v["quality"]),
        fps=args.fps if args.fps is not None else int(v.get("fps") or 0),
        compat=not args.any_codec and bool(v.get("compat", True)),
        audio_format=args.audio_format or a["format"],
        thumbnail=not args.no_thumbnail and bool(a.get("thumbnail", True)),
        subs=args.subs or bool(v.get("subs")),
        subs_langs=list(v.get("subs_langs") or ["ja", "en"]),
        sponsorblock=args.sponsorblock or bool(v.get("sponsorblock")),
        sb_categories=list(cfg.get("sponsorblock_categories") or ["sponsor"]),
        sections=args.section or "",
        playlist=args.playlist,
        items=args.items or "",
        cookies=args.cookies or cfg.get("cookies", "auto"),
        save_video=args.save or v.get("save", "photos"),
        save_audio="ringtone-trim" if getattr(args, "for_ringtone", False) else args.save or a.get("save", "files"),
        save_image=args.save or cfg["image"].get("save", "photos"),
        zip_over=int(cfg["playlist"].get("zip_over") or 0),
        image_zip_over=int(cfg["image"].get("zip_over") or 0),
        tiktok_photo_audio=bool(cfg.get("sns", {}).get("tiktok_photo_audio")),
        engine=args.engine or "",
        alt=dict(cfg.get("alt") or {}),
    )
    if req.engine == "cobalt" and not req.alt.get("cobalt_url"):
        raise ValueError("To use cobalt, set alt.cobalt_url first.\n"
                         "Example: tapsave config alt.cobalt_url https://cobalt.example.com")
    if req.quality != "best" and not req.quality.isdigit():
        raise ValueError("--quality must be a number or best")
    media.parse_sections(req.sections)  # validate the format
    return req


# --------------------------------------------------------------------------
# History and state
# --------------------------------------------------------------------------

def history_path() -> str:
    return env.data_path("history.jsonl")


def append_history(entry: dict) -> None:
    os.makedirs(env.data_dir(), exist_ok=True)
    with open(history_path(), "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def read_history(n: int) -> list[dict]:
    try:
        with open(history_path(), encoding="utf-8") as f:
            lines = f.readlines()[-n:]
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


def last_request_path() -> str:
    return env.data_path("state", "last-request.json")


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

def cmd_download(args, cfg: dict, req: media.Request | None = None) -> dict:
    if req is None:
        urls = media.extract_urls(gather_text(args))
        if not urls:
            return shortcut.make_result("error", "No URL found. Share a URL or copy one to the clipboard.")
        req = make_request(args, cfg, urls)

    ffmpeg = env.ffmpeg_available()
    task = ({"video": "Saving a playlist as video", "audio": "Saving a playlist as audio",
             "gallery": "Saving images", "auto": "Saving the posts"} if req.playlist else
            {"video": "Saving video", "audio": "Saving audio", "gallery": "Saving images",
             "auto": "Saving the post"})[req.mode]
    as_gif = getattr(args, "as_gif", False)
    if as_gif:
        if not ffmpeg:
            return shortcut.make_result("error", "ffmpeg is needed for this (use the full a-Shell, not a-Shell mini).")
        task = "Saving as a GIF"
    ui.begin(i18n.tr(task) + (f" ({req.quality}p)" if req.mode == "video" and req.quality.isdigit() else ""),
             f"{len(req.urls)} links" if len(req.urls) > 1 else media.short_url(req.urls[0]))
    if not ffmpeg and req.mode in ("video", "auto"):
        ui.note("No ffmpeg: only formats with video and audio combined can be downloaded")
    if not ffmpeg and (req.sections or req.sponsorblock or req.subs):
        ui.note("No ffmpeg: section clipping, SponsorBlock and subtitles are disabled")

    env.save_json(last_request_path(), {"request": req.__dict__, "status": "running",
                                        "started": time.time()})

    def on_retryable(msg: str) -> bool:
        if not cfg["update"].get("retry_after_deps_update", True) or updater.recently_updated_deps():
            return False
        ui.stage("Download failed; upgrading yt-dlp and retrying")
        return updater.update_deps(force=True, cfg=cfg)

    started = time.time()
    out = media.run(req, ffmpeg=ffmpeg, on_retryable=on_retryable)
    files = out["files"]
    if as_gif and files:
        files = _videos_to_gifs(files, cfg, out["errors"], getattr(args, "gif_width", 480) or 480)
    status = "ok" if files and not out["errors"] else ("partial" if files else "error")
    env.save_json(last_request_path(), {"request": req.__dict__, "status": status,
                                        "started": started, "finished": time.time()})

    if files and cfg.get("keep_copy"):
        import shutil
        lib = env.data_path("library")
        os.makedirs(lib, exist_ok=True)
        for p, _ in files:
            shutil.copy2(p, media.unique_path(lib, os.path.basename(p)))

    append_history({"time": time.strftime("%Y-%m-%d %H:%M"), "mode": req.mode, "urls": req.urls,
                    "title": out["title"], "status": status,
                    "files": [os.path.basename(p) for p, _ in files]})

    msg = ""
    if out["errors"]:
        msg = ("Some downloads failed:\n" if files else "Download failed:\n") + "\n\n".join(out["errors"])
        if not files:
            msg += "\n\n" + RESUME_HINT
    return shortcut.make_result(status, msg, title=out["title"],
                                files=[shortcut.file_entry(p, s) for p, s in files])


def _videos_to_gifs(files: list, cfg: dict, errors: list, width: int) -> list:
    """Downloaded videos -> animated GIFs next to them (the videos are removed); other files stay."""
    ui.stage("Making a GIF")
    out = []
    for p, save in files:
        if convert.ext_of(p) not in convert.VIDEO_IN:
            out.append((p, save))
            continue
        try:
            dst, _ = convert.convert_one("gif", p, os.path.dirname(p), gif_width=width, gif_fps=15)
        except convert.ConvertFailed as e:
            errors.append(f"{os.path.basename(p)}: {e}")
            continue
        try:
            os.remove(p)
        except OSError:
            pass
        out.append((dst, _save_for("image", cfg)))
    return out


def cmd_resume(args, cfg: dict) -> dict:
    last = env.load_json(last_request_path())
    if not last.get("request"):
        return shortcut.make_result("error", "There is no download to resume")
    req = media.Request(**last["request"])
    ui.note(f"Resuming the last download ({last.get('status')})")
    return cmd_download(args, cfg, req=req)


def cmd_info(args, cfg: dict) -> dict:
    urls = media.extract_urls(gather_text(args))
    if not urls:
        return shortcut.make_result("error", "No URL found")
    try:
        text = media.info(urls[0], playlist=args.playlist, cookies=args.cookies or cfg.get("cookies", "auto"))
    except Exception as e:
        return shortcut.make_result("error", f"Could not get the information:\n{str(e)[:300]}")
    ui.text(text)
    return shortcut.make_result("info", text, title="Video info")


def cmd_update(args, cfg: dict) -> dict:
    if args.rollback:
        updater.rollback()
        return shortcut.make_result("info", "Rolled back to the previous version", title="Update")
    lines = []
    st = updater.check(cfg, force=True)
    if st.get("error"):
        lines.append(f"Could not get update information: {st['error']}")
    newer = updater.code_update_available(st)
    m = st.get("manifest") or {}
    if newer:
        try:
            v = updater.apply_code_update(cfg, m)
            lines.append(f"Updated Tapsave {__version__} -> {v}")
            if m.get("notes"):
                lines.append(f"Changes: {m['notes']}")
        except Exception as e:
            lines.append(f"Tapsave update failed: {e}")
    elif not st.get("error"):
        lines.append(f"Tapsave is up to date ({__version__})")
    updater.update_deps(force=True, cfg=cfg)
    lines.append("Upgraded yt-dlp / gallery-dl and the other engines")
    extra = {}
    sc = updater.shortcut_update(st, args.sc_version)
    if sc:
        extra["shortcut_update"] = sc
        lines.append(f"A new shortcut version {sc['version']} is available")
    ui.text("\n".join(lines))
    return shortcut.make_result("info", "\n".join(lines), title="Update", extra=extra)


def cmd_link(args, cfg: dict) -> dict:
    """short / expand / clean. The resulting link(s) go to the result's "clipboard" field."""
    urls = media.extract_urls(gather_text(args))
    if not urls:
        return shortcut.make_result("error", "No URL found. Share a URL or copy one to the clipboard.")
    lc = cfg.get("links") or {}
    services = list(lc.get("services") or links.DEFAULT_SERVICES)
    if args.service:
        services = [args.service] + [s for s in services if s != args.service]
    outputs, lines, errors = [], [], []
    for url in urls:
        try:
            if args.command == "clean":
                new = links.clean(url)
                outputs.append(new)
                lines.append(new if new != url else f"{new}\n(no tracking parameters found)")
            elif args.command == "short":
                src = url if args.keep_tracking or not lc.get("clean_before_shorten", True) else links.clean(url)
                short, label = links.shorten(src, services)
                outputs.append(short)
                lines.append(f"{short}  ({label})" + (f"\n<- {src}" if len(urls) > 1 else ""))
            else:
                chain = links.expand(url)
                final = links.clean(chain[-1])
                outputs.append(final)
                hops = "\n".join(f"{i}. {u}" for i, u in enumerate(chain[1:-1], 1))
                lines.append(final + (f"\n\nvia:\n{hops}" if hops else "")
                             + ("" if len(chain) > 1 else "\n(this URL does not redirect)"))
        except links.LinkError as e:
            errors.append(f"{url}\n{e}")
    titles = {"short": "Short link", "expand": "Expanded link", "clean": "Clean link"}
    if not outputs:
        return shortcut.make_result("error", "\n\n".join(errors), title=titles[args.command])
    text = "\n\n".join(lines) + ("\n\nFailed:\n" + "\n\n".join(errors) if errors else "")
    text += "\n\nCopied to the clipboard."
    ui.text(text)
    return shortcut.make_result("info", text, title=titles[args.command],
                                extra={"clipboard": "\n".join(outputs)})


# --------------------------------------------------------------------------
# Tools: convert / thumbnail / QR / subscriptions
# --------------------------------------------------------------------------

def _save_for(kind: str, cfg: dict) -> str:
    return {"video": cfg["video"].get("save", "photos"), "image": cfg["image"].get("save", "photos"),
            "audio": cfg["audio"].get("save", "files"), "ringtone": "ringtone"}.get(kind, "files")


def cmd_convert(args, cfg: dict) -> dict:
    if not args.text or args.text[0] not in convert.OPS:
        return shortcut.make_result("error", f"Usage: tapsave convert <{'|'.join(convert.OPS)}> FILE... (or --inbox)")
    op, paths = args.text[0], [p for p in args.text[1:] if os.path.isfile(p)]
    from_inbox = False
    if not paths and (args.inbox or not args.text[1:]):
        paths = [p for p in env.inbox_files() if convert.ext_of(p) in
                 convert.VIDEO_IN | convert.AUDIO_IN | convert.JPEG_IN]
        from_inbox = True
    if not paths:
        return shortcut.make_result("error", "No files to convert. Choose videos in the shortcut, or pass file paths.")
    if not env.ffmpeg_available() and op != "strip":
        return shortcut.make_result("error", "ffmpeg is needed for this (use the full a-Shell, not a-Shell mini).")
    media.parse_sections(args.section or "")
    ui.begin({"compress": "Compressing", "gif": "Making a GIF", "trim": "Trimming", "audio": "Extracting audio",
              "h264": "Converting to H.264", "strip": "Removing metadata", "ringtone": "Making a ringtone"}[op], f"{len(paths)} file(s)")
    outbox = media.reset_outbox()
    started = time.time()
    too_long = op == "ringtone" and not args.section and any(
        convert.duration(p) > convert.RINGTONE_MAX + 0.5 for p in paths)
    done, errors = convert.run(op, paths, outbox, target_mb=args.target_mb or 25, section=args.section or "",
                               audio_format=args.audio_format or cfg["audio"]["format"], gif_width=args.gif_width)
    if from_inbox:  # the inputs are copies made by "Put File"
        for p in paths:
            try:
                os.remove(p)
            except OSError:
                pass
    files = [shortcut.file_entry(p, _save_for(kind, cfg)) for p, kind in done]
    lines = [f"{os.path.basename(p)}  {os.path.getsize(p) / 1e6:.1f}MB" for p, _ in done]
    msg = "\n".join(lines)
    if errors:
        msg += ("\n\nFailed:\n" if msg else "Failed:\n") + "\n".join(errors)
    status = "ok" if done and not errors else ("partial" if done else "error")

    titles = {"compress": "Compressed", "gif": "GIF", "trim": "Trimmed", "audio": "Audio extracted",
              "h264": "Converted to H.264", "strip": "Metadata removed", "ringtone": "Ringtone"}
    note = msg if status != "ok" else ""
    if too_long and done:
        cut = (f"The part was longer than {convert.RINGTONE_MAX} seconds, so the first "
               f"{convert.RINGTONE_MAX} seconds were kept.")
        note = cut + "\n\n" + note if note else cut
    return shortcut.make_result(status, note, title=titles[op], files=files)


def cmd_thumb(args, cfg: dict) -> dict:
    urls = media.extract_urls(gather_text(args))
    if not urls:
        return shortcut.make_result("error", "No URL found")
    outbox = media.reset_outbox()
    files, errors, title = [], [], ""
    for u in urls:
        try:
            path, title = extras.thumbnail(u, outbox, media.cookie_opts(args.cookies or cfg.get("cookies", "auto")),
                                           env.ffmpeg_available())
            files.append(shortcut.file_entry(path, args.save or cfg["image"].get("save", "photos")))
            ui.note(f"Saved {os.path.basename(path)}")
        except extras.ExtraFailed as e:
            errors.append(f"{u}\n{e}")
    status = "ok" if files and not errors else ("partial" if files else "error")
    return shortcut.make_result(status, "\n\n".join(errors), title=f"Thumbnail: {title}" if title else "Thumbnail",
                                files=files)


def cmd_qr(args, cfg: dict) -> dict:
    text = gather_text(args).strip()
    urls = media.extract_urls(text)
    payload = urls[0] if urls else text
    if not payload:
        return shortcut.make_result("error", "Nothing to encode. Share a URL or some text.")
    note = ""
    if urls and args.short:
        lc = cfg.get("links") or {}
        try:
            src = links.clean(payload) if lc.get("clean_before_shorten", True) else payload
            payload, label = links.shorten(src, list(lc.get("services") or links.DEFAULT_SERVICES))
            note = f"{payload}  ({label})"
        except links.LinkError as e:
            note = f"Could not shorten ({e}); the QR code holds the full URL."
    outbox = media.reset_outbox()
    stem = alt.safe_name(re.sub(r"^https?://", "", payload), 60)
    try:
        path = extras.qr_png(payload, os.path.join(outbox, f"QR {stem}.png"))
    except extras.ExtraFailed as e:
        return shortcut.make_result("error", str(e), title="QR code")
    ui.text(f"{os.path.basename(path)}\n{payload}")
    return shortcut.make_result("ok", note, title="QR code", files=[shortcut.file_entry(path, args.save or "share")],
                                extra={"clipboard": payload} if note and urls else None)


def cmd_sub(args, cfg: dict) -> dict:
    action = args.text[0] if args.text else "list"
    sc = cfg.get("subs") or {}
    try:
        if action == "list":
            text = subs.describe(subs.load())
            ui.text(text)
            return shortcut.make_result("info", text, title="Subscriptions")
        if action in ("remove", "rm", "del"):
            num = args.text[1] if len(args.text) > 1 else gather_text(args).strip()
            if not str(num).strip().isdigit():
                return shortcut.make_result("error", "Give the number from the list, e.g. tapsave sub remove 2")
            s = subs.remove(int(num))
            return shortcut.make_result("info", f"Unsubscribed from {s['name']}", title="Subscriptions")
        if action == "add":
            urls = media.extract_urls(gather_text(args))
            if not urls:
                return shortcut.make_result("error", "Share a channel or playlist URL to subscribe.")
            latest = args.latest or int(sc.get("latest", 3))
            mode = "audio" if args.audio_only else "video"
            s, marked = subs.add(urls[0], mode=mode, latest=latest, from_now=not args.include_existing,
                                 cookies=media.cookie_opts(args.cookies or cfg.get("cookies", "auto")))
            when = (f"{marked} existing item(s) were marked as seen; only new uploads will be saved."
                    if not args.include_existing else f"The newest {latest} item(s) will be saved on the next sync.")
            return shortcut.make_result("info", f"Subscribed to {s['name']} ({mode}).\n{when}\n\n"
                                        "Run \"Subscriptions -> Sync now\", or set up a Shortcuts automation "
                                        "(see the README).", title="Subscriptions")
    except subs.SubError as e:
        return shortcut.make_result("error", str(e), title="Subscriptions")
    return shortcut.make_result("error", "Usage: tapsave sub add URL | sub list | sub remove N")


def cmd_sync(args, cfg: dict) -> dict:
    items = subs.load()
    if not items:
        return shortcut.make_result("info", subs.describe(items), title="Sync")
    ffmpeg = env.ffmpeg_available()
    media.reset_outbox()
    files, errors, got = [], [], []
    started = time.time()
    for s in items:
        ui.item(s["name"])
        req = make_request(argparse.Namespace(**{**vars(args), "command": s.get("mode", "video"),
                                                 "playlist": True, "engine": "ytdlp"}), cfg, [s["url"]])
        req.items = f"1-{int(s.get('latest', 3))}"
        req.archive = subs.archive_path()
        req.zip_over = 0
        req.name_tmpl = "%(uploader,channel|)s - %(title).80B.%(ext)s"
        out = media.run(req, ffmpeg=ffmpeg, keep_outbox=True)
        files += out["files"]
        if out["files"]:
            got.append(f"{s['name']}: {len(out['files'])} new")
        errors += [f"{s['name']}: {e}" for e in out["errors"]]
    append_history({"time": time.strftime("%Y-%m-%d %H:%M"), "mode": "sync", "urls": [s["url"] for s in items],
                    "title": f"sync: {len(files)} new", "status": "ok" if not errors else "partial",
                    "files": [os.path.basename(p) for p, _ in files]})
    if not files and not errors:
        return shortcut.make_result("info", "No new videos.", title="Sync")
    msg = "\n".join(got) + ("\n\nFailed:\n" + "\n\n".join(errors) if errors else "")

    status = "ok" if files and not errors else ("partial" if files else "error")
    return shortcut.make_result(status, msg if status != "ok" else "", title=f"Sync: {len(files)} new",
                                files=[shortcut.file_entry(p, sv) for p, sv in files])


def _installed(dist: str) -> bool:
    return _version_of(dist) != "not installed"


def cmd_selftest(args, cfg: dict) -> dict:
    """Make small test files and send them back with "debug" set, so the shortcut shows each step.

    Used to find which step fails when saving to Photos / Files."""
    outbox = media.reset_outbox()
    files = []
    ui.stage("Making test files")
    mp4 = os.path.join(outbox, "Tapsave test video.mp4")
    if env.ffmpeg_available() and env.run_command(
            "ffmpeg -nostdin -y -loglevel error -f lavfi -i testsrc=duration=2:size=320x240:rate=15 "
            "-f lavfi -i sine=frequency=440:duration=2 -c:v libx264 -pix_fmt yuv420p -c:a aac -shortest "
            f'"{mp4}"') == 0 and os.path.exists(mp4):
        files.append(shortcut.file_entry(mp4, "photos"))
    else:
        ui.note("Could not make the test video (ffmpeg)")
    try:
        files.append(shortcut.file_entry(extras.qr_png("Tapsave test", os.path.join(outbox, "Tapsave test image.png")),
                                         "photos"))
    except extras.ExtraFailed as e:
        ui.note(str(e))
    txt = os.path.join(outbox, "Tapsave test.txt")
    with open(txt, "w", encoding="utf-8") as f:
        f.write(f"Tapsave {__version__} test file. You can delete it.\n")
    files.append(shortcut.file_entry(txt, "files"))
    paths = "\n".join(f["path"] for f in files)
    return shortcut.make_result("ok", f"Test files were made in:\n{paths}", title="Test",
                                files=files, extra={"debug": True})


def _version_of(mod: str) -> str:
    try:
        from importlib.metadata import version
        return version(mod)
    except Exception:
        return "not installed"


def cmd_doctor(args, cfg: dict) -> dict:
    st = env.load_json(updater.state_path())
    a = cfg.get("alt") or {}

    def onoff(key: str) -> str:
        return "" if a.get(key, True) else " (disabled)"

    rows = [
        ("Tapsave", __version__),
        ("Python", platform.python_version()),
        ("Device", platform.machine() + (" (a-Shell)" if env.is_ashell() else "")),
        ("yt-dlp", _version_of("yt-dlp")),
        ("gallery-dl", _version_of("gallery-dl")),
        ("WebKit JSI", _version_of("yt-dlp-apple-webkit-jsi")),
        ("pytubefix", _version_of("pytubefix") + onoff("pytubefix")
         + (" (cannot be installed on a-Shell)" if env.is_ashell() and not _installed("pytubefix") else "")),
        ("instaloader", _version_of("instaloader") + onoff("instaloader")),
        ("tikwm", ("enabled" if a.get("tikwm", True) else "disabled")),
        ("cobalt", alt.cobalt_check(a.get("cobalt_url", ""))),
        ("ffmpeg", ("yes" if env.ffmpeg_available() else "no")
         + ("" if env.ffprobe_available() else ", no ffprobe (SponsorBlock disabled)")),
        ("Safari cookies", "yes" if os.path.exists(env.safari_cookie_file()) else "no"),
        ("Update source", f"{cfg['update']['repo']}@{cfg['update']['branch']}"),
        ("Last check", time.strftime("%m/%d %H:%M", time.localtime(st["checked_at"])) if st.get("checked_at") else "-"),
        ("Latest version", (st.get("manifest") or {}).get("version", "-")),
        ("Installed in", INSTALL_DIR),
        ("Data", env.data_dir()),
    ]
    if st.get("error"):
        rows.append(("Update error", st["error"][:80]))
    if st.get("deps_failed"):
        rows.append(("Not installed", ", ".join(st["deps_failed"])))
    text = "\n".join(f"{k}: {v}" for k, v in rows)
    ui.text(text)
    return shortcut.make_result("info", text, title="Diagnostics")


def cmd_history(args, cfg: dict) -> dict:
    items = read_history(args.n)
    if not items:
        return shortcut.make_result("info", "No history yet", title="History")
    mark = {"ok": "✅", "partial": "⚠️", "error": "❌"}
    lines = [f"{mark.get(h.get('status'), '-')} {h.get('time')} [{h.get('mode')}] "
             f"{h.get('title') or (h.get('urls') or [''])[0]}" for h in reversed(items)]
    text = "\n".join(lines)
    ui.text(text)
    return shortcut.make_result("info", text, title="History")


def cmd_config(args, cfg: dict) -> dict:
    if len(args.text) >= 2:
        try:
            cfg = config.set_value(args.text[0], " ".join(args.text[1:]))
        except KeyError:
            return shortcut.make_result("error", f"Unknown setting: {args.text[0]}")
        msg = f"Changed {args.text[0]}"
    else:
        msg = f"Config file: {config.config_path()}"
    text = msg + "\n" + json.dumps(cfg, ensure_ascii=False, indent=1)
    ui.text(text)
    return shortcut.make_result("info", text, title="Settings")


def cmd_clean(args, cfg: dict) -> dict:
    import shutil
    for d in (env.outbox_dir(), env.work_root()):
        shutil.rmtree(d, ignore_errors=True)
    return shortcut.make_result("info", "Deleted temporary files", title="Clean up")


def cmd_setup(args, cfg: dict) -> dict:
    ui.stage("Installing yt-dlp and the other packages")
    for d in (env.data_dir(), env.outbox_dir(), env.data_path("state")):
        os.makedirs(d, exist_ok=True)
    if not os.path.exists(config.config_path()):
        env.save_json(config.config_path(), {"video": {"quality": cfg["video"]["quality"]}})
    failed = updater.install_deps(quiet=False)
    st = env.load_json(updater.state_path())
    st["deps_at"] = time.time()
    st["deps_failed"] = failed
    env.save_json(updater.state_path(), st)
    env.purge_modules(updater.MODULES)
    result = cmd_doctor(args, cfg)
    fatal, note = updater.describe_failures(failed)
    if fatal:
        result["status"] = "error"
        result["title"] = "Setup failed"
    else:
        result["title"] = "Setup complete"
    if note:
        result["message"] = note + "\n\n" + result["message"]
    return result


ERROR_TITLES = {"video": "Saving video", "audio": "Saving audio", "gallery": "Saving images", "auto": "Saving",
                "resume": "Resuming", "info": "Video info", "update": "Update", "thumb": "Thumbnail",
                "qr": "QR code", "sync": "Sync", "setup": "Setup", "convert": "Converting", "sub": "Subscriptions",
                "short": "Short link", "clean": "Clean link", "expand": "Expanded link", "config": "Settings"}

TASK_TITLES = {"resume": "Resuming the last download", "info": "Reading the video info",
               "update": "Checking for updates", "thumb": "Saving the thumbnail", "qr": "Making a QR code",
               "sync": "Checking subscriptions", "setup": "Setting up Tapsave", "sub": "Subscriptions",
               "selftest": "Testing saving"}

COMMANDS = {
    "info": cmd_info, "resume": cmd_resume, "update": cmd_update, "doctor": cmd_doctor,
    "history": cmd_history, "config": cmd_config, "cleanup": cmd_clean, "setup": cmd_setup,
    "short": cmd_link, "expand": cmd_link, "clean": cmd_link,
    "convert": cmd_convert, "thumb": cmd_thumb, "qr": cmd_qr, "sub": cmd_sub, "sync": cmd_sync,
    "selftest": cmd_selftest,
}


def keep_big_files(result: dict, cfg: dict) -> None:
    """Leave files that are too big for Shortcuts in a-Shell's folder in the Files app.

    Since iOS 27.2, a-Shell's Get File only works "as a copy", which loads the whole file into memory and
    times out on very large files (https://github.com/holzschu/a-shell/issues/1138)."""
    limit = float(cfg.get("big_file_mb", 800)) * 1e6
    big = [f for f in result.get("files", []) if os.path.exists(f["path"]) and os.path.getsize(f["path"]) > limit]
    if not big:
        return
    import shutil
    folder = os.path.join(env.documents(), "Tapsave")
    os.makedirs(folder, exist_ok=True)
    for f in big:
        dst = media.unique_path(folder, f["name"])
        shutil.move(f["path"], dst)
        f.update(path=dst, name=os.path.basename(dst), save="kept")
    names = ", ".join(f["name"] for f in big)
    note = (f"Too big to hand over to Shortcuts, so kept in the Files app: On My iPhone > a-Shell > Tapsave "
            f"({names}). Move it to Photos from there (Share > Save Video).")
    result["message"] = (result.get("message", "") + "\n\n" + note).strip()


class ArgsError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # report to the shortcut instead of exiting inside a-Shell
        raise ArgsError(message)


def _peek(argv: list[str], flag: str) -> str | None:
    """Value of --flag in argv without parsing (parsing may fail)."""
    for i, a in enumerate(argv):
        if a == flag and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith(flag + "="):
            return a.split("=", 1)[1]
    return None


def _update_and_rerun(argv: list[str], cfg: dict) -> int | None:
    """The shortcut is newer than this program: install the newest program now and run the command
    with it, in this same process. Returns None when there is nothing newer to install."""
    if os.environ.get("TAPSAVE_RERUN") or "--no-update" in argv:
        return None
    st = updater.check(cfg, force=True)
    if not updater.code_update_available(st):
        return None
    try:
        updater.apply_code_update(cfg, st["manifest"])
    except Exception as e:
        print(f"[tapsave] could not update: {e}", file=sys.stderr)
        return None
    import importlib
    os.environ["TAPSAVE_RERUN"] = "1"
    env.purge_modules(("tapsave",))
    new_cli = importlib.import_module("tapsave.cli")
    return new_cli.main(argv)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    sc_version = _peek(argv, "--sc-version")
    behind = bool(sc_version) and updater.is_newer(sc_version, __version__)
    i18n.set_lang(_peek(argv, "--lang") or i18n.detect(None))
    try:
        args = build_parser().parse_args(argv)
    except ArgsError as e:
        if behind:
            rerun = _update_and_rerun(argv, config.load())
            if rerun is not None:
                return rerun
        hint = (f"\n\nThe shortcut ({sc_version}) is newer than Tapsave ({__version__}). "
                "Choose More > Update, then try again.") if behind else ""
        result = shortcut.make_result("error", i18n.tr(f"{e}{hint}"), title="Tapsave")
        print(f"tapsave: error: {e}", file=sys.stderr)
        shortcut.send(_peek(argv, "--shortcut"), result)
        return 2
    if args.command == "version":
        print(__version__)
        return 0
    cfg = config.load()
    i18n.set_lang(args.lang or i18n.detect(cfg.get("lang")))
    if behind and not args.no_update and args.command not in ("update", "setup"):
        rerun = _update_and_rerun(argv, cfg)
        if rerun is not None:
            return rerun
    try:  # keep the copy in $SHORTCUTS (used by the quick link tools) up to date
        env.sync_shortcuts_mirror(INSTALL_DIR, __version__)
    except Exception:
        pass
    name = args.shortcut  # where to send the result (none = only print in a-Shell)
    upd: dict = {}
    if args.progress:
        args.emit = True
    ui.setup(quiet=args.emit, report=args.progress and env.is_ashell())
    if args.command in TASK_TITLES:
        ui.begin(TASK_TITLES[args.command])

    try:
        if not args.no_update and args.command in DOWNLOAD_CMDS + ("resume", "info", "sync", "thumb"):
            upd = updater.auto(cfg, args.sc_version)
        if args.command in DOWNLOAD_CMDS:
            result = cmd_download(args, cfg)
        else:
            result = COMMANDS[args.command](args, cfg)
    except ValueError as e:  # bad argument formats etc.
        result = shortcut.make_result("error", str(e))
    except Exception as e:
        log = env.data_path("state", "last-error.txt")
        try:
            os.makedirs(os.path.dirname(log), exist_ok=True)
            with open(log, "w", encoding="utf-8") as f:
                traceback.print_exc(file=f)
        except OSError:
            pass
        if not ui.S.screen:
            traceback.print_exc()
        result = shortcut.make_result("error", f"Unexpected error: {e}\n(details: tapsave-data/state/last-error.txt)")

    if upd.get("shortcut_update") and "shortcut_update" not in result:
        result["shortcut_update"] = upd["shortcut_update"]
    if upd.get("code_updated") and result["status"] != "ok":
        # a successful save only shows a notification; the a-Shell screen already showed the update
        result["message"] = (result.get("message", "") +
                             f"\n\nUpdated Tapsave to {upd['code_updated']} (takes effect next run)").strip()

    keep_big_files(result, cfg)
    failed = result["status"] == "error"
    if failed and not result.get("title"):  # the shortcut shows "Error: <title>"
        result["title"] = ERROR_TITLES.get(args.command, "Tapsave")
    # Translate what the user sees (results are made in English; see i18n.py)
    for k in ("title", "message"):
        if result.get(k):
            result[k] = i18n.tr(result[k])
    if failed and not cfg.get("return_on_error", True):
        name = None  # stay in a-Shell so the log can be read
    where = {"photos": "Photos", "files": "Files", "share": "Share", "kept": "a-Shell folder"}
    lines = [f"{os.path.getsize(f['path']) / 1e6:5.1f} MB → {i18n.tr(where.get(f['save'], f['save']))}  {f['name']}"
             for f in result.get("files", []) if os.path.exists(f["path"])]
    if failed or (result.get("message") and result["status"] != "info"):
        lines += result.get("message", "").split("\n")[:6]
    ui.finish(not failed, lines, result.get("title", ""))
    ui.close()
    if args.emit:
        print(shortcut.encode_payload(result))
        name = None  # the shortcut reads the payload from the command output
    shortcut.send(name, result)
    return 1 if failed else 0
