#!/usr/bin/env python3
"""
Extract wall/door/window geometry from a scanned floor-plan sheet in docs/.

Pipeline:
  1. Build a "ink" mask: dark, low-saturation pixels (black line-work), which
     excludes the colored room-number text and radiation-monitor dot markers.
  2. Run probabilistic Hough transform on the ink mask to get raw line segments,
     keep only near-axis-aligned ones (0/45/90/135 deg) above a minimum length
     (drops most text-glyph strokes and dot/number noise).
  3. Group segments into collinear runs (same angle bucket + close perpendicular
     offset), then merge along-the-run: touching/near-touching segments become
     one continuous wall; a short gap (door/window width) becomes an "opening";
     a long gap means the run ends (not the same wall).
  4. Classify each opening as a door vs a window by sampling the ink pattern in
     a band around the gap: a thin line still crossing the gap (window pane/sill
     line) -> window; a stray diagonal tick near one end of the gap (door-swing
     arc) -> door; otherwise -> opening (unclassified).

Output includes both pixel coordinates (image space) and, where axis-grid
calibration succeeds (see tools/calibrate_axis.py), meter coordinates in a
local per-sheet frame tied to the sheet's own structural column grid.

Usage:
  python3 tools/extract_geometry.py docs/P41_Data13-2.jpg kb/geometry/P41_Data13-2.json \
      [--overlay kb/geometry/overlay/P41_Data13-2.png]
"""
import argparse
import json
import math
import sys
from collections import defaultdict

import cv2
import numpy as np
from skimage.morphology import skeletonize

from calibrate_axis import calibrate, to_meters, to_canonical_meters

ANGLE_BUCKETS_DEG = [0, 45, 90, 135]
ANGLE_TOL_DEG = 6
MIN_LINE_LEN = 22          # px, drop short Hough fragments (text strokes/noise)
MAX_HOUGH_GAP = 4          # px, Hough bridges only anti-aliasing gaps
COLLINEAR_PERP_TOL = 4     # px, perpendicular offset tolerance to call two segs "same wall line"
MERGE_GAP_MAX = 6          # px, gaps smaller than this are just line-drawing breaks, auto-joined
OPENING_GAP_MIN = 7        # px, gaps at least this wide are candidate door/window openings
OPENING_GAP_MAX = 55       # px, gaps wider than this => not an opening, the wall run just ends


def ink_mask(bgr):
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    s = hsv[:, :, 1].astype(np.int16)
    v = hsv[:, :, 2].astype(np.int16)
    mask = ((v < 130) & (s < 50)).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    return mask


def _line_kernel(length, angle_deg):
    size = length | 1
    canvas = np.zeros((size, size), np.uint8)
    cv2.line(canvas, (0, size // 2), (size - 1, size // 2), 1, 1)
    m = cv2.getRotationMatrix2D((size / 2, size / 2), angle_deg, 1.0)
    return cv2.warpAffine(canvas, m, (size, size), flags=cv2.INTER_NEAREST)


def directional_mask(raw_mask, length=19):
    """Keep only ink that contains a straight run >= `length` px at one of the
    four wall orientations -- drops text glyphs/hatching/dot markers, which
    are short and curved, while keeping wall and table-grid line-work."""
    out = np.zeros_like(raw_mask)
    for ang in ANGLE_BUCKETS_DEG:
        k = _line_kernel(length, ang)
        out = cv2.bitwise_or(out, cv2.morphologyEx(raw_mask, cv2.MORPH_OPEN, k))
    return out


def refine_plan_bbox(cal, top_frac, bottom_frac, right_frac, left_frac, shape):
    """Tighten the fixed-fraction crop (BATCH_CROPS, tuned per template and
    occasionally too loose -- e.g. a room-schedule table that starts higher,
    or spans wider, than the fraction assumed) using the sheet's OWN
    axis-grid tick positions from calibrate_axis.py, which are detected
    precisely per-sheet rather than guessed per-template: the column-tick
    row's "band_center" (the shared y all column ticks sit on) is the
    building's bottom edge, almost always tighter than a guessed
    bottom_frac since a schedule table below the plan starts right after
    that row; symmetrically the row-tick column's band_center (shared x)
    is the building's right edge, where a schedule table to the right
    begins.

    Deliberately does NOT use the ticks' own min/max to bound the other two
    sides (left/top, or the near side of whichever axis) -- a tick list
    that's merely incomplete (missed the outermost tick or two, which does
    happen) would then crop into real plan content instead of past it;
    band_center only needs the ticks it DID find to agree on a shared
    coordinate, which is far more robust to a few missing ticks. Each cap
    is only trusted when it's consistent with the OTHER axis's own tick
    span (i.e. at/past its far end, not inside it) -- without this guard, a
    calibration that locked onto some unrelated-but-regular pattern
    elsewhere on the sheet (happens occasionally despite calibrate_axis.py's
    own safeguards) could cap the crop down to a sliver of the real plan
    instead of excluding a table. Falls back to the fixed fraction
    wherever calibration didn't succeed for that axis, or failed the
    cross-check -- this only ever shrinks the fixed-fraction box, never
    grows it, so a bad calibration can't let MORE stray content in than
    before."""
    h, w = shape
    x0, y0 = left_frac * w, top_frac * h
    x1, y1 = right_frac * w, bottom_frac * h

    cx = cal.get("x") if cal else None
    cy = cal.get("y") if cal else None
    # also require OCR anchoring (not just scale calibration) on that axis:
    # anchoring confirms the tick list matched real printed digits/letters,
    # rather than merely being *some* equally-spaced pattern -- calibration
    # alone has been observed to lock onto an unrelated regular feature
    # elsewhere on a sheet (e.g. a table's own row dividers), which anchoring
    # then correctly fails to read any axis label out of.
    has_cx = cx and cx.get("tick_px") and cx.get("anchor", {}).get("anchored")
    has_cy = cy and cy.get("tick_px") and cy.get("anchor", {}).get("anchored")

    def near_other_far_end(band_center, other, image_extent):
        """Is `band_center` consistent with sitting past the far end of the
        OTHER axis's own tick span, on whichever side (near 0 or near the
        image extent) `band_center` itself is on? (A column-tick row can
        sit at the sheet's top OR bottom edge depending on the template --
        not always the bottom -- so "far end" has to be worked out, not
        assumed.)"""
        if other is None:
            return True
        ticks, m = other["tick_px"], other["module_px"]
        if band_center <= image_extent / 2:
            return band_center <= min(ticks) + m
        return band_center >= max(ticks) - m

    if has_cx:
        band, m = cx["band_center"], cx["module_px"]  # a y-coordinate
        if near_other_far_end(band, cy if has_cy else None, h):
            if band <= h / 2:
                y0 = max(y0, band - m * 0.5)
            else:
                y1 = min(y1, band + m * 0.5)
    if has_cy:
        band, m = cy["band_center"], cy["module_px"]  # an x-coordinate
        if near_other_far_end(band, cx if has_cx else None, w):
            if band <= w / 2:
                x0 = max(x0, band - m * 0.5)
            else:
                x1 = min(x1, band + m * 0.5)

    return max(0, x0), max(0, y0), min(w, x1), min(h, y1)


def crop_to_bbox(mask, x0, y0, x1, y1, excludes=()):
    h, w = mask.shape
    out = np.zeros_like(mask)
    x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
    out[y0:y1, x0:x1] = mask[y0:y1, x0:x1]
    for (ex0, ex1, ey0, ey1) in excludes:
        out[int(h * ey0):int(h * ey1), int(w * ex0):int(w * ex1)] = 0
    return out


# (top, bottom, right, left, excludes) fraction-of-image crop keeping only
# the plan area, keyed by docs/ filename prefix batch. Tuned by inspection;
# "default" applies to any prefix not listed.
BATCH_CROPS = {
    "default": (0.07, 0.90, 0.80, 0.0, ()),
    "P99": (0.0, 1.0, 1.0, 0.0, ((0.0, 0.37, 0.0, 0.63),)),
    "i-have-floor-plans": (0.0, 1.0, 1.0, 0.0, ((0.0, 0.27, 0.0, 0.45),)),
    # P61_Data12-19 ("Blok VSRO") share the P61 prefix with P61_Data01-11
    # ("Blok A,V") but use a different page layout: a full-width room-
    # schedule table starting well above `default`'s bottom_frac (not a
    # right-side table), and real plan content extending past `default`'s
    # right_frac. Listed individually (not as a "P61_Data1" prefix) since
    # that would also match P61_Data10/11, which are the other sub-template.
    **{f"P61_Data{n}": (0.07, 0.76, 0.97, 0.0, ()) for n in range(12, 20)},
}


def angle_of(x1, y1, x2, y2):
    return math.degrees(math.atan2(y2 - y1, x2 - x1)) % 180


def nearest_bucket(angle):
    best = min(ANGLE_BUCKETS_DEG, key=lambda b: min(abs(angle - b), abs(angle - b - 180)))
    d = min(abs(angle - best), abs(angle - best - 180))
    return best if d <= ANGLE_TOL_DEG else None


def rotate_to_bucket(x1, y1, x2, y2, bucket):
    theta = -math.radians(bucket)
    c, s = math.cos(theta), math.sin(theta)

    def rot(x, y):
        return x * c - y * s, x * s + y * c

    return rot(x1, y1), rot(x2, y2)


def detect_segments(mask):
    lines = cv2.HoughLinesP(
        mask, 1, np.pi / 360, threshold=18,
        minLineLength=MIN_LINE_LEN, maxLineGap=MAX_HOUGH_GAP,
    )
    out = []
    if lines is None:
        return out
    lines = lines.reshape(-1, 4)
    for l in lines:
        x1, y1, x2, y2 = [int(v) for v in l]
        ang = angle_of(x1, y1, x2, y2)
        b = nearest_bucket(ang)
        if b is None:
            continue
        out.append((x1, y1, x2, y2, b))
    return out


def group_and_merge(segments):
    """Group raw segments into collinear runs, then merge/gap-find along each run."""
    buckets = defaultdict(list)
    for (x1, y1, x2, y2, b) in segments:
        (rx1, ry1), (rx2, ry2) = rotate_to_bucket(x1, y1, x2, y2, b)
        perp = round((ry1 + ry2) / 2 / COLLINEAR_PERP_TOL) * COLLINEAR_PERP_TOL
        buckets[(b, perp)].append((min(rx1, rx2), max(rx1, rx2), x1, y1, x2, y2))

    # second pass: merge adjacent perp-rows that are within tolerance of each other
    merged_rows = defaultdict(list)
    for (b, perp), items in buckets.items():
        merged_rows[(b, perp)].extend(items)

    walls = []
    openings = []
    for (b, perp), items in merged_rows.items():
        items.sort(key=lambda t: t[0])
        run_start = None
        run_end = None
        run_pixels = []  # original-space endpoints for current contiguous run
        for (rx1, rx2, ox1, oy1, ox2, oy2) in items:
            if run_start is None:
                run_start, run_end = rx1, rx2
                run_pixels = [(ox1, oy1), (ox2, oy2)]
                continue
            gap = rx1 - run_end
            if gap <= MERGE_GAP_MAX:
                run_end = max(run_end, rx2)
                run_pixels.append((ox1, oy1))
                run_pixels.append((ox2, oy2))
            elif OPENING_GAP_MIN <= gap <= OPENING_GAP_MAX:
                walls.append(_endpoints(run_pixels, b))
                openings.append(_gap_endpoints(run_pixels, (ox1, oy1, ox2, oy2), b))
                run_start, run_end = rx1, rx2
                run_pixels = [(ox1, oy1), (ox2, oy2)]
            else:
                walls.append(_endpoints(run_pixels, b))
                run_start, run_end = rx1, rx2
                run_pixels = [(ox1, oy1), (ox2, oy2)]
        if run_pixels:
            walls.append(_endpoints(run_pixels, b))
    return walls, openings


def _endpoints(pixel_pts, bucket):
    xs = [p[0] for p in pixel_pts]
    ys = [p[1] for p in pixel_pts]
    if bucket in (0,):
        pixel_pts = sorted(pixel_pts, key=lambda p: p[0])
    elif bucket in (90,):
        pixel_pts = sorted(pixel_pts, key=lambda p: p[1])
    else:
        pixel_pts = sorted(pixel_pts, key=lambda p: (p[0] + p[1]))
    p1, p2 = pixel_pts[0], pixel_pts[-1]
    return {"p1": list(p1), "p2": list(p2), "angle_deg": bucket}


def _gap_endpoints(prev_pixels, next_seg, bucket):
    p1 = prev_pixels[-1]
    p2 = (next_seg[0], next_seg[1])
    return {"p1": list(p1), "p2": list(p2), "angle_deg": bucket, "kind": "opening"}


def _perp_thickness(mask, fx, fy, dx, dy, max_r=14):
    """Ink run-length through (fx,fy) along the direction perpendicular to
    (dx,dy) (the wall's own direction) -- i.e. how "thick" whatever stroke is
    at this point is, measured across the wall, not along it."""
    h, w = mask.shape
    pdx, pdy = -dy, dx
    norm = math.hypot(pdx, pdy) or 1
    pdx, pdy = pdx / norm, pdy / norm
    thickness = 0
    for sign in (1, -1):
        for r in range(0, max_r):
            x = int(round(fx + sign * r * pdx))
            y = int(round(fy + sign * r * pdy))
            if not (0 <= x < w and 0 <= y < h) or mask[y, x] == 0:
                break
            thickness += 1
    return thickness


def classify_openings(mask, openings, wall_thickness):
    h, w = mask.shape
    for op in openings:
        x1, y1 = op["p1"]
        x2, y2 = op["p2"]
        gap_len = math.hypot(x2 - x1, y2 - y1)
        dx, dy = (x2 - x1) / (gap_len or 1), (y2 - y1) / (gap_len or 1)
        # Sample thickness-across-the-wall at points along the gap: a real
        # doorway is empty (near-zero thickness) for most of its span, maybe
        # with a short swing-arc tick near one jamb; a false "gap" left by
        # Hough fragmentation of an actually-continuous wall reads as full
        # wall thickness all the way across; a window pane/sill line reads
        # as a thin (much less than wall-thickness) but *continuous* stroke
        # across the whole span.
        n = 10
        thicknesses = []
        for t in range(1, n):
            fx = x1 + (x2 - x1) * t / n
            fy = y1 + (y2 - y1) * t / n
            thicknesses.append(_perp_thickness(mask, fx, fy, dx, dy))
        empty = sum(1 for th in thicknesses if th <= 1)
        full = sum(1 for th in thicknesses if th >= wall_thickness * 0.75)
        thin_continuous = sum(1 for th in thicknesses if 1 < th < wall_thickness * 0.6)
        if full >= len(thicknesses) * 0.8:
            op["kind"] = None  # not a real opening -- Hough fragmentation artifact
        elif thin_continuous >= len(thicknesses) * 0.8:
            op["kind"] = "window"
        else:
            op["kind"] = "door"
        op["gap_len_px"] = round(gap_len, 1)
    return [op for op in openings if op["kind"] is not None]


def drop_duplicate_walls(walls):
    seen = set()
    out = []
    for w in walls:
        key = (tuple(w["p1"]), tuple(w["p2"]), w["angle_deg"])
        length = math.hypot(w["p2"][0] - w["p1"][0], w["p2"][1] - w["p1"][1])
        if length < MIN_LINE_LEN:
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append(w)
    return out


def estimate_wall_thickness(mask, walls):
    by_len = sorted(walls, key=lambda w_: math.hypot(w_["p2"][0] - w_["p1"][0], w_["p2"][1] - w_["p1"][1]), reverse=True)
    samples = []
    for w_ in by_len[:40]:
        x1, y1 = w_["p1"]
        x2, y2 = w_["p2"]
        length = math.hypot(x2 - x1, y2 - y1) or 1
        dx, dy = (x2 - x1) / length, (y2 - y1) / length
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        samples.append(_perp_thickness(mask, mx, my, dx, dy))
    return float(np.median(samples)) if samples else 8.0


def crop_for(image_path):
    import os
    name = os.path.basename(image_path)
    for prefix, crop in BATCH_CROPS.items():
        if prefix != "default" and name.startswith(prefix):
            return crop
    return BATCH_CROPS["default"]


def extract(image_path):
    bgr = cv2.imread(image_path)
    if bgr is None:
        raise SystemExit(f"could not read {image_path}")
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    crop = crop_for(image_path)
    top, bottom, right, left, excludes = crop
    # calibration first: its tick positions let us tighten this fixed,
    # per-template crop down to the sheet's own actual plan extent (see
    # refine_plan_bbox) before any wall/opening detection runs, instead of
    # trusting the fixed fractions alone to keep legend/table content out.
    cal = calibrate(gray, crop)
    x0, y0, x1, y1 = refine_plan_bbox(cal, top, bottom, right, left, gray.shape)

    raw = ink_mask(bgr)
    raw = crop_to_bbox(raw, x0, y0, x1, y1, excludes)
    dmask = directional_mask(raw)
    # skeletonize to a 1px centerline network: these sheets draw walls either
    # as thin double-line outlines or as thick solid-filled bands, and Hough
    # on a thick fill yields many redundant near-duplicate parallel lines --
    # skeletonizing first makes both styles look the same to the line finder.
    skel = skeletonize(dmask > 0)
    mask = (skel.astype(np.uint8)) * 255
    segs = detect_segments(mask)
    walls, openings = group_and_merge(segs)
    walls = drop_duplicate_walls(walls)
    wall_thickness = estimate_wall_thickness(raw, walls)
    openings = classify_openings(raw, openings, wall_thickness)

    _add_meter_coords(walls, cal)
    _add_meter_coords(openings, cal)

    return bgr, mask, walls, openings, cal


def _round_or_none(v):
    return round(v, 3) if v is not None else None


def _add_meter_coords(items, cal):
    for item in items:
        mx1, my1 = to_meters(*item["p1"], cal)
        mx2, my2 = to_meters(*item["p2"], cal)
        item["p1_m"] = [_round_or_none(mx1), _round_or_none(my1)]
        item["p2_m"] = [_round_or_none(mx2), _round_or_none(my2)]
        gx1, gy1 = to_canonical_meters(*item["p1"], cal)
        gx2, gy2 = to_canonical_meters(*item["p2"], cal)
        item["p1_m_global"] = [_round_or_none(gx1), _round_or_none(gy1)]
        item["p2_m_global"] = [_round_or_none(gx2), _round_or_none(gy2)]


def draw_geometry(bgr, walls, openings):
    out = bgr.copy()
    for w in walls:
        cv2.line(out, tuple(w["p1"]), tuple(w["p2"]), (255, 0, 0), 2)
    colors = {"door": (0, 0, 255), "window": (0, 200, 0), "opening": (0, 165, 255)}
    for o in openings:
        cv2.line(out, tuple(o["p1"]), tuple(o["p2"]), colors.get(o["kind"], (0, 165, 255)), 3)
    return out


def save_overlay(bgr, walls, openings, path):
    cv2.imwrite(path, draw_geometry(bgr, walls, openings))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("out_json")
    ap.add_argument("--overlay")
    args = ap.parse_args()

    bgr, mask, walls, openings, cal = extract(args.image)
    data = {
        "source": args.image,
        "image_size": {"width": bgr.shape[1], "height": bgr.shape[0]},
        "coord_space": "pixel (image space, top-left origin, Y down) in p1/p2; "
                       "p1_m/p2_m are meters in a local per-sheet frame (+X image "
                       "left->right, +Y bottom->top); p1_m_global/p2_m_global are "
                       "meters anchored to the sheet's own OCR'd axis-grid labels "
                       "(axis number / row-letter sequence index * 6.0m) -- directly "
                       "comparable across sheets of the same building axis grid. "
                       "Any of these is null if that calibration/anchoring failed.",
        "method": "tools/extract_geometry.py (Hough-line wall detection + gap classification), "
                  "tools/calibrate_axis.py (axis-grid calibration + OCR anchoring)",
        "calibration": cal,
        "walls": walls,
        "openings": openings,
    }
    with open(args.out_json, "w") as f:
        json.dump(data, f, indent=1)

    if args.overlay:
        save_overlay(bgr, walls, openings, args.overlay)

    counts = defaultdict(int)
    for o in openings:
        counts[o["kind"]] += 1
    cal_status = "+".join(ax for ax in ("x", "y") if cal.get(ax)) or "none"
    anchor_status = "+".join(ax for ax in ("x", "y") if (cal.get(ax) or {}).get("anchor", {}).get("anchored")) or "none"
    print(f"{args.image}: {len(walls)} wall segments, {len(openings)} openings "
          f"({dict(counts)}), calibration: {cal_status}, anchored: {anchor_status}", file=sys.stderr)


if __name__ == "__main__":
    main()
