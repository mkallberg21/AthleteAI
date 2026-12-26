"""Build the tap-only help menu (offdays/web/static/help-menu.json) from ops/help-menu.md.

ops/help-menu.md is the only place the words live. This reads its screens (menus with buttons, answers in
quote blocks) exactly as written and writes them as JSON for offdays/web/static/help.html to show. No rewording.

    python scripts/build_help_menu.py          # write the JSON
    python scripts/build_help_menu.py --check  # exit 1 if the JSON is out of date (tests use this)
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "ops" / "help-menu.md"
TARGET = ROOT / "offdays" / "web" / "static" / "help-menu.json"

BUTTON = re.compile(r"^- (.+?) → \*\*([A-Z0-9]+)\*\*\s*$")
MENU_HEAD = re.compile(r"^## ([A-Z0-9]+): (.+?)\s*$")
ANSWER_HEAD = re.compile(r"^\*\*([A-Z0-9]+): (.+?)\*\*\s*$")
SKIP = {"How it behaves (build rules)", "ANSWER SCREENS", "Before launch"}


def parse(text: str) -> dict:
    screens: dict[str, dict] = {}
    current: dict | None = None
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        m = MENU_HEAD.match(line)
        if m or line.startswith("## ") or line.startswith("### "):
            current = None
            if m:
                current = {"id": m.group(1), "title": m.group(2), "buttons": [], "body": []}
                screens[current["id"]] = current
            continue
        m = ANSWER_HEAD.match(line)
        if m:
            current = {"id": m.group(1), "title": m.group(2), "buttons": [], "body": []}
            screens[current["id"]] = current
            continue
        if current is None:
            continue
        b = BUTTON.match(line)
        if b:
            current["buttons"].append({"label": b.group(1), "to": b.group(2)})
        elif line.startswith(">"):
            current["body"].append(line[1:][1:] if line[1:2] == " " else line[1:])
    for s in screens.values():
        s["kind"] = "menu" if s["buttons"] else "answer"
        s["body"] = "\n".join(s["body"]).strip("\n")
    order = list(screens)
    return {"start": "START", "safe": "SAFE", "help": "HELP", "order": order, "screens": screens}


def build() -> str:
    return json.dumps(parse(SOURCE.read_text(encoding="utf-8")), indent=1, ensure_ascii=False) + "\n"


def main() -> int:
    out = build()
    if "--check" in sys.argv:
        ok = TARGET.exists() and TARGET.read_text(encoding="utf-8").replace("\r\n", "\n") == out
        print("help-menu.json is up to date" if ok else "help-menu.json is out of date: run scripts/build_help_menu.py")
        return 0 if ok else 1
    TARGET.write_text(out, encoding="utf-8", newline="\n")
    print(f"wrote {TARGET.relative_to(ROOT)} ({len(json.loads(out)['screens'])} screens)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
