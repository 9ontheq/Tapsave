import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from tapsave import alt, env, media, sites  # noqa: E402
from tapsave.sites import GALLERY, YTDLP  # noqa: E402


def route(url, resolved=None):
    return sites.route(url, resolver=lambda u: resolved or u)


class RouteTest(unittest.TestCase):
    def test_tiktok(self):
        r = route("https://www.tiktok.com/@a.b/video/7300000000000000001?is_from_webapp=1&sender_device=pc")
        self.assertEqual((r.site, r.kind, r.engines), ("tiktok", "video", [YTDLP, GALLERY]))
        self.assertEqual(r.url, "https://www.tiktok.com/@a.b/video/7300000000000000001")
        r = route("https://www.tiktok.com/@a/photo/7300000000000000002")
        self.assertEqual((r.kind, r.engines), ("images", [GALLERY]))
        r = route("https://www.tiktok.com/@someone")
        self.assertEqual(r.kind, "profile")

    def test_tiktok_short_link_resolved(self):
        r = route("https://vm.tiktok.com/ZMabc123/", "https://www.tiktok.com/@u/photo/7300000000000000003?_r=1")
        self.assertEqual((r.kind, r.engines), ("images", [GALLERY]))
        self.assertTrue(sites.is_short_link("https://www.tiktok.com/t/ZTabc/"))

    def test_instagram(self):
        r = route("https://www.instagram.com/reel/Cxyz123/?igsh=MWQ1ZGUxMzBkMA==")
        self.assertEqual((r.site, r.kind, r.engines), ("instagram", "video", [YTDLP, GALLERY]))
        self.assertEqual(r.url, "https://www.instagram.com/reel/Cxyz123/")
        self.assertEqual(route("https://www.instagram.com/p/Cxyz123/").engines, [GALLERY, YTDLP])
        self.assertEqual(route("https://www.instagram.com/someuser/p/Cxyz123/").kind, "mixed")
        self.assertEqual(route("https://www.instagram.com/stories/user/123/").engines, [GALLERY])
        self.assertEqual(route("https://www.instagram.com/someuser/").kind, "profile")

    def test_instagram_share(self):
        r = route("https://www.instagram.com/share/reel/BAabc/", "https://www.instagram.com/reel/Cq1/")
        self.assertEqual(r.kind, "video")
        r = route("https://www.instagram.com/share/BAabc/")  # when it cannot be resolved
        self.assertEqual(r.engines, [GALLERY])

    def test_other_sites(self):
        self.assertEqual(route("https://x.com/u/status/1?s=20").url, "https://x.com/u/status/1")
        self.assertEqual(route("https://twitter.com/u/status/1").site, "x")
        # X app share link (?s=46&t=...) and a URL with a video number
        self.assertEqual(route("https://x.com/u/status/1/video/2?s=46&t=AbC").url, "https://x.com/u/status/1/video/2")
        self.assertEqual(route("https://x.com/u/status/1").engines, [YTDLP, GALLERY])
        self.assertEqual(route("https://youtu.be/abc").engines, [YTDLP])
        self.assertEqual(route("https://example.com/v").site, "other")
        self.assertEqual(sites.site_of("m.facebook.com"), "facebook")

    def test_engines_for_mode(self):
        photo = route("https://www.tiktok.com/@a/photo/1")
        self.assertEqual(sites.engines_for("video", photo), [GALLERY])  # image posts stay images even with "Save video"
        self.assertEqual(sites.engines_for("audio", photo), [GALLERY])  # gets the music
        yt = route("https://youtu.be/abc")
        self.assertEqual(sites.engines_for("video", yt), [YTDLP])
        self.assertEqual(sites.engines_for("gallery", yt), [GALLERY])
        other = route("https://example.com/v")
        self.assertEqual(sites.engines_for("video", other), [YTDLP])
        self.assertEqual(sites.engines_for("auto", other), [YTDLP, GALLERY])

    def test_login_hint(self):
        ig = route("https://www.instagram.com/reel/C1/")
        msg = "ERROR: [Instagram] C1: Instagram sent an empty media response. use --cookies-from-browser"
        self.assertIn("log in", sites.login_hint(ig, msg))
        self.assertEqual(sites.login_hint(ig, "HTTP Error 500"), "")
        self.assertEqual(sites.login_hint(route("https://example.com/"), msg), "")
        x = route("https://x.com/u/status/1")
        self.assertEqual(sites.login_hint(x, "[twitter] 'Unavailable'", logged_in=True), "")
        self.assertIn("X (Twitter)", sites.login_hint(x, "[twitter] 'Unavailable'", logged_in=False))
        self.assertEqual(sites.login_hint(route("https://www.tiktok.com/@a/video/1"), "boom", logged_in=False), "")


class OuttmplTest(unittest.TestCase):
    def test_sns_names(self):
        import yt_dlp
        ydl = yt_dlp.YoutubeDL({"quiet": True})
        info = {"id": "67", "ext": "mp4", "uploader": "scout2015", "uploader_id": "5327", "channel": "Scout"}
        name = lambda site: ydl.evaluate_outtmpl(sites.outtmpl_for(site), info)
        self.assertEqual(name("tiktok"), "scout2015_67.mp4")
        self.assertEqual(name("instagram"), "Scout_67.mp4")
        self.assertEqual(name("x"), "5327_67.mp4")
        self.assertIsNone(sites.outtmpl_for("youtube"))
        o = media.build_ytdlp_opts(media.Request(mode="video", urls=[]), "/w", True, "tiktok")
        self.assertIn("%(uploader", o["outtmpl"])


class GalleryConfigTest(unittest.TestCase):
    def test_tiktok_audio_switch(self):
        req = media.Request(mode="auto", urls=[])
        c = media.gallery_config(req, "/w")
        self.assertFalse(c[("extractor", "tiktok")]["audio"])
        self.assertIn("{post_shortcode}", c[("extractor", "instagram")]["filename"])
        c = media.gallery_config(req, "/w", audio_only=True)
        self.assertEqual((c[("extractor", "tiktok")]["audio"], c[("extractor", "tiktok")]["photos"]), (True, False))

    def test_filename_formats_valid(self):
        from gallery_dl import formatter
        kw = {"username": "u", "post_shortcode": "C1", "num": 2, "extension": "jpg", "user": "t", "id": 5,
              "author": {"name": "n"}, "tweet_id": 9}
        out = {k: formatter.parse(v["filename"]).format_map(kw) for k, v in sites.GALLERY_SITE_CONFIG.items()}
        self.assertEqual(out["instagram"], "u_C1_2.jpg")
        self.assertEqual(out["tiktok"], "t_5_02.jpg")
        self.assertEqual(formatter.parse(sites.GALLERY_SITE_CONFIG["tiktok"]["filename"]).format_map(
            dict(kw, num=0, extension="mp4")), "t_5.mp4")


class RunRoutingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = mock.patch.dict(os.environ, {"TAPSAVE_DATA": self.tmp.name, "TAPSAVE_ASHELL": "0"})
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def _gal(self, names):
        def gal(req, url, wd, audio_only=False):
            os.makedirs(wd, exist_ok=True)
            out = []
            for n in names:
                p = os.path.join(wd, n)
                open(p, "w").close()
                out.append(os.path.abspath(p))
            return out, "post"
        return gal

    def test_tiktok_photo_skips_ytdlp(self):
        req = media.Request(mode="video", urls=["https://www.tiktok.com/@a/photo/1"])
        with mock.patch.object(media, "ytdlp_download") as y, \
                mock.patch.object(media, "gallery_download", side_effect=self._gal(["a_1_01.jpg", "a_1_02.jpg"])):
            out = media.run(req, ffmpeg=True, resolver=lambda u: u)
        y.assert_not_called()
        self.assertEqual([s for _, s in out["files"]], ["photos", "photos"])

    def test_instagram_login_hint_after_all_engines_fail(self):
        req = media.Request(mode="video", urls=["https://www.instagram.com/reel/C1/"])

        def fail_y(*a, **k):
            raise media.DownloadFailed("ERROR: [Instagram] C1: Instagram sent an empty media response")

        def fail_g(*a, **k):
            raise media.DownloadFailed("no images or videos found\n[instagram] HttpError: 401 Unauthorized")

        with mock.patch.object(media, "ytdlp_download", side_effect=fail_y) as y, \
                mock.patch.object(media, "gallery_download", side_effect=fail_g), \
                mock.patch.object(alt, "instaloader_download", side_effect=alt.AltFailed("instaloader: 401")):
            out = media.run(req, ffmpeg=True, on_retryable=lambda m: True, resolver=lambda u: u)
        self.assertEqual(y.call_count, 1)  # a login error, so no upgrade-and-retry
        self.assertIn("log in", out["errors"][0])

    def test_instagram_carousel_mixed(self):
        req = media.Request(mode="auto", urls=["https://www.instagram.com/p/C1/"])
        with mock.patch.object(media, "gallery_download",
                               side_effect=self._gal(["u_C1_1.jpg", "u_C1_2.mp4", "u_C1_3.webp"])):
            out = media.run(req, ffmpeg=True, resolver=lambda u: u)
        self.assertEqual([s for _, s in out["files"]], ["photos", "photos", "photos"])

    def test_unknown_site_no_gallery_on_network_error(self):
        req = media.Request(mode="auto", urls=["https://example.com/v"])
        with mock.patch.object(media, "ytdlp_download", side_effect=media.DownloadFailed("HTTP Error 500")), \
                mock.patch.object(media, "gallery_download") as g:
            out = media.run(req, ffmpeg=True, resolver=lambda u: u)
        g.assert_not_called()
        self.assertEqual(out["files"], [])


if __name__ == "__main__":
    unittest.main()
