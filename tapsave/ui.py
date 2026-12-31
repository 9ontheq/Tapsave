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

BOLD, DIM, RED, GREEN, RESET = "\033[1m", "\033[2m", "\033[31m", "\033[32m", "\033[0m"
# Cursor home, clear the screen, and clear the scrollback (so old runs do not pile up in a-Shell)
CLEAR = "\033[H\033[2J\033[3J"


class _State:
    def __init__(self):
        self.screen = False
        self.quiet = False
        self.task = ""
        self.subtitle = ""
        self.stage = ""
        self.pct: float | None = None
        self.detail = ""
        self.notes: list[str] = []
        self.result: list[str] = []
        self.result_ok: bool | None = None
        self.last_draw = 0.0


S = _State()


def setup(quiet: bool = False) -> None:
    """Choose the mode. Called once by the CLI."""
    mode = os.environ.get("TAPSAVE_UI")
    S.quiet = quiet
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
    return max(28, min(shutil.get_terminal_size((40, 20)).columns, 60))


def _cut(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n - 1] + "…"


def _draw(force: bool = False) -> None:
    now = time.time()
    if not force and now - S.last_draw < 0.25:
        return
    S.last_draw = now
    w = _width()
    rule = DIM + "─" * w + RESET
    lines = [f"{BOLD}Tapsave{RESET}", rule]
    if S.task:
        lines.append(BOLD + _cut(S.task, w) + RESET)
    if S.subtitle:
        lines.append(DIM + _cut(S.subtitle, w) + RESET)
    lines.append("")
    if S.result_ok is None:
        if S.stage:
            lines.append("● " + _cut(S.stage, w - 2))
        if S.pct is not None:
            bar_w = w - 6
            fill = int(bar_w * min(max(S.pct, 0), 100) / 100)
            lines.append("█" * fill + DIM + "░" * (bar_w - fill) + RESET + f" {S.pct:3.0f}%")
        if S.detail:
            lines.append(DIM + _cut(S.detail, w) + RESET)
    else:
        mark = f"{GREEN}✓ Done{RESET}" if S.result_ok else f"{RED}✕ Failed{RESET}"
        lines.append(BOLD + mark + RESET)
        lines += [_cut(x, w) for x in S.result]
    if S.notes:
        lines.append("")
        lines += [DIM + "· " + _cut(n, w - 2) + RESET for n in S.notes[-3:]]
    lines.append(rule)
    sys.stdout.write(CLEAR + "\n".join(lines) + "\n")
    sys.stdout.flush()


def _plain(text: str, err: bool = False) -> None:
    if not S.quiet:
        print(text, file=sys.stderr if err else sys.stdout)


# --------------------------------------------------------------------------
# API used by the rest of Tapsave
# --------------------------------------------------------------------------

def begin(task: str, subtitle: str = "") -> None:
    S.task, S.subtitle, S.stage, S.pct, S.detail = task, subtitle, "Starting", None, ""
    S.notes, S.result, S.result_ok = [], [], None
    if S.screen:
        _draw(force=True)
    else:
        _plain(f"== {task}" + (f" | {subtitle}" if subtitle else ""))


def item(subtitle: str) -> None:
    """The thing being worked on now (a URL, a title, a file name)."""
    S.subtitle = subtitle
    if S.screen:
        _draw(force=True)
    else:
        _plain(f"\n> {subtitle}")


def stage(text: str) -> None:
    S.stage, S.pct, S.detail = text, None, ""
    if S.screen:
        _draw(force=True)
    else:
        _plain(f"* {text}")


def progress(done: float, total: float | None, speed: float | None = None, eta: float | None = None,
             stage_text: str = "Downloading") -> None:
    S.stage = stage_text
    S.pct = done / total * 100 if total else None
    parts = []
    if speed:
        parts.append(f"{speed / 1e6:.1f} MB/s")
    if eta is not None:
        parts.append(f"{int(eta) // 60}:{int(eta) % 60:02d} left")
    parts.append(f"{done / 1e6:.1f} MB" + (f" of {total / 1e6:.1f} MB" if total else ""))
    S.detail = " · ".join(parts)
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
    if S.notes and S.notes[-1] == text:
        return
    S.notes.append(text)
    if S.screen:
        _draw(force=True)
    else:
        _plain(f"  {text}")


def warn(text: str) -> None:
    S.notes.append(text.split("\n")[0])
    if S.screen:
        _draw(force=True)
    else:
        _plain(f"! {text}", err=True)


def finish(ok: bool, lines: list[str], title: str = "") -> None:
    S.result_ok, S.result, S.pct = ok, lines, None
    if title:
        S.subtitle = title
    if S.screen:
        if ok:
            S.result.append("")
            S.result.append(DIM + "Returning to Shortcuts…" + RESET)
        _draw(force=True)
    else:
        _plain(("\nDone" if ok else "\nFailed") + "".join("\n  " + x for x in lines), err=not ok)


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
