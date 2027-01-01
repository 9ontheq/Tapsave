import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "dev"))
import set_icloud_link as sil  # noqa: E402

URL = "https://www.icloud.com/shortcuts/0123456789abcdef0123456789abcdef"
NOTES = ("Changes\n\n## Install\n\nOpen this link on the iPhone or iPad:\n\n"
         "- https://github.com/o/r/releases/latest/download/Tapsave.shortcut\n- https://is.gd/x (short link)\n\nmore\n")


class AddLinkTest(unittest.TestCase):
    def test_first_in_install_list(self):
        out = sil.add_link(NOTES, URL)
        self.assertIn(f":\n\n- iCloud link: {URL}\n- https://github.com/", out)

    def test_replaces_old_link_once(self):
        once = sil.add_link(NOTES, "https://www.icloud.com/shortcuts/" + "f" * 32)
        twice = sil.add_link(once, URL)
        self.assertEqual(twice.count("iCloud link"), 1)
        self.assertIn(URL, twice)
        self.assertEqual(sil.add_link(twice, URL), twice)

    def test_japanese_link_goes_to_the_japanese_list(self):
        notes = NOTES + "\n日本語版（Japanese）: Tapsave-ja.shortcut\n\n- https://github.com/o/r/releases/latest/download/Tapsave-ja.shortcut\n"
        out = sil.add_link(sil.add_link(notes, URL), URL.replace("0", "9"), "ja")
        en, ja = out.split("日本語版")
        self.assertIn(f"- iCloud link: {URL}\n- https://github.com/o/r/releases/latest/download/Tapsave.shortcut", en)
        self.assertNotIn("Japanese)", en)
        self.assertIn("Tapsave-ja.shortcut\n\n- iCloud link (Japanese): " + URL.replace("0", "9") + "\n- https://", ja)

    def test_no_install_section(self):
        self.assertEqual(sil.add_link("Notes", URL), f"Notes\n\n## Install\n\n- iCloud link: {URL}\n")


class MainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        shutil.copy(os.path.join(sil.ROOT, "update.json"), self.tmp.name)
        self.root = mock.patch.object(sil, "ROOT", self.tmp.name)
        self.root.start()
        self.calls, self.edited = [], []

    def tearDown(self):
        self.root.stop()
        self.tmp.cleanup()

    def runner(self, cmd, **kw):
        self.calls.append(cmd[:3])
        if cmd[:3] == ["gh", "release", "view"]:
            return NOTES
        if cmd[:3] == ["gh", "release", "edit"]:
            with open(cmd[cmd.index("--notes-file") + 1], encoding="utf-8") as f:
                self.edited.append(f.read())
        return ""

    def test_edits_notes_and_update_json(self):
        self.assertEqual(sil.main(["v2.0.0", URL + "/"], runner=self.runner), 0)
        self.assertIn(f"- iCloud link: {URL}\n", self.edited[0])
        with open(os.path.join(self.tmp.name, "update.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["shortcut"]["url"], URL)
        self.assertNotIn(["git", "-C", self.tmp.name], self.calls)

    def test_push(self):
        sil.main(["v2.0.0", URL, "--push"], runner=self.runner)
        self.assertEqual([c[0] for c in self.calls].count("git"), 2)

    def test_notes_only(self):
        sil.main(["v2.0.0", URL, "--notes-only"], runner=self.runner)
        with open(os.path.join(self.tmp.name, "update.json"), encoding="utf-8") as f:
            self.assertNotEqual(json.load(f)["shortcut"]["url"], URL)

    def test_rejects_other_urls(self):
        self.assertEqual(sil.main(["v2.0.0", "https://example.com/x"], runner=self.runner), 2)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
