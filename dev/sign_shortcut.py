#!/usr/bin/env python3
"""Sign a shortcut without a Mac, using a signing service.

    python3 dev/sign_shortcut.py [src/Tapsave.plist] [-o dist/Tapsave.shortcut] [--service shortcuty]

iOS only imports shortcuts signed by Apple, and Apple only signs them through `shortcuts sign` on a Mac
that is logged in to an Apple ID. A signing service runs such a Mac and returns the signed file.

Services:
  shortcuty   https://sign.shortcuty.app/  free, no key
              (API: https://github.com/Shortcuty/Signing-Server-API-Documentation)
  hubsign     RoutineHub's HubSign, needs an API key (env ROUTINEHUB_API_KEY, Developer membership)
  <URL>       your own server (e.g. https://github.com/scaxyz/shortcut-signing-server)

These are third-party services: the shortcut is sent to them. Tapsave's shortcut is public anyway.
A signed shortcut is an Apple Encrypted Archive and starts with the bytes "AEA1"; anything else is rejected.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
USER_AGENT = "tapsave-release"
SIGNED_MAGIC = b"AEA1"
ACCEPTED_TYPES = ("application/octet-stream", "application/x-plist", "application/x-apple-shortcut")


class SignError(Exception):
    pass


def multipart(fields: dict, file_field: str, filename: str, data: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    out = b""
    for k, v in fields.items():
        out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n").encode()
    out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{filename}\"\r\n"
            "Content-Type: application/octet-stream\r\n\r\n").encode() + data + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return out, f"multipart/form-data; boundary={boundary}"


def to_binary(plist: bytes) -> bytes:
    import plistlib
    return plistlib.dumps(plistlib.loads(plist), fmt=plistlib.FMT_BINARY, sort_keys=True)


def request_for(service: str, name: str, plist: bytes) -> tuple[str, bytes, str]:
    """(URL, body, content type) for a service."""
    if service == "shortcuty":
        # https://github.com/Shortcuty/Signing-Server-API-Documentation : raw upload of the workflow bytes.
        # Sent as a binary plist: the XML text contains shell commands, which web firewalls tend to block.
        return "https://sign.shortcuty.app/api/v1/sign", to_binary(plist), "application/octet-stream"
    if service == "hubsign":
        key = os.environ.get("ROUTINEHUB_API_KEY")
        if not key:
            raise SignError("hubsign needs the ROUTINEHUB_API_KEY environment variable")
        body, ctype = multipart({"shortcut_name": name, "api_key": key}, "shortcut_file", f"{name}.shortcut", plist)
        return "https://routinehub.co/api/v1/sign-shortcut", body, ctype
    if service.startswith(("http://", "https://")):
        body, ctype = multipart({}, "file", f"{name}.shortcut", plist)
        return service, body, ctype
    raise SignError(f"unknown service: {service}")


def retryable(code: int, ctype: str) -> bool:
    # Busy or failing servers, and HTML pages (e.g. a Cloudflare challenge) are worth another try
    return code == 429 or code >= 500 or (ctype.startswith("text/html") and code in (200, 403))


def sign(plist: bytes, name: str, service: str = "shortcuty", attempts: int = 4, backoff: float = 5,
         opener=None, sleep=time.sleep) -> bytes:
    if not plist.lstrip().startswith(b"<?xml"):
        raise SignError("expected an XML plist (src/Tapsave.plist)")
    url, body, ctype = request_for(service, name, plist)
    open_ = opener or (lambda req: urllib.request.urlopen(req, timeout=120))
    last = ""
    for attempt in range(1, attempts + 1):
        headers = {"Content-Type": ctype, "User-Agent": USER_AGENT}
        if ctype == "application/octet-stream":
            headers["X-Filename"] = f"{name}.shortcut"
        req = urllib.request.Request(url, data=body, method="POST", headers=headers)
        try:
            with open_(req) as r:
                code, hdrs, data = r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            code, hdrs, data = e.code, e.headers, e.read()
        except (urllib.error.URLError, OSError) as e:
            code, hdrs, data = 0, {}, str(e).encode()
        rtype = (hdrs.get("Content-Type") if hdrs else "") or ""
        if code == 200 and data[:4] == SIGNED_MAGIC:
            # Shortcuty reports checksums of what it received and returned; check them when present
            want_in = hdrs.get("X-Shortcut-Input-SHA256")
            want_out = hdrs.get("X-Shortcut-Signed-SHA256")
            raw_upload = ctype == "application/octet-stream"  # body is exactly the workflow bytes
            if want_in and raw_upload and want_in.lower() != hashlib.sha256(body).hexdigest():
                raise SignError("the service signed different bytes than were sent")
            if want_out and want_out.lower() != hashlib.sha256(data).hexdigest():
                raise SignError("the signed file was damaged in transit")
            return data
        last = f"HTTP {code} {rtype}: {data[:200]!r}"
        if code == 200 and rtype.split(";")[0] in ACCEPTED_TYPES:
            raise SignError(f"the service returned a file that is not signed ({data[:4]!r})")
        if attempt < attempts and (code == 0 or retryable(code, rtype)):
            print(f"signing failed ({last[:80]}), retrying in {backoff:g} s", file=sys.stderr)
            sleep(backoff)
            backoff *= 2
            continue
        break
    raise SignError(f"{service} did not sign the shortcut: {last}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Sign a shortcut with a signing service")
    ap.add_argument("plist", nargs="?", default=os.path.join(ROOT, "src", "Tapsave.plist"))
    ap.add_argument("-o", "--output", default=os.path.join(ROOT, "dist", "Tapsave.shortcut"))
    ap.add_argument("--service", default=os.environ.get("SIGNING_SERVICE", "shortcuty"))
    ap.add_argument("--name", default=None, help="shortcut name (default: the file name)")
    a = ap.parse_args(argv)
    name = a.name or os.path.splitext(os.path.basename(a.plist))[0]
    with open(a.plist, "rb") as f:
        plist = f.read()
    try:
        signed = sign(plist, name, a.service)
    except SignError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    os.makedirs(os.path.dirname(os.path.abspath(a.output)), exist_ok=True)
    with open(a.output, "wb") as f:
        f.write(signed)
    print(f"Signed with {a.service}: {a.output} ({len(signed)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
