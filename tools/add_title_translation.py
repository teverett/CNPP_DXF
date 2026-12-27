#!/usr/bin/env python3
"""
Add the sheet's title, in both Russian and English, to each
kb/sheets/<name>.json (PNN_ sheets) or kb/geometry/<name>.json (the broader
non-PNN_ set, see tools/batch_extract_geometry.py) -- the only sheet-wide
Russian text that file otherwise carries none of (wall/door/window
geometry itself has no text).

The translation isn't re-done here: kb/images/<name>.md captions already
give it, written by actually viewing the sheet, as
  ...titled "<russian title>" (<english translation>)...
or
  ...titled "<russian title>" -- <english translation>.
This script just extracts that pair and copies it over, so a reader of
kb/geometry/<name>.json doesn't have to cross-reference kb/images/ to know
what sheet/elevation/block it's looking at.

Usage: python3 tools/add_title_translation.py
"""
import glob
import json
import os
import re

PAT_PAREN = re.compile(r'"(.+?)"\s*\(((?:[^()]|\([^()]*\))+)\)')
PAT_DASH = re.compile(r'"(.+?)"\s*[—-]\s*([A-Za-z][^.]*\.)')
# every real title in this sheet set opens with one of these -- anchoring on
# it (tried first) skips past any earlier, unrelated quoted fragment in the
# caption's lead-in prose (e.g. a parenthetical credit/source note) that the
# unanchored patterns below can otherwise latch onto instead.
PAT_PAREN_ANCHORED = re.compile(r'"((?:I{1,2}\s+очередь|ПЛАН)(?:.+?))"\s*\(((?:[^()]|\([^()]*\))+)\)')
MAX_TITLE_LEN = 125  # a real title is one sentence; a much longer "title"
                     # means the regex ran past the real closing quote into
                     # surrounding prose (seen with reversed EN-then-RU
                     # captions, or titles with their own nested quotes the
                     # patterns above don't handle) -- reject rather than
                     # store garbage.


def find_title(caption_text):
    idx = caption_text.find("## Description")
    window = caption_text[idx:idx + 1000] if idx >= 0 else caption_text[:1000]
    m = PAT_PAREN_ANCHORED.search(window) or PAT_PAREN.search(window) or PAT_DASH.search(window)
    if not m:
        return None, None
    title_ru = m.group(1).strip()
    title_en = m.group(2).strip().rstrip(".")
    if len(title_ru) > MAX_TITLE_LEN or not re.search(r"[А-Яа-яЁё]", title_ru):
        return None, None
    return title_ru, title_en


def main():
    updated = 0
    skipped = []
    # kb/sheets/*.json: the consolidated PNN_ sheets (this tool's primary
    # scope, see .claude/skills/process-pnn-sheets/SKILL.md); kb/geometry/*.json:
    # the older, still-separate per-tool files for the broader non-PNN_
    # floor-plan-sheet-captioned set (see tools/batch_extract_geometry.py).
    geom_paths = sorted(glob.glob("kb/sheets/*.json")) + sorted(glob.glob("kb/geometry/*.json"))
    for geom_path in geom_paths:
        name = os.path.splitext(os.path.basename(geom_path))[0]
        caption_path = os.path.join("kb/images", name + ".md")
        if not os.path.exists(caption_path):
            skipped.append((name, "no caption file"))
            continue
        with open(caption_path, encoding="utf-8") as f:
            caption_text = f.read()
        title_ru, title_en = find_title(caption_text)
        with open(geom_path, encoding="utf-8") as f:
            data = json.load(f)
        if title_ru is None:
            skipped.append((name, "no quoted title found in caption"))
            # clear any stale/bad value a previous, buggier run wrote
            data.pop("title_ru", None)
            data.pop("title_en", None)
            data.pop("title_source", None)
            with open(geom_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1, ensure_ascii=False)
            continue
        data["title_ru"] = title_ru
        data["title_en"] = title_en
        data["title_source"] = caption_path
        with open(geom_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, ensure_ascii=False)
        updated += 1

    print(f"updated {updated} geometry files")
    if skipped:
        print(f"skipped {len(skipped)}:")
        for name, reason in skipped:
            print(f"  {name}: {reason}")


if __name__ == "__main__":
    main()
