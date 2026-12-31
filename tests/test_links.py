import base64
import io
import os
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from email.message import Message
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from tapsave import cli, links, shortcut  # noqa: E402


class Resp:
    def __init__(self, body: str = ""):
        self.body = body.encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def read(self, n=-1):
        return self.body


def redirect(url, location, code=301):
    h = Message()
    h["Location"] = location
    return urllib.error.HTTPError(url, code, "Moved", h, None)


class CleanTest(unittest.TestCase):
    def test_generic(self):
        self.assertEqual(links.clean("https://example.com/a?id=1&utm_source=x&utm_medium=y&fbclid=z"),
                         "https://example.com/a?id=1")
        self.assertEqual(links.clean("https://example.com/a"), "https://example.com/a")

    def test_youtube_and_spotify(self):
        self.assertEqual(links.clean("https://youtu.be/abc?si=XYZ&t=30"), "https://youtu.be/abc?t=30")
        self.assertEqual(links.clean("https://www.youtube.com/watch?v=abc&si=1&feature=share"),
                         "https://www.youtube.com/watch?v=abc")
        self.assertEqual(links.clean("https://open.spotify.com/track/1?si=abc"), "https://open.spotify.com/track/1")

    def test_x_and_tiktok(self):
        self.assertEqual(links.clean("https://x.com/u/status/1?s=46&t=abc"), "https://x.com/u/status/1")
        self.assertEqual(links.clean("https://www.tiktok.com/@a/video/1?is_from_webapp=1&sender_device=pc"),
                         "https://www.tiktok.com/@a/video/1")
        # "t" is only tracking on X; elsewhere it is kept
        self.assertEqual(links.clean("https://example.com/?t=5"), "https://example.com/?t=5")

    def test_amazon(self):
        u = ("https://www.amazon.co.jp/%E5%95%86%E5%93%81/dp/B0ABCDEFGH/ref=sr_1_1?crid=X&keywords=y"
             "&qid=1&sr=8-1")
        self.assertEqual(links.clean(u), "https://www.amazon.co.jp/dp/B0ABCDEFGH")
        self.assertEqual(links.clean("https://www.amazon.com/gp/product/B000000001?psc=1"),
                         "https://www.amazon.com/dp/B000000001")

    def test_non_web(self):
        self.assertEqual(links.clean("mailto:a@b"), "mailto:a@b")


class ShortenTest(unittest.TestCase):
    def test_first_service(self):
        seen = []

        def opener(req):
            seen.append(req.full_url)
            return Resp("https://is.gd/abc\n")
        self.assertEqual(links.shorten("https://example.com/x?a=1&b=2", opener=opener), ("https://is.gd/abc", "is.gd"))
        self.assertIn("url=https%3A%2F%2Fexample.com%2Fx%3Fa%3D1%26b%3D2", seen[0])

    def test_fallback(self):
        def opener(req):
            if "is.gd" in req.full_url:
                return Resp("Error: Sorry, the URL you entered is on our internal blacklist.")
            if "da.gd" in req.full_url:
                raise urllib.error.HTTPError(req.full_url, 503, "busy", Message(), None)
            return Resp("https://v.gd/q")
        self.assertEqual(links.shorten("https://example.com/", opener=opener), ("https://v.gd/q", "v.gd"))

    def test_all_fail(self):
        def opener(req):
            raise OSError("offline")
        with self.assertRaises(links.LinkError) as cm:
            links.shorten("https://example.com/", opener=opener)
        self.assertIn("is.gd: OSError", str(cm.exception))

    def test_not_web(self):
        with self.assertRaises(links.LinkError):
            links.shorten("ftp://x")


class ExpandTest(unittest.TestCase):
    def test_chain(self):
        hops = {"https://bit.ly/a": "https://t.co/b", "https://t.co/b": "/final?x=1"}

        def opener(req):
            if req.full_url in hops:
                raise redirect(req.full_url, hops[req.full_url])
            return Resp("<html>")
        self.assertEqual(links.expand("https://bit.ly/a", opener=opener),
                         ["https://bit.ly/a", "https://t.co/b", "https://t.co/final?x=1"])

    def test_loop_and_error(self):
        def loop(req):
            raise redirect(req.full_url, req.full_url)
        self.assertEqual(links.expand("https://a/", opener=loop), ["https://a/"])

        def down(req):
            raise OSError("no route")
        with self.assertRaises(links.LinkError):
            links.expand("https://a/", opener=down)


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"TAPSAVE_DATA": self.tmp.name, "TAPSAVE_ASHELL": "0"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def run_cli(self, *argv):
        sent = {}
        buf = io.StringIO()
        with mock.patch.object(shortcut, "send", side_effect=lambda n, r: sent.update(name=n, res=r)), \
                redirect_stdout(buf):
            rc = cli.main(list(argv))
        return rc, sent, buf.getvalue()

    def test_short_cleans_first_and_sets_clipboard(self):
        with mock.patch.object(links, "shorten", return_value=("https://is.gd/z", "is.gd")) as sh:
            rc, sent, _ = self.run_cli("short", "https://youtu.be/abc?si=TRACK", "--shortcut", "Tapsave")
        self.assertEqual(rc, 0)
        self.assertEqual(sh.call_args[0][0], "https://youtu.be/abc")
        self.assertEqual(sent["res"]["clipboard"], "https://is.gd/z")
        self.assertEqual(sent["name"], "Tapsave")

    def test_service_first(self):
        with mock.patch.object(links, "shorten", return_value=("https://da.gd/z", "da.gd")) as sh:
            self.run_cli("short", "https://e.com/", "--service", "dagd")
        self.assertEqual(sh.call_args[0][1][0], "dagd")

    def test_emit_prints_payload_and_does_not_open_shortcut(self):
        b64 = base64.b64encode("look https://e.com/?utm_source=a".encode()).decode()
        rc, sent, out = self.run_cli("clean", "--emit", "--b64", b64, "--shortcut", "Tapsave")
        self.assertIsNone(sent["name"])
        line = [ln for ln in out.splitlines() if ln.startswith(shortcut.PREFIX)][-1]
        self.assertEqual(shortcut.decode_payload(line)["clipboard"], "https://e.com/")

    def test_expand(self):
        with mock.patch.object(links, "expand", return_value=["https://bit.ly/a", "https://e.com/p?utm_source=x"]):
            _, sent, _ = self.run_cli("expand", "https://bit.ly/a")
        self.assertEqual(sent["res"]["clipboard"], "https://e.com/p")

    def test_error(self):
        with mock.patch.object(links, "shorten", side_effect=links.LinkError("every shortener failed")):
            rc, sent, _ = self.run_cli("short", "https://e.com/")
        self.assertEqual(rc, 1)
        self.assertIn("every shortener failed", sent["res"]["message"])


if __name__ == "__main__":
    unittest.main()
