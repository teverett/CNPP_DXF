#!/usr/bin/env python3
"""
OCR the in-plan room-number labels drawn INSIDE each sheet's floor plan
(e.g. the bold "338", or "012" with a small "4" printed just below it for
"012/4") and spatially match each one to the matching kb/rooms/<name>.json
room-schedule entry (by room number), if one was extracted for this sheet.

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

Adds a top-level "room_labels" array to kb/geometry/<name>.json:
  {"number": "012/4", "p_px": [x, y], "schedule_match": "012/1-4" | null}
and, when matched, a "locations" array on the corresponding
kb/rooms/<name>.json entry: [{"p_px": [x,y]}, ...] (one schedule entry,
e.g. "012/1-8", can cover several drawn sub-rooms).

Usage:
  python3 tools/extract_room_labels.py docs/P41_Data13-2.jpg kb/geometry/P41_Data13-2.json kb/rooms/P41_Data13-2.json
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
from calibrate_axis import calibrate  # noqa: E402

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


def process(image_path, geometry_json_path, rooms_json_path=None):
    bgr = cv2.imread(image_path)
    if bgr is None:
        raise SystemExit(f"could not read {image_path}")
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)

    with open(geometry_json_path, encoding="utf-8") as f:
        geom = json.load(f)
    crop = crop_for(image_path)
    cal = geom.get("calibration") or calibrate(gray, crop)
    bbox = tight_plan_bbox(cal, gray.shape)
    if bbox is None:
        geom["room_labels"] = []
        return geom, None

    items = ocr_labels(gray, bbox)
    merged = merge_sub_digits(items)

    schedule = None
    if rooms_json_path and os.path.exists(rooms_json_path):
        with open(rooms_json_path, encoding="utf-8") as f:
            schedule = json.load(f)

    room_labels = []
    seen = set()
    for number, box in merged:
        cx, cy = label_center(box)
        key = (number, round(cx / 10), round(cy / 10))
        if key in seen:
            continue
        seen.add(key)
        match = match_schedule(number, schedule["rooms"]) if schedule else None
        room_labels.append({
            "number": number,
            "p_px": [round(cx, 1), round(cy, 1)],
            "schedule_match": match["number"] if match else None,
        })
        if match is not None:
            match.setdefault("locations", []).append({"p_px": [round(cx, 1), round(cy, 1)]})

    geom["room_labels"] = room_labels
    return geom, schedule


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image", nargs="?")
    ap.add_argument("geometry_json", nargs="?")
    ap.add_argument("rooms_json", nargs="?")
    ap.add_argument("--batch", action="store_true")
    args = ap.parse_args()

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def find_doc(name):
        matches = glob.glob(os.path.join(root, "docs", name + ".*"))
        return matches[0] if matches else None

    if args.batch:
        n_ok = n_fail = total_labels = 0
        for geom_path in sorted(glob.glob(os.path.join(root, "kb/geometry/*.json"))):
            name = os.path.splitext(os.path.basename(geom_path))[0]
            if name == "_batch_report":
                continue
            image_path = find_doc(name)
            if image_path is None:
                n_fail += 1
                continue
            rooms_path = os.path.join(root, "kb/rooms", name + ".json")
            try:
                geom, schedule = process(image_path, geom_path, rooms_path)
            except Exception as e:  # noqa: BLE001
                print(f"FAIL {name}: {e}", file=sys.stderr)
                n_fail += 1
                continue
            with open(geom_path, "w", encoding="utf-8") as f:
                json.dump(geom, f, indent=1, ensure_ascii=False)
            if schedule is not None:
                with open(rooms_path, "w", encoding="utf-8") as f:
                    json.dump(schedule, f, indent=1, ensure_ascii=False)
            n = len(geom["room_labels"])
            total_labels += n
            print(f"{name}: {n} room labels", file=sys.stderr)
            n_ok += 1
        print(json.dumps({"ok": n_ok, "failed": n_fail, "total_labels": total_labels}))
    else:
        if not (args.image and args.geometry_json):
            ap.error("image and geometry_json are required unless --batch")
        geom, schedule = process(args.image, args.geometry_json, args.rooms_json)
        with open(args.geometry_json, "w", encoding="utf-8") as f:
            json.dump(geom, f, indent=1, ensure_ascii=False)
        if schedule is not None and args.rooms_json:
            with open(args.rooms_json, "w", encoding="utf-8") as f:
                json.dump(schedule, f, indent=1, ensure_ascii=False)
        print(f"{args.image}: {len(geom['room_labels'])} room labels", file=sys.stderr)


if __name__ == "__main__":
    main()
