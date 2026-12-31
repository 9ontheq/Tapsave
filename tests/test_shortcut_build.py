import os
import plistlib
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "shortcuts"))
import build_shortcut as bs  # noqa: E402


def walk_refs(obj):
    if isinstance(obj, dict):
        if obj.get("Type") == "Variable" and "VariableName" in obj:
            yield ("var", obj["VariableName"])
        if obj.get("Type") == "ActionOutput":
            yield ("out", obj["OutputUUID"])
        for v in obj.values():
            yield from walk_refs(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk_refs(v)


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.wf = bs.build("Tapsave", "me/tapsave", "main", "2.0.0")
        self.acts = self.wf["WFWorkflowActions"]

    def test_plist_roundtrip_and_deterministic(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(bs.main(["--out", d]), 0)
            with open(os.path.join(d, "Tapsave.plist"), "rb") as f:
                data = f.read()
            self.assertEqual(len(plistlib.loads(data)["WFWorkflowActions"]), len(bs.build(
                "Tapsave", bs.DEFAULT_REPO, "main", bs.shortcut_version())["WFWorkflowActions"]))
            self.assertEqual(bs.main(["--out", d, "--check"]), 0)  # building again gives the same bytes

    def test_committed_source_is_up_to_date(self):
        self.assertEqual(bs.main(["--check"]), 0, "run: python3 shortcuts/build_shortcut.py")

    def test_control_flow_balanced(self):
        open_groups = {}
        for a in self.acts:
            p = a["WFWorkflowActionParameters"]
            g = p.get("GroupingIdentifier")
            if not g:
                continue
            mode = p["WFControlFlowMode"]
            if mode == 0:
                open_groups[g] = a["WFWorkflowActionIdentifier"]
            elif mode == 2:
                self.assertEqual(open_groups.pop(g), a["WFWorkflowActionIdentifier"])
            else:
                self.assertIn(g, open_groups)
        self.assertEqual(open_groups, {})

    def test_menu_cases_match_items(self):
        menus = {}
        for a in self.acts:
            if a["WFWorkflowActionIdentifier"] != "is.workflow.actions.choosefrommenu":
                continue
            p = a["WFWorkflowActionParameters"]
            if p["WFControlFlowMode"] == 0:
                menus[p["GroupingIdentifier"]] = (p["WFMenuItems"], [])
            elif p["WFControlFlowMode"] == 1:
                menus[p["GroupingIdentifier"]][1].append(p["WFMenuItemTitle"])
        for items, cases in menus.values():
            self.assertEqual(items, cases)

    def test_refs_defined_before_use(self):
        seen_uuid, seen_var = set(), {"Repeat Item"}
        for a in self.acts:
            p = a["WFWorkflowActionParameters"]
            for kind, name in walk_refs({k: v for k, v in p.items() if k != "UUID"}):
                if kind == "out":
                    self.assertIn(name, seen_uuid)
                else:
                    self.assertIn(name, seen_var, f"variable {name} is used before it is defined")
            seen_uuid.add(p["UUID"])
            if a["WFWorkflowActionIdentifier"].endswith(("setvariable", "appendvariable")):
                seen_var.add(p["WFVariableName"])

    def test_token_positions(self):
        t = bs.Builder.tok("動画 🎬 ", bs.var("a"), "x", bs.var("b"))  # non-ASCII: offsets are UTF-16 units
        s = t["Value"]["string"]
        units = s.encode("utf-16-le")
        for k in t["Value"]["attachmentsByRange"]:
            pos = int(k.strip("{}").split(",")[0])
            self.assertEqual(units[pos * 2:pos * 2 + 2].decode("utf-16-le"), bs.OBJ)

    def test_command_contains_protocol_flags(self):
        texts = [a["WFWorkflowActionParameters"]["WFTextActionText"]["Value"]["string"]
                 for a in self.acts if a["WFWorkflowActionIdentifier"].endswith("gettext")]
        run = [t for t in texts if t.startswith("dash -c 'clear; if [ -f $HOME/Documents/tapsave/tapsave.py ]")]
        self.assertEqual(len(run), 1)
        for flag in ("then python3 $HOME/Documents/tapsave/tapsave.py", "--b64", "--shortcut", "--sc-version",
                     " && clear; elif",
                     "elif curl -fsSL", "/tapsave/main/bootstrap.py", "Could not download Tapsave", "fi'"):
            self.assertIn(flag, run[0])

    def test_cli_accepts_menu_args(self):
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
        from tapsave import cli
        texts = [a["WFWorkflowActionParameters"]["WFTextActionText"]["Value"]
                 for a in self.acts if a["WFWorkflowActionIdentifier"].endswith("gettext")]
        argsets = [t["string"].replace(bs.OBJ, "") for t in texts
                   if t["string"].split(" ")[0] in cli.DOWNLOAD_CMDS + cli.LINK_CMDS + cli.TOOL_CMDS + (
                       "info", "resume", "update", "history", "doctor", "setup", "cleanup", "config")]
        self.assertGreater(len(argsets), 30)
        for s in argsets:
            fill = {"--section ": ["0:00-1:00"], "--items ": ["1-3"], "remove ": ["1"],
                    "alt.cobalt_url ": ["https://c.example"], "convert ": ["gif"]}
            argv = s.split() + next((v for k, v in fill.items() if s.endswith(k)), [])
            cli.build_parser().parse_args(argv)
        # the conversion choices are set in a separate variable ("op") and inserted after "convert"
        from tapsave import convert
        ops = [t["string"].replace(bs.OBJ, "") for t in texts if t["string"].split(" ")[0] in convert.OPS]
        self.assertGreaterEqual(len(ops), 8)  # also matches "audio ..." download commands; all must parse
        for op in ops:
            argv = ["convert"] + op.split() + (["0:00-0:05"] if op.endswith("--section ") else []) + ["--inbox"]
            a = cli.build_parser().parse_args(argv)
            self.assertIn(a.text[0], convert.OPS)

    def test_new_actions_present(self):
        ids = {a["WFWorkflowActionIdentifier"] for a in self.acts}
        for i in (bs.PUTFILE, "is.workflow.actions.selectphoto", "is.workflow.actions.image.convert",
                  "is.workflow.actions.setclipboard", "is.workflow.actions.share"):
            self.assertIn(i, ids)
        conv = [a for a in self.acts if a["WFWorkflowActionIdentifier"].endswith("image.convert")][0]
        self.assertFalse(conv["WFWorkflowActionParameters"]["WFImagePreserveMetadata"])

    def test_context_kinds(self):
        cases = {
            "https://youtu.be/jNQXAC9IVRw?si=x": "youtube",
            "Me at the zoo https://www.youtube.com/watch?v=jNQXAC9IVRw": "youtube",
            "https://www.youtube.com/watch?v=a&list=PL1": "ytlist",
            "https://www.youtube.com/@jawed": "ytlist",
            "https://music.youtube.com/playlist?list=OL1": "ytlist",
            "https://www.tiktok.com/@a/video/1": "social",  # "/@" only means a channel on YouTube
            "https://www.instagram.com/reel/C1/": "social",
            "https://x.com/u/status/1": "social",
            "https://www.netflix.com/title/1": "web",
            "https://example.com/v.mp4": "web",
            "IMG_0001.MOV": "files",
        }
        for text, kind in cases.items():
            self.assertEqual(bs.kind_of(text, has_input=True), kind, text)
        self.assertEqual(bs.kind_of("", has_input=False), "none")

    def test_context_menu_items_exist(self):
        for kind, title, items in bs.CONTEXT_MENUS:
            for item in items:
                self.assertTrue(item in bs.ITEMS or item in bs.CONTEXT_EXTRA, item)
        self.assertEqual({k for k, _, _ in bs.CONTEXT_MENUS} | {"none"},
                         {"youtube", "ytlist", "social", "web", "files", "none"})

    def test_items_emitted_once(self):
        # every item's actions appear once (menus only set "pick"), so the shortcut stays small
        put = [a for a in self.acts if a["WFWorkflowActionIdentifier"] == bs.PUTFILE]
        self.assertEqual(len(put), 2)  # Convert, and the ringtone part chosen after downloading
        trim = [a for a in self.acts if a["WFWorkflowActionIdentifier"].endswith("trimvideo")]
        self.assertEqual(len(trim), 3)  # Trim with preview, ringtone from a file, ringtone after downloading
        handlers = [a for a in self.acts if a["WFWorkflowActionIdentifier"].endswith("detect.dictionary")]
        self.assertEqual(len(handlers), 2)  # the result handler (once) and the link tools quick path
        self.assertLess(len(self.acts), 800)

    def test_icon(self):
        self.assertEqual(self.wf["WFWorkflowIcon"], {"WFWorkflowIconStartColor": 463140863,
                                                     "WFWorkflowIconGlyphNumber": 59692})

    def test_save_video_asks_resolution(self):
        menus = [a["WFWorkflowActionParameters"] for a in self.acts
                 if a["WFWorkflowActionIdentifier"].endswith("choosefrommenu")
                 and a["WFWorkflowActionParameters"]["WFControlFlowMode"] == 0]
        res = [m for m in menus if str(m.get("WFMenuPrompt", "")).startswith("Resolution")]
        self.assertEqual(len(res), 2)  # Save video, and Video (quality & options)
        self.assertIn("4K (2160p)", res[0]["WFMenuItems"])

    def test_selftest_alerts(self):
        titles = [a["WFWorkflowActionParameters"].get("WFAlertActionTitle") for a in self.acts
                  if a["WFWorkflowActionIdentifier"].endswith("alert")]
        for t in ("Test 1 of 3: result received", "Test 2 of 3: got the file from a-Shell", "Test 3 of 3: saved"):
            self.assertIn(t, titles)

    def walk_inputs(self):
        """(action id, parameter name, value) for every action input that is a variable attachment."""
        for a in self.acts:
            for name, v in a["WFWorkflowActionParameters"].items():
                if isinstance(v, dict) and v.get("WFSerializationType") == "WFTextTokenAttachment":
                    yield a["WFWorkflowActionIdentifier"], name, v["Value"]
                if name == "WFInput" and isinstance(v, dict) and v.get("Type") == "Variable":
                    yield a["WFWorkflowActionIdentifier"], name, v["Variable"]["Value"]

    def test_no_dictionary_keys_in_inputs_or_conditions(self):
        # Shortcuts rejects these with "Choose a value for each parameter of this action". Working
        # shortcuts (and the Shortcuts editor) use Get Dictionary Value first; keys are only used in text.
        n = 0
        for ident, name, value in self.walk_inputs():
            n += 1
            for agg in value.get("Aggrandizements") or []:
                self.assertNotIn("DictionaryKey", agg, f"{ident} {name}: {value}")
        self.assertGreater(n, 100)

    def test_conditions_look_like_editor_made_ones(self):
        # Same shape as conditions in a shortcut made with the Shortcuts editor: a variable or action
        # output, optionally coerced to text, and a comparison string for "is" / "contains"
        for a in self.acts:
            p = a["WFWorkflowActionParameters"]
            if not a["WFWorkflowActionIdentifier"].endswith("conditional") or p["WFControlFlowMode"] != 0:
                continue
            value = p["WFInput"]["Variable"]["Value"]
            self.assertIn(value["Type"], ("Variable", "ActionOutput", "ExtensionInput", "Clipboard"))
            for agg in value.get("Aggrandizements") or []:
                self.assertEqual(agg, {"Type": "WFCoercionVariableAggrandizement",
                                       "CoercionItemClass": "WFStringContentItem"})
            if p["WFCondition"] in (bs.IS, bs.IS_NOT, bs.CONTAINS):
                self.assertIsInstance(p.get("WFConditionalActionString"), str)

    def test_status_check_reads_the_status_value(self):
        # "If status is error" must look at Get Dictionary Value "status" of the result
        for i, a in enumerate(self.acts):
            p = a["WFWorkflowActionParameters"]
            if a["WFWorkflowActionIdentifier"].endswith("conditional") and p.get("WFConditionalActionString") == "error":
                prev = self.acts[i - 1]
                self.assertEqual(prev["WFWorkflowActionIdentifier"], "is.workflow.actions.getvalueforkey")
                self.assertEqual(prev["WFWorkflowActionParameters"]["WFDictionaryKey"], "status")
                self.assertEqual(p["WFInput"]["Variable"]["Value"]["OutputUUID"],
                                 prev["WFWorkflowActionParameters"]["UUID"])
                break
        else:
            self.fail("no status check")

    def test_file_is_renamed_after_get_file(self):
        ids = [a["WFWorkflowActionIdentifier"] for a in self.acts]
        i = ids.index(bs.GETFILE)
        self.assertEqual(ids[i + 1], "is.workflow.actions.setitemname")

    def test_get_file_as_a_copy(self):
        # iOS 27.2: Get File without "as a copy" crashes Shortcuts (a-shell issue 1138)
        gets = [a["WFWorkflowActionParameters"] for a in self.acts if a["WFWorkflowActionIdentifier"] == bs.GETFILE]
        self.assertTrue(gets)
        self.assertTrue(all(g.get("copyFile") is True for g in gets))

    def test_automation_entry(self):
        conds = [a["WFWorkflowActionParameters"].get("WFConditionalActionString") for a in self.acts
                 if a["WFWorkflowActionIdentifier"].endswith("conditional")]
        self.assertIn("tapsave-sync", conds)


if __name__ == "__main__":
    unittest.main()
