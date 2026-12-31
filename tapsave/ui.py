"""What a-Shell shows while Tapsave works

In a-Shell the screen is redrawn as a small status card instead of scrolling log lines:

    Tapsave
    ─────────────────────────────
    Saving video
    YouTube · Me at the zoo

    ● Downloading
    ██████████████░░░░░░░░  64%
    2.3 MB/s · 0:04 left

    · Trying gallery-dl
    ─────────────────────────────

Elsewhere (a normal terminal, tests, the a-Shell extension) the same calls print plain lines.
TAPSAVE_UI=screen or TAPSAVE_UI=plain forces a mode.
"""

from __future__ import annotations

import os
import shutil
import sys
import time

from . import env
from .i18n import tr

BOLD, DIM, RED, GREEN, CYAN, RESET = "\033[1m", "\033[2m", "\033[31m", "\033[32m", "\033[36m", "\033[0m"
# Cursor home, clear the screen, and clear the scrollback (so old runs do not pile up in a-Shell)
CLEAR = "\033[H\033[2J\033[3J"


class _State:
    def __init__(self):
        self.screen = False
        self.quiet = False
        self.task = ""
        self.icon = ""
        self.frame = 0
        self.subtitle = ""
        self.stage = ""
        self.pct: float | None = None
        self.detail = ""
        self.notes: list[str] = []
        self.result: list[str] = []
        self.result_ok: bool | None = None
        self.last_draw = 0.0
        self.report = False      # report to Shortcuts with a-Shell's `progress` command
        self.last_report = 0.0


S = _State()


def setup(quiet: bool = False, report: bool = False) -> None:
    """Choose the mode. Called once by the CLI.

    report: running under a-Shell's "Execute Long Command"; nothing is shown on screen, and progress is
    reported to Shortcuts with the `progress` command (`progress P% text`, `progress --title text`)."""
    mode = os.environ.get("TAPSAVE_UI")
    S.quiet = quiet or report
    S.report = report
    # a-Shell's output may not look like a terminal to Python, so do not require isatty() there
    S.screen = not quiet and (mode == "screen" or (mode != "plain" and env.is_ashell()))
    if S.screen:
        if env.is_ashell():
            env.run_command("clear")         # a-Shell's own clear also resets its scrollback
            env.run_command("hideKeyboard")  # keep the keyboard out of the way
        sys.stdout.write(CLEAR + "\033[?25l")  # hide the cursor
        _draw(force=True)


def close() -> None:
    if S.screen:
        sys.stdout.write("\033[?25h")
        sys.stdout.flush()


def _width() -> int:
    return max(30, min(shutil.get_terminal_size((40, 20)).columns, 60))


def _dw(ch: str) -> int:
    """Display width of a character (CJK and emoji take two cells)."""
    import unicodedata
    if ch in "\u200d\ufe0f" or unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in "WF" else 1


def _fit(text: str, n: int) -> str:
    """Cut to n display cells (with …) and pad to exactly n."""
    text = " ".join(str(text).split())
    out, w = "", 0
    for ch in text:
        cw = _dw(ch)
        if w + cw > n - (1 if sum(_dw(c) for c in text) > n else 0):
            out += "…"
            w += 1
            break
        out += ch
        w += cw
    return out + " " * max(0, n - w)


def _cut(text: str, n: int) -> str:
    return _fit(text, n).rstrip()


LOGO = ["▀█▀ ▄▀█ █▀█ █▀ ▄▀█ █ █ █▀▀",
        " █  █▀█ █▀▀ ▄█ █▀█ ▀▄▀ ██▄"]
SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def _draw(force: bool = False) -> None:
    now = time.time()
    if not force and now - S.last_draw < 0.25:
        return
    S.last_draw = now
    S.frame = getattr(S, "frame", 0) + 1
    w = _width()
    inner = w - 4  # "│ " + text + " │"

    def row(text: str = "", style: str = "") -> str:
        body = _fit(text, inner)
        return DIM + "│ " + RESET + (style + body + RESET if style else body) + DIM + " │" + RESET

    from . import __version__
    lines = [CYAN + LOGO[0] + RESET, CYAN + LOGO[1] + RESET + DIM + f"  {__version__}" + RESET] if w >= 32 else \
        [BOLD + "Tapsave" + RESET]
    lines.append(DIM + "╭" + "─" * (w - 2) + "╮" + RESET)
    lines.append(row((S.icon + " " if S.icon else "") + (S.task or "Tapsave"), BOLD))
    if S.subtitle:
        lines.append(row(S.subtitle, DIM))
    lines.append(DIM + "├" + "─" * (w - 2) + "┤" + RESET)
    if S.result_ok is None:
        spin = SPIN[S.frame % len(SPIN)]
        lines.append(row(f"{spin} {S.stage or tr('Working')}"))
        if S.pct is not None:
            bar_w = inner - 6
            fill = int(bar_w * min(max(S.pct, 0), 100) / 100)
            bar = "█" * fill + "░" * (bar_w - fill)
            lines.append(DIM + "│ " + RESET + CYAN + bar[:fill] + RESET + DIM + bar[fill:] + RESET
                         + f" {S.pct:4.0f}%" + DIM + " │" + RESET)
        if S.detail:
            lines.append(row(S.detail, DIM))
    else:
        lines.append(row(tr("✓ Done") if S.result_ok else tr("✕ Failed"), (GREEN if S.result_ok else RED) + BOLD))
        for x in S.result:
            lines.append(row(x))
    lines.append(DIM + "╰" + "─" * (w - 2) + "╯" + RESET)
    for n in S.notes[-3:]:
        lines.append(DIM + "  · " + _cut(n, w - 4) + RESET)
    sys.stdout.write(CLEAR + "\n".join(lines) + "\n")
    sys.stdout.flush()


def _progress_cmd(args: str, force: bool = False) -> None:
    if not S.report:
        return
    if not force:  # percentage updates: about once a second is enough for Shortcuts
        now = time.time()
        if now - S.last_report < 1.0:
            return
        S.last_report = now
    env.run_command("progress " + args)


def _q(text: str) -> str:
    """Quote for ios_system: single quotes, without quotes inside."""
    return "'" + " ".join(str(text).replace("'", "").split())[:200] + "'"


def _plain(text: str, err: bool = False) -> None:
    if not S.quiet:
        print(text, file=sys.stderr if err else sys.stdout)


# --------------------------------------------------------------------------
# API used by the rest of Tapsave
# --------------------------------------------------------------------------

ICONS = (("ringtone", "🔔"), ("video", "🎬"), ("audio", "🎵"), ("images", "📷"), ("post", "📱"), ("playlist", "📃"),
         ("thumbnail", "📷"), ("qr", "🔳"), ("subscriptions", "📺"), ("updat", "🔄"), ("setting up", "📦"),
         ("test", "🧪"), ("compress", "🎥"), ("gif", "🎥"), ("trim", "🎥"), ("convert", "🎥"),
         ("extract", "🎵"), ("metadata", "🎥"), ("resum", "🔄"))


def begin(task: str, subtitle: str = "") -> None:
    low = task.lower()
    task, subtitle = tr(task), tr(subtitle)
    S.icon = next((icon for word, icon in ICONS if word in low), "⚡")
    S.task, S.subtitle, S.stage, S.pct, S.detail = task, subtitle, tr("Starting"), None, ""
    S.notes, S.result, S.result_ok = [], [], None
    _progress_cmd("--title " + _q(task), force=True)
    _progress_cmd("--indeterminate " + _q(subtitle or "Starting"), force=True)
    if S.screen:
        _draw(force=True)
    else:
        _plain(f"== {task}" + (f" | {subtitle}" if subtitle else ""))


def item(subtitle: str) -> None:
    """The thing being worked on now (a URL, a title, a file name)."""
    S.subtitle = subtitle
    _progress_cmd("--indeterminate " + _q(subtitle), force=True)
    if S.screen:
        _draw(force=True)
    else:
        _plain(f"\n> {subtitle}")


def stage(text: str) -> None:
    text = tr(text)
    S.stage, S.pct, S.detail = text, None, ""
    _progress_cmd("--indeterminate " + _q(text), force=True)
    if S.screen:
        _draw(force=True)
    else:
        _plain(f"* {text}")


def progress(done: float, total: float | None, speed: float | None = None, eta: float | None = None,
             stage_text: str = "Downloading") -> None:
    stage_text = tr(stage_text)
    S.stage = stage_text
    S.pct = done / total * 100 if total else None
    parts = []
    if speed:
        parts.append(f"{speed / 1e6:.1f} MB/s")
    if eta is not None:
        parts.append(tr("{time} left").format(time=f"{int(eta) // 60}:{int(eta) % 60:02d}"))
    parts.append(tr("{done} of {total}").format(done=f"{done / 1e6:.1f} MB", total=f"{total / 1e6:.1f} MB")
                 if total else f"{done / 1e6:.1f} MB")
    S.detail = " · ".join(parts)
    if S.pct is not None:
        _progress_cmd(f"{int(S.pct)}% " + _q(f"{stage_text} · {S.detail}"))
    else:
        _progress_cmd("--indeterminate " + _q(f"{stage_text} · {S.detail}"))
    if S.screen:
        _draw()
    elif not S.quiet:
        pct = f"{S.pct:5.1f}%" if S.pct is not None else ""
        sys.stdout.write(f"\r  {pct} {S.detail}   ")
        sys.stdout.flush()


def progress_done() -> None:
    S.pct, S.detail = None, ""
    if not S.screen and not S.quiet:
        sys.stdout.write("\n")


def note(text: str) -> None:
    text = tr(text)
    if S.notes and S.notes[-1] == text:
        return
    S.notes.append(text)
    if S.screen:
        _draw(force=True)
    else:
        _plain(f"  {text}")


def warn(text: str) -> None:
    text = tr(text)
    S.notes.append(text.split("\n")[0])
    if S.screen:
        _draw(force=True)
    else:
        _plain(f"! {text}", err=True)


def finish(ok: bool, lines: list[str], title: str = "") -> None:
    lines, title = [tr(x) for x in lines], tr(title)
    S.result_ok, S.result, S.pct = ok, lines, None
    _progress_cmd("--done", force=True)
    if title:
        S.subtitle = title
    if S.screen:
        if ok:
            S.result.append("")
            S.result.append(tr("Returning to Shortcuts…"))
        _draw(force=True)
    else:
        _plain(("\n" + tr("Done") if ok else "\n" + tr("Failed")) + "".join("\n  " + x for x in lines), err=not ok)


def text(body: str) -> None:
    """Text that is shown in the shortcut afterwards (lists, settings): print it only in plain mode."""
    if not S.screen:
        _plain(body)


class YtdlpLogger:
    """yt-dlp logger: hide its debug/info chatter, show warnings and errors as notes."""

    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    # Technical warnings that do not need the user's attention
    QUIET = ("ffprobe", "JavaScript", "PO Token", "po_token", "formats may be missing", "--ffmpeg-location",
             "nsig", "n challenge", "impersonat", "Falling back", "falling back")

    def warning(self, msg):
        msg = str(msg).replace("WARNING: ", "")
        if any(q in msg for q in self.QUIET):
            return
        note(_cut(msg, 120))

    def error(self, msg):
        warn(_cut(str(msg).replace("ERROR: ", ""), 160))
