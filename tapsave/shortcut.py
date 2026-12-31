"""Passing results back to the shortcut

a-Shell re-launches the same shortcut with
`open shortcuts://run-shortcut?name=<name>&input=text&text=<payload>`.

Payload format: "tapsave-result:" + base64url(JSON)
- base64url characters (A-Z a-z 0-9 - _) are not touched by URL encoding, so the shortcut receives
  the same string whether or not Shortcuts URL-decodes it.
- The JSON is padded with spaces to a multiple of 3 bytes so no "=" padding appears.
- The shortcut replaces "-" with "+" and "_" with "/" before Base64-decoding.
"""

from __future__ import annotations

import base64
import json
import os
import urllib.parse

from . import env

PREFIX = "tapsave-result:"
MAX_URL = 60000


def encode_payload(result: dict) -> str:
    # Leave out an empty message: the shortcut shows a "Note" alert whenever the key has a value
    if not str(result.get("message") or "").strip():
        result = {k: v for k, v in result.items() if k != "message"}
    raw = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    raw += b" " * ((3 - len(raw) % 3) % 3)
    return PREFIX + base64.urlsafe_b64encode(raw).decode("ascii")


def decode_payload(text: str) -> dict:
    assert text.startswith(PREFIX)
    b = text[len(PREFIX):].replace("-", "+").replace("_", "/")
    return json.loads(base64.b64decode(b).decode("utf-8"))


def callback_url(name: str, result: dict) -> str:
    return ("shortcuts://run-shortcut?name=" + urllib.parse.quote(name, safe="")
            + "&input=text&text=" + encode_payload(result))


def file_entry(path: str, save: str) -> dict:
    return {"path": os.path.abspath(path), "name": os.path.basename(path), "save": save}


def make_result(status: str, message: str = "", *, title: str = "", files=None,
                extra: dict | None = None) -> dict:
    res = {"tapsave": 1, "status": status, "title": title, "message": message,
           "files": files or []}
    if extra:
        res.update(extra)
    return res


def send(name: str | None, result: dict) -> None:
    """Save the result and, if a name is given, return to that shortcut."""
    try:
        env.save_json(env.data_path("state", "last-result.json"), result)
    except OSError:
        pass  # e.g. inside the a-Shell extension, where ~/Documents is not available
    if not name:
        return
    url = callback_url(name, result)
    if len(url) > MAX_URL:
        # Too long: drop the file list and only report the count
        slim = dict(result, files=result["files"][:1],
                    message=result.get("message", "") + f"\n({len(result['files'])} files. The rest are in the tapsave-outbox folder)")
        url = callback_url(name, slim)
    env.open_url(url)
