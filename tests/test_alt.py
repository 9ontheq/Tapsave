import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from tapsave import alt, media, sites  # noqa: E402
from tapsave.sites import COBALT, DIRECT, GALLERY, INSTALOADER, PYTUBE, TIKWM, YTDLP  # noqa: E402


def route(url):
    return sites.route(url, resolver=lambda u: u)


class PlanTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(sites, "_importable", return_value=True)
        p.start()
        self.addCleanup(p.stop)

    def test_pytubefix_only_when_installed(self):
        with mock.patch.object(sites, "_importable", return_value=False):
            self.assertEqual(sites.plan("video", route("https://youtu.be/abc"), {}), [YTDLP])

    def test_youtube_gets_pytubefix(self):
        r = route("https://youtu.be/abc")
        self.assertEqual(sites.plan("video", r, {}), [YTDLP, PYTUBE])
        self.assertEqual(sites.plan("audio", r, {"pytubefix": False}), [YTDLP])
        self.assertEqual(sites.plan("video", r, {"enabled": False}), [YTDLP])

    def test_cobalt_only_when_configured(self):
        r = route("https://www.tiktok.com/@a/video/1")
        self.assertEqual(sites.plan("video", r, {}), [YTDLP, GALLERY, TIKWM])
        self.assertEqual(sites.plan("video", r, {"cobalt_url": "https://c.example"}),
                         [YTDLP, GALLERY, TIKWM, COBALT])
        self.assertEqual(sites.plan("video", r, {"tikwm": False}), [YTDLP, GALLERY])
        self.assertEqual(sites.plan("gallery", r, {"cobalt_url": "https://c.example"}), [GALLERY])

    def test_forced(self):
        r = route("https://youtu.be/abc")
        self.assertEqual(sites.plan("video", r, {}, forced=COBALT), [COBALT])


class HelperTest(unittest.TestCase):
    def test_select_items(self):
        self.assertEqual(alt.select_items(5, ""), [0, 1, 2, 3, 4])
        self.assertEqual(alt.select_items(20, "1-3,15,30"), [0, 1, 2, 14])
        self.assertEqual(alt.select_items(5, "4-"), [3, 4])

    def test_cobalt_quality(self):
        self.assertEqual(alt.cobalt_quality("best"), "max")
        self.assertEqual(alt.cobalt_quality("1080"), "1080")
        self.assertEqual(alt.cobalt_quality("1000"), "720")
        self.assertEqual(alt.cobalt_quality("100"), "144")

    def test_cobalt_body_and_headers(self):
        req = media.Request(mode="audio", urls=[], audio_format="mp3")
        b = alt.cobalt_body(req, "https://x/1")
        self.assertEqual((b["downloadMode"], b["audioFormat"]), ("audio", "mp3"))
        self.assertEqual(alt.cobalt_headers("k")["Authorization"], "Api-Key k")
        self.assertEqual(alt.cobalt_headers("Bearer t")["Authorization"], "Bearer t")
        self.assertNotIn("Authorization", alt.cobalt_headers(""))

    def test_safe_name(self):
        self.assertEqual(alt.safe_name('a/b:c?"d'), "a_b_c_d")
        self.assertEqual(alt.safe_name(""), "download")


def stream(**kw):
    base = dict(resolution=None, video_codec="", audio_codec="", includes_audio_track=False,
                includes_video_track=False, abr_kbps=0, fps=30, bitrate=0)
    base.update(kw)
    return SimpleNamespace(**base)


class PickStreamsTest(unittest.TestCase):
    def setUp(self):
        self.streams = [
            stream(resolution="360p", video_codec="avc1.42", audio_codec="mp4a", includes_audio_track=True,
                   includes_video_track=True),
            stream(resolution="1080p", video_codec="vp9", includes_video_track=True, bitrate=9),
            stream(resolution="1080p", video_codec="avc1.64", includes_video_track=True, bitrate=5),
            stream(resolution="720p", video_codec="avc1.4d", includes_video_track=True),
            stream(resolution="2160p", video_codec="av01", includes_video_track=True),
            stream(audio_codec="opus", includes_audio_track=True, abr_kbps=160),
            stream(audio_codec="mp4a.40.2", includes_audio_track=True, abr_kbps=128),
        ]

    def test_compat_video(self):
        v, a = alt.pick_streams(self.streams, "video", "1080", True, 0, True)
        self.assertEqual((v.resolution, v.video_codec, a.audio_codec), ("1080p", "avc1.64", "mp4a.40.2"))

    def test_quality_limit(self):
        v, _ = alt.pick_streams(self.streams, "video", "720", True, 0, True)
        self.assertEqual(v.resolution, "720p")

    def test_any_codec_best(self):
        v, a = alt.pick_streams(self.streams, "video", "best", False, 0, True)
        self.assertEqual(v.resolution, "2160p")
        self.assertEqual(a.audio_codec, "opus")

    def test_no_ffmpeg_progressive(self):
        v, a = alt.pick_streams(self.streams, "video", "1080", True, 0, False)
        self.assertEqual((v.resolution, a), ("360p", None))

    def test_audio(self):
        v, a = alt.pick_streams(self.streams, "audio", "1080", True, 0, True)
        self.assertEqual((v, a.audio_codec), (None, "mp4a.40.2"))


class NewEnginePlanTest(unittest.TestCase):
    def test_instagram_gets_instaloader(self):
        self.assertEqual(sites.plan("video", route("https://www.instagram.com/reel/C1/"), {}),
                         [YTDLP, GALLERY, INSTALOADER])
        self.assertEqual(sites.plan("auto", route("https://www.instagram.com/p/C1/"), {}),
                         [GALLERY, YTDLP, INSTALOADER])
        # stories have no shortcode: instaloader is not used
        self.assertNotIn(INSTALOADER, sites.plan("auto", route("https://www.instagram.com/stories/u/1/"), {}))

    def test_tiktok_photo_gets_tikwm(self):
        self.assertEqual(sites.plan("video", route("https://www.tiktok.com/@a/photo/1"), {}), [GALLERY, TIKWM])

    def test_direct_media(self):
        r = route("https://cdn.example.com/a/b/clip.m3u8?token=1")
        self.assertEqual(r.kind, "direct")
        self.assertEqual(sites.plan("video", r, {}), [YTDLP, DIRECT])
        self.assertEqual(route("https://example.com/watch").kind, "unknown")

    def test_shortcode(self):
        self.assertEqual(sites.instagram_shortcode("https://www.instagram.com/user/p/AbC-1_/?x=1"), "AbC-1_")
        self.assertEqual(sites.instagram_shortcode("https://www.instagram.com/reels/Zz9/"), "Zz9")
        self.assertIsNone(sites.instagram_shortcode("https://www.instagram.com/someone/"))


class TikwmPlanTest(unittest.TestCase):
    VIDEO = {"id": "7", "title": "t", "author": {"unique_id": "a.b"}, "play": "/video/media/play/7.mp4",
             "hdplay": "https://cdn/hd.mp4", "music": "https://cdn/m.mp3"}
    PHOTO = {"id": "8", "author": {"unique_id": "u"}, "images": ["https://cdn/1.jpeg?x", "https://cdn/2"],
             "music": "https://cdn/m.mp3"}

    def test_video_prefers_hd(self):
        self.assertEqual(alt.tikwm_plan(self.VIDEO, "video", False), [("https://cdn/hd.mp4", "a.b_7.mp4")])

    def test_relative_url(self):
        v = dict(self.VIDEO, hdplay="")
        self.assertEqual(alt.tikwm_plan(v, "video", False)[0][0], "https://www.tikwm.com/video/media/play/7.mp4")

    def test_photos_and_music(self):
        self.assertEqual(alt.tikwm_plan(self.PHOTO, "video", False),
                         [("https://cdn/1.jpeg?x", "u_8_01.jpeg"), ("https://cdn/2", "u_8_02.jpg")])
        self.assertEqual(len(alt.tikwm_plan(self.PHOTO, "video", True)), 3)
        self.assertEqual(alt.tikwm_plan(self.PHOTO, "audio", False), [("https://cdn/m.mp3", "u_8.mp3")])

    def test_api_error(self):
        class R:
            def __init__(self, body): self.body = body
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def read(self): return json.dumps(self.body).encode()
        with self.assertRaises(alt.AltFailed) as cm:
            alt.tikwm_info("u", opener=lambda req: R({"code": -1, "msg": "Url parsing is failed!"}))
        self.assertIn("Url parsing", str(cm.exception))


class DirectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_plain_file(self):
        def fetch(u, p, label):
            with open(p, "wb") as f:
                f.write(b"x")
        req = media.Request(mode="video", urls=[])
        files, _, title = alt.direct_download(req, "https://h/a/My%20Clip.mp4?sig=1", self.tmp.name, False,
                                              fetch=fetch)
        self.assertEqual(os.path.basename(files[0]), "My Clip.mp4")
        self.assertEqual(title, "My Clip")

    def test_m3u8_needs_ffmpeg(self):
        req = media.Request(mode="video", urls=[])
        with self.assertRaises(alt.AltFailed):
            alt.direct_download(req, "https://h/live.m3u8", self.tmp.name, False)

    def test_m3u8_uses_ffmpeg(self):
        req = media.Request(mode="video", urls=[])

        def fake(args):
            out = args.rsplit('"', 2)[-2]
            open(out, "wb").close()
            fake.args = args
            return True
        with mock.patch.object(alt, "ffmpeg", side_effect=fake):
            files, _, _ = alt.direct_download(req, "https://h/live.m3u8", self.tmp.name, True)
        self.assertTrue(files[0].endswith("live.mp4"))
        self.assertIn("aac_adtstoasc", fake.args)


# ---------------------------------------------------------------- cobalt (local fake server)
class FakeCobalt(BaseHTTPRequestHandler):
    responses: list = []
    bodies: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/":
            return self._json(200, {"cobalt": {"version": "11.0"}})
        data = b"FILE:" + self.path.encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", 'attachment; filename="srv.mp4"')
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        FakeCobalt.bodies.append((json.loads(self.rfile.read(n)), self.headers.get("Authorization")))
        code, body = FakeCobalt.responses.pop(0)
        self._json(code, body)

    def _json(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class CobaltTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), FakeCobalt)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        FakeCobalt.bodies.clear()

    def tearDown(self):
        self.tmp.cleanup()

    def dl(self, responses, mode="video", **kw):
        FakeCobalt.responses[:] = responses
        req = media.Request(mode=mode, urls=[], **kw)
        return alt.cobalt_download(req, "https://www.tiktok.com/@a/video/1", self.tmp.name, False,
                                   self.base, "KEY")

    def test_tunnel(self):
        files, _, title = self.dl([(200, {"status": "tunnel", "url": self.base + "/t/1",
                                          "filename": "tiktok_a_1.mp4"})])
        self.assertEqual([os.path.basename(f) for f in files], ["tiktok_a_1.mp4"])
        with open(files[0], "rb") as f:
            self.assertEqual(f.read(), b"FILE:/t/1")
        self.assertEqual(FakeCobalt.bodies[0][1], "Api-Key KEY")
        self.assertEqual(title, "tiktok_a_1")

    def test_picker_images(self):
        files, _, _ = self.dl([(200, {"status": "picker", "audio": self.base + "/a",
                                      "picker": [{"type": "photo", "url": self.base + "/p1"},
                                                 {"type": "photo", "url": self.base + "/p2"}]})])
        self.assertEqual([os.path.basename(f) for f in files], ["cobalt_01.jpg", "cobalt_02.jpg"])

    def test_picker_audio_mode(self):
        files, _, _ = self.dl([(200, {"status": "picker", "audio": self.base + "/a",
                                      "audioFilename": "bgm.mp3",
                                      "picker": [{"type": "photo", "url": self.base + "/p1"}]})],
                              mode="audio", audio_format="mp3")
        self.assertEqual([os.path.basename(f) for f in files], ["bgm.mp3"])

    def test_error_message(self):
        with self.assertRaises(alt.AltFailed) as cm:
            self.dl([(400, {"status": "error", "error": {"code": "error.api.content.post.private"}})])
        self.assertIn("private", str(cm.exception))

    def test_retry_without_new_fields_on_invalid_body(self):
        self.dl([(400, {"status": "error", "error": {"code": "error.api.invalid_body"}}),
                 (200, {"status": "redirect", "url": self.base + "/r", "filename": "v.mp4"})])
        self.assertIn("localProcessing", FakeCobalt.bodies[0][0])
        self.assertNotIn("localProcessing", FakeCobalt.bodies[1][0])

    def test_not_configured(self):
        req = media.Request(mode="video", urls=[])
        with self.assertRaises(alt.AltFailed):
            alt.cobalt_download(req, "u", self.tmp.name, False, "")

    def test_check(self):
        self.assertIn("v11.0", alt.cobalt_check(self.base))
        self.assertEqual(alt.cobalt_check(""), "not configured")


# ---------------------------------------------------------------- fallback order on failure
class FallbackTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(sites, "_importable", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"TAPSAVE_DATA": self.tmp.name, "TAPSAVE_ASHELL": "0"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def ok(self, name):
        def f(req, url, workdir, *a, **k):
            os.makedirs(workdir, exist_ok=True)
            p = os.path.join(workdir, name)
            open(p, "wb").close()
            return [os.path.abspath(p)], {}, "t"
        return f

    def test_youtube_falls_back_to_pytubefix(self):
        req = media.Request(mode="video", urls=["https://youtu.be/abc"])
        with mock.patch.object(media, "ytdlp_download",
                               side_effect=media.DownloadFailed("ERROR: Requested format is not available")), \
                mock.patch.object(alt, "pytube_download", side_effect=self.ok("v.mp4")) as p:
            out = media.run(req, ffmpeg=True, resolver=lambda u: u)
        p.assert_called_once()
        self.assertEqual([os.path.basename(f) for f, _ in out["files"]], ["v.mp4"])

    def test_unknown_site_skips_gallery_but_tries_cobalt(self):
        req = media.Request(mode="video", urls=["https://example.com/v"],
                            alt={"cobalt_url": "https://c.example"})
        with mock.patch.object(media, "ytdlp_download", side_effect=media.DownloadFailed("HTTP Error 500")), \
                mock.patch.object(media, "gallery_download") as g, \
                mock.patch.object(alt, "cobalt_download", side_effect=self.ok("c.mp4")) as c:
            out = media.run(req, ffmpeg=True, resolver=lambda u: u)
        g.assert_not_called()
        c.assert_called_once()
        self.assertEqual(len(out["files"]), 1)

    def test_forced_engine_only(self):
        req = media.Request(mode="video", urls=["https://youtu.be/abc"], engine=PYTUBE)
        with mock.patch.object(media, "ytdlp_download") as y, \
                mock.patch.object(alt, "pytube_download", side_effect=self.ok("v.mp4")):
            media.run(req, ffmpeg=True, resolver=lambda u: u)
        y.assert_not_called()

    def test_all_fail_lists_each_engine(self):
        req = media.Request(mode="video", urls=["https://youtu.be/abc"])
        with mock.patch.object(media, "ytdlp_download", side_effect=media.DownloadFailed("ERROR: boom")), \
                mock.patch.object(alt, "pytube_download", side_effect=alt.AltFailed("HTTP Error 403: Forbidden")):
            out = media.run(req, ffmpeg=True, resolver=lambda u: u)
        err = out["errors"][0]
        self.assertIn("[yt-dlp] boom", err)
        self.assertIn("[pytubefix] HTTP Error 403", err)
        self.assertNotIn("log in", err)  # a 403 from a fallback engine is not a login problem

    def test_unexpected_exception_in_alt_is_failure(self):
        req = media.Request(mode="video", urls=["https://youtu.be/abc"])
        with mock.patch.object(media, "ytdlp_download", side_effect=media.DownloadFailed("ERROR: boom")), \
                mock.patch.object(alt, "pytube_download", side_effect=KeyError("x")):
            out = media.run(req, ffmpeg=True, resolver=lambda u: u)
        self.assertIn("KeyError", out["errors"][0])


if __name__ == "__main__":
    unittest.main()
