"""The tap-only help menu: ops/help-menu.md is the source, help-menu.json is built from it, help.html shows it.

The rules come from the menu file itself: no place to type anywhere, every menu ends with the red "I'm hurt or
feel unsafe" button, every answer has Still need help, nothing about price, every button goes somewhere real, no
unfilled {PLACEHOLDER}, and the answers say what the privacy page says.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "offdays" / "web" / "static"
MENU = json.loads((STATIC / "help-menu.json").read_text(encoding="utf-8"))
SCREENS = MENU["screens"]
PAGE = (STATIC / "help.html").read_text(encoding="utf-8")


def test_the_json_is_built_from_the_current_menu_file():
    r = subprocess.run([sys.executable, "scripts/build_help_menu.py", "--check"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_there_is_nowhere_to_type():
    assert not re.search(r"<(input|textarea|select)\b|contenteditable", PAGE, re.I)
    assert "localStorage" not in PAGE and "sendBeacon" not in PAGE and "XMLHttpRequest" not in PAGE
    assert PAGE.count("fetch(") == 1 and "fetch('help-menu.json'" in PAGE, "it reads the menu and sends nothing"


def test_every_screen_the_file_names_is_there():
    expected = {"START", "ATH", "PAR", "COA", "DIR", "SAFE", "S1", "S2", "S3", "HELP", "L1", "L2", "L3", "L4", "R1",
                "P1", "P2", "P3", "P4", "P5", "P6", "P7", "B1", "D1", "D2", "D3", "D4", "V1", "V2", "V3"}
    assert set(SCREENS) == expected


def test_every_button_goes_somewhere_and_every_answer_is_reachable():
    targets = {b["to"] for s in SCREENS.values() for b in s["buttons"]}
    assert targets <= set(SCREENS), targets - set(SCREENS)
    reachable = targets | {MENU["start"], MENU["help"]}
    assert set(SCREENS) <= reachable, set(SCREENS) - reachable


def test_every_role_menu_ends_with_the_safety_button():
    for sid in ("START", "ATH", "PAR", "COA", "DIR"):
        assert SCREENS[sid]["buttons"][-1]["to"] == "SAFE", sid
    assert [b["to"] for b in SCREENS["SAFE"]["buttons"]] == ["S1", "S2", "S3"]
    assert 'class="safe"' in PAGE and "#b3261e" in PAGE


def test_answers_carry_still_need_help_back_and_main_menu():
    assert "Still need help?" in PAGE and 'data-nav="back"' in PAGE and 'data-nav="main"' in PAGE
    assert all(SCREENS[s]["body"] for s in SCREENS if SCREENS[s]["kind"] == "answer")


def test_nothing_about_price_and_no_placeholders_left():
    text = " ".join(s["title"] + " " + s["body"] + " " + " ".join(b["label"] for b in s["buttons"]) for s in SCREENS.values())
    assert not re.search(r"\$|\bprice|\bcost|\bfee\b|\bfees\b|per athlete|cents|dollar", text, re.I)
    assert not re.search(r"\{[A-Z_]+\}", text)


def test_the_safety_answers_name_911_and_the_hotline():
    assert "911" in SCREENS["S1"]["body"] and "911" in SCREENS["S2"]["body"]
    assert "1-800-422-4453" in SCREENS["S3"]["body"]


def test_answers_agree_with_the_app():
    from offdays import guardians, second_step

    assert f"expire after {guardians.INVITE_TTL_DAYS} days" in " ".join(SCREENS["L2"]["body"].split())
    assert f"It lasts {second_step.CODE_MINUTES} minutes" in " ".join(SCREENS["L3"]["body"].split())
    privacy = " ".join((STATIC / "privacy.html").read_text(encoding="utf-8").split())
    assert "at most 14 days" in privacy and "up to 14 days" in SCREENS["P5"]["body"]
    p2 = " ".join(SCREENS["P2"]["body"].split())
    assert "Soreness or pain" in p2 and "camera picture" in p2, "P2 lists what the privacy page lists"


def test_the_help_page_links_to_the_menu():
    assert 'href="help.html"' in (STATIC / "support.html").read_text(encoding="utf-8")
