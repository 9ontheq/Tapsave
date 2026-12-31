"""Converting files that are already on the iPhone (videos, audio, photos) with a-Shell's ffmpeg

The shortcut copies the chosen files into $SHORTCUTS with a-Shell's "Put File"; `tapsave convert <op>`
picks them up (or takes paths as arguments), converts them, and returns the results.

Operations:
  compress  fit a video under a size (default 25 MB, e.g. for LINE / Discord / mail)
  gif       animated GIF (optionally a section only)
  trim      keep a section without re-encoding (--section 1:00-2:30)
  audio     extract the audio track (m4a by default, or -a mp3 ...)
  h264      re-encode to H.264 + AAC mp4 for old devices / Windows / web uploads
  ringtone  ringtone (m4a, up to 30 seconds, short fades; optionally --section)
  strip     remove metadata such as the GPS location (video: no re-encoding; JPEG: lossless)
"""

from __future__ import annotations

import os
import re
import shutil
import sys

from . import env, ui

OPS = ("compress", "gif", "trim", "audio", "h264", "strip", "ringtone")
RINGTONE_MAX = 30  # seconds; iPhone ringtones are at most 30 seconds
VIDEO_IN = {"mp4", "mov", "m4v", "mkv", "webm", "avi", "3gp"}
AUDIO_IN = {"m4a", "mp3", "aac", "wav", "flac", "ogg", "opus", "caf", "aiff"}
JPEG_IN = {"jpg", "jpeg"}

AUDIO_CODECS = {"m4a": ("m4a", "-c:a aac -b:a 192k"), "mp3": ("mp3", "-c:a libmp3lame -q:a 2"),
                "opus": ("opus", "-c:a libopus -b:a 128k"), "flac": ("flac", "-c:a flac"),
                "wav": ("wav", "-c:a pcm_s16le"), "best": ("m4a", "-c:a aac -b:a 256k")}


class ConvertFailed(Exception):
    pass


def ext_of(path: str) -> str:
    return path.rsplit(".", 1)[-1].lower() if "." in os.path.basename(path) else ""


def out_path(src: str, out_dir: str, suffix: str, ext: str) -> str:
    stem = os.path.splitext(os.path.basename(src))[0]
    p = os.path.join(out_dir, f"{stem}{suffix}.{ext}")
    i = 2
    while os.path.exists(p):
        p = os.path.join(out_dir, f"{stem}{suffix} ({i}).{ext}")
        i += 1
    return p


def ffmpeg(args: str) -> bool:
    return env.run_command("ffmpeg -nostdin -y -hide_banner -loglevel error " + args) == 0


def duration(path: str) -> float:
    """Length in seconds (ffmpeg's banner, then mutagen). 0 if unknown."""
    rc, out = env.run_capture(f'ffmpeg -nostdin -hide_banner -i "{path}"')
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", out)
    if m:
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    try:
        import mutagen
        f = mutagen.File(path)
        return float(f.info.length) if f and f.info else 0.0
    except Exception:
        return 0.0


def compress_plan(seconds: float, target_mb: float, audio_kbps: int = 128) -> tuple[int, int]:
    """(video kbps, max height) for a target size. Pure function.

    Leaves ~5% for container overhead, and lowers the resolution when the bitrate gets small so the
    result still looks acceptable."""
    if seconds <= 0:
        raise ConvertFailed("could not read the video length")
    total_kbps = target_mb * 8 * 1024 * 0.95 / seconds
    video = int(total_kbps - audio_kbps)
    if video < 100:
        raise ConvertFailed(f"{target_mb:g} MB is too small for {seconds / 60:.1f} minutes of video")
    height = 1080 if video >= 4000 else 720 if video >= 1500 else 540 if video >= 800 else 360
    return video, height


def section_args(section: str) -> str:
    """'1:00-2:30' -> '-ss 60 -to 150' (only the first section)."""
    if not section:
        return ""
    from .media import parse_sections
    start, end = parse_sections(section)[0]
    return f"-ss {start:g}" + (f" -to {end:g}" if end != float("inf") else "")


def _h264(src: str, dst: str, extra_in: str, vf: str, vkbps: int | None, abr: str) -> None:
    """Encode with the iPhone's hardware encoder (VideoToolbox), falling back to libx264."""
    vf_arg = f'-vf "{vf}"' if vf else ""
    common = f'{extra_in} -i "{src}" {vf_arg} -c:a aac -b:a {abr} -movflags +faststart -pix_fmt yuv420p'
    rate = f"-b:v {vkbps}k -maxrate {int(vkbps * 1.3)}k -bufsize {vkbps * 2}k" if vkbps else ""
    attempts = [f"-c:v h264_videotoolbox {rate or '-q:v 60'} -allow_sw 1",
                f"-c:v libx264 -preset veryfast {rate or '-crf 23'}"]
    for enc in attempts:
        if ffmpeg(f'{common} {enc} "{dst}"') and os.path.exists(dst) and os.path.getsize(dst) > 0:
            return
        if os.path.exists(dst):
            os.remove(dst)
    raise ConvertFailed("ffmpeg could not encode the video")


def strip_jpeg(data: bytes) -> bytes:
    """Remove EXIF / XMP / comments from a JPEG without re-encoding. Pure function."""
    if data[:2] != b"\xff\xd8":
        raise ConvertFailed("not a JPEG file")
    out, i = bytearray(b"\xff\xd8"), 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            raise ConvertFailed("broken JPEG")
        marker = data[i + 1]
        if marker == 0xDA:  # start of scan: the rest is image data
            out += data[i:]
            return bytes(out)
        length = int.from_bytes(data[i + 2:i + 4], "big")
        seg = data[i:i + 2 + length]
        # APP1 (EXIF/XMP), APP13 (Photoshop/IPTC), COM: drop. Keep APP0 (JFIF), APP2 (ICC colour) etc.
        if marker not in (0xE1, 0xED, 0xFE):
            out += seg
        i += 2 + length
    raise ConvertFailed("broken JPEG")


def convert_one(op: str, src: str, out_dir: str, *, target_mb: float = 25, section: str = "",
                audio_format: str = "m4a", gif_width: int = 480, gif_fps: int = 12) -> tuple[str, str]:
    """Convert one file. Returns (output path, kind) where kind is video | image | audio | file."""
    ext = ext_of(src)
    os.makedirs(out_dir, exist_ok=True)
    is_video = ext in VIDEO_IN
    if op in ("compress", "gif", "h264") and not is_video:
        raise ConvertFailed(f"{os.path.basename(src)} is not a video")
    if op == "strip":
        if ext in JPEG_IN:
            dst = out_path(src, out_dir, "", "jpg")
            with open(src, "rb") as f:
                data = strip_jpeg(f.read())
            with open(dst, "wb") as f:
                f.write(data)
            return dst, "image"
        if not (is_video or ext in AUDIO_IN):
            raise ConvertFailed(f"{os.path.basename(src)}: only videos, audio and JPEG photos are supported "
                                "(the shortcut converts other photos itself)")
        dst = out_path(src, out_dir, "", "mp4" if ext in ("mov", "m4v") else ext)
        if not ffmpeg(f'-i "{src}" -map 0 -map_metadata -1 -map_chapters -1 -c copy "{dst}"'):
            raise ConvertFailed("ffmpeg could not rewrite the file")
        return dst, "video" if is_video else "audio"
    if op == "trim":
        if not section:
            raise ConvertFailed("trim needs --section, e.g. 0:10-0:40")
        dst = out_path(src, out_dir, "_trim", "mp4" if is_video and ext in ("mov", "m4v") else ext)
        if not ffmpeg(f'{section_args(section)} -i "{src}" -map 0 -c copy -avoid_negative_ts make_zero "{dst}"'):
            raise ConvertFailed("ffmpeg could not cut the file")
        return dst, "video" if is_video else "audio"
    if op == "audio":
        if not (is_video or ext in AUDIO_IN):
            raise ConvertFailed(f"{os.path.basename(src)} has no audio track")
        out_ext, codec = AUDIO_CODECS.get(audio_format, AUDIO_CODECS["m4a"])
        dst = out_path(src, out_dir, "", out_ext)
        sec = section_args(section)
        if out_ext == "m4a" and ffmpeg(f'{sec} -i "{src}" -vn -c:a copy "{dst}"'):
            return dst, "audio"  # AAC already: no re-encoding
        if os.path.exists(dst):
            os.remove(dst)
        if not ffmpeg(f'{sec} -i "{src}" -vn {codec} "{dst}"'):
            raise ConvertFailed("ffmpeg could not extract the audio")
        return dst, "audio"
    if op == "gif":
        dst = out_path(src, out_dir, "", "gif")
        vf = (f"fps={gif_fps},scale='min({gif_width},iw)':-2:flags=lanczos,split[a][b];"  # never enlarged
              f"[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4")
        if not ffmpeg(f'{section_args(section)} -i "{src}" -filter_complex "{vf}" -loop 0 "{dst}"'):
            raise ConvertFailed("ffmpeg could not make the GIF")
        return dst, "image"
    if op == "h264":
        dst = out_path(src, out_dir, "_h264", "mp4")
        _h264(src, dst, section_args(section), "", None, "160k")
        return dst, "video"
    if op == "compress":
        seconds = duration(src)
        if section:
            from .media import parse_sections
            start, end = parse_sections(section)[0]
            seconds = min(seconds, end) - start if seconds else end - start
        if os.path.getsize(src) <= target_mb * 1024 * 1024 and not section:
            dst = out_path(src, out_dir, "", ext)
            shutil.copy2(src, dst)
            ui.note(f"{os.path.basename(src)} is already under {target_mb:g} MB")
            return dst, "video"
        vkbps, height = compress_plan(seconds, target_mb, 96)
        dst = out_path(src, out_dir, f"_{target_mb:g}MB", "mp4")
        vf = f"scale=-2:'min({height},ih)'"
        ui.stage(f"Compressing to ~{target_mb:g} MB ({vkbps} kbps, up to {height}p)")
        _h264(src, dst, section_args(section), vf, vkbps, "96k")
        size = os.path.getsize(dst) / 1024 / 1024
        if size > target_mb * 1.05:  # encoder overshoot: one more pass with a lower bitrate
            os.remove(dst)
            _h264(src, dst, section_args(section), vf, int(vkbps * target_mb / size * 0.92), "96k")
        return dst, "video"
    if op == "ringtone":
        if not (is_video or ext in AUDIO_IN):
            raise ConvertFailed(f"{os.path.basename(src)} is not a video or audio file")
        start, end = 0.0, float("inf")
        if section:
            from .media import parse_sections
            start, end = parse_sections(section)[0]
        length = duration(src)
        keep = min(RINGTONE_MAX, end - start, (length - start) if length > start else RINGTONE_MAX)
        fade = min(1.0, keep / 4)
        af = f"afade=t=in:d={min(0.3, keep / 10):.2f},afade=t=out:st={keep - fade:.2f}:d={fade:.2f}"
        dst = out_path(src, out_dir, " (ringtone)", "m4a")
        if not ffmpeg(f'-ss {start:g} -t {keep:.2f} -i "{src}" -vn -map_metadata -1 -af "{af}" '
                      f'-c:a aac -b:a 192k -ar 44100 "{dst}"'):
            raise ConvertFailed("ffmpeg could not make the ringtone")
        return dst, "ringtone"
    raise ConvertFailed(f"unknown operation: {op}")


def run(op: str, files: list[str], out_dir: str, **kw) -> tuple[list[tuple[str, str]], list[str]]:
    """Convert several files. Returns ([(path, kind)], [error messages])."""
    done, errors = [], []
    for i, f in enumerate(files, 1):
        ui.item(f"{os.path.basename(f)}" + (f" ({i} of {len(files)})" if len(files) > 1 else ""))
        try:
            done.append(convert_one(op, f, out_dir, **kw))
            ui.note(f"Made {os.path.basename(done[-1][0])}")
        except ConvertFailed as e:
            ui.warn(str(e))
            errors.append(f"{os.path.basename(f)}: {e}")
    return done, errors
