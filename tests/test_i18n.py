"""Translations: the catalog, the Japanese shortcut, and Japanese messages from the program."""

import io
import os
import re
import string
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "shortcuts"))
sys.path.insert(0, HERE)
import build_shortcut as bs  # noqa: E402
import i18n_scan  # noqa: E402
from shortcut_sim import File, Sim  # noqa: E402
from tapsave import cli, i18n, shortcut, ui, updater  # noqa: E402
from tapsave.catalog_ja import JA  # noqa: E402


def build_ja():
    holder = []
    orig = bs.Builder.__init__

    def init(self, lang="en"):
        orig(self, lang)
        holder.append(self)
    with mock.patch.object(bs.Builder, "__init__", init):
        wf = bs.build("Tapsave-ja", "9ontheq/Tapsave", "master", "9.9.9", "ja")
    return wf["WFWorkflowActions"], holder[-1]


WF_JA, BUILDER_JA = build_ja()


class LangReset(unittest.TestCase):
    def tearDown(self):
        i18n.set_lang("en")


class TrTest(LangReset):
    def test_exact_template_and_lines(self):
        self.assertEqual(i18n.tr("No URL found", "ja"), "URL が見つかりません")
        self.assertEqual(i18n.tr("Unsubscribed from Some Channel", "ja"), "Some Channel の登録を解除しました")
        self.assertEqual(i18n.tr("Failed:\nNo URL found\nsomething from yt-dlp", "ja"),
                         "失敗:\nURL が見つかりません\nsomething from yt-dlp")
        self.assertEqual(i18n.tr("  Saved a.mp4", "ja"), "  a.mp4 を保存しました")
        self.assertEqual(i18n.tr("No URL found", "en"), "No URL found")

    def test_reordered_and_translated_parts(self):
        self.assertEqual(i18n.tr("25 MB is too small for 60.0 minutes of video", "ja"),
                         "60.0 分の動画を 25 MB に収めることはできません")
        self.assertEqual(i18n.tr("  5.0 MB → Photos  a.mp4", "ja"), "  5.0 MB → 写真  a.mp4")

    def test_parts_are_not_translated_unless_marked(self):
        # a channel called "Video" stays "Video"
        self.assertEqual(i18n.tr("Unsubscribed from Video", "ja"), "Video の登録を解除しました")

    def test_catalog_placeholders_match(self):
        for k, v in JA.items():
            n = k.count("{}") + k.count("{t}")
            if n:
                fields = [f for _, f, _, _ in string.Formatter().parse(v) if f is not None]
                self.assertTrue(len(fields) == n, (k, v))
            else:
                self.assertEqual(re.findall(r"\{\w+\}", k), re.findall(r"\{\w+\}", v), k)

    def test_detect(self):
        self.assertEqual(i18n.detect("ja"), "ja")
        with mock.patch.dict(os.environ, {"LANG": "ja_JP.UTF-8", "LC_ALL": ""}):
            self.assertEqual(i18n.detect(""), "ja")
        with mock.patch.dict(os.environ, {"LANG": "en_US.UTF-8", "LC_ALL": ""}):
            self.assertEqual(i18n.detect(None), "en")


class CoverageTest(unittest.TestCase):
    def test_every_program_text_has_a_translation(self):
        self.assertEqual(i18n_scan.missing("ja"), [])

    def test_every_shortcut_text_has_a_translation(self):
        self.assertEqual(BUILDER_JA.missing, [])

    def test_scan_finds_texts(self):
        self.assertGreater(len(i18n_scan.scan()), 150)


class JapaneseShortcutTest(unittest.TestCase):
    def menus(self):
        out = {}
        for a in WF_JA:
            p = a["WFWorkflowActionParameters"]
            if a["WFWorkflowActionIdentifier"].endswith("choosefrommenu"):
                g = out.setdefault(p["GroupingIdentifier"], {"items": None, "cases": []})
                if p["WFControlFlowMode"] == 0:
                    g["items"] = p["WFMenuItems"]
                elif p["WFControlFlowMode"] == 1:
                    g["cases"].append(p["WFMenuItemTitle"])
        return out

    def test_menus_are_japanese_and_cases_match_items(self):
        for g in self.menus().values():
            self.assertEqual(g["items"], g["cases"])
        main = [g["items"] for g in self.menus().values() if "🎬 動画を保存" in g["items"]]
        self.assertTrue(main)

    def test_commands_ask_for_japanese(self):
        ev = Sim(WF_JA, input="https://youtu.be/x", menu=lambda p, items: items[0]).run()
        cmd = [e for e in ev if e[0] == "ashell"][-1][2]
        self.assertIn(" --lang ja && clear;", cmd)
        self.assertIn("--lang ja --shortcut ", cmd)  # also when Tapsave is installed by boot.py
        self.assertIn("--shortcut ", cmd)
        self.assertIn("Tapsave-ja", [str(v) for v in [a["WFWorkflowActionParameters"].get("WFTextActionText")
                                                      for a in WF_JA] if v and "Tapsave-ja" in str(v)][0])

    def test_background_command_asks_for_japanese(self):
        def ashell(cmd, window):
            return "TAPSAVE_LONG" if "awk" in cmd else ""
        ev = Sim(WF_JA, input="https://youtu.be/x", ios="27.2", ashell=ashell).run()
        long_cmd = [e for e in ev if e[0] == "ashell" and e[1] == "long"][0][2]
        self.assertIn(" --lang ja --progress", long_cmd)

    def test_english_shortcut_has_no_lang(self):
        wf = bs.build("Tapsave", "9ontheq/Tapsave", "master", "9.9.9")["WFWorkflowActions"]
        self.assertNotIn("--lang", str(wf))

    def test_result_dialogs_are_japanese(self):
        res = shortcut.make_result("ok", "", title="Song",
                                   files=[{"path": "/g/Song.m4a", "name": "Song.m4a", "save": "ringtone"}])
        ev = Sim(WF_JA, input=shortcut.encode_payload(res), files={"/g/Song.m4a": b"x"}).run()
        dialogs = [e for e in ev if e[0] in ("alert", "notification")]
        self.assertEqual(dialogs[0][1], "着信音に設定")
        self.assertEqual(dialogs[-1], ("notification", "Tapsave-ja", "保存しました: Song"))

    def test_built_file_is_up_to_date(self):
        with open(os.path.join(bs.SRC, "Tapsave-ja.plist"), "rb") as f:
            self.assertEqual(f.read(), bs.render(bs.build("Tapsave-ja", bs.DEFAULT_REPO, bs.DEFAULT_BRANCH,
                                                          bs.shortcut_version(), "ja")))


class ProgramTest(LangReset):
    def run_cli(self, *argv):
        sent = {}
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {"TAPSAVE_DATA": d, "TAPSAVE_SHORTCUTS": d, "TAPSAVE_ASHELL": "0", "TAPSAVE_UI": "plain"}), \
                mock.patch.object(shortcut, "send", side_effect=lambda n, r: sent.update(res=r, name=n)), \
                redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            cli.main(list(argv) + ["--no-update"])
        return sent, out.getvalue() + err.getvalue()

    def test_error_in_japanese(self):
        sent, out = self.run_cli("video", "--lang", "ja", "--shortcut", "Tapsave-ja")
        self.assertEqual(sent["name"], "Tapsave-ja")
        self.assertEqual(sent["res"]["message"], "URL が見つかりません。URL を共有するか、クリップボードにコピーしてください。")
        self.assertEqual(sent["res"]["title"], "動画を保存")
        self.assertIn("失敗", out)

    def test_english_by_default(self):
        with mock.patch.dict(os.environ, {"LANG": "en_US.UTF-8", "LC_ALL": ""}):
            sent, _ = self.run_cli("video")
        self.assertEqual(sent["res"]["title"], "Saving video")

    def test_bad_arguments_in_japanese(self):
        sent, _ = self.run_cli("video", "--lang", "ja", "--sc-version", "99.0.0", "--quality")
        self.assertIn("ショートカット（99.0.0）が Tapsave", sent["res"]["message"])

    def test_screen_in_japanese(self):
        i18n.set_lang("ja")
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"TAPSAVE_UI": "screen"}), redirect_stdout(buf):
            ui.setup()
            ui.begin("Saving video", "youtu.be/x")
            ui.S.last_draw = 0  # draw now, not a quarter second later
            ui.progress(5e6, 10e6, 2e6, 3)
            ui.finish(True, ["  5.0 MB → 写真  a.mp4"], "Me at the zoo")
            ui.close()
        text = buf.getvalue()
        for want in ("動画を保存", "ダウンロード中", "残り 0:03", "5.0 MB / 10.", "✓ 完了", "ショートカットに戻ります…"):
            self.assertIn(want, text)

    def test_shortcut_update_link_per_language(self):
        sc = {"version": "9.0.0", "url": "https://github.com/o/r/releases/latest/download/Tapsave.shortcut"}
        st = {"manifest": {"shortcut": sc}}
        i18n.set_lang("ja")
        self.assertEqual(updater.shortcut_update(st, "1.0.0")["url"],
                         "https://github.com/o/r/releases/latest/download/Tapsave-ja.shortcut")
        sc["url_ja"] = "https://www.icloud.com/shortcuts/" + "a" * 32
        self.assertEqual(updater.shortcut_update(st, "1.0.0")["url"], sc["url_ja"])
        i18n.set_lang("en")
        self.assertEqual(updater.shortcut_update(st, "1.0.0")["url"], sc["url"])

    def test_english_icloud_link_is_not_sent_to_japanese_users(self):
        sc = {"url": "https://www.icloud.com/shortcuts/" + "b" * 32}
        self.assertTrue(i18n.shortcut_url(sc, "ja").endswith("/releases/latest/download/Tapsave-ja.shortcut"))


if __name__ == "__main__":
    unittest.main()
