"""Find the texts users see in tapsave/*.py, as catalog keys (f-string parts become {}).

Looked at: shortcut.make_result() messages and titles, ui.begin / stage / note / warn / progress / finish,
raised errors, and dictionaries named *titles / *TITLES. Run directly to list texts without a translation:

    python3 tests/i18n_scan.py ja
"""

from __future__ import annotations

import ast
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.join(HERE, "..", "tapsave")
SKIP_FILES = {"catalog_ja.py", "i18n.py"}
UI_FUNCS = {"begin", "stage", "note", "warn", "progress", "finish"}
MSG_NAMES = {"msg", "note", "hint", "message", "lines"}


def template(node) -> str | None:
    """A text node as a template, or None when it is not text."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        out = ""
        for v in node.values:
            if isinstance(v, ast.Constant):
                out += str(v.value)
            else:
                out += "{}"
        return out
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = template(node.left), template(node.right)
        if a is None and b is None:
            return None
        return (a if a is not None else "{}") + (b if b is not None else "{}")
    if isinstance(node, ast.IfExp):
        return None  # each branch is scanned on its own
    return None


def _texts(node) -> list[str]:
    """Every text template in an expression (both branches of an if, values of a dict)."""
    t = template(node)
    if t is not None:
        return [t]
    out = []
    if isinstance(node, ast.IfExp):
        out += _texts(node.body) + _texts(node.orelse)
    elif isinstance(node, ast.BinOp):
        out += _texts(node.left) + _texts(node.right)
    elif isinstance(node, ast.Dict):
        for v in node.values:
            out += _texts(v)
    elif isinstance(node, ast.Subscript):
        out += _texts(node.value)
    elif isinstance(node, (ast.List, ast.Tuple)):
        for e in node.elts:
            out += _texts(e)
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "join":
        pass
    return out


def scan() -> list[tuple[str, int, str]]:
    found = []
    for fn in sorted(os.listdir(PKG)):
        if not fn.endswith(".py") or fn in SKIP_FILES:
            continue
        path = os.path.join(PKG, fn)
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        for node in ast.walk(tree):
            texts = []
            if isinstance(node, ast.Call):
                f = node.func
                name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
                owner = getattr(f.value, "id", "") if isinstance(f, ast.Attribute) else ""
                if name == "make_result":
                    texts += _texts(node.args[1]) if len(node.args) > 1 else []
                    for kw in node.keywords:
                        if kw.arg in ("message", "title"):
                            texts += _texts(kw.value)
                elif owner == "ui" and name in UI_FUNCS or (fn == "ui.py" and owner == "" and name in UI_FUNCS):
                    args = node.args[1:] if name in ("finish",) else node.args[:2]
                    if name == "progress":
                        args = []
                    for a in args:
                        texts += _texts(a)
                    for kw in node.keywords:
                        if kw.arg in ("title", "stage_text", "subtitle"):
                            texts += _texts(kw.value)
            elif isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and node.exc.args:
                n = getattr(node.exc.func, "id", "") or getattr(node.exc.func, "attr", "")
                if n.endswith(("Failed", "Error")) and n not in ("RuntimeError", "SystemExit", "OSError"):
                    texts += _texts(node.exc.args[0])
            elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
                names = [getattr(t, "id", "") for t in node.targets]
                if any(n.lower().endswith(("titles", "where")) for n in names):
                    texts += _texts(node.value)
            elif isinstance(node, (ast.Assign, ast.AugAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                names = [getattr(t, "id", "") for t in targets]
                if fn != "ui.py" and any(n in MSG_NAMES or n.endswith(("_HINT", "_MSG")) for n in names):
                    texts += _texts(node.value)
                    if isinstance(node.value, ast.ListComp):
                        texts += _texts(node.value.elt)
            if fn != "ui.py" and isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and node.func.attr == "append" \
                    and getattr(node.func.value, "id", "") in ("lines", "got") and node.args:
                texts += _texts(node.args[0])
            for t in texts:
                for line in t.split("\n"):
                    line = line.strip()
                    if any(c.isalpha() for c in line.replace("{}", "")):
                        found.append((fn, getattr(node, "lineno", 0), line))
    return found


def missing(lang: str) -> list[tuple[str, int, str]]:
    sys.path.insert(0, os.path.join(HERE, ".."))
    from tapsave import i18n
    return [(f, n, t) for f, n, t in scan() if i18n.tr_line(t, lang) is None]


if __name__ == "__main__":
    seen = set()
    for f, n, t in missing(sys.argv[1] if len(sys.argv) > 1 else "ja"):
        if t not in seen:
            seen.add(t)
            print(f"{f}:{n}: {t}")
