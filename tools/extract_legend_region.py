#!/usr/bin/env python3
"""
OCR one sheet's own legend box (the "Условные обозначения" radiation-zone
color/symbol key) straight from its kb/sheets/<name>.json "regions.legend"
bbox (see tools/detect_regions.py -- must run first), into that same
file's "legend_entries" key -- one entry per symbol/color -> meaning row,
each with a best-effort mechanical English gloss (meaning_en_gloss,
en_confidence) matched against this legend's own small, near-fixed
vocabulary (see GLOSS_PATTERNS below) -- not a transcription of the OCR'd
Russian meaning itself.

This is the per-sheet, region-scoped counterpart to tools/extract_legend.py
(which instead parses the shared `## Legend` section already written by
hand into kb/images/*.md captions, once, not per sheet). Use this one when
you need the legend as actually printed on THIS sheet's own scan -- the OCR
quality is on par with tools/extract_rooms.py's room-schedule OCR, i.e.
first-pass/approximate, not a verified transcription.

Usage:
  python3 tools/extract_legend_region.py docs/PNN_/P21_Data08.jpg
  python3 tools/extract_legend_region.py --batch
"""
import argparse
import json
import re
import sys

import cv2

import sheet_io
from extract_rooms import ocr_lines  # noqa: E402

# a legend row is "<code/placeholder> <dash> <meaning>", e.g.
#   "NNN - Помещ. I подзоны Ку>6,4 мР/ч"
#   "ФД - 02"
#   "ДГ - 7, 15"
ROW_RE = re.compile(r"^(.{1,24}?)\s*[-—–]\s*(.+)$")

# Mechanical RU->EN gloss for this legend's own small, near-fixed vocabulary
# (the same ~8 radiation-zone/sensor entries recur on nearly every sheet --
# see kb/legend.json, built from hand-written captions, for the canonical
# wording these glosses are lifted from). Matched against the dose-rate
# NUMBER range rather than the roman-numeral zone label ("I"/"II"/"III"),
# since OCR mangles the numeral badly (seen as "№!", "|", "1!") but the
# numeric range mostly survives -- order matters: zone III's and zone II's
# own ranges each contain zone I's bare "6,4", so they're tried first.
GLOSS_PATTERNS = [
    (re.compile(r"0[.,‚]?\s*5\s*-\s*2\s*мр", re.IGNORECASE),
     "subzone III, dose rate 0.5-2 mR/h"),
    (re.compile(r"2\s*-\s*6\s*[.,‚]?\s*4", re.IGNORECASE),
     "subzone II, dose rate 2-6.4 mR/h"),
    (re.compile(r">\s*6\s*[.,‚]?\s*4", re.IGNORECASE),
     "subzone I, dose rate >6.4 mR/h"),
    (re.compile(r"бдаб", re.IGNORECASE), "airborne beta-activity sensor"),
    (re.compile(r"бад", re.IGNORECASE), "aerosol activity sensor"),
    (re.compile(r"фд", re.IGNORECASE), "radiation sensor (dose detector)"),
    (re.compile(r"дг", re.IGNORECASE), "gas analyzer sensor"),
    (re.compile(r"бсл", re.IGNORECASE), "BSL unit (signal/logic block)"),
]


def gloss(symbol, meaning):
    """Best-effort mechanical English gloss of one legend row, matched
    against GLOSS_PATTERNS -- NOT a transcription of `meaning` itself (OCR
    noise on this region is heavy enough that matching whole phrases isn't
    reliable; see kb/regions/README.md), just a recognition of which of the
    handful of standard entries this row most likely is. `None` when
    nothing matches (room-schedule rows that leaked across the legend/
    schedule boundary -- see that same README -- correctly glass this way,
    since they aren't legend vocabulary at all)."""
    text = f"{symbol} {meaning}"
    hits = [g for pat, g in GLOSS_PATTERNS if pat.search(text)]
    if not hits:
        return None, "none"
    # de-dupe while keeping order (a garbled OCR merge of two columns can
    # repeat the same code twice, e.g. the symbol AND the meaning both
    # containing "БДАБ")
    hits = list(dict.fromkeys(hits))
    confidence = "mechanical" if len(hits) == 1 else "partial"
    return "; ".join(hits), confidence


def extract(image_path, regions):
    """`regions` is the sheet's own kb/sheets/<name>.json "regions" dict
    (from tools/detect_regions.py, which must run first)."""
    legend = regions["legend"]
    if not legend["present"]:
        return []

    bgr = cv2.imread(image_path)
    if bgr is None:
        raise SystemExit(f"could not read {image_path}")
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    x0, y0, x1, y1 = (int(v) for v in legend["bbox_px"])
    lines = ocr_lines(gray[y0:y1, x0:x1], x_off=x0, y_off=y0)
    lines.sort(key=lambda l: min(b[1] for b in l["boxes"]))

    entries = []
    for line in lines:
        text = re.sub(r"\s+", " ", " ".join(line["words"])).strip()
        if not text:
            continue
        m = ROW_RE.match(text)
        if not m:
            continue
        symbol, meaning = m.group(1).strip(), m.group(2).strip()
        if not re.search(r"[A-Za-zА-ЯЁа-яё0-9]", symbol):
            continue
        meaning_en, en_confidence = gloss(symbol, meaning)
        entries.append({
            "symbol": symbol, "meaning": meaning,
            "meaning_en_gloss": meaning_en, "en_confidence": en_confidence,
        })
    return entries


def _process(name, image_path=None):
    sheet = sheet_io.load_sheet(name)
    regions = sheet.get("regions")
    if regions is None:
        raise SystemExit(f"{name}: no \"regions\" key in kb/sheets/{name}.json -- "
                          f"run tools/detect_regions.py first")
    image_path = image_path or sheet_io.find_doc(name)
    entries = extract(image_path, regions)
    sheet_io.update_sheet(name, legend_entries=entries)
    return entries


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image", nargs="?", help="docs/PNN_/<name>.* path")
    ap.add_argument("--batch", action="store_true", help="run over every docs/PNN_/P##_Data##.* sheet")
    args = ap.parse_args()

    if args.batch:
        n_ok = n_empty = n_fail = 0
        for name in sheet_io.sheet_names():
            try:
                entries = _process(name)
            except Exception as e:  # noqa: BLE001
                print(f"FAIL {name}: {e}", file=sys.stderr)
                n_fail += 1
                continue
            print(f"{name}: {len(entries)} legend entries", file=sys.stderr)
            if entries:
                n_ok += 1
            else:
                n_empty += 1
        print(json.dumps({"ok": n_ok, "empty": n_empty, "failed": n_fail}, indent=1))
    else:
        if not args.image:
            ap.error("image is required unless --batch")
        name = sheet_io.name_of(args.image)
        entries = _process(name, args.image)
        print(json.dumps(entries, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
