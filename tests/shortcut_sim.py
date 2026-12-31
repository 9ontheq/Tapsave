"""A small interpreter for the Shortcuts actions that Tapsave's shortcut uses.

It runs the generated plist step by step and records what the user would see (alerts, notifications,
menus) and what the shortcut does (saving, a-Shell commands), so the tests can check every path.

Behaviour follows the Shortcuts app where it matters:
- "has any value" is true for an empty text (a dictionary value of "" showed an empty alert on iOS)
- a missing dictionary key has no value
- text comparisons ignore case for "contains"
Unknown actions fail the test, so new actions get a deliberate implementation here.
"""

from __future__ import annotations

import base64
import json
import re

OBJ = "￼"
IS, IS_NOT, CONTAINS, HAS_VALUE, NO_VALUE = 4, 5, 99, 100, 101


class Stop(Exception):
    pass


class File:
    def __init__(self, path: str, name: str):
        self.path, self.name = path, name

    def __repr__(self):
        return f"File({self.name})"


class Sim:
    def __init__(self, actions: list[dict], *, input=None, clipboard: str = "", menu=None, ask=None,
                 ashell=None, files=None, ios: str = "26.4"):
        """menu(prompt, items) -> chosen item; ask(prompt, default) -> text;
        ashell(command, window) -> output text; files: {path: bytes} visible to Get File."""
        self.acts = actions
        self.input = input
        self.clipboard = clipboard
        self.menu_fn = menu or (lambda prompt, items: items[0])
        self.ask_fn = ask or (lambda prompt, default: default)
        self.ashell_fn = ashell or (lambda command, window: "")
        self.files = files or {}
        self.ios = ios
        self.vars: dict = {}
        self.outputs: dict = {}
        self.events: list[tuple] = []
        self.pos = 0
        self.groups = self._index_groups()

    # ------------------------------------------------------------------ values
    def _index_groups(self) -> dict:
        g: dict = {}
        for i, a in enumerate(self.acts):
            p = a["WFWorkflowActionParameters"]
            if "GroupingIdentifier" in p:
                g.setdefault(p["GroupingIdentifier"], []).append(i)
        return g

    def ref(self, r: dict):
        t = r.get("Type")
        if t == "Variable":
            v = self.vars.get(r["VariableName"])
        elif t == "ActionOutput":
            if r["OutputUUID"] not in self.outputs:
                raise AssertionError(f"output {r.get('OutputName')} used before its action ran")
            v = self.outputs[r["OutputUUID"]]
        elif t == "ExtensionInput":
            v = self.input
        elif t == "Clipboard":
            v = self.clipboard
        else:
            raise AssertionError(f"unknown reference {r}")
        for agg in r.get("Aggrandizements") or []:
            if agg.get("Type") == "WFDictionaryValueVariableAggrandizement":
                v = v.get(agg["DictionaryKey"]) if isinstance(v, dict) else None
            elif agg.get("Type") == "WFCoercionVariableAggrandizement":
                v = self.text(v) if v is not None else None
            else:
                raise AssertionError(f"unknown aggrandizement {agg}")
        return v

    @staticmethod
    def text(v) -> str:
        if v is None:
            return ""
        if isinstance(v, File):
            return v.name
        if isinstance(v, list) and all(isinstance(x, File) for x in v):
            return "\n".join(x.name for x in v)
        if isinstance(v, (dict, list)):
            return json.dumps(v, ensure_ascii=False)
        if isinstance(v, bool):
            return "Yes" if v else "No"
        return str(v)

    def value(self, p):
        """A parameter: plain value, text with variables, or a variable attachment."""
        if isinstance(p, dict) and p.get("WFSerializationType") == "WFTextTokenString":
            s, atts = p["Value"]["string"], p["Value"].get("attachmentsByRange", {})
            spans = sorted(((int(k.strip("{}").split(",")[0]), r) for k, r in atts.items()), key=lambda x: x[0])
            out, i16, si = "", 0, 0
            u = s.encode("utf-16-le")
            pieces, last = [], 0
            for start, r in spans:
                pieces.append(u[last * 2:start * 2].decode("utf-16-le"))
                pieces.append(self.text(self.ref(r)))
                last = start + 1
            pieces.append(u[last * 2:].decode("utf-16-le"))
            return "".join(pieces)
        if isinstance(p, dict) and p.get("WFSerializationType") == "WFTextTokenAttachment":
            return self.ref(p["Value"])
        return p

    # ------------------------------------------------------------------ control flow
    def jump_to(self, group: str, modes: tuple, after: int):
        for i in self.groups[group]:
            if i > after and self.acts[i]["WFWorkflowActionParameters"]["WFControlFlowMode"] in modes:
                return i
        raise AssertionError("unbalanced control flow")

    def run(self, limit: int = 20000):
        loops: list = []
        steps = 0
        try:
            while self.pos < len(self.acts):
                steps += 1
                assert steps < limit, "too many steps"
                a = self.acts[self.pos]
                ident = a["WFWorkflowActionIdentifier"].replace("is.workflow.actions.", "")
                p = a["WFWorkflowActionParameters"]
                mode = p.get("WFControlFlowMode")
                nxt = self.pos + 1
                out = None
                if ident == "conditional":
                    if mode == 0:
                        v = self.value(p["WFInput"]["Variable"]) if "Variable" in p["WFInput"] else None
                        if ident and p["WFCondition"] in (IS, IS_NOT, CONTAINS):
                            assert isinstance(p.get("WFConditionalActionString"), str), "missing comparison"
                        ok = self.compare(v, p["WFCondition"], p.get("WFConditionalActionString"))
                        if not ok:
                            nxt = self.jump_to(p["GroupingIdentifier"], (1, 2), self.pos) + 1
                    elif mode == 1:  # reached Otherwise after the If branch: skip to End If
                        nxt = self.jump_to(p["GroupingIdentifier"], (2,), self.pos) + 1
                elif ident == "choosefrommenu":
                    if mode == 0:
                        prompt = self.value(p.get("WFMenuPrompt", ""))
                        choice = self.menu_fn(prompt, list(p["WFMenuItems"]))
                        assert choice in p["WFMenuItems"], f"{choice} not in menu {prompt}"
                        self.events.append(("menu", prompt, choice))
                        for i in self.groups[p["GroupingIdentifier"]]:
                            q = self.acts[i]["WFWorkflowActionParameters"]
                            if q["WFControlFlowMode"] == 1 and q["WFMenuItemTitle"] == choice:
                                nxt = i + 1
                                break
                        else:
                            raise AssertionError(f"no case for {choice}")
                    elif mode == 1:  # end of the chosen case
                        nxt = self.jump_to(p["GroupingIdentifier"], (2,), self.pos) + 1
                elif ident == "repeat.each":
                    if mode == 0:
                        items = self.value(p["WFInput"])
                        items = items if isinstance(items, list) else ([] if items is None else [items])
                        end = self.jump_to(p["GroupingIdentifier"], (2,), self.pos)
                        if not items:
                            nxt = end + 1
                        else:
                            loops.append([self.pos, end, items, 0])
                            self.vars["Repeat Item"] = items[0]
                    else:
                        loop = loops[-1]
                        loop[3] += 1
                        if loop[3] < len(loop[2]):
                            self.vars["Repeat Item"] = loop[2][loop[3]]
                            nxt = loop[0] + 1
                        else:
                            loops.pop()
                else:
                    out = self.action(ident, p)
                if "UUID" in p:
                    self.outputs[p["UUID"]] = out
                self.pos = nxt
        except Stop:
            pass
        return self.events

    @staticmethod
    def compare(v, cond, s):
        has = v is not None and v != [] and v != {}
        t = Sim.text(v)
        if cond == HAS_VALUE:
            return has
        if cond == NO_VALUE:
            return not has
        if cond == IS:
            return t == s
        if cond == IS_NOT:
            return t != s
        if cond == CONTAINS:
            return s.lower() in t.lower()
        raise AssertionError(f"unknown condition {cond}")

    # ------------------------------------------------------------------ actions
    def action(self, ident: str, p: dict):
        v = self.value
        if ident == "comment":
            return None
        if ident == "gettext":
            return v(p["WFTextActionText"])
        if ident == "setvariable":
            self.vars[p["WFVariableName"]] = v(p["WFInput"])
            return None
        if ident == "getvalueforkey":
            d = v(p["WFInput"])
            assert p.get("WFGetDictionaryValueType") == "Value"
            return d.get(p["WFDictionaryKey"]) if isinstance(d, dict) else None
        if ident == "detect.dictionary":
            raw = v(p["WFInput"])
            return json.loads(raw) if isinstance(raw, str) else raw
        if ident == "base64encode":
            data = self.text(v(p["WFInput"]))
            if p["WFEncodeMode"] == "Decode":
                return base64.b64decode(data).decode("utf-8")
            assert p.get("WFBase64LineBreakMode") == "None"
            return base64.b64encode(data.encode()).decode()
        if ident == "text.replace":
            s = self.text(v(p["WFInput"]))
            find, rep = p["WFReplaceTextFind"], p.get("WFReplaceTextReplace", "")
            return re.sub(find, rep, s) if p.get("WFReplaceTextRegularExpression") else s.replace(find, rep)
        if ident == "alert":
            self.events.append(("alert", self.text(v(p["WFAlertActionTitle"])), self.text(v(p["WFAlertActionMessage"]))))
            return None
        if ident == "notification":
            self.events.append(("notification", self.text(v(p.get("WFNotificationActionTitle", ""))),
                                self.text(v(p["WFNotificationActionBody"]))))
            return None
        if ident == "ask":
            ans = self.ask_fn(self.text(v(p["WFAskActionPrompt"])), p.get("WFAskActionDefaultAnswer", ""))
            self.events.append(("ask", p["WFAskActionPrompt"], ans))
            return ans
        if ident == "exit":
            self.events.append(("stop",))
            raise Stop()
        if ident in ("openapp", "delay"):
            return None
        if ident == "openurl":
            self.events.append(("openurl", self.text(v(p["WFInput"]))))
            return None
        if ident == "setclipboard":
            self.clipboard = self.text(v(p["WFInput"]))
            self.events.append(("clipboard", self.clipboard))
            return None
        if ident == "setitemname":
            f = v(p["WFInput"])
            assert isinstance(f, File), f"Set Name needs a file, got {f!r}"
            return File(f.path, self.text(v(p["WFName"])))
        if ident in ("savetocameraroll", "previewdocument", "documentpicker.save", "share"):
            items = v(p["WFInput"])
            for f in items if isinstance(items, list) else [items]:
                assert isinstance(f, File), f"{ident} needs files, got {f!r}"
                self.events.append((ident, f.name))
            return None
        if ident == "selectphoto":
            self.events.append(("selectphoto",))
            return [File("/photos/IMG_1.MOV", "IMG_1.MOV")]
        if ident == "documentpicker.open":
            assert p.get("WFShowFilePicker") is True
            self.events.append(("pickfile",))
            return [File("/files/song.m4a", "song.m4a")]
        if ident == "trimvideo":
            f = v(p["WFInputMedia"])
            assert isinstance(f, File), f"Trim Media needs a file, got {f!r}"
            self.events.append(("trim", f.name))
            ext = f.name.rsplit(".", 1)[-1]
            return File("/trimmed/" + f.name, f"Trimmed.{ext}")
        if ident == "appendvariable":
            name = p["WFVariableName"]
            cur = self.vars.get(name)
            cur = [] if cur is None else (cur if isinstance(cur, list) else [cur])
            new = v(p["WFInput"])
            self.vars[name] = cur + (new if isinstance(new, list) else [new])
            return None
        if ident == "image.convert":
            assert p.get("WFImagePreserveMetadata") is False
            items = v(p["WFInput"])
            return [File(f.path, f.name.rsplit(".", 1)[0] + ".jpg") for f in (items if isinstance(items, list) else [items])]
        if ident == "getdevicedetails":
            assert p["WFDeviceDetail"] == "System Version"
            return self.ios
        if ident == "AsheKube.app.a-Shell.ExecuteLongCommandIntent":
            d = p["AppIntentDescriptor"]
            assert d == {"TeamIdentifier": "VG8Z23C8YL", "BundleIdentifier": "AsheKube.app.a-Shell",
                         "Name": "a-Shell", "AppIntentIdentifier": "ExecuteLongCommandIntent"}, d
            assert p["keepGoing"] is True, "keepGoing lets our own error result come back"
            cmd = self.text(v(p["command"]))
            self.events.append(("ashell", "long", cmd))
            return self.ashell_fn(cmd, "long")
        if ident == "AsheKube.app.a-Shell.ExecuteCommandIntent":
            cmd = self.text(v(p["command"]))
            self.events.append(("ashell", p["openWindow"], cmd))
            return self.ashell_fn(cmd, p["openWindow"])
        if ident == "AsheKube.app.a-Shell.GetFileIntent":
            path = self.text(v(p["fileName"]))
            assert p.get("copyFile") is True, "Get File must use 'as a copy' on iOS 27.2"
            if path not in self.files:
                raise AssertionError(f"Get File: {path} not found")
            return File(path, path)  # "as a copy" names the file after the whole path
        if ident == "AsheKube.app.a-Shell.PutFileIntent":
            items = v(p["file"]) or []
            self.events.append(("putfile", [f.name for f in (items if isinstance(items, list) else [items])]))
            return None
        raise AssertionError(f"action not supported by the simulator: {ident}")
