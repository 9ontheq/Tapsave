"""Run the generated shortcut in a simulator and check what the user sees on every path."""

import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "shortcuts"))
sys.path.insert(0, HERE)
import build_shortcut as bs  # noqa: E402
from shortcut_sim import Sim  # noqa: E402
from tapsave import cli, shortcut  # noqa: E402

WF = bs.build("Tapsave", "9ontheq/Tapsave", "master", "9.9.9")["WFWorkflowActions"]


def dialogs(events):
    return [e for e in events if e[0] in ("alert", "notification", "menu", "ask")]


def run_result(result, **kw):
    """The shortcut started by a-Shell with a result."""
    files = {f["path"]: b"x" for f in result.get("files", [])}
    return Sim(WF, input=shortcut.encode_payload(result), files=files, **kw).run()


def scripted(choices: dict, default_first=True):
    """menu() that picks by prompt prefix."""
    def pick(prompt, items):
        for prefix, choice in choices.items():
            if str(prompt).startswith(prefix):
                return choice
        return items[0]
    return pick


class ResultTest(unittest.TestCase):
    def entry(self, name, save="photos"):
        return {"path": f"/group/tapsave-outbox/{name}", "name": name, "save": save}

    def test_saved_video(self):
        ev = run_result(shortcut.make_result("ok", "", title="Me at the zoo", files=[self.entry("zoo.mp4")]))
        self.assertIn(("savetocameraroll", "zoo.mp4"), ev)  # the real name, not the path
        self.assertEqual(dialogs(ev), [("notification", "", "Saved: Me at the zoo")])
        self.assertEqual(ev[-1], ("stop",))

    def test_save_destinations(self):
        ev = run_result(shortcut.make_result("ok", "", title="t", files=[
            self.entry("a.m4a", "files"), self.entry("b.png", "share"), self.entry("c.jpg", "photos")]))
        self.assertIn(("documentpicker.save", "a.m4a"), ev)
        self.assertIn(("previewdocument", "b.png"), ev)
        self.assertIn(("savetocameraroll", "c.jpg"), ev)
        self.assertEqual([d[0] for d in dialogs(ev)], ["notification"])

    def test_error(self):
        ev = run_result(shortcut.make_result("error", "Download failed:\nboom", title="Video"))
        self.assertEqual(dialogs(ev), [("alert", "Error: Video", "Download failed:\nboom")])
        self.assertNotIn("savetocameraroll", [e[0] for e in ev])

    def test_error_without_title_has_a_title(self):
        sent = {}
        with mock.patch.object(shortcut, "send", side_effect=lambda n, r: sent.update(res=r)):
            cli.main(["video", "no link here", "--no-update", "--shortcut", "Tapsave"])
        ev = run_result(sent["res"])
        (kind, title, message), = dialogs(ev)
        self.assertEqual(kind, "alert")
        self.assertFalse(title.endswith(": "), title)
        self.assertIn("No URL found", message)

    def test_info(self):
        ev = run_result(shortcut.make_result("info", "Tapsave: 2.0.4", title="Diagnostics"))
        self.assertEqual(dialogs(ev), [("alert", "Diagnostics", "Tapsave: 2.0.4")])

    def test_partial_shows_the_note(self):
        ev = run_result(shortcut.make_result("partial", "Some downloads failed:\nx", title="2 items",
                                             files=[self.entry("a.mp4")]))
        self.assertEqual(dialogs(ev), [("notification", "", "Saved: 2 items"),
                                       ("alert", "Note", "Some downloads failed:\nx")])

    def test_no_empty_note(self):
        # the bug from 2.0.4: an empty message showed an empty "Note" alert
        ev = run_result(shortcut.make_result("ok", "", title="t", files=[self.entry("a.mp4")]))
        self.assertNotIn("alert", [d[0] for d in dialogs(ev)])

    def test_clipboard(self):
        ev = run_result(shortcut.make_result("info", "https://is.gd/a\n\nCopied to the clipboard.",
                                             title="Short link", extra={"clipboard": "https://is.gd/a"}))
        self.assertIn(("clipboard", "https://is.gd/a"), ev)
        self.assertEqual([d[0] for d in dialogs(ev)], ["alert"])

    def test_kept_big_file_is_not_fetched(self):
        res = shortcut.make_result("ok", "Too big to hand over to Shortcuts, so kept in the Files app.",
                                   title="t", files=[self.entry("big.mp4", "kept")])
        ev = Sim(WF, input=shortcut.encode_payload(res), files={}).run()  # Get File would fail: no file
        self.assertNotIn("savetocameraroll", [e[0] for e in ev])
        self.assertEqual([d[0] for d in dialogs(ev)], ["notification", "alert"])

    def test_test_saving_alerts_only_in_test(self):
        res = shortcut.make_result("ok", "", title="Test", files=[self.entry("v.mp4"), self.entry("t.txt", "files")],
                                   extra={"debug": True})
        titles = [d[1] for d in dialogs(run_result(res))]
        self.assertEqual(titles, ["Test 1 of 3: result received",
                                  "Test 2 of 3: got the file from a-Shell", "Test 3 of 3: saved",
                                  "Test 2 of 3: got the file from a-Shell", "Test 3 of 3: saved", ""])

    def test_real_selftest_result(self):
        with tempfile.TemporaryDirectory() as d:
            sc = os.path.join(d, "sc")
            os.makedirs(sc)
            sent = {}
            with mock.patch.dict(os.environ, {"TAPSAVE_DATA": os.path.join(d, "data"), "TAPSAVE_SHORTCUTS": sc,
                                              "TAPSAVE_ASHELL": "0"}), \
                    mock.patch.object(shortcut, "send", side_effect=lambda n, r: sent.update(res=r)):
                cli.main(["selftest", "--shortcut", "Tapsave"])
            ev = run_result(sent["res"])
        saved = [e for e in ev if e[0] in ("savetocameraroll", "documentpicker.save")]
        self.assertIn(("documentpicker.save", "Tapsave test.txt"), saved)
        self.assertIn(("savetocameraroll", "Tapsave test image.png"), saved)

    def test_downloaded_ringtone_is_trimmed_then_made(self):
        ev = run_result(shortcut.make_result("ok", "", title="Song", files=[self.entry("Song.m4a", "ringtone-trim")]))
        self.assertEqual(dialogs(ev), [("alert", "Make a ringtone", bs.RINGTONE_HINT)])
        self.assertIn(("trim", "Song.m4a"), ev)
        self.assertIn(("putfile", ["Song.m4a"]), ev)  # named back after Trim Media
        cmd = [e for e in ev if e[0] == "ashell"][-1]
        self.assertEqual(cmd[1], "open")
        self.assertIn("python3 $HOME/Documents/tapsave/tapsave.py convert ringtone --inbox --shortcut Tapsave "
                      "--sc-version 9.9.9 && clear'", cmd[2])
        self.assertEqual(ev[-1], ("stop",))

    def test_finished_ringtone_explains_then_shares(self):
        ev = run_result(shortcut.make_result("ok", "", title="Ringtone",
                                             files=[self.entry("Song (ringtone).m4a", "ringtone")]))
        self.assertEqual(dialogs(ev), [("alert", "Set as ringtone", bs.RINGTONE_HOWTO),
                                       ("notification", "", "Saved: Ringtone")])
        self.assertIn(("share", "Song (ringtone).m4a"), ev)

    def test_shortcut_update_offer(self):
        res = shortcut.make_result("ok", "", title="t", extra={
            "shortcut_update": {"version": "3.0.0", "url": "https://example.com/Tapsave.shortcut"}})
        ev = Sim(WF, input=shortcut.encode_payload(res), menu=scripted({"Shortcut version": "Update now"})).run()
        self.assertIn(("menu", "Shortcut version 3.0.0 is available", "Update now"), ev)
        self.assertIn(("openurl", "https://example.com/Tapsave.shortcut"), ev)

    def test_no_update_offer_without_url(self):
        ev = run_result(shortcut.make_result("ok", "", title="t"))
        self.assertNotIn("menu", [e[0] for e in ev])


class BackgroundTest(unittest.TestCase):
    """iOS 27+: Execute Long Command runs Tapsave in the background and returns the result."""

    def env(self, long_output, check="TAPSAVE_LONG"):
        def ashell(cmd, window):
            if window == "close" and cmd.startswith("awk"):
                return check + "\n"
            if window == "long":
                return long_output
            return ""
        return ashell

    def run_video(self, ios, ashell, files=None):
        return Sim(WF, input="https://youtu.be/x", ios=ios, files=files or {},
                   menu=scripted({"YouTube": "🎬 Save video", "Resolution": "1080p (recommended)"}), ashell=ashell).run()

    def test_ios_27_runs_in_the_background(self):
        res = shortcut.make_result("ok", "", title="Zoo", files=[
            {"path": "/g/tapsave-outbox/zoo.mp4", "name": "zoo.mp4", "save": "photos"}])
        ev = self.run_video("27.2", self.env("progress output\n" + shortcut.encode_payload(res) + "\n"),
                            {"/g/tapsave-outbox/zoo.mp4": b"x"})
        windows = [e[1] for e in ev if e[0] == "ashell"]
        self.assertEqual(windows, ["close", "long"])  # never opens a-Shell
        long_cmd = [e[2] for e in ev if e[0] == "ashell" and e[1] == "long"][0]
        self.assertIn("tapsave.py video -q 1080 --b64=", long_cmd)
        self.assertIn(" --progress;", long_cmd)
        self.assertNotIn("--shortcut", long_cmd)  # nothing to call back
        self.assertIn(("savetocameraroll", "zoo.mp4"), ev)
        self.assertEqual(dialogs(ev)[-1], ("notification", "", "Saved: Zoo"))

    def test_background_error_is_shown(self):
        res = shortcut.make_result("error", "Download failed:\nboom", title="Saving video")
        ev = self.run_video("27.2", self.env(shortcut.encode_payload(res)))
        self.assertEqual(dialogs(ev)[-1], ("alert", "Error: Saving video", "Download failed:\nboom"))
        self.assertNotIn("open", [e[1] for e in ev if e[0] == "ashell"])

    def test_not_installed_falls_back_to_the_app(self):
        ev = self.run_video("27.2", self.env("TAPSAVE_NOT_INSTALLED\n"))
        self.assertEqual([e[1] for e in ev if e[0] == "ashell"], ["close", "long", "open"])

    def test_older_ios_never_reaches_the_new_action(self):
        for ios in ("26.4", "18.7"):
            ev = self.run_video(ios, self.env("", check="TAPSAVE_APP"))
            self.assertEqual([e[1] for e in ev if e[0] == "ashell"], ["close", "open"], ios)

    def test_check_failing_falls_back_to_the_app(self):
        ev = self.run_video("27.2", lambda c, w: "")  # e.g. the extension did not run
        self.assertEqual([e[1] for e in ev if e[0] == "ashell"], ["close", "open"])

    def test_version_check_script(self):
        import subprocess
        a, mid = bs.LONG_CHECK.split("{ios}")
        mid = mid.format(min_ios=27, min_ashell=20402)
        cases = {("27.2", "2.4.2"): "LONG", ("27.2", "2.4.1"): "APP", ("26.4", "2.4.2"): "APP",
                 ("27.2", ""): "LONG", ("18.7", ""): "APP", ("28.0", "3.0.0"): "LONG"}
        for (ios, app), want in cases.items():
            out = subprocess.run(["sh", "-c", a + ios + mid], capture_output=True, text=True,
                                 env={"APPVERSION": app, "PATH": os.environ.get("PATH", "")}).stdout.strip()
            self.assertEqual(out, "TAPSAVE_" + want, (ios, app))


class MenuTest(unittest.TestCase):
    def command(self, events):
        cmds = [e for e in events if e[0] == "ashell" and e[1] == "open"]
        self.assertEqual(len(cmds), 1, events)
        return cmds[0][2]

    def test_youtube_save_video_asks_resolution(self):
        ev = Sim(WF, input="https://youtu.be/jNQXAC9IVRw",
                 menu=scripted({"YouTube": "🎬 Save video", "Resolution": "720p"})).run()
        menus = [e[1] for e in ev if e[0] == "menu"]
        self.assertEqual(menus, ["YouTube", "Resolution (the closest one available is saved)"])
        cmd = self.command(ev)
        self.assertIn("tapsave.py video -q 720 --b64=", cmd)
        self.assertIn("--shortcut Tapsave --sc-version 9.9.9", cmd)

    def test_every_context_menu(self):
        cases = {"https://www.youtube.com/@jawed": "YouTube channel / playlist",
                 "https://www.tiktok.com/@a/video/1": "Social media post",
                 "https://example.com/v.mp4": "Web page"}
        for url, title in cases.items():
            ev = Sim(WF, input=url, menu=scripted({title: "🖼 Save thumbnail" if "Social" in title or "Web" in title
                                                   else "➕ Subscribe (video)"})).run()
            self.assertEqual(ev[0][:2], ("menu", title), url)
            self.assertIn(" thumb --b64=" if "Social" in title or "Web" in title else " sub add --b64=", self.command(ev))

    def test_nothing_shared_and_empty_clipboard_still_parses(self):
        from tapsave import cli
        ev = Sim(WF, menu=scripted({"Tapsave": "⚙️ More", "More": "🩺 Diagnostics"})).run()
        cmd = self.command(ev)
        self.assertIn(" doctor --b64= --shortcut ", cmd)
        argv = cmd[cmd.index(" doctor ") + 1:].split(" &&")[0].split()
        self.assertEqual(cli.build_parser().parse_args(argv).b64, "")

    def test_tiktok_menu_says_save_video(self):
        ev = Sim(WF, input="https://www.tiktok.com/@a/video/1", menu=scripted({"Social media post": bs.SOCIAL_SAVE})).run()
        items = [a["WFWorkflowActionParameters"].get("WFMenuItems") for a in WF
                 if a["WFWorkflowActionParameters"].get("WFMenuPrompt") == "Social media post"][0]
        self.assertEqual(items[0], "🎬 Save video / photos")
        self.assertIn("tapsave.py auto --b64=", self.command(ev))

    def test_x_post_can_be_saved_as_gif(self):
        ev = Sim(WF, input="https://x.com/a/status/1", menu=scripted({"Social media post": "🎞 Save as GIF"})).run()
        self.assertIn("tapsave.py video --as-gif --b64=", self.command(ev))

    def test_all_options_opens_the_full_menu(self):
        ev = Sim(WF, input="https://youtu.be/x", menu=scripted({"YouTube": "☰ All options", "Tapsave": "⚙️ More",
                                                                "More": "🩺 Diagnostics"})).run()
        self.assertEqual([e[1] for e in ev if e[0] == "menu"], ["YouTube", "Tapsave", "More"])
        self.assertIn(" doctor --b64=", self.command(ev))

    def test_nothing_shared_opens_the_full_menu(self):
        ev = Sim(WF, input=None, clipboard="", menu=scripted({"Tapsave": "🎵 Save audio", "Audio": "mp3"})).run()
        self.assertEqual(ev[0][1], "Tapsave")
        self.assertIn(" audio -a mp3 --b64=", self.command(ev))

    def test_copied_link_is_used(self):
        ev = Sim(WF, input=None, clipboard="https://youtu.be/x", menu=scripted({"YouTube": "🖼 Save thumbnail"})).run()
        self.assertIn(" thumb --b64=aHR0cHM6Ly95b3V0dS5iZS94 ", self.command(ev))

    def test_every_full_menu_item_reaches_a_command_or_stops(self):
        for item in bs.FULL_MENU:
            ev = Sim(WF, input="https://youtu.be/x", menu=scripted({"YouTube": "☰ All options", "Tapsave": item}),
                     ashell=lambda c, w: "").run()
            ends = [e[0] for e in ev]
            self.assertTrue("ashell" in ends or ends[-1] == "stop", (item, ev))

    def test_automation_sync(self):
        ev = Sim(WF, input="tapsave-sync").run()
        self.assertNotIn("menu", [e[0] for e in ev])
        self.assertIn(" sync --b64=", self.command(ev))

    def test_link_tools_quick_path(self):
        payload = shortcut.encode_payload(shortcut.make_result(
            "info", "https://is.gd/a\n\nCopied to the clipboard.", title="Short link", extra={"clipboard": "https://is.gd/a"}))
        ev = Sim(WF, input="https://youtu.be/x", menu=scripted({"YouTube": "🔗 Link tools", "Link tools": "✂️ Shorten URL"}),
                 ashell=lambda c, w: "noise\n" + payload + "\n" if w == "close" else "").run()
        self.assertEqual([e[1] for e in ev if e[0] == "ashell"], ["close"])  # no app switch
        self.assertIn(("clipboard", "https://is.gd/a"), ev)
        self.assertEqual(dialogs(ev)[-1][:2], ("alert", "Short link"))
        self.assertEqual(ev[-1], ("stop",))

    def test_link_tools_fall_back_to_the_app(self):
        ev = Sim(WF, input="https://youtu.be/x", menu=scripted({"YouTube": "🔗 Link tools", "Link tools": "🧹 Remove tracking"}),
                 ashell=lambda c, w: "Traceback ..." if w == "close" else "").run()
        self.assertIn(" clean --b64=", self.command(ev))

    def test_convert_shared_files(self):
        from shortcut_sim import File
        ev = Sim(WF, input=[File("/p/IMG_1.MOV", "IMG_1.MOV")],
                 menu=scripted({"Shared files": "🎞 Convert my videos", "Convert": "📉 Compress to 10 MB"})).run()
        self.assertIn(("putfile", ["IMG_1.MOV"]), ev)
        self.assertNotIn(("selectphoto",), ev)
        self.assertIn(" convert compress --target-mb 10 --inbox --b64=", self.command(ev))

    def test_convert_from_menu_picks_photos(self):
        ev = Sim(WF, input=None, menu=scripted({"Tapsave": "🎞 Convert my videos", "Convert": "✂️ Trim by time (no quality loss)"}),
                 ask=lambda p, d: "0:01-0:05").run()
        self.assertIn(("selectphoto",), ev)
        self.assertIn(" convert trim --section 0:01-0:05 --inbox ", self.command(ev))

    def test_trim_with_preview_stays_in_shortcuts(self):
        from shortcut_sim import File
        ev = Sim(WF, input=[File("/p/IMG_1.MOV", "IMG_1.MOV")],
                 menu=scripted({"Shared files": "🎞 Convert my videos", "Convert": "✂️ Trim (with preview)",
                                "Save the trimmed": "Save to Photos"})).run()
        self.assertIn(("trim", "IMG_1.MOV"), ev)
        self.assertIn(("savetocameraroll", "Trimmed.MOV"), ev)
        self.assertNotIn("ashell", [e[0] for e in ev])
        self.assertEqual(ev[-1], ("stop",))

    def test_ringtone_from_a_file(self):
        ev = Sim(WF, input=None, menu=scripted({"Tapsave": "🎞 Convert my videos", "Convert": "🔔 Make a ringtone",
                                                "Make a ringtone from": "An audio file in Files"})).run()
        self.assertIn(("pickfile",), ev)
        self.assertNotIn(("selectphoto",), ev)
        self.assertEqual([d[1] for d in dialogs(ev) if d[0] == "alert"], ["Make a ringtone"])
        self.assertIn(("trim", "song.m4a"), ev)
        self.assertIn(("putfile", ["Trimmed.m4a"]), ev)
        self.assertIn(" convert ringtone --inbox --b64=", self.command(ev))

    def test_ringtone_from_a_shared_video(self):
        from shortcut_sim import File
        ev = Sim(WF, input=[File("/p/IMG_1.MOV", "IMG_1.MOV")],
                 menu=scripted({"Shared files": "🎞 Convert my videos", "Convert": "🔔 Make a ringtone"})).run()
        self.assertNotIn("Make a ringtone from", [e[1] for e in ev if e[0] == "menu"])
        self.assertIn(("trim", "IMG_1.MOV"), ev)
        self.assertIn(" convert ringtone --inbox ", self.command(ev))

    def test_ringtone_from_a_link(self):
        ev = Sim(WF, input="https://youtu.be/x", menu=scripted({"YouTube": "🎵 Save audio",
                                                               "Audio": "🔔 Make a ringtone"})).run()
        self.assertIn(" audio -a m4a --for-ringtone --b64=", self.command(ev))

    def test_photos_without_location(self):
        from shortcut_sim import File
        ev = Sim(WF, input=[File("/p/IMG_2.HEIC", "IMG_2.HEIC")],
                 menu=scripted({"Shared files": "🛡 Share photos without location", "Location": "Share"})).run()
        self.assertIn(("share", "IMG_2.jpg"), ev)
        self.assertNotIn("ashell", [e[0] for e in ev])

    def test_every_command_is_accepted_by_the_cli(self):
        """Walk every menu path and check the resulting command line parses."""
        import itertools
        seen = set()
        prompts = {}

        def collect(prompt, items):
            prompts.setdefault(str(prompt), items)
            return items[0]
        Sim(WF, input="https://youtu.be/x", menu=collect, ashell=lambda c, w: "").run()
        for item in bs.FULL_MENU:
            for sub in [None] + [str(i) for i in range(12)]:
                def pick(prompt, items, item=item, sub=sub):
                    if str(prompt) == "YouTube":
                        return "☰ All options"
                    if str(prompt) == "Tapsave":
                        return item
                    if sub is not None and sub.isdigit() and int(sub) < len(items):
                        return items[int(sub)]
                    return items[0]
                ev = Sim(WF, input="https://youtu.be/x", menu=pick, ask=lambda p, d: d or "1",
                         ashell=lambda c, w: "").run()
                import re
                for e in ev:
                    m = re.search(r"then python3 \S+/tapsave\.py (.*?) && clear;", e[2]) if e[0] == "ashell" else None
                    if m:
                        argv = m.group(1).split()
                        cli.build_parser().parse_args(argv)
                        seen.add(argv[0])
        self.assertGreaterEqual(len(seen), 12, seen)


if __name__ == "__main__":
    unittest.main()
