#!/usr/bin/env python3
"""
Detect staircases drawn on a floor-plan sheet: the standard architectural
convention of a run of short, evenly-spaced, parallel "tread" strokes inside
a bounded shaft -- visually distinct from the wall/door/window line-work
tools/extract_geometry.py already finds (those are long, thick, and not
periodic).

Finds each flight's footprint (bounding box), orientation (which axis the
flight runs along), tread count/spacing, and -- where an in-plan room-number
label (tools/extract_room_labels.py) sits near the flight and that room's
kb/rooms/<name>.json schedule entry is itself textually tagged as a
staircase ("Лестница") -- the room number it belongs to.

Does NOT determine direction of travel (ascending/descending, which way is
"up") -- that would need reading an arrow/break-line convention this project
hasn't tackled, and isn't attempted here. Only footprint + run axis.

Method:
  1. Reuse tools/extract_geometry.py's ink mask and plan-bbox crop (same
     region wall/door/window detection scans), from the sheet's own
     kb/geometry/<name>.json calibration where available (avoids
     recalibrating from scratch).
  2. Run a *fine* probabilistic Hough transform (short minLineLength, unlike
     extract_geometry.py's wall-only MIN_LINE_LEN=22) restricted to
     horizontal/vertical segments only (stairs on these sheets are always
     drawn axis-aligned to the building grid; this also excludes the 45-deg
     diagonal hatching used by unrelated equipment-box symbols, e.g.
     "Теплообменник" heat-exchanger icons).
  3. Keep only *thin* segments (sampled perpendicular-to-the-line ink
     thickness small) -- drops short wall fragments, which are thick.
  4. Cluster same-orientation thin segments into "combs": a run of several
     roughly equal-length segments at evenly-spaced positions along the
     perpendicular axis, with overlapping extent along their own axis (i.e.
     candidate tread lines belonging to the same flight, side by side).
     This periodicity/uniformity requirement is what distinguishes a real
     stair hatch from incidental short ink fragments (text strokes, noise).

First-pass heuristic like every other kb/ extractor in this project, and a
rough one even by that standard -- **recall is low and precision is
imperfect**. Tuned deliberately toward precision (tight tread-count/spacing/
length-consistency thresholds) since the geometric signature this looks for
-- a box of short, evenly-spaced, parallel strokes -- isn't unique to
stairs: a batch run across all 143 sheets found only 8 flights total (a
small fraction of the ~65 schedule entries textually tagged "Лестница" in
kb/rooms/), and a visual spot-check of those 8 found 2 clearly real stairs,
1 clear false positive (a row of evenly-spaced facade/site-plan columns),
and 1 ambiguous case that looks more like shelving/rack hatching than a
stair. None were close enough to a matching in-plan room-number label to
get a `room_number`. Treat every entry here as "worth a visual look", not
as a confirmed stair -- expect missed flights (faint/low-contrast sheets,
or where Hough recall on the real tread strokes themselves was too patchy
to reach MIN_TREAD_COUNT) and flights reported individually even where a
real stairwell is drawn as two or more offset runs around a landing (no
attempt to merge those into one stairwell).

Usage:
  python3 tools/detect_stairs.py docs/P01_Data02.jpg kb/geometry/P01_Data02.json
  python3 tools/detect_stairs.py --batch
"""
import argparse
import glob
import json
import math
import os
import sys
from collections import defaultdict

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extract_geometry import (  # noqa: E402
    ink_mask, crop_for, refine_plan_bbox, crop_to_bbox, angle_of, _perp_thickness,
)
from calibrate_axis import calibrate, to_meters, to_canonical_meters  # noqa: E402

ANGLE_TOL_DEG = 4
TREAD_MIN_LEN = 6      # px, shorter than extract_geometry's wall MIN_LINE_LEN=22
TREAD_MAX_LEN = 70     # px, longer than this is more likely a short wall fragment
TREAD_MAX_GAP = 2      # px, Hough bridging within one tread stroke
TREAD_MAX_THICK = 3    # px, perpendicular ink thickness -- thin stroke, not a wall
HOUGH_THRESHOLD = 8

DEDUP_POS_TOL = 3      # px, merge near-duplicate Hough detections of one tread
MAX_COMB_GAP = 28       # px, max spacing between adjacent treads in a comb
BAND_SLACK_PX = 6       # px, treads need not perfectly align -- some tolerance
MIN_TREAD_COUNT = 4     # real flights have several treads; cuts short text/icon combs
MAX_GAP_CV = 0.45       # spacing coefficient of variation (std/mean)
MAX_LEN_CV = 0.35       # tread-length coefficient of variation
MIN_RUN_PX = 40          # px, drops small icon-hatch (e.g. equipment symbols) false positives
MAX_RUN_PX = 420         # total flight length sanity cap (drops gridline artifacts)
MIN_WIDTH_PX = 15        # px, each tread's own length -- a real stair has some minimum width
ROOM_LABEL_MAX_DIST = 90  # px, how far a room-number label may sit from a flight


TILE_SIZE = 480   # px
TILE_STRIDE = 360  # px, overlap = TILE_SIZE - TILE_STRIDE


def _hough_short_segments(mask):
    lines = cv2.HoughLinesP(
        mask, 1, np.pi / 360, threshold=HOUGH_THRESHOLD,
        minLineLength=TREAD_MIN_LEN, maxLineGap=TREAD_MAX_GAP,
    )
    return [] if lines is None else lines.reshape(-1, 4).tolist()


def _collect_candidates(mask):
    """Run the fine, low-threshold Hough pass in overlapping tiles rather
    than once over the whole (busy) plan mask. cv2's probabilistic Hough
    implementation processes edge pixels in a random order and retires
    pixels once claimed by a found line; over a large, ink-dense image with
    a permissive threshold this is tuned for finding faint periodic
    patterns, the random draw for one region can be starved by unrelated
    competing lines elsewhere in the image, or get its pixels silently
    absorbed into some longer coincidentally-aligned line (confirmed
    empirically: a known real tread comb was found reliably when the
    containing region was processed in isolation, but was partly or wholly
    missing when the exact same mask was passed to Hough in one shot).
    Reusing the same calibrated plan bbox mask that wall detection uses,
    just scanned locally, is a more reliable match for the same lesson
    already applied to OCR elsewhere in this project (kb/rooms/README.md)."""
    h, w = mask.shape
    v_items, h_items = [], []
    y = 0
    while y < h:
        y1 = min(y + TILE_SIZE, h)
        x = 0
        while x < w:
            x1 = min(x + TILE_SIZE, w)
            tile = mask[y:y1, x:x1]
            if np.count_nonzero(tile):
                for tx1, ty1, tx2, ty2 in _hough_short_segments(tile):
                    gx1, gy1, gx2, gy2 = tx1 + x, ty1 + y, tx2 + x, ty2 + y
                    length = math.hypot(gx2 - gx1, gy2 - gy1)
                    if length > TREAD_MAX_LEN:
                        continue
                    ang = angle_of(gx1, gy1, gx2, gy2)
                    mx, my = (gx1 + gx2) / 2, (gy1 + gy2) / 2
                    if abs(ang - 90) <= ANGLE_TOL_DEG:
                        thick = _perp_thickness(mask, mx, my, 0, 1, max_r=TREAD_MAX_THICK + 3)
                        if thick > TREAD_MAX_THICK:
                            continue
                        lo, hi = sorted((gy1, gy2))
                        v_items.append((mx, lo, hi, length))
                    elif abs(ang) <= ANGLE_TOL_DEG or abs(ang - 180) <= ANGLE_TOL_DEG:
                        thick = _perp_thickness(mask, mx, my, 1, 0, max_r=TREAD_MAX_THICK + 3)
                        if thick > TREAD_MAX_THICK:
                            continue
                        lo, hi = sorted((gx1, gx2))
                        h_items.append((my, lo, hi, length))
            if x1 >= w:
                break
            x += TILE_STRIDE
        if y1 >= h:
            break
        y += TILE_STRIDE
    return v_items, h_items


def _dedup(items):
    """Merge near-duplicate Hough detections of the SAME tread stroke: close
    in position AND overlapping/touching in extent. Position-closeness
    alone isn't enough -- two genuinely separate fragments of a long line
    (e.g. a dashed axis-grid reference line) share nearly the same x by
    construction (it's one vertical line), so merging on position alone
    chains them into one fake tread spanning the line's whole length."""
    items = sorted(items, key=lambda it: it[0])
    out = []
    for it in items:
        if out and abs(it[0] - out[-1][0]) <= DEDUP_POS_TOL and \
                min(out[-1][2], it[2]) - max(out[-1][1], it[1]) > -2:
            lo = min(out[-1][1], it[1])
            hi = max(out[-1][2], it[2])
            length = max(out[-1][3], it[3])
            out[-1] = (out[-1][0], lo, hi, length)
        else:
            out.append(it)
    return out


class _DSU:
    def __init__(self, n):
        self.parent = list(range(n))

    def find(self, i):
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def union(self, i, j):
        ri, rj = self.find(i), self.find(j)
        if ri != rj:
            self.parent[ri] = rj


def _cluster(items):
    """Group same-orientation thin segments into combs: several segments at
    distinct, evenly-spaced positions along their own axis (x for vertical
    treads) that all sit in the same band along their own extent (y for
    vertical treads) -- real side-by-side tread strokes are all the same
    height, aligned.

    This has to be a genuine 2D spatial grouping (union-find over pairwise
    "close enough" links), not a single sweep over all segments sorted by
    position: a busy floor plan has plenty of unrelated ink at any given x
    column, at totally different heights, and a few of those coincidentally
    sit between a real comb's own positions once everything is sorted by x
    alone -- that unrelated item then breaks what would otherwise be one
    contiguous run, even though every real tread was there all along.
    Checking proximity in both axes before grouping, rather than relying on
    one sorted-order sweep to keep real neighbors adjacent, is what avoids
    that. (A pairwise-only check without this had its own separate failure
    mode: a single long line -- e.g. a dashed axis-grid reference line --
    Hough-fragments into many short pieces that chain together through
    sliding partial overlaps, none of which share a real common band; the
    length/spacing-regularity and total-span filters below are what catch
    that case instead.)"""
    items = sorted(items, key=lambda it: it[0])
    n = len(items)
    dsu = _DSU(n)
    for i in range(n):
        xi, loi, hii, _ = items[i]
        for j in range(i + 1, n):
            xj, loj, hij, _ = items[j]
            if xj - xi > MAX_COMB_GAP:
                break
            overlap = min(hii, hij) - max(loi, loj)
            if overlap >= -BAND_SLACK_PX:
                dsu.union(i, j)

    groups = defaultdict(list)
    for i in range(n):
        groups[dsu.find(i)].append(items[i])

    out = []
    for c in groups.values():
        c = sorted(c, key=lambda it: it[0])
        if len(c) < MIN_TREAD_COUNT:
            continue
        positions = [it[0] for it in c]
        gaps = [positions[i + 1] - positions[i] for i in range(len(positions) - 1)]
        lens = [it[3] for it in c]
        gap_mean, gap_std = float(np.mean(gaps)), float(np.std(gaps))
        len_mean, len_std = float(np.mean(lens)), float(np.std(lens))
        total_span = positions[-1] - positions[0]
        if gap_mean <= 0 or (gap_std / gap_mean) > MAX_GAP_CV:
            continue
        if len_mean <= 0 or (len_std / len_mean) > MAX_LEN_CV:
            continue
        if not (MIN_RUN_PX <= total_span <= MAX_RUN_PX):
            continue
        if len_mean < MIN_WIDTH_PX:
            continue
        out.append({
            "items": c,
            "spacing_px": round(float(gap_mean), 1),
            "tread_count": len(c),
            "run_px": round(float(total_span), 1),
            "width_px": round(float(np.mean([it[2] - it[1] for it in c])), 1),
        })
    return out


def find_flights(mask):
    """Returns a list of dicts: bbox_px [x0,y0,x1,y1], run_angle_deg (0 = flight
    runs horizontally, treads are vertical strokes; 90 = flight runs
    vertically, treads are horizontal strokes), tread_count, spacing_px,
    run_px (flight length), width_px (flight/stair width)."""
    v_items, h_items = _collect_candidates(mask)
    flights = []
    for c in _cluster(_dedup(v_items)):
        xs = [it[0] for it in c["items"]]
        los = [it[1] for it in c["items"]]
        his = [it[2] for it in c["items"]]
        flights.append({
            "bbox_px": [round(min(xs), 1), round(min(los), 1), round(max(xs), 1), round(max(his), 1)],
            "run_angle_deg": 0,
            "tread_count": c["tread_count"],
            "spacing_px": c["spacing_px"],
            "run_px": c["run_px"],
            "width_px": c["width_px"],
        })
    for c in _cluster(_dedup(h_items)):
        ys = [it[0] for it in c["items"]]
        los = [it[1] for it in c["items"]]
        his = [it[2] for it in c["items"]]
        flights.append({
            "bbox_px": [round(min(los), 1), round(min(ys), 1), round(max(his), 1), round(max(ys), 1)],
            "run_angle_deg": 90,
            "tread_count": c["tread_count"],
            "spacing_px": c["spacing_px"],
            "run_px": c["run_px"],
            "width_px": c["width_px"],
        })
    return flights


def _label_distance(bbox, p_px):
    x0, y0, x1, y1 = bbox
    px, py = p_px
    dx = max(x0 - px, 0, px - x1)
    dy = max(y0 - py, 0, py - y1)
    return math.hypot(dx, dy)


def match_room(flight, room_labels, schedule_rooms):
    schedule_by_number = {r["number"]: r for r in (schedule_rooms or [])}
    best = None
    for rl in room_labels or []:
        d = _label_distance(flight["bbox_px"], rl["p_px"])
        if d > ROOM_LABEL_MAX_DIST:
            continue
        if best is None or d < best[0]:
            best = (d, rl)
    if best is None:
        return None, None
    rl = best[1]
    number = rl.get("schedule_match") or rl["number"]
    entry = schedule_by_number.get(number)
    text_ru = entry["text_ru"] if entry else None
    confidence = "matched-labeled-room" if entry and "лестниц" in text_ru.lower() else (
        "matched-unconfirmed-room" if entry else "tread-pattern-only")
    return number, {"text_ru": text_ru, "confidence": confidence}


def process(image_path, geometry_json_path, rooms_json_path=None):
    bgr = cv2.imread(image_path)
    if bgr is None:
        raise SystemExit(f"could not read {image_path}")
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)

    with open(geometry_json_path, encoding="utf-8") as f:
        geom = json.load(f)
    crop = crop_for(image_path)
    cal = geom.get("calibration") or calibrate(gray, crop)
    top, bottom, right, left, excludes = crop
    x0, y0, x1, y1 = refine_plan_bbox(cal, top, bottom, right, left, gray.shape)

    raw = ink_mask(bgr)
    raw = crop_to_bbox(raw, x0, y0, x1, y1, excludes)
    flights = find_flights(raw)

    schedule = None
    if rooms_json_path and os.path.exists(rooms_json_path):
        with open(rooms_json_path, encoding="utf-8") as f:
            schedule = json.load(f)
    room_labels = geom.get("room_labels") or []

    for fl in flights:
        number, info = match_room(fl, room_labels, schedule["rooms"] if schedule else None)
        fl["room_number"] = number
        fl["room_text_ru"] = info["text_ru"] if info else None
        fl["confidence"] = info["confidence"] if info else "tread-pattern-only"
        bx0, by0, bx1, by1 = fl["bbox_px"]
        m1 = to_meters(bx0, by0, cal)
        m2 = to_meters(bx1, by1, cal)
        if m1[0] is not None and m2[0] is not None:
            fl["run_m"] = round(abs(m2[0] - m1[0]) if fl["run_angle_deg"] == 0 else abs(m2[1] - m1[1]), 2)
            fl["width_m"] = round(abs(m2[1] - m1[1]) if fl["run_angle_deg"] == 0 else abs(m2[0] - m1[0]), 2)
        else:
            fl["run_m"] = None
            fl["width_m"] = None

    geom["stairs"] = flights
    return geom


def draw_stairs_overlay(bgr, flights):
    out = bgr.copy()
    for fl in flights:
        x0, y0, x1, y1 = [int(v) for v in fl["bbox_px"]]
        color = (0, 140, 255) if fl["confidence"] == "tread-pattern-only" else (255, 0, 255)
        cv2.rectangle(out, (x0, y0), (x1, y1), color, 2)
        label = fl.get("room_number") or "?"
        cv2.putText(out, label, (x0, max(0, y0 - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image", nargs="?")
    ap.add_argument("geometry_json", nargs="?")
    ap.add_argument("rooms_json", nargs="?")
    ap.add_argument("--overlay")
    ap.add_argument("--batch", action="store_true")
    args = ap.parse_args()

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def find_doc(name):
        matches = glob.glob(os.path.join(root, "docs", name + ".*"))
        return matches[0] if matches else None

    if args.batch:
        n_ok = n_fail = total = matched = 0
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
                geom = process(image_path, geom_path, rooms_path)
            except Exception as e:  # noqa: BLE001
                print(f"FAIL {name}: {e}", file=sys.stderr)
                n_fail += 1
                continue
            with open(geom_path, "w", encoding="utf-8") as f:
                json.dump(geom, f, indent=1, ensure_ascii=False)
            n = len(geom["stairs"])
            total += n
            matched += sum(1 for s in geom["stairs"] if s["room_number"])
            print(f"{name}: {n} stair flights", file=sys.stderr)
            n_ok += 1
        print(json.dumps({"ok": n_ok, "failed": n_fail, "total_flights": total, "matched_to_room": matched}))
    else:
        if not (args.image and args.geometry_json):
            ap.error("image and geometry_json are required unless --batch")
        geom = process(args.image, args.geometry_json, args.rooms_json)
        with open(args.geometry_json, "w", encoding="utf-8") as f:
            json.dump(geom, f, indent=1, ensure_ascii=False)
        print(f"{args.image}: {len(geom['stairs'])} stair flights", file=sys.stderr)
        if args.overlay:
            bgr = cv2.imread(args.image)
            cv2.imwrite(args.overlay, draw_stairs_overlay(bgr, geom["stairs"]))


if __name__ == "__main__":
    main()
