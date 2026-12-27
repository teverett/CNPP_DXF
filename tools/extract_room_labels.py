#!/usr/bin/env python3
"""
OCR the in-plan room-number labels drawn INSIDE each sheet's floor plan
(e.g. the bold "338", or "012" with a small "4" printed just below it for
"012/4") and spatially match each one to the matching kb/sheets/<name>.json
"rooms" entry (by room number), if one was extracted for this sheet.

Unlike the room-schedule table (tools/extract_rooms.py), these labels are
large, bold, and isolated -- much friendlier to OCR -- so this step is
higher-yield/accuracy than the table extraction, closer in reliability to
the axis-grid digit OCR in tools/calibrate_axis.py.

Does NOT also derive each room's drawn footprint/boundary (flood-filling
the wall/opening geometry already in kb/geometry/<name>.json for the
enclosed region each label sits in) -- tried, abandoned: the automated wall
detector's RECALL is too incomplete for this particular use. A missed
doorway gap is already a known, documented limitation elsewhere in this
project, but flood-fill partitioning turns out to need the walls
themselves to be a complete, gap-free mesh too, and on every sheet checked
they aren't: the "rooms" a flood fill finds are one giant region covering
nearly the whole plan (missing wall segments connect what should be
separate rooms), not real room boundaries. See kb/rooms/README.md.

Adds a top-level "room_labels" array to kb/sheets/<name>.json:
  {"number": "012/4", "p_px": [x, y],
   "grid": {"x": "37-38", "y": "Е-Ж"}, "schedule_match": "012/1-4" | null}
and, when matched, a "locations" array on the corresponding entry in that
same file's "rooms" list: [{"p_px": [x,y], "grid": {...}}, ...] (one
schedule entry, e.g. "012/1-8", can cover several drawn sub-rooms).

"grid" (tools/calibrate_axis.py's grid_ref()) maps each room to the
structural axis grid lines it sits between -- which column number(s) and
row letter(s) bracket its drawn position -- so a room can be looked up or
cross-referenced by grid position, not just by number. `null` on an axis
that isn't OCR-anchored for this sheet (see "calibration" in
kb/sheets/README.md).

Usage:
  python3 tools/extract_room_labels.py docs/PNN_/P41_Data13-2.jpg
  python3 tools/extract_room_labels.py --batch
"""
import argparse
import glob
import json
import os
import re
import sys

import cv2
import numpy as np
import pytesseract

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extract_rooms import tight_plan_bbox  # noqa: E402
from extract_geometry import crop_for  # noqa: E402
from calibrate_axis import calibrate, grid_ref  # noqa: E402
import sheet_io  # noqa: E402

PRIMARY_RE = re.compile(r"^\d{1,4}(?:/[\d,\-]+)?$")
SUB_RE = re.compile(r"^\d{1,2}$")
SUB_MAX_WIDTH = 16   # px; the small subzone-count digit below a room number
SUB_MAX_DX = 20      # how far right/left of the primary label's left edge
SUB_MAX_DY_GAP = 30  # how far below the primary label's bottom edge


def ocr_labels(gray, bbox):
    x0, y0, x1, y1 = (int(v) for v in bbox)
    plan = gray[y0:y1, x0:x1]
    data = pytesseract.image_to_data(
        plan, config="--psm 11 -c tessedit_char_whitelist=0123456789/,-",
        output_type=pytesseract.Output.DICT)
    n = len(data["text"])
    items = []
    for i in range(n):
        t = data["text"][i].strip().strip(".")
        conf = float(data["conf"][i]) if data["conf"][i] not in ("-1", "") else -1
        if not t or conf <= 40:
            continue
        box = (data["left"][i] + x0, data["top"][i] + y0, data["width"][i], data["height"][i])
        items.append((t, box, conf))
    return items


def merge_sub_digits(items):
    primaries = [(t, b, c) for t, b, c in items if PRIMARY_RE.match(t) and b[2] >= SUB_MAX_WIDTH]
    subs = [(t, b, c) for t, b, c in items if SUB_RE.match(t) and b[2] < SUB_MAX_WIDTH]
    used = set()
    merged = []
    for t, (x, y, w, h), c in primaries:
        if "/" in t:
            merged.append((t, (x, y, w, h)))
            continue
        best = None
        for j, (st, (sx, sy, sw, sh), sc) in enumerate(subs):
            if j in used:
                continue
            if abs(sx - x) > SUB_MAX_DX:
                continue
            dy = sy - (y + h)
            if not (-5 <= dy <= SUB_MAX_DY_GAP):
                continue
            if best is None or dy < best[1]:
                best = (j, dy, st)
        if best:
            used.add(best[0])
            merged.append((f"{t}/{best[2]}", (x, y, w, h)))
        else:
            merged.append((t, (x, y, w, h)))
    return merged


def label_center(box):
    x, y, w, h = box
    return x + w / 2, y + h / 2


def parse_number_base(s):
    base = s.split("/")[0]
    return base


def parse_schedule_subs(number):
    """'012/1-8' -> {1..8}; '011/5,6' -> {5,6}; '338' -> None (no sub-range,
    matches any/no sub)."""
    if "/" not in number:
        return None
    sub = number.split("/", 1)[1]
    vals = set()
    for part in sub.split(","):
        part = part.strip()
        if "-" in part:
            try:
                lo, hi = part.split("-")
                vals.update(range(int(lo), int(hi) + 1))
            except ValueError:
                continue
        elif part.isdigit():
            vals.add(int(part))
    return vals or None


def match_schedule(label_number, schedule_entries):
    base = parse_number_base(label_number)
    label_sub = label_number.split("/", 1)[1] if "/" in label_number else None
    label_sub_val = int(label_sub) if label_sub and label_sub.isdigit() else None
    for entry in schedule_entries:
        if parse_number_base(entry["number"]) != base:
            continue
        subs = parse_schedule_subs(entry["number"])
        if subs is None or label_sub_val is None or label_sub_val in subs:
            return entry
    return None


def process(image_path, sheet):
    """`sheet` is the sheet's own kb/sheets/<name>.json dict (loaded by the
    caller); updated and returned in place with "room_labels" set, and
    "locations" added to any matched entries in its own "rooms" list."""
    bgr = cv2.imread(image_path)
    if bgr is None:
        raise SystemExit(f"could not read {image_path}")
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)

    crop = crop_for(image_path)
    cal = sheet.get("calibration") or calibrate(gray, crop)
    bbox = tight_plan_bbox(cal, gray.shape)
    # prefer the sheet's own already-detected building_layout bbox (tools/
    # detect_regions.py) wherever it's actually tighter -- same reasoning
    # as tools/extract_geometry.py's own extract(): an independent bbox
    # recomputation here can miss a correction that only ever got applied
    # to the REPORTED region, letting room-label OCR pick up stray digits
    # outside the real building (e.g. in the title block or schedule).
    region_bbox = (sheet.get("regions") or {}).get("building_layout", {}).get("bbox_px")
    if region_bbox:
        rx0, ry0, rx1, ry1 = region_bbox
        if bbox is None:
            bbox = (rx0, ry0, rx1, ry1)
        else:
            bx0, by0, bx1, by1 = bbox
            bbox = (max(bx0, rx0), max(by0, ry0), min(bx1, rx1), min(by1, ry1))
    if bbox is None:
        sheet["room_labels"] = []
        return sheet

    items = ocr_labels(gray, bbox)
    merged = merge_sub_digits(items)
    rooms = sheet.get("rooms") or []

    room_labels = []
    seen = set()
    for number, box in merged:
        cx, cy = label_center(box)
        key = (number, round(cx / 10), round(cy / 10))
        if key in seen:
            continue
        seen.add(key)
        match = match_schedule(number, rooms) if rooms else None
        grid = grid_ref(cx, cy, cal)
        room_labels.append({
            "number": number,
            "p_px": [round(cx, 1), round(cy, 1)],
            "grid": grid,
            "schedule_match": match["number"] if match else None,
        })
        if match is not None:
            match.setdefault("locations", []).append({"p_px": [round(cx, 1), round(cy, 1)], "grid": grid})

    sheet["room_labels"] = room_labels
    return sheet


def _process_name(name, image_path=None):
    image_path = image_path or sheet_io.find_doc(name)
    sheet = sheet_io.load_sheet(name)
    sheet = process(image_path, sheet)
    sheet_io.save_sheet(name, sheet)
    return sheet


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image", nargs="?", help="docs/PNN_/<name>.* path")
    ap.add_argument("--batch", action="store_true", help="run over every docs/PNN_/P##_Data##.* sheet")
    args = ap.parse_args()

    if args.batch:
        n_ok = n_fail = total_labels = 0
        for name in sheet_io.sheet_names():
            image_path = sheet_io.find_doc(name)
            if image_path is None:
                n_fail += 1
                continue
            try:
                sheet = _process_name(name, image_path)
            except Exception as e:  # noqa: BLE001
                print(f"FAIL {name}: {e}", file=sys.stderr)
                n_fail += 1
                continue
            n = len(sheet["room_labels"])
            total_labels += n
            print(f"{name}: {n} room labels", file=sys.stderr)
            n_ok += 1
        print(json.dumps({"ok": n_ok, "failed": n_fail, "total_labels": total_labels}))
    else:
        if not args.image:
            ap.error("image is required unless --batch")
        name = sheet_io.name_of(args.image)
        sheet = _process_name(name, args.image)
        print(f"{args.image}: {len(sheet['room_labels'])} room labels", file=sys.stderr)


if __name__ == "__main__":
    main()
