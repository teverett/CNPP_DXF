#!/usr/bin/env python3
"""
Render the final QA overlay for a sheet: the source image with extracted
walls (blue) / doors (red) / windows (green) drawn on top (same as
extract_geometry.py's own --overlay), PLUS -- if the geometry JSON has a
title_en (see tools/add_title_translation.py) -- the sheet's Russian title
text erased and replaced with its English translation.

Run this (instead of extract_geometry.py --overlay) once a geometry JSON
already has title_en, i.e. after add_title_translation.py has run. The
pipeline order is:
  1. tools/batch_extract_geometry.py   (walls/doors/windows -> kb/geometry/*.json)
  2. tools/add_title_translation.py    (adds title_ru/title_en to the same files)
  3. tools/render_overlay.py --batch   (final kb/geometry/overlay/*.jpg)

Title localization: OCR the top ~14% of the sheet (Cyrillic, word-level
boxes), then walk the words in reading order greedily matching them against
title_ru's own tokens (fuzzy, so small OCR misreads don't break the match).
This -- rather than guessing a fixed region, or taking a whole OCR "line" or
"paragraph" (title_ru's own layout doesn't reliably delimit from anything
narrated above/below it) -- stops exactly where the known title text stops,
even when the title runs across more than one OCR line, or something
unrelated (a room label, a sub-block header) sits on the very next line at
a similar position.
"""
import argparse
import difflib
import glob
import json
import os
import re
import sys

import cv2
import numpy as np
import pytesseract

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extract_geometry import draw_geometry  # noqa: E402

TITLE_BAND_FRAC = 0.14
MATCH_RATIO = 0.6


def _normalize(s):
    s = s.lower().replace("ё", "е")
    return re.sub(r"[^\w]+", "", s, flags=re.UNICODE)


def _tokens_match(a, b):
    if not a or not b:
        return False
    if a == b or a.startswith(b) or b.startswith(a):
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= MATCH_RATIO


def find_title_bbox(gray, title_ru):
    h, w = gray.shape
    band = gray[0:int(h * TITLE_BAND_FRAC), :]
    data = pytesseract.image_to_data(
        band, lang="rus", config="--psm 6", output_type=pytesseract.Output.DICT)
    n = len(data["text"])
    words = []
    for i in range(n):
        txt = data["text"][i].strip()
        conf = float(data["conf"][i]) if data["conf"][i] not in ("-1", "") else -1
        if txt and conf >= 40:
            words.append({
                "norm": _normalize(txt),
                "box": (data["left"][i], data["top"][i], data["width"][i], data["height"][i]),
                "order": (data["block_num"][i], data["par_num"][i], data["line_num"][i], data["left"][i]),
            })
    words.sort(key=lambda d: d["order"])

    title_tokens = [t for t in (_normalize(w) for w in title_ru.split()) if t]
    if not title_tokens:
        return None

    boxes = []
    ti = 0
    started = False
    for word in words:
        if ti >= len(title_tokens):
            break
        if _tokens_match(word["norm"], title_tokens[ti]):
            boxes.append(word["box"])
            ti += 1
            started = True
        elif ti + 1 < len(title_tokens) and _tokens_match(word["norm"], title_tokens[ti + 1]):
            # tolerate one title token OCR never produced at all (e.g. a
            # roman numeral misread as a stray glyph) by peeking ahead
            boxes.append(word["box"])
            ti += 2
            started = True
        elif started:
            break
    if len(boxes) < max(2, len(title_tokens) // 3):
        return None  # matched too little of the title to trust the region
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[0] + b[2] for b in boxes)
    y1 = max(b[1] + b[3] for b in boxes)
    return x0, y0, x1, y1


def _wrap_to_width(text, font, font_scale, thickness, max_width):
    words = text.split()
    lines, cur = [], ""
    for word in words:
        trial = (cur + " " + word).strip()
        if cv2.getTextSize(trial, font, font_scale, thickness)[0][0] <= max_width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def replace_title(img, title_ru, title_en, bbox=None):
    if bbox is None:
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        bbox = find_title_bbox(gray, title_ru)
    if bbox is None:
        return img, False
    x0, y0, x1, y1 = bbox
    pad = 4
    h, w = img.shape[:2]
    # generous left padding: a leading title token OCR sometimes garbles
    # entirely (e.g. a roman numeral misread as a stray glyph) and so never
    # enters the matched bbox at all -- push left far enough to catch it too.
    x0, y0 = max(0, x0 - 45), max(0, y0 - pad)
    x1, y1 = min(w, x1 + pad), min(h, y1 + pad)
    box_h = y1 - y0
    max_width = w - x0 - 10  # hard cap: never draw/wrap past the image's own right edge

    font = cv2.FONT_HERSHEY_SIMPLEX
    # cap the starting scale: a title that was only one OCR line in Russian
    # often needs two lines once translated (English tends to run longer),
    # and sizing purely off the original (single-line) box height then
    # produces text tall enough to spill past the (correspondingly enlarged)
    # white box into the plan below.
    font_scale = min(max(0.4, box_h / 38), 1.5)
    thickness = 1 if font_scale < 0.9 else 2
    lines = [title_en]
    while True:
        lines = _wrap_to_width(title_en, font, font_scale, thickness, max_width)
        widest = max(cv2.getTextSize(ln, font, font_scale, thickness)[0][0] for ln in lines)
        if (widest <= max_width and len(lines) <= 2) or font_scale <= 0.3:
            break
        font_scale -= 0.05
        thickness = 1 if font_scale < 0.9 else 2

    (_, th), _ = cv2.getTextSize(lines[0], font, font_scale, thickness)
    line_gap = int(th * 1.5)
    text_block_h = line_gap * len(lines)
    box_bottom = max(y1, y0 + text_block_h + 16)
    widest = max(cv2.getTextSize(ln, font, font_scale, thickness)[0][0] for ln in lines)
    box_right = max(x1, x0 + widest + 8)

    cv2.rectangle(img, (x0, y0), (box_right, box_bottom), (255, 255, 255), -1)
    ty = y0 + line_gap
    for ln in lines:
        cv2.putText(img, ln, (x0, ty), font, font_scale, (0, 0, 0), thickness, cv2.LINE_AA)
        ty += line_gap
    return img, True


def render_one(image_path, geometry_json_path, out_path):
    with open(geometry_json_path, encoding="utf-8") as f:
        data = json.load(f)
    bgr = cv2.imread(image_path)
    if bgr is None:
        return False, "could not read image"
    title_ru, title_en = data.get("title_ru"), data.get("title_en")
    bbox = None
    if title_ru and title_en:
        # OCR the title band on the clean source image, before any geometry
        # is drawn on top of it -- the wall/door overlay can cross through
        # the title band (more so since wall-recall improved and far more
        # lines are drawn), and once enough of them cross the title text
        # itself, OCR against title_ru's own tokens stops matching. Finding
        # the bbox first makes title replacement independent of how much
        # overlay ends up in that band.
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        bbox = find_title_bbox(gray, title_ru)
    out = draw_geometry(bgr, data["walls"], data["openings"])
    replaced = False
    if title_ru and title_en:
        # replacing after drawing geometry (using the bbox found above, on
        # the clean image) still repaints over any stray geometry marks the
        # overlay left in that band, same as before.
        out, replaced = replace_title(out, title_ru, title_en, bbox=bbox)
    cv2.imwrite(out_path, out)
    return True, "title replaced" if replaced else "title not found/skipped"


def find_doc(root, name):
    matches = glob.glob(os.path.join(root, "docs", name + ".*"))
    return matches[0] if matches else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image", nargs="?")
    ap.add_argument("geometry_json", nargs="?")
    ap.add_argument("--out")
    ap.add_argument("--batch", action="store_true", help="render every kb/geometry/*.json")
    args = ap.parse_args()

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if args.batch:
        overlay_dir = os.path.join(root, "kb/geometry/overlay")
        os.makedirs(overlay_dir, exist_ok=True)
        n_ok = n_fail = n_titled = 0
        for geom_path in sorted(glob.glob(os.path.join(root, "kb/geometry/*.json"))):
            name = os.path.splitext(os.path.basename(geom_path))[0]
            if name == "_batch_report":
                continue
            image_path = find_doc(root, name)
            if image_path is None:
                print(f"SKIP {name}: no source image found", file=sys.stderr)
                n_fail += 1
                continue
            out_path = os.path.join(overlay_dir, name + ".jpg")
            ok, msg = render_one(image_path, geom_path, out_path)
            print(f"{name}: {msg}", file=sys.stderr)
            n_ok += ok
            n_titled += msg.startswith("title replaced")
        print(json.dumps({"ok": n_ok, "failed": n_fail, "titled": n_titled}))
    else:
        if not (args.image and args.geometry_json and args.out):
            ap.error("image, geometry_json, --out are required unless --batch")
        ok, msg = render_one(args.image, args.geometry_json, args.out)
        print(msg, file=sys.stderr)


if __name__ == "__main__":
    main()
