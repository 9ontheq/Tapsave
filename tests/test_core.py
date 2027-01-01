import io
import json
import os
import sys
import tarfile
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tapsave import config, env, media, shortcut, updater  # noqa: E402
from tapsave import cli  # noqa: E402


class TempData(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"TAPSAVE_DATA": self.tmp.name,
                                                "TAPSAVE_ASHELL": "0"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()


# ---------------------------------------------------------------- media
class UrlTest(unittest.TestCase):
    def test_extract_multiple(self):
        # Japanese share text: URLs must stop at CJK punctuation
        t = "見て「動画」 https://youtu.be/a?si=x。あと https://x.com/u/status/1 と https://youtu.be/a?si=x"
        self.assertEqual(media.extract_urls(t), ["https://youtu.be/a?si=x", "https://x.com/u/status/1"])

    def test_none(self):
        self.assertEqual(media.extract_urls("なし"), [])

    def test_strip_playlist(self):
        self.assertEqual(media.strip_playlist("https://www.youtube.com/watch?v=abc&list=PL&index=2&t=5"),
                         "https://www.youtube.com/watch?v=abc&t=5")
        self.assertEqual(media.strip_playlist("https://m.youtube.com/watch?v=a&list=b"),
                         "https://m.youtube.com/watch?v=a")
        u = "https://example.com/watch?v=1&list=2"
        self.assertEqual(media.strip_playlist(u), u)

    def test_looks_like_image(self):
        self.assertTrue(media.looks_like_image("https://a/b/c.JPG?x=1"))
        self.assertFalse(media.looks_like_image("https://youtu.be/abc"))

    def test_sections(self):
        self.assertEqual(media.parse_sections("1:00-2:30, 1:00:00-"), [(60, 150), (3600, float("inf"))])
        self.assertEqual(media.parse_sections("-10"), [(0, 10)])
        for bad in ("abc", "2:00-1:00", "1:00"):
            with self.assertRaises(ValueError):
                media.parse_sections(bad)


class OptsTest(unittest.TestCase):
    def req(self, **kw):
        return media.Request(**{"mode": "video", "urls": ["u"], **kw})

    def keys(self, o):
        return [p["key"] for p in o["postprocessors"]]

    def test_format_strings_parse(self):
        import yt_dlp
        ydl = yt_dlp.YoutubeDL({"quiet": True})
        for c in (True, False):
            for f in (True, False):
                ydl.build_format_selector(media.video_format(c, f))
        for codec in ("m4a", "mp3", "best"):
            for f in (True, False):
                ydl.build_format_selector(media.audio_format(codec, f))

    def test_video(self):
        o = media.build_ytdlp_opts(self.req(quality="720", fps=60, subs=True), "/w", ffmpeg=True)
        self.assertEqual(o["format_sort"], ["res:720", "fps:60"])
        self.assertEqual(o["merge_output_format"], "mp4")
        self.assertIn("avc", o["format"])
        self.assertEqual(self.keys(o), ["FFmpegEmbedSubtitle", "FFmpegMetadata"])
        self.assertTrue(o["noplaylist"])

    def test_best_any_codec(self):
        o = media.build_ytdlp_opts(self.req(quality="best", compat=False), "/w", ffmpeg=True)
        self.assertEqual(o["format"], "bv*+ba/b")
        self.assertNotIn("format_sort", o)

    def test_audio(self):
        o = media.build_ytdlp_opts(self.req(mode="audio", audio_format="mp3"), "/w", ffmpeg=True)
        self.assertEqual(self.keys(o), ["FFmpegExtractAudio", "FFmpegMetadata",
                                        "FFmpegThumbnailsConvertor", "EmbedThumbnail"])
        o = media.build_ytdlp_opts(self.req(mode="audio", audio_format="wav"), "/w", ffmpeg=True)
        self.assertNotIn("EmbedThumbnail", self.keys(o))

    def test_no_ffmpeg_drops_pps(self):
        o = media.build_ytdlp_opts(self.req(sponsorblock=True, sections="0-10", subs=True), "/w", ffmpeg=False)
        self.assertEqual(o["postprocessors"], [])
        self.assertNotIn("download_ranges", o)
        self.assertNotIn("+", o["format"])

    def test_sponsorblock_and_sections(self):
        o = media.build_ytdlp_opts(self.req(sponsorblock=True, sb_categories=["sponsor"], sections="0:10-0:20"),
                                   "/w", ffmpeg=True)
        self.assertEqual(self.keys(o)[:2], ["SponsorBlock", "ModifyChapters"])
        self.assertTrue(callable(o["download_ranges"]))

    def test_sponsorblock_needs_ffprobe(self):
        req = self.req(sponsorblock=True)
        keys = lambda o: [pp["key"] for pp in o["postprocessors"]]  # noqa: E731
        self.assertIn("SponsorBlock", keys(media.build_ytdlp_opts(req, "/w", ffmpeg=True)))
        self.assertNotIn("SponsorBlock", keys(media.build_ytdlp_opts(req, "/w", ffmpeg=True, ffprobe=False)))

    def test_playlist(self):
        o = media.build_ytdlp_opts(self.req(playlist=True, items="1-3"), "/w", ffmpeg=True)
        self.assertFalse(o["noplaylist"])
        self.assertEqual(o["playlist_items"], "1-3")
        self.assertIn("playlist_index", o["outtmpl"])

    def test_opts_accepted_by_yt_dlp(self):
        import yt_dlp
        for mode in ("video", "audio"):
            with tempfile.TemporaryDirectory() as d:
                with yt_dlp.YoutubeDL(media.build_ytdlp_opts(
                        self.req(mode=mode, sponsorblock=True, sections="0-5", subs=True), d, ffmpeg=True)):
                    pass

    def test_cookies(self):
        self.assertEqual(media.cookie_opts("none"), {})
        self.assertEqual(media.cookie_opts("safari"), {"cookiesfrombrowser": ("safari",)})
        self.assertEqual(media.cookie_opts("/x/c.txt"), {"cookiefile": "/x/c.txt"})
        with mock.patch.object(env, "is_ashell", return_value=False):
            self.assertEqual(media.cookie_opts("auto"), {})

    def test_classify(self):
        r = self.req()
        self.assertEqual(media.classify("a.mp4", r, "avc1.64001F"), "photos")
        self.assertEqual(media.classify("a.mp4", r, "vp09.00.40.08"), "files")
        self.assertEqual(media.classify("a.mp4", r, None), "photos")
        self.assertEqual(media.classify("a.JPG", r), "photos")
        self.assertEqual(media.classify("a.m4a", r), "files")
        self.assertEqual(media.classify("a.zip", r), "files")

    def test_request_id_stable(self):
        self.assertEqual(self.req().request_id(), self.req().request_id())
        self.assertNotEqual(self.req().request_id(), self.req(quality="720").request_id())

    def test_fallback_regex(self):
        self.assertTrue(media.FALLBACK_TO_GALLERY.search("ERROR: [twitter] 1: No video could be found in this tweet"))
        self.assertTrue(media.FALLBACK_TO_GALLERY.search("ERROR: Unsupported URL: https://x"))
        self.assertTrue(media.FALLBACK_TO_GALLERY.search("ERROR: [generic] x: HTTP Error 403"))
        self.assertTrue(media.NON_RETRYABLE.search("ERROR: Private video. Sign in"))
        self.assertFalse(media.NON_RETRYABLE.search("ERROR: unable to extract player response"))
        self.assertTrue(media.NON_RETRYABLE.search("ERROR: [vimeo] 1: HTTP Error 401: Unauthorized"))


class RunTest(TempData):
    def test_run_moves_to_outbox_and_zips(self):
        req = media.Request(mode="video", urls=["https://a/1", "https://a/2"], zip_over=99, image_zip_over=3)

        def fake(req_, url, wd, ff, site="other"):
            os.makedirs(wd, exist_ok=True)
            out = []
            for i in range(2):
                p = os.path.join(wd, f"v{i}.mp4")
                open(p, "w").write("x")
                out.append(os.path.abspath(p))
            return out, {}, "title"

        with mock.patch.object(media, "ytdlp_download", side_effect=fake):
            out = media.run(req, ffmpeg=True)
        self.assertEqual(len(out["files"]), 1)
        p, save = out["files"][0]
        self.assertTrue(p.endswith(".zip"))
        self.assertEqual(save, "files")
        self.assertEqual(os.listdir(env.work_root()), [])

    def test_retry_then_fallback(self):
        req = media.Request(mode="auto", urls=["https://x.com/u/status/1"])
        calls = []

        def fail(*a):
            calls.append(1)
            raise media.DownloadFailed("ERROR: No video could be found in this tweet")

        def gal(req_, url, wd, audio_only=False):
            os.makedirs(wd, exist_ok=True)
            p = os.path.join(wd, "img.jpg")
            open(p, "w").write("x")
            return [os.path.abspath(p)], "post"

        with mock.patch.object(media, "ytdlp_download", side_effect=fail), \
                mock.patch.object(media, "gallery_download", side_effect=gal):
            out = media.run(req, ffmpeg=True, on_retryable=lambda m: True)
        self.assertEqual(len(calls), 1)  # NON_RETRYABLE, so no retry
        self.assertEqual(out["files"][0][1], "photos")

    def test_retryable_error_retries_once(self):
        req = media.Request(mode="video", urls=["https://a/1"])
        n = []

        def flaky(req_, url, wd, ff, site="other"):
            n.append(1)
            if len(n) == 1:
                raise media.DownloadFailed("ERROR: Unable to extract nsig")
            os.makedirs(wd, exist_ok=True)
            p = os.path.join(wd, "ok.mp4")
            open(p, "w").write("x")
            return [os.path.abspath(p)], {}, "t"

        with mock.patch.object(media, "ytdlp_download", side_effect=flaky):
            out = media.run(req, ffmpeg=True, on_retryable=lambda m: True)
        self.assertEqual(len(n), 2)
        self.assertEqual(len(out["files"]), 1)

    def test_gallery_unsupported(self):
        req = media.Request(mode="gallery", urls=["https://example.invalid/nothing"])
        out = media.run(req, ffmpeg=False)
        self.assertEqual(out["files"], [])
        self.assertIn("unsupported", out["errors"][0])


# ---------------------------------------------------------------- shortcut
class ShortcutTest(unittest.TestCase):
    def test_roundtrip(self):
        res = shortcut.make_result("ok", "完了 100% & done", title="タイトル/'\"",
                                   files=[shortcut.file_entry("/a/b c.mp4", "photos")])
        text = shortcut.encode_payload(res)
        body = text[len(shortcut.PREFIX):]
        self.assertNotIn("=", body)
        self.assertTrue(all(c.isalnum() or c in "-_" for c in body))
        self.assertEqual(shortcut.decode_payload(text), res)

    def test_callback_url(self):
        u = shortcut.callback_url("My Tapsave", shortcut.make_result("ok"))
        self.assertTrue(u.startswith("shortcuts://run-shortcut?name=My%20Tapsave&input=text&text=tapsave-result:"))


# ---------------------------------------------------------------- config
class ConfigTest(TempData):
    def test_defaults_and_set(self):
        self.assertEqual(config.load()["video"]["quality"], "1080")
        c = config.set_value("video.quality", "720")
        self.assertEqual(c["video"]["quality"], "720")
        c = config.set_value("video.sponsorblock", "on")
        self.assertIs(c["video"]["sponsorblock"], True)
        c = config.set_value("video.subs_langs", "ja,en,ko")
        self.assertEqual(c["video"]["subs_langs"], ["ja", "en", "ko"])
        self.assertEqual(c["audio"]["format"], "m4a")  # everything else keeps its default
        with self.assertRaises(KeyError):
            config.set_value("video.nope", "1")


# ---------------------------------------------------------------- updater
def make_tarball(version: str, extra: dict | None = None) -> bytes:
    buf = io.BytesIO()
    files = {"tapsave.py": "print('hi')\n", "VERSION": version + "\n", "tapsave/cli.py": "#\n"}
    files.update(extra or {})
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, content in files.items():
            data = content.encode()
            ti = tarfile.TarInfo(f"tapsave-main/{name}")
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


class UpdaterTest(TempData):
    def cfg(self):
        return config.load()

    def test_versions(self):
        self.assertTrue(updater.is_newer("2.0.10", "2.0.9"))
        self.assertTrue(updater.is_newer("v2.1", "2.0.5"))
        self.assertFalse(updater.is_newer("2.0.0", "2.0.0"))

    def test_check_throttle_and_offline(self):
        cfg = self.cfg()
        with mock.patch.object(updater, "fetch_manifest", return_value={"version": "9.0.0"}) as f:
            st = updater.check(cfg)
            updater.check(cfg)  # within the interval, so nothing is fetched
            self.assertEqual(f.call_count, 1)
        self.assertEqual(updater.code_update_available(st), "9.0.0")
        with mock.patch.object(updater, "fetch_manifest", side_effect=OSError("offline")):
            st = updater.check(cfg, force=True)
        self.assertEqual(st["error"], "offline")
        self.assertEqual(st["manifest"]["version"], "9.0.0")  # the previous manifest is kept

    def test_apply_and_rollback(self):
        root = tempfile.mkdtemp(dir=self.tmp.name)
        inst = os.path.join(root, "tapsave")
        os.makedirs(inst)
        open(os.path.join(inst, "VERSION"), "w").write("1.0.0")
        tb = make_tarball("2.5.0")
        v = updater.apply_code_update(self.cfg(), {"version": "2.5.0"}, install_dir=inst,
                                      fetch=lambda url, timeout: tb)
        self.assertEqual(v, "2.5.0")
        self.assertEqual(open(os.path.join(inst, "VERSION")).read().strip(), "2.5.0")
        self.assertTrue(os.path.isdir(inst + ".bak"))
        self.assertEqual([n for n in os.listdir(root) if n.startswith(".tapsave-update")], [])
        updater.rollback(install_dir=inst)
        self.assertEqual(open(os.path.join(inst, "VERSION")).read().strip(), "1.0.0")

    def test_apply_rejects_bad_archives(self):
        root = tempfile.mkdtemp(dir=self.tmp.name)
        inst = os.path.join(root, "tapsave")
        os.makedirs(inst)
        open(os.path.join(inst, "VERSION"), "w").write("1.0.0")
        # required file missing
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            ti = tarfile.TarInfo("x/readme")
            tf.addfile(ti, io.BytesIO(b""))
        with self.assertRaises(RuntimeError):
            updater.apply_code_update(self.cfg(), {}, install_dir=inst, fetch=lambda u, timeout: buf.getvalue())
        # path traversal
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            ti = tarfile.TarInfo("x/../../evil")
            tf.addfile(ti, io.BytesIO(b""))
        with self.assertRaises(RuntimeError):
            updater.apply_code_update(self.cfg(), {}, install_dir=inst, fetch=lambda u, timeout: buf.getvalue())
        self.assertEqual(open(os.path.join(inst, "VERSION")).read(), "1.0.0")  # untouched
        # git checkouts are refused
        os.makedirs(os.path.join(inst, ".git"))
        with self.assertRaises(RuntimeError):
            updater.apply_code_update(self.cfg(), {}, install_dir=inst, fetch=lambda u, timeout: make_tarball("3"))

    def test_shortcut_update(self):
        st = {"manifest": {"shortcut": {"version": "2.1.0", "url": "https://www.icloud.com/shortcuts/x"}}}
        self.assertEqual(updater.shortcut_update(st, "2.0.0")["version"], "2.1.0")
        self.assertIsNone(updater.shortcut_update(st, "2.1.0"))
        self.assertIsNone(updater.shortcut_update(st, None))
        st["manifest"]["shortcut"]["url"] = ""
        self.assertIsNone(updater.shortcut_update(st, "1.0"))

    def test_deps_throttle(self):
        with mock.patch.object(env, "pip_install", return_value=0) as pip:
            self.assertTrue(updater.update_deps(cfg=self.cfg()))
            self.assertFalse(updater.update_deps(cfg=self.cfg()))
            self.assertEqual(pip.call_count, 1)
        self.assertTrue(updater.recently_updated_deps())

    def test_manifest_file_is_valid(self):
        root = os.path.join(os.path.dirname(__file__), "..")
        m = json.load(open(os.path.join(root, "update.json")))
        self.assertEqual(m["version"], open(os.path.join(root, "VERSION")).read().strip())


# ---------------------------------------------------------------- cli
class CliTest(TempData):
    def run_cli(self, argv):
        sent = {}
        with mock.patch.object(shortcut, "send", side_effect=lambda n, r: sent.update(name=n, res=r)), \
                mock.patch.object(env, "read_clipboard", return_value=""):
            rc = cli.main(argv)
        return rc, sent

    def test_no_url(self):
        rc, sent = self.run_cli(["video", "hello", "--no-update", "--shortcut", "Tapsave"])
        self.assertEqual(rc, 1)
        self.assertEqual(sent["res"]["status"], "error")
        self.assertEqual(sent["name"], "Tapsave")

    def test_b64_input(self):
        import base64
        args = cli.build_parser().parse_args(
            ["video", "--b64", base64.b64encode("見て https://youtu.be/x?a=1&b='2'".encode()).decode()])
        self.assertEqual(media.extract_urls(cli.gather_text(args)), ["https://youtu.be/x?a=1&b="])

    def test_clipboard_is_not_read_again_for_the_shortcut(self):
        # the shortcut already sends the clipboard; pbpaste in a-Shell would ask "Allow Paste" every time
        p = cli.build_parser()
        with mock.patch.object(env, "read_clipboard", return_value="https://youtu.be/c") as clip:
            self.assertEqual(cli.gather_text(p.parse_args(["sync", "--b64="])).strip(), "")
            clip.assert_not_called()
            self.assertIn("https://youtu.be/c", cli.gather_text(p.parse_args(["video"])))
            self.assertIn("https://youtu.be/c", cli.gather_text(p.parse_args(["video", "--b64=", "--clip"])))
        self.assertEqual(clip.call_count, 2)

    def test_history_and_config(self):
        cli.append_history({"time": "t", "mode": "video", "title": "A", "status": "ok", "urls": []})
        rc, sent = self.run_cli(["history"])
        self.assertIn("A", sent["res"]["message"])
        rc, sent = self.run_cli(["config", "video.quality", "480"])
        self.assertEqual(config.load()["video"]["quality"], "480")

    def test_resume_without_state(self):
        rc, sent = self.run_cli(["resume", "--no-update"])
        self.assertEqual(sent["res"]["status"], "error")

    def test_bad_section_reported(self):
        rc, sent = self.run_cli(["video", "https://youtu.be/x", "--section", "abc", "--no-update"])
        self.assertEqual(sent["res"]["status"], "error")
        self.assertIn("invalid", sent["res"]["message"])


if __name__ == "__main__":
    unittest.main()
