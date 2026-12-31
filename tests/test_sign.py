import email.message
import hashlib
import os
import sys
import unittest
import urllib.error

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "dev"))
import sign_shortcut as ss  # noqa: E402

PLIST = b'<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>a</key><string>b</string></dict></plist>'
SIGNED = b"AEA1" + b"\x00" * 60


def headers(**kw):
    h = email.message.Message()
    for k, v in kw.items():
        h[k.replace("_", "-")] = v
    return h


class Resp:
    def __init__(self, status, data, **hdr):
        self.status, self.data, self.headers = status, data, headers(**hdr)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def read(self):
        return self.data


def http_error(code, ctype, body=b""):
    import io
    return urllib.error.HTTPError("u", code, "x", headers(Content_Type=ctype), io.BytesIO(body))


class SignTest(unittest.TestCase):
    def run_sign(self, responses, **kw):
        sent, waits = [], []

        def opener(req):
            sent.append(req)
            r = responses.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        out = ss.sign(PLIST, "Tapsave", opener=opener, sleep=waits.append, **kw)
        return out, sent, waits

    def test_success_with_checksums(self):
        body = ss.to_binary(PLIST)
        ok = Resp(200, SIGNED, Content_Type="application/octet-stream",
                  X_Shortcut_Input_SHA256=hashlib.sha256(body).hexdigest(),
                  X_Shortcut_Signed_SHA256=hashlib.sha256(SIGNED).hexdigest())
        out, sent, _ = self.run_sign([ok])
        self.assertEqual(out, SIGNED)
        self.assertEqual(sent[0].full_url, "https://sign.shortcuty.app/api/v1/sign")
        self.assertEqual(sent[0].data[:8], b"bplist00")
        self.assertEqual(sent[0].get_header("X-filename"), "Tapsave.shortcut")

    def test_checksum_mismatch(self):
        bad = Resp(200, SIGNED, Content_Type="application/octet-stream", X_Shortcut_Signed_SHA256="00")
        with self.assertRaises(ss.SignError):
            self.run_sign([bad])

    def test_retries_firewall_page_then_succeeds(self):
        out, sent, waits = self.run_sign([http_error(403, "text/html"), http_error(503, "application/json"),
                                          Resp(200, SIGNED, Content_Type="application/octet-stream")])
        self.assertEqual((out, len(sent), waits), (SIGNED, 3, [5, 10]))

    def test_input_error_is_not_retried(self):
        with self.assertRaises(ss.SignError) as cm:
            self.run_sign([http_error(422, "application/json", b'{"error":{"code":"invalid_workflow"}}')])
        self.assertIn("invalid_workflow", str(cm.exception))

    def test_unsigned_output_rejected(self):
        with self.assertRaises(ss.SignError):
            self.run_sign([Resp(200, b"bplist00...", Content_Type="application/octet-stream")])

    def test_gives_up(self):
        with self.assertRaises(ss.SignError):
            self.run_sign([http_error(429, "application/json")] * 2, attempts=2)

    def test_requires_xml_source(self):
        with self.assertRaises(ss.SignError):
            ss.sign(b"bplist00", "x")

    def test_hubsign_needs_key(self):
        os.environ.pop("ROUTINEHUB_API_KEY", None)
        with self.assertRaises(ss.SignError):
            ss.request_for("hubsign", "x", PLIST)


if __name__ == "__main__":
    unittest.main()
