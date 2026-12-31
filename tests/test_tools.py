import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from tapsave import INSTALL_DIR, cli, config, convert, env, extras, media, shortcut, subs  # noqa: E402


class TempEnv(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sc = os.path.join(self.tmp.name, "shortcuts")
        os.makedirs(self.sc)
        self.env = mock.patch.dict(os.environ, {"TAPSAVE_DATA": os.path.join(self.tmp.name, "data"),
                                                "TAPSAVE_SHORTCUTS": self.sc, "TAPSAVE_ASHELL": "0"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()


# ---------------------------------------------------------------- $SHORTCUTS
class ShortcutsDirTest(TempEnv):
    def test_outbox_is_in_shortcuts(self):
        self.assertEqual(env.outbox_dir(), os.path.join(self.sc, "tapsave-outbox"))

    def test_inbox_only_recent_files(self):
        new = os.path.join(self.sc, "IMG_1.MOV")
        open(new, "wb").close()
        os.makedirs(os.path.join(self.sc, "tapsave"))
        self.assertEqual(env.inbox_files(), [new])
        self.assertEqual(env.inbox_files(max_age_sec=-1), [])

    def test_mirror(self):
        self.assertTrue(env.sync_shortcuts_mirror(INSTALL_DIR, "9.9.9-test"))
        dest = os.path.join(self.sc, "tapsave")
        self.assertTrue(os.path.exists(os.path.join(dest, "tapsave.py")))
        self.assertTrue(os.path.exists(os.path.join(dest, "tapsave", "links.py")))
        with open(os.path.join(dest, "VERSION"), "w") as f:
            f.write("9.9.9-test")
        self.assertFalse(env.sync_shortcuts_mirror(INSTALL_DIR, "9.9.9-test"))  # already current

    def test_no_shortcuts_outside_ashell(self):
        with mock.patch.dict(os.environ, {"TAPSAVE_SHORTCUTS": ""}):
            self.assertIsNone(env.shortcuts_dir())
            self.assertTrue(env.outbox_dir().endswith(os.path.join("data", "outbox")))


# ---------------------------------------------------------------- convert
class ConvertPureTest(unittest.TestCase):
    def test_compress_plan(self):
        v, h = convert.compress_plan(60, 25, 96)
        self.assertTrue(3000 < v < 3400)
        self.assertEqual(h, 720)
        self.assertEqual(convert.compress_plan(600, 25, 96)[1], 360)
        with self.assertRaises(convert.ConvertFailed):
            convert.compress_plan(3600, 10)
        with self.assertRaises(convert.ConvertFailed):
            convert.compress_plan(0, 10)

    def test_section_args(self):
        self.assertEqual(convert.section_args("1:00-2:30"), "-ss 60 -to 150")
        self.assertEqual(convert.section_args("0:05-"), "-ss 5")
        self.assertEqual(convert.section_args(""), "")

    def test_strip_jpeg(self):
        seg = lambda m, body: bytes([0xFF, m]) + (len(body) + 2).to_bytes(2, "big") + body  # noqa: E731
        jfif, exif, icc = seg(0xE0, b"JFIF\0"), seg(0xE1, b"Exif\0\0GPS..."), seg(0xE2, b"ICC_PROFILE")
        img = b"\xff\xd8" + jfif + exif + icc + seg(0xFE, b"comment") + b"\xff\xda\x00\x02DATA\xff\xd9"
        out = convert.strip_jpeg(img)
        self.assertNotIn(b"Exif", out)
        self.assertNotIn(b"comment", out)
        self.assertIn(b"JFIF", out)
        self.assertIn(b"ICC_PROFILE", out)
        self.assertTrue(out.endswith(b"DATA\xff\xd9"))
        with self.assertRaises(convert.ConvertFailed):
            convert.strip_jpeg(b"PNG")

    def test_out_path_unique(self):
        with tempfile.TemporaryDirectory() as d:
            p = convert.out_path("/x/IMG_1.MOV", d, "_trim", "mp4")
            self.assertEqual(os.path.basename(p), "IMG_1_trim.mp4")
            open(p, "w").close()
            self.assertEqual(os.path.basename(convert.out_path("/x/IMG_1.MOV", d, "_trim", "mp4")),
                             "IMG_1_trim (2).mp4")

    def test_rejects_non_video(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(convert.ConvertFailed):
                convert.convert_one("gif", "/x/a.jpg", d)
            with self.assertRaises(convert.ConvertFailed):
                convert.convert_one("trim", "/x/a.mp4", d)  # no section


class ConvertCliTest(TempEnv):
    def run_cli(self, *argv):
        sent = {}
        with mock.patch.object(shortcut, "send", side_effect=lambda n, r: sent.update(res=r)):
            cli.main(list(argv) + ["--no-update"])
        return sent["res"]

    def test_inbox_strip_jpeg_deletes_inputs(self):
        src = os.path.join(self.sc, "IMG_9.JPG")
        with open(src, "wb") as f:
            f.write(b"\xff\xd8\xff\xe1\x00\x06Exif\xff\xda\x00\x02D\xff\xd9")
        res = self.run_cli("convert", "strip", "--inbox")
        self.assertEqual(res["status"], "ok", res["message"])
        self.assertEqual([(f["name"], f["save"]) for f in res["files"]], [("IMG_9.jpg", "photos")])
        self.assertFalse(os.path.exists(src))
        self.assertTrue(res["files"][0]["path"].startswith(os.path.join(self.sc, "tapsave-outbox")))

    def test_ringtone_from_inbox(self):
        src = os.path.join(self.sc, "Trimmed.m4a")
        open(src, "wb").close()

        def fake_ffmpeg(args):
            dst = args.rsplit('"', 2)[-2]
            self.assertIn("-t 30.00", args)
            self.assertIn("afade=t=out:st=29.00:d=1.00", args)
            open(dst, "wb").write(b"m4a")
            return True
        with mock.patch.object(convert, "ffmpeg", side_effect=fake_ffmpeg), \
                mock.patch.object(convert, "duration", return_value=45.0), \
                mock.patch.object(cli.env, "ffmpeg_available", return_value=True):
            res = self.run_cli("convert", "ringtone", "--inbox")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["title"], "Ringtone")
        self.assertEqual([(f["name"], f["save"]) for f in res["files"]], [("Trimmed (ringtone).m4a", "ringtone")])
        self.assertIn("first 30 seconds", res["message"])
        self.assertFalse(os.path.exists(src))

    def test_for_ringtone_hands_audio_to_the_shortcut(self):
        args = cli.build_parser().parse_args(["audio", "--for-ringtone"])
        self.assertEqual(cli.make_request(args, config.load(), ["https://youtu.be/x"]).save_audio, "ringtone-trim")

    def test_as_gif_turns_downloaded_videos_into_gifs(self):
        out_dir = os.path.join(self.tmp.name, "dl")
        os.makedirs(out_dir)
        vid, img = os.path.join(out_dir, "tweet.mp4"), os.path.join(out_dir, "photo.jpg")
        for p in (vid, img):
            open(p, "wb").close()
        made = []

        def fake_ffmpeg(args):
            self.assertIn("scale='min(480,iw)'", args)
            dst = args.rsplit('"', 2)[-2]
            open(dst, "wb").close()
            made.append(dst)
            return True
        with mock.patch.object(cli.media, "run", return_value={"files": [(vid, "photos"), (img, "photos")],
                                                               "title": "A post", "errors": []}) as run, \
                mock.patch.object(convert, "ffmpeg", side_effect=fake_ffmpeg), \
                mock.patch.object(cli.env, "ffmpeg_available", return_value=True):
            res = self.run_cli("video", "--as-gif", "--b64", "aHR0cHM6Ly94LmNvbS9hL3N0YXR1cy8x")
        self.assertEqual(run.call_args[0][0].mode, "video")
        self.assertEqual(res["status"], "ok", res["message"])
        self.assertEqual([(f["name"], f["save"]) for f in res["files"]], [("tweet.gif", "photos"), ("photo.jpg", "photos")])
        self.assertFalse(os.path.exists(vid))
        self.assertEqual(made, [os.path.join(out_dir, "tweet.gif")])

    def test_as_gif_needs_ffmpeg(self):
        with mock.patch.object(cli.env, "ffmpeg_available", return_value=False):
            res = self.run_cli("video", "--as-gif", "--b64", "aHR0cHM6Ly94LmNvbS9hL3N0YXR1cy8x")
        self.assertEqual(res["status"], "error")
        self.assertIn("ffmpeg", res["message"])

    def test_no_files(self):
        res = self.run_cli("convert", "gif", "--inbox")
        self.assertEqual(res["status"], "error")

    def test_bad_op(self):
        self.assertEqual(self.run_cli("convert", "explode")["status"], "error")


# ---------------------------------------------------------------- subscriptions
class SubsTest(TempEnv):
    ENTRIES = [{"id": "a1", "ie_key": "Youtube"}, {"id": "b2", "ie_key": "Youtube"}]

    def peeker(self, url, latest, cookies=None):
        return "Some Channel - Videos", self.ENTRIES[:latest]

    def test_normalize(self):
        self.assertEqual(subs.normalize("https://www.youtube.com/@name"), "https://www.youtube.com/@name/videos")
        self.assertEqual(subs.normalize("https://youtube.com/@name/?si=x"), "https://youtube.com/@name/videos")
        u = "https://www.youtube.com/playlist?list=PL1"
        self.assertEqual(subs.normalize(u), u)

    def test_add_from_now_marks_existing(self):
        s, marked = subs.add("https://www.youtube.com/@x", latest=2, peeker=self.peeker)
        self.assertEqual((s["name"], marked), ("Some Channel", 2))
        self.assertEqual(subs.read_archive(), {"youtube a1", "youtube b2"})
        with self.assertRaises(subs.SubError):
            subs.add("https://www.youtube.com/@x", peeker=self.peeker)

    def test_add_include_existing(self):
        _, marked = subs.add("https://www.youtube.com/@y", from_now=False, peeker=self.peeker)
        self.assertEqual(marked, 0)
        self.assertEqual(subs.read_archive(), set())

    def test_remove(self):
        subs.add("https://www.youtube.com/@x", peeker=self.peeker)
        self.assertEqual(subs.remove(1)["name"], "Some Channel")
        with self.assertRaises(subs.SubError):
            subs.remove(1)

    def test_sync_runs_each_subscription_with_archive(self):
        subs.save([{"url": "https://www.youtube.com/@a/videos", "name": "A", "mode": "video", "latest": 3},
                   {"url": "https://www.youtube.com/@b/videos", "name": "B", "mode": "audio", "latest": 1}])
        reqs = []

        def fake_run(req, ffmpeg, keep_outbox=False, **k):
            reqs.append((req, keep_outbox))
            if req.mode == "audio":
                p = os.path.join(env.outbox_dir(), "B - x.m4a")
                os.makedirs(env.outbox_dir(), exist_ok=True)
                open(p, "w").close()
                return {"files": [(p, "files")], "title": "x", "errors": []}
            return {"files": [], "title": "", "errors": []}
        sent = {}
        with mock.patch.object(media, "run", side_effect=fake_run), \
                mock.patch.object(env, "ffmpeg_available", return_value=True), \
                mock.patch.object(shortcut, "send", side_effect=lambda n, r: sent.update(res=r)):
            cli.main(["sync", "--no-update"])
        self.assertEqual([(r.mode, r.items, r.engine, r.playlist, k) for r, k in reqs],
                         [("video", "1-3", "ytdlp", True, True), ("audio", "1-1", "ytdlp", True, True)])
        self.assertTrue(all(r.archive == subs.archive_path() for r, _ in reqs))
        self.assertEqual(sent["res"]["title"], "Sync: 1 new")
        o = media.build_ytdlp_opts(reqs[0][0], "/w", True)
        self.assertEqual((o["download_archive"], o["playlist_items"]), (subs.archive_path(), "1-3"))

    def test_sync_nothing_new(self):
        subs.save([{"url": "u", "name": "A", "mode": "video", "latest": 3}])
        sent = {}
        with mock.patch.object(media, "run", return_value={"files": [], "title": "", "errors": []}), \
                mock.patch.object(env, "ffmpeg_available", return_value=True), \
                mock.patch.object(shortcut, "send", side_effect=lambda n, r: sent.update(res=r)):
            cli.main(["sync", "--no-update"])
        self.assertEqual((sent["res"]["status"], sent["res"]["message"]), ("info", "No new videos."))


# ---------------------------------------------------------------- dependencies
class DepsTest(unittest.TestCase):
    def test_one_by_one_after_failure(self):
        from tapsave import updater
        calls = []

        def pip(pkgs):
            calls.append(list(pkgs))
            return 1 if "segno" in pkgs else 0
        with mock.patch.object(env, "is_ashell", return_value=True):
            failed = updater.install_deps(installer=pip)
        self.assertEqual(failed, ["segno"])
        self.assertEqual(calls[0], updater.DEPS)
        self.assertEqual(len(calls), 1 + len(updater.DEPS))
        self.assertNotIn("pytubefix", updater.DEPS)

    def test_no_retry_when_ok(self):
        from tapsave import updater
        calls = []
        self.assertEqual(updater.install_deps(installer=lambda p: calls.append(p) or 0), [])
        self.assertEqual(len(calls), 1)

    def test_describe(self):
        from tapsave import updater
        self.assertEqual(updater.describe_failures([]), (False, ""))
        fatal, msg = updater.describe_failures(["segno"])
        self.assertFalse(fatal)
        self.assertIn("segno", msg)
        self.assertTrue(updater.describe_failures(["yt-dlp", "segno"])[0])


class SetupTest(TempEnv):
    def test_optional_failure_is_not_an_error(self):
        from tapsave import updater
        sent = {}
        with mock.patch.object(updater, "install_deps", return_value=["instaloader"]), \
                mock.patch.object(shortcut, "send", side_effect=lambda n, r: sent.update(res=r)):
            cli.main(["setup"])
        self.assertEqual((sent["res"]["status"], sent["res"]["title"]), ("info", "Setup complete"))
        self.assertIn("Could not install: instaloader", sent["res"]["message"])
        self.assertIn("Not installed: instaloader", sent["res"]["message"])

    def test_required_failure_is_an_error(self):
        from tapsave import updater
        sent = {}
        with mock.patch.object(updater, "install_deps", return_value=["yt-dlp"]), \
                mock.patch.object(shortcut, "send", side_effect=lambda n, r: sent.update(res=r)):
            cli.main(["setup"])
        self.assertEqual(sent["res"]["status"], "error")


# ---------------------------------------------------------------- display
class UiTest(TempEnv):
    def test_screen_frames(self):
        import io
        from contextlib import redirect_stdout
        from tapsave import ui
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"TAPSAVE_UI": "screen", "COLUMNS": "40"}), redirect_stdout(buf):
            ui.setup()
            ui.begin("Saving video", "youtu.be/x")
            ui.progress(5e6, 10e6, 2e6, 3)
            ui.note("a note")
            ui.note("a note")  # repeated notes are shown once
            ui.finish(True, ["1.0 MB -> Photos  a.mp4"], "Title")
            ui.close()
        frames = [f for f in buf.getvalue().split("\x1b[H\x1b[2J") if f.strip()]
        self.assertTrue(any("50%" in f and "2.0 MB/s" in f for f in frames))
        self.assertIn("Done", frames[-1])
        self.assertIn("Title", frames[-1])
        self.assertEqual(frames[-1].count("a note"), 1)
        ui.S.screen = False

    def test_fit_uses_display_width(self):
        from tapsave import ui
        for text in ("日本語のとても長い動画タイトルがここに入ります", "short", "🎬 Saving video", "a" * 80):
            out = ui._fit(text, 30)
            self.assertEqual(sum(ui._dw(c) for c in out), 30, out)
        self.assertTrue(ui._fit("a" * 80, 30).rstrip().endswith("…"))

    def test_progress_reporting_for_execute_long_command(self):
        from tapsave import ui
        calls = []
        with mock.patch.object(env, "run_command", side_effect=lambda c, timeout=None: calls.append(c) or 0):
            ui.setup(report=True)
            ui.begin("Saving video", "youtu.be/x")
            ui.progress(5e6, 10e6, 2e6, 3)
            ui.finish(True, [])
        ui.S.report = False
        ui.S.quiet = False
        self.assertEqual(calls[0], "progress --title 'Saving video'")
        self.assertIn("progress 50% 'Downloading · 2.0 MB/s · 0:03 left · 5.0 MB of 10.0 MB'", calls)
        self.assertEqual(calls[-1], "progress --done")

    def test_selftest(self):
        sent = {}
        with mock.patch.object(shortcut, "send", side_effect=lambda n, r: sent.update(res=r)):
            cli.main(["selftest"])
        r = sent["res"]
        self.assertTrue(r["debug"])
        self.assertIn("files", [f["save"] for f in r["files"]])
        self.assertTrue(all(os.path.exists(f["path"]) for f in r["files"]))


# ---------------------------------------------------------------- the "Note" alert
class NoteTest(TempEnv):
    def test_empty_message_is_left_out(self):
        text = shortcut.encode_payload(shortcut.make_result("ok", "", title="t", files=[]))
        self.assertNotIn("message", shortcut.decode_payload(text))
        text = shortcut.encode_payload(shortcut.make_result("ok", "  \n", title="t"))
        self.assertNotIn("message", shortcut.decode_payload(text))
        self.assertEqual(shortcut.decode_payload(shortcut.encode_payload(
            shortcut.make_result("partial", "one failed")))["message"], "one failed")

    def test_update_note_not_added_to_successful_saves(self):
        from tapsave import updater
        sent = {}
        ok = shortcut.make_result("ok", "", title="t")
        with mock.patch.object(updater, "auto", return_value={"code_updated": "9.9.9"}), \
                mock.patch.object(cli, "cmd_download", return_value=ok), \
                mock.patch.object(shortcut, "send", side_effect=lambda n, r: sent.update(res=r)):
            cli.main(["video", "https://youtu.be/x"])
        self.assertNotIn("message", shortcut.decode_payload(shortcut.encode_payload(sent["res"])))


# ---------------------------------------------------------------- big files
class BigFileTest(TempEnv):
    def test_big_files_stay_in_files_app(self):
        home = os.path.join(self.tmp.name, "docs")
        with mock.patch.dict(os.environ, {"TAPSAVE_HOME": home}):
            small, big = os.path.join(self.sc, "a.mp4"), os.path.join(self.sc, "b.mp4")
            for p, n in ((small, 10), (big, 3000)):
                with open(p, "wb") as f:
                    f.write(b"x" * n)
            res = shortcut.make_result("ok", "", files=[shortcut.file_entry(small, "photos"),
                                                        shortcut.file_entry(big, "photos")])
            cli.keep_big_files(res, {"big_file_mb": 0.001})
        self.assertEqual([f["save"] for f in res["files"]], ["photos", "kept"])
        self.assertTrue(res["files"][1]["path"].startswith(os.path.join(home, "Tapsave")))
        self.assertIn("a-Shell > Tapsave", res["message"])


# ---------------------------------------------------------------- shortcut newer than the program
class VersionSkewTest(TempEnv):
    def run_cli(self, argv):
        sent = {}
        with mock.patch.object(shortcut, "send", side_effect=lambda n, r: sent.update(name=n, res=r)):
            rc = cli.main(argv)
        return rc, sent

    def test_peek(self):
        self.assertEqual(cli._peek(["x", "--sc-version", "2.0.1"], "--sc-version"), "2.0.1")
        self.assertEqual(cli._peek(["--shortcut=Tapsave"], "--shortcut"), "Tapsave")
        self.assertIsNone(cli._peek(["--shortcut"], "--shortcut"))

    def test_unknown_command_goes_back_to_the_shortcut(self):
        with mock.patch.object(cli, "_update_and_rerun", return_value=None) as up:
            rc, sent = self.run_cli(["newcmd", "--sc-version", "99.0.0", "--shortcut", "Tapsave"])
        up.assert_called_once()
        self.assertEqual((rc, sent["name"], sent["res"]["status"]), (2, "Tapsave", "error"))
        self.assertIn("More > Update", sent["res"]["message"])

    def test_newer_shortcut_triggers_update_and_rerun(self):
        with mock.patch.object(cli, "_update_and_rerun", return_value=0) as up:
            rc, sent = self.run_cli(["doctor", "--sc-version", "99.0.0", "--shortcut", "Tapsave"])
        up.assert_called_once()
        self.assertEqual((rc, sent), (0, {}))

    def test_same_version_runs_normally(self):
        from tapsave import __version__
        with mock.patch.object(cli, "_update_and_rerun") as up:
            rc, sent = self.run_cli(["doctor", "--sc-version", __version__, "--shortcut", "Tapsave"])
        up.assert_not_called()
        self.assertEqual(sent["res"]["title"], "Diagnostics")


# ---------------------------------------------------------------- thumbnails / QR
class ExtrasTest(unittest.TestCase):
    def test_youtube_urls(self):
        self.assertEqual(extras.youtube_thumbnail_urls("https://youtu.be/jNQXAC9IVRw?si=x")[0],
                         "https://i.ytimg.com/vi/jNQXAC9IVRw/maxresdefault.jpg")
        self.assertEqual(len(extras.youtube_thumbnail_urls("https://www.youtube.com/shorts/abcdefghijk")), 3)
        self.assertEqual(extras.youtube_thumbnail_urls("https://example.com"), [])

    def test_best_thumbnail(self):
        info = {"thumbnails": [{"url": "s", "width": 120, "height": 90}, {"url": "l", "width": 1280, "height": 720},
                               {"url": "n"}]}
        self.assertEqual(extras.best_thumbnail(info), "l")
        self.assertEqual(extras.best_thumbnail({"thumbnail": "t"}), "t")

    def test_og_image(self):
        self.assertEqual(extras.og_image('<meta property="og:image" content="https://a/b.jpg?x=1&amp;y=2">'),
                         "https://a/b.jpg?x=1&y=2")
        self.assertEqual(extras.og_image("<meta content='c.png' property='og:image'>"), "c.png")
        self.assertIsNone(extras.og_image("<html>"))

    def test_qr(self):
        try:
            import segno  # noqa: F401
        except ImportError:
            self.skipTest("segno not installed")
        with tempfile.TemporaryDirectory() as d:
            p = extras.qr_png("https://is.gd/abc", os.path.join(d, "q.png"))
            with open(p, "rb") as f:
                self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n")
        with self.assertRaises(extras.ExtraFailed):
            extras.qr_png("", "/tmp/x.png")


if __name__ == "__main__":
    unittest.main()
