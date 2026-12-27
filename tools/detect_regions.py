#!/usr/bin/env python3
"""
Split each P##_Data## sheet into its 4 functional regions -- title block,
building layout (the actual floor-plan/blueprint), legend ("Условные
обозначения", a color/symbol key), and room schedule ("Экспликация
помещений", a number -> room-name table) -- and save each region's bbox
into the sheet's own consolidated kb/sheets/<name>.json (see tools/sheet_io.py),
under its "regions" key, so a downstream parser can be pointed at exactly
the region it cares about (e.g. only OCR the schedule box for room names,
instead of competing with the busy plan content in a single full-page pass).

Method, per region:
  - building_layout: reuse tools/extract_geometry.py's own calibrated plan
    bbox (axis-grid tick calibration + per-template fixed-fraction crop,
    tightened by refine_plan_bbox) -- already the tested, in-production
    definition of "the blueprint area" that wall/door/window detection
    itself scans.
  - title_block: the full-width band above building_layout's own top edge.
    Also records title_text_bbox, a tight word-level bbox from OCR-matching
    the sheet's own known title_ru (tools/render_overlay.py's
    find_title_bbox) when available, for QA.
  - legend / schedule: OCR (tesseract) every margin strip outside
    building_layout (tools/extract_rooms.py's own margin_strips) plus any
    template-specific BATCH_CROPS exclude box, grouped into lines. A line
    matching the region's own keyword ("условные"/"обозначения" for the
    legend; "экспликация"/"наименование" or a bare room-entry pattern like
    extract_rooms.py's LINE_HAS_ENTRY_RE for the schedule) anchors the
    region; the bbox then grows to include every other line in the same
    strip within GAP_MAX px of the growing box (vertically close AND not
    far off horizontally) -- these sheets draw both as one dense, bordered
    table/box with nothing else nearby, so "keep absorbing nearby OCR
    lines" converges on the real box without needing to detect its drawn
    border directly. Absent on a sheet (no matching line found at all) ->
    `present: false`, `bbox_px: null`.

    The grown bbox is then snapped to the table's own drawn border (a
    directional scan for the nearest row/column that's mostly dark ink,
    starting from each edge and searching outward) wherever one is found --
    this matters most when a sheet's legend and schedule tables sit in the
    same margin column back-to-back with nothing distinguishing them at the
    OCR-line level (bad scan quality defeats both the keyword anchor and
    LINE_HAS_ENTRY_RE on the other table's own rows), which would otherwise
    let one table's growth swallow its neighbor whole.

Usage:
  python3 tools/detect_regions.py docs/PNN_/P21_Data08.jpg
  python3 tools/detect_regions.py --batch
"""
import argparse
import json
import os
import re
import sys

import cv2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extract_geometry import crop_for, refine_plan_bbox  # noqa: E402
from calibrate_axis import calibrate  # noqa: E402
from extract_rooms import ocr_lines, margin_strips, LINE_HAS_ENTRY_RE  # noqa: E402
from render_overlay import find_title_bbox, _normalize  # noqa: E402
import sheet_io  # noqa: E402

LEGEND_KEYWORDS = ("условн", "обозначен")
SCHEDULE_KEYWORDS = ("экспликац", "наименован", "ведомост")
GAP_MAX = 70     # px, max vertical gap between lines still "the same box"
X_SLOP = 220     # px, how far off horizontally a line can sit and still count

# Some templates' own BATCH_CROPS exclude box (tools/extract_geometry.py) is
# ALREADY a known, by-hand-verified region of a specific kind (see that
# file's own comments) -- a fallback for when OCR can't confirm it directly,
# which happens on a couple of low-resolution/low-contrast scan families
# where tesseract's line segmentation garbles this particular table badly
# enough that neither the keyword anchor nor LINE_HAS_ENTRY_RE ever fires on
# it (confirmed: P99_Data01's own top-left schedule table OCRs as near-
# unreadable noise despite being a clean printed table visually).
EXCLUDE_BOX_KIND = {
    "P99": "schedule",
    "i-have-floor-plans": "schedule",
}


def _line_bbox(line):
    xs0 = [b[0] for b in line["boxes"]]
    ys0 = [b[1] for b in line["boxes"]]
    xs1 = [b[0] + b[2] for b in line["boxes"]]
    ys1 = [b[1] + b[3] for b in line["boxes"]]
    return min(xs0), min(ys0), max(xs1), max(ys1)


def _line_text(line):
    return " ".join(line["words"])


def _matches_any(norm_text, keywords):
    return any(k in norm_text for k in keywords)


def _grow_box(lines, seed_idx):
    boxes = [_line_bbox(l) for l in lines]
    x0, y0, x1, y1 = boxes[seed_idx]
    used = {seed_idx}
    changed = True
    while changed:
        changed = False
        for i, (lx0, ly0, lx1, ly1) in enumerate(boxes):
            if i in used:
                continue
            vgap = max(0, ly0 - y1, y0 - ly1)
            hgap = max(0, lx0 - x1, x0 - lx1)
            if vgap <= GAP_MAX and hgap <= X_SLOP:
                x0, y0, x1, y1 = min(x0, lx0), min(y0, ly0), max(x1, lx1), max(y1, ly1)
                used.add(i)
                changed = True
    return (x0, y0, x1, y1), used


def _overlaps(box, other, margin=10):
    if other is None:
        return False
    ox0, oy0, ox1, oy1 = other
    bx0, by0, bx1, by1 = box
    return not (bx1 < ox0 - margin or bx0 > ox1 + margin or by1 < oy0 - margin or by0 > oy1 + margin)


BORDER_SEARCH_MAX = 350  # px, how far outward to look for a table's own drawn border
BORDER_THRESH_FRAC = 0.55  # fraction of the scanned span that must be dark ink


def _row_dark_frac(gray, y, x0, x1):
    x0, x1 = max(0, int(x0)), min(gray.shape[1], int(x1))
    if x1 <= x0 or not (0 <= int(y) < gray.shape[0]):
        return 0.0
    return float((gray[int(y), x0:x1] < 150).mean())


def _col_dark_frac(gray, x, y0, y1):
    y0, y1 = max(0, int(y0)), min(gray.shape[0], int(y1))
    if y1 <= y0 or not (0 <= int(x) < gray.shape[1]):
        return 0.0
    return float((gray[y0:y1, int(x)] < 150).mean())


def _scan_border(start, stop_outward, step, frac_fn):
    y = int(start)
    stop_outward = int(stop_outward)
    while (y >= stop_outward) if step < 0 else (y <= stop_outward):
        if frac_fn(y) >= BORDER_THRESH_FRAC:
            return y
        y += step
    return None


def _snap_to_border(gray, bbox, strip_bounds):
    """Tighten `bbox` to the table's own drawn border, searched outward from
    each edge within `strip_bounds` -- falls back to the OCR-grown edge
    (unchanged) wherever no border line is found within BORDER_SEARCH_MAX.

    Scans the row/column span across the WHOLE strip width/height, not just
    `bbox`'s own (often much narrower, e.g. a single short title line) span:
    a real table border is a long, mostly-unbroken rule spanning the table's
    full width, which is what actually distinguishes it from a normal text
    line's own ink density -- scanning only across a narrow seed box, dense
    Cyrillic text alone can cross the same dark-fraction threshold and read
    as a false "border" a few pixels into the very next text line."""
    sx0, sy0, sx1, sy1 = strip_bounds
    x0, y0, x1, y1 = bbox
    top = _scan_border(int(y0), max(sy0, y0 - BORDER_SEARCH_MAX), -1, lambda y: _row_dark_frac(gray, y, sx0, sx1))
    bottom = _scan_border(int(y1), min(sy1, y1 + BORDER_SEARCH_MAX), 1, lambda y: _row_dark_frac(gray, y, sx0, sx1))
    ry0, ry1 = (top if top is not None else y0), (bottom if bottom is not None else y1)
    left = _scan_border(int(x0), max(sx0, x0 - BORDER_SEARCH_MAX), -1, lambda x: _col_dark_frac(gray, x, sy0, sy1))
    right = _scan_border(int(x1), min(sx1, x1 + BORDER_SEARCH_MAX), 1, lambda x: _col_dark_frac(gray, x, sy0, sy1))
    # None (not a fallback value) wherever no border was found in that
    # direction -- the caller must treat that as "no constraint from this
    # side", not as a wall sitting exactly at the seed's own tiny edge.
    return left, top, right, bottom


def _is_other_region_line(text, other_keywords, is_legend_call):
    norm = _normalize(text)
    if _matches_any(norm, other_keywords):
        return True
    # a bare room-entry line ("NNN <Cyrillic text>") is always schedule
    # content, never a legend row (radiation-zone legend rows never lead
    # with a room number) -- used as a barrier when scanning for the legend.
    if is_legend_call and LINE_HAS_ENTRY_RE.search(text):
        return True
    return False


def _clamp_to_grid_extent(bbox, cal):
    """building_layout must never extend past the sheet's own structural
    grid-line labels (the circled axis number/letter ticks) by more than
    about one grid module -- that margin covers the building's real
    exterior wall sitting just past the outermost axis line, not the
    legend/schedule margin area beyond it. refine_plan_bbox's own
    fixed-fraction fallback (used whenever its calibration-tightening check
    doesn't fire) can be much looser than this on a sheet whose plan
    doesn't actually reach that far -- confirmed on a sheet where the
    fallback right edge sat ~2.6 grid modules past the rightmost detected
    tick, deep into the schedule/legend margin. Only ever shrinks `bbox`,
    same philosophy as refine_plan_bbox itself, and only on axes where tick
    positions were actually detected (`cal["x"]`/`cal["y"]` present)."""
    x0, y0, x1, y1 = bbox
    cx, cy = cal.get("x"), cal.get("y")
    if cx and cx.get("tick_px"):
        margin = cx["module_px"]
        x0 = max(x0, min(cx["tick_px"]) - margin)
        x1 = min(x1, max(cx["tick_px"]) + margin)
    if cy and cy.get("tick_px"):
        margin = cy["module_px"]
        y0 = max(y0, min(cy["tick_px"]) - margin)
        y1 = min(y1, max(cy["tick_px"]) + margin)
    return x0, y0, x1, y1


def _clamp_to_excludes(bbox, excludes, w, h):
    """building_layout must never overlap a template's own BATCH_CROPS
    exclude box either -- those mark a known OTHER region by template (e.g.
    the P21_Data05-14 family's bottom-right legend corner), but
    refine_plan_bbox never consulted them when shaping building_layout
    itself (excludes only ever blanked pixels for wall detection). Confirmed
    necessary: P21_Data09's building_layout bbox overlapped its own
    legend's exclude-box-derived bbox by 304x42px before this fix.

    For each exclude box that overlaps `bbox`, shrinks `bbox` on whichever
    single side/axis removes the overlap at the lower area cost -- clamping
    either axis alone is always sufficient (two rectangles that don't
    overlap on one axis can't overlap at all), so there's no need to trim
    both."""
    x0, y0, x1, y1 = bbox
    for ex0, ex1, ey0, ey1 in excludes:
        exl, exr, eyt, eyb = ex0 * w, ex1 * w, ey0 * h, ey1 * h
        if exr <= x0 or exl >= x1 or eyb <= y0 or eyt >= y1:
            continue  # no overlap with this exclude box
        candidates = []
        if exl >= w / 2:
            candidates.append(("x1", exl, (x1 - exl) * (y1 - y0)))
        else:
            candidates.append(("x0", exr, (exr - x0) * (y1 - y0)))
        if eyt >= h / 2:
            candidates.append(("y1", eyt, (x1 - x0) * (y1 - eyt)))
        else:
            candidates.append(("y0", eyb, (x1 - x0) * (eyb - y0)))
        side, value, _ = min(candidates, key=lambda c: c[2])
        if side == "x1":
            x1 = min(x1, value)
        elif side == "x0":
            x0 = max(x0, value)
        elif side == "y1":
            y1 = min(y1, value)
        else:
            y0 = max(y0, value)
    return x0, y0, x1, y1


GUIDELINE_NAMES = ["left_guideline", "right_guideline", "top_guideline", "bottom_guideline"]
REGION_PRIORITY = GUIDELINE_NAMES + ["building_layout", "title_block", "legend", "schedule"]

BORDER_SEARCH_BAND_FRAC = 0.10   # how far in from each edge to look for the page-border line
BORDER_LINE_WIDTH = 3            # px, half-width of the reported guideline strip
BORDER_CONFIDENCE_MIN = 0.3      # min dark-pixel fraction along the line to trust it


def find_page_border(gray):
    """Most of these sheets are drawn inside a thin rectangular frame/border
    line -- a drafting-template page border, inset a bit from the sheet's
    own scanned image edges (not the image edge itself) -- running the
    FULL width/height, independent of and often *inside* where
    building_layout's own calibration-driven bbox would otherwise extend
    (confirmed: wall detection picked up this border itself as a false
    "wall" on a sheet where building_layout crossed it). Detected directly
    and simply: for each of the 4 edges, the column/row within a narrow
    search band near that edge with the most dark pixels total -- a long
    line (even a dashed one) reliably has far more ink in its own column/
    row than anything else nearby. Returns {"left": x, "right": x, "top":
    y, "bottom": y} with `None` for any edge whose best candidate's dark-
    pixel fraction falls under BORDER_CONFIDENCE_MIN (absent/undetected
    rather than a low-confidence guess -- some sheets don't draw this
    border clearly, or at all)."""
    h, w = gray.shape
    dark = gray < 230

    def best(axis_len, other_len, search_range, counts_fn):
        best_pos, best_count = None, -1
        for pos in search_range:
            c = counts_fn(pos)
            if c > best_count:
                best_pos, best_count = pos, c
        if best_pos is None or best_count / other_len < BORDER_CONFIDENCE_MIN:
            return None
        return best_pos

    xb = int(w * BORDER_SEARCH_BAND_FRAC)
    yb = int(h * BORDER_SEARCH_BAND_FRAC)
    left = best(h, h, range(0, xb), lambda x: int(dark[:, x].sum()))
    right = best(h, h, range(w - xb, w), lambda x: int(dark[:, x].sum()))
    top = best(w, w, range(0, yb), lambda y: int(dark[y, :].sum()))
    bottom = best(w, w, range(h - yb, h), lambda y: int(dark[y, :].sum()))
    return {"left": left, "right": right, "top": top, "bottom": bottom}


def _shrink_away(lower, higher):
    """Shrink `lower` bbox so it no longer overlaps `higher`, by clamping
    whichever single edge costs the least area (never both -- clamping
    either axis alone is always enough to kill a rectangle overlap).
    Returns `lower` unchanged if it doesn't actually overlap `higher`, or
    `None` if `lower` is so fully contained in (or otherwise unresolvable
    against) `higher` that no single-edge clamp leaves a valid box --
    the caller should then drop `lower` (mark it absent) rather than report
    a bogus bbox."""
    lx0, ly0, lx1, ly1 = lower
    hx0, hy0, hx1, hy1 = higher
    ix0, iy0 = max(lx0, hx0), max(ly0, hy0)
    ix1, iy1 = min(lx1, hx1), min(ly1, hy1)
    if ix1 <= ix0 or iy1 <= iy0:
        return lower  # no overlap
    candidates = []
    if hx0 <= lx0 < hx1:
        candidates.append((hx1, ly0, lx1, ly1))
    if hx0 < lx1 <= hx1:
        candidates.append((lx0, ly0, hx0, ly1))
    if hy0 <= ly0 < hy1:
        candidates.append((lx0, hy1, lx1, ly1))
    if hy0 < ly1 <= hy1:
        candidates.append((lx0, ly0, lx1, hy0))
    candidates = [c for c in candidates if c[2] > c[0] and c[3] > c[1]]
    if not candidates:
        return None
    return max(candidates, key=lambda c: (c[2] - c[0]) * (c[3] - c[1]))


def _resolve_overlaps(regions):
    """Final pass: the 4 regions must never overlap. Earlier stages mostly
    guarantee this already (building_layout is clamped against the grid
    extent and template excludes before legend/schedule are even searched
    for, and legend/schedule use a barrier to avoid overlapping each
    other) -- but title_block (a full-width band, by construction) can
    still overlap a legend/schedule box that starts higher up the page
    than building_layout's own top edge (common: the margin column often
    starts right at the sheet's top, not pushed down to building_layout's
    level), and independently-rounded edges can leave a sub-pixel sliver
    overlap between two boxes that were each clamped to "the same" shared
    boundary. Resolved by REGION_PRIORITY: building_layout and title_block
    (both grounded in calibration/wall detection or direct title-text OCR)
    never get shrunk; legend/schedule get shrunk away from anything higher
    priority, least-destructively, and from each other in turn. A region
    that can't be resolved this way (fully contained in a higher-priority
    one) is dropped (marked absent) rather than left overlapping."""
    boxes = {}
    for name in REGION_PRIORITY:
        r = regions.get(name, {})
        bbox = r.get("bbox_px")
        if bbox is not None and r.get("present", True):
            boxes[name] = tuple(bbox)
    for i, hi in enumerate(REGION_PRIORITY):
        if hi not in boxes:
            continue
        for lo in REGION_PRIORITY[i + 1:]:
            if lo not in boxes:
                continue
            if hi in GUIDELINE_NAMES and lo in GUIDELINE_NAMES:
                # the 4 border guidelines are one continuous page frame --
                # they're SUPPOSED to meet (overlap) at its own corners;
                # that's not a conflict between unrelated regions.
                continue
            shrunk = _shrink_away(boxes[lo], boxes[hi])
            if shrunk is None:
                if hi in GUIDELINE_NAMES:
                    # a thin guideline strip can run straight through the
                    # middle of a much wider region (title_block spans the
                    # full page width by construction) -- no single-edge
                    # clamp can exclude a sliver from the middle of a box,
                    # so there's nothing useful to resolve here; leave `lo`
                    # as-is rather than dropping an otherwise-legitimate
                    # region over a cosmetic line crossing through it.
                    continue
                del boxes[lo]
                regions[lo]["present"] = False
                regions[lo]["bbox_px"] = None
            else:
                boxes[lo] = shrunk
    for name, box in boxes.items():
        regions[name]["bbox_px"] = [round(v, 1) for v in box]


def _find_region(strips_lines, keywords, gray, strip_bounds, other_keywords=(),
                  exclude_bbox=None, require_entry_pattern=False):
    """strips_lines: list of (strip_name, [line, ...]) with line boxes
    already in full-image coordinates. Returns (bbox, strip_name, anchor)
    or (None, None, None) if nothing matched in any strip.

    A strip holding both the legend and the schedule back-to-back (common:
    they often share one bottom-right margin column) is the main hazard
    here -- OCR line-gap growth doesn't know about the two tables' own
    drawn borders, which on a noisy scan can be too faint to detect
    directly by ink density either (tried, unreliable: a genuine border row
    measured no darker than an ordinary text row on a spot-checked sheet).
    What IS reliable: the OTHER region's own anchor line (its keyword, or
    for the schedule its bare room-entry pattern) is itself always real
    content on the other side of whatever divides the two tables -- so its
    y-position becomes a hard barrier this region's growth may not cross,
    found BEFORE any filtering, independent of (usually much larger than)
    GAP_MAX."""
    is_legend_call = keywords is LEGEND_KEYWORDS
    best = None
    for strip_name, raw_lines in strips_lines:
        barrier_ys = sorted(
            (_line_bbox(l)[1] + _line_bbox(l)[3]) / 2
            for l in raw_lines if _is_other_region_line(_line_text(l), other_keywords, is_legend_call)
        )
        lines = [l for l in raw_lines
                 if not _is_other_region_line(_line_text(l), other_keywords, is_legend_call)
                 and not _overlaps(_line_bbox(l), exclude_bbox)]
        if not lines:
            continue
        seed_idx = None
        anchor = None
        from_keyword = False
        for i, line in enumerate(lines):
            text = _line_text(line)
            norm = _normalize(text)
            if keywords and _matches_any(norm, keywords):
                seed_idx = i
                anchor = text
                from_keyword = True
                break
        if seed_idx is None and require_entry_pattern:
            for i, line in enumerate(lines):
                if LINE_HAS_ENTRY_RE.search(_line_text(line)):
                    seed_idx = i
                    anchor = _line_text(line)
                    break
        if seed_idx is None:
            continue
        seed_line = lines[seed_idx]
        seed_y = (_line_bbox(seed_line)[1] + _line_bbox(seed_line)[3]) / 2
        barrier_above = max((y for y in barrier_ys if y < seed_y), default=None)
        barrier_below = min((y for y in barrier_ys if y > seed_y), default=None)
        if barrier_above is not None or barrier_below is not None:
            lines = [l for l in lines
                     if l is seed_line
                     or ((barrier_above is None or _line_bbox(l)[1] > barrier_above)
                         and (barrier_below is None or _line_bbox(l)[3] < barrier_below))]
            seed_idx = next(i for i, l in enumerate(lines) if l is seed_line)
        # also try to snap to the table's own drawn border (searched
        # outward from the seed, within whatever the barriers above already
        # allow) -- a secondary refinement, since it isn't reliably
        # detectable on every scan (see docstring); falls back to the
        # OCR-grown edge wherever no border is found.
        sx0, sy0, sx1, sy1 = strip_bounds[strip_name]
        sy0 = max(sy0, barrier_above) if barrier_above is not None else sy0
        sy1 = min(sy1, barrier_below) if barrier_below is not None else sy1
        hx0, hy0, hx1, hy1 = _snap_to_border(gray, _line_bbox(lines[seed_idx]), (sx0, sy0, sx1, sy1))
        bbox, used = _grow_box(lines, seed_idx)
        x0, y0, x1, y1 = bbox
        bbox = (
            max(x0, hx0) if hx0 is not None else x0,
            max(y0, hy0) if hy0 is not None else y0,
            min(x1, hx1) if hx1 is not None else x1,
            min(y1, hy1) if hy1 is not None else y1,
        )
        # a keyword hit (e.g. "Экспликация помещений" itself) is strong
        # evidence on its own even with thin OCR yield; a bare require_entry_
        # pattern fallback (no keyword, just numbers-that-look-like-room-
        # entries) needs corroboration -- >=2 absorbed lines actually
        # matching the entry pattern -- or a single stray in-plan room
        # label that leaked into the margin reads as a whole "schedule".
        if not from_keyword:
            n_entries = sum(1 for i in used if LINE_HAS_ENTRY_RE.search(_line_text(lines[i])))
            if n_entries < 2:
                continue
        # prefer the strip where the matched region ends up largest/densest
        # (most absorbed lines) -- the real table, not a stray one-off match
        score = len(used)
        if best is None or score > best[3]:
            best = (bbox, strip_name, anchor, score)
    if best is None:
        return None, None, None
    return best[0], best[1], best[2]


def detect(image_path):
    bgr = cv2.imread(image_path)
    if bgr is None:
        raise SystemExit(f"could not read {image_path}")
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    border = find_page_border(gray)
    guideline_regions = {}
    for side, name_key in (("left", "left_guideline"), ("right", "right_guideline"),
                            ("top", "top_guideline"), ("bottom", "bottom_guideline")):
        pos = border[side]
        if pos is None:
            guideline_regions[name_key] = {"present": False, "bbox_px": None,
                                            "method": "page-border line detection (find_page_border)"}
            continue
        if side in ("left", "right"):
            bbox = [pos - BORDER_LINE_WIDTH, 0, pos + BORDER_LINE_WIDTH, h]
        else:
            bbox = [0, pos - BORDER_LINE_WIDTH, w, pos + BORDER_LINE_WIDTH]
        guideline_regions[name_key] = {
            "present": True,
            "bbox_px": [round(v, 1) for v in bbox],
            "method": "page-border line detection (find_page_border)",
        }

    # the "content frame" -- inside all 4 detected guidelines, falling back
    # to the full image edge on any side with none detected -- bounds every
    # other region below, so e.g. title_block (originally the full page
    # width) doesn't overlap a vertical guideline simply because it spans
    # past it; this also fixes a would-be overlap with no good single-edge
    # resolution (a thin vertical guideline running through the MIDDLE of a
    # wide horizontal title_block can't be excluded by shrinking either
    # edge -- see _resolve_overlaps).
    content_x0 = border["left"] + BORDER_LINE_WIDTH if border["left"] is not None else 0
    content_x1 = border["right"] - BORDER_LINE_WIDTH if border["right"] is not None else w
    content_y0 = border["top"] + BORDER_LINE_WIDTH if border["top"] is not None else 0
    content_y1 = border["bottom"] - BORDER_LINE_WIDTH if border["bottom"] is not None else h

    crop = crop_for(image_path)
    cal = calibrate(gray, crop)
    bx0, by0, bx1, by1 = refine_plan_bbox(cal, *crop[:4], gray.shape)
    bx0, by0, bx1, by1 = _clamp_to_grid_extent((bx0, by0, bx1, by1), cal)
    bx0, by0, bx1, by1 = _clamp_to_excludes((bx0, by0, bx1, by1), crop[4], w, h)
    # never cross the page border itself (see find_page_border) -- confirmed
    # necessary: wall/door detection picked up this border line as a false
    # "wall" on a sheet where building_layout's own calibrated bbox crossed
    # it. The final _resolve_overlaps() pass below also guards this (and
    # catches title_block/legend/schedule doing the same), but building_layout
    # is clamped directly here too, consistent with its other "only ever
    # shrinks" clamps above.
    if border["left"] is not None:
        bx0 = max(bx0, border["left"] + BORDER_LINE_WIDTH)
    if border["right"] is not None:
        bx1 = min(bx1, border["right"] - BORDER_LINE_WIDTH)
    if border["top"] is not None:
        by0 = max(by0, border["top"] + BORDER_LINE_WIDTH)
    if border["bottom"] is not None:
        by1 = min(by1, border["bottom"] - BORDER_LINE_WIDTH)

    # Regions must never overlap: title_block and building_layout share one
    # boundary by construction (title_block is everything above
    # building_layout's own top edge) -- but that boundary is only as good
    # as refine_plan_bbox's calibration-tightened `by0`, which can come back
    # too far UP (i.e. not tight enough) on a sheet where calibration fell
    # back to the raw per-template top_frac instead of truly tightening.
    # When that happens the real printed title text -- located directly via
    # OCR word-matching, independent of calibration -- sits BELOW `by0`,
    # inside what would otherwise be mislabeled "building_layout". Checked
    # before finalizing either box, and used to push the shared boundary
    # down past the real title text whenever that's further down than
    # calibration alone decided.
    name = sheet_io.name_of(image_path)
    title_ru = sheet_io.load_sheet(name).get("title_ru")
    title_text_bbox = find_title_bbox(gray, title_ru) if title_ru else None
    if title_text_bbox and title_text_bbox[3] > by0:
        by0 = min(title_text_bbox[3] + 5, by1 - 1)

    building_layout = {
        "bbox_px": [round(bx0, 1), round(by0, 1), round(bx1, 1), round(by1, 1)],
        "method": "axis-grid calibration + per-template crop (extract_geometry.refine_plan_bbox)",
    }

    title_block = {
        "bbox_px": [round(content_x0, 1), round(content_y0, 1), round(content_x1, 1), round(by0, 1)],
        "method": "content-frame-width band above building_layout's own top edge",
    }
    if title_text_bbox:
        title_block["title_text_bbox_px"] = [round(v, 1) for v in title_text_bbox]

    # candidate OCR strips: margin_strips() outside the calibrated plan bbox,
    # plus any template-specific exclude box (already known non-plan regions
    # by template, e.g. P99's top-left schedule table) -- named for QA/debug.
    strips = [(f"margin_{i}", s) for i, s in enumerate(margin_strips((bx0, by0, bx1, by1), gray.shape))]
    for i, (ex0, ex1, ey0, ey1) in enumerate(crop[4]):
        strips.append((f"exclude_{i}", (int(ex0 * w), int(ey0 * h), int(ex1 * w), int(ey1 * h))))

    strip_bounds = {}
    strips_lines = []
    for name, (sx0, sy0, sx1, sy1) in strips:
        if sx1 - sx0 < 20 or sy1 - sy0 < 20:
            continue
        strip_bounds[name] = (sx0, sy0, sx1, sy1)
        lines = ocr_lines(gray[sy0:sy1, sx0:sx1], x_off=sx0, y_off=sy0)
        strips_lines.append((name, lines))

    legend_bbox, legend_strip, legend_anchor = _find_region(
        strips_lines, LEGEND_KEYWORDS, gray, strip_bounds, other_keywords=SCHEDULE_KEYWORDS)
    legend = {
        "present": legend_bbox is not None,
        "bbox_px": [round(v, 1) for v in legend_bbox] if legend_bbox else None,
        "strip": legend_strip,
        "anchor_text": legend_anchor,
        "method": "ocr keyword match (условные обозначения) + nearby-line growth + border snap",
    }

    schedule_bbox, schedule_strip, schedule_anchor = _find_region(
        strips_lines, SCHEDULE_KEYWORDS, gray, strip_bounds, other_keywords=LEGEND_KEYWORDS,
        exclude_bbox=legend_bbox, require_entry_pattern=True)
    schedule = {
        "present": schedule_bbox is not None,
        "bbox_px": [round(v, 1) for v in schedule_bbox] if schedule_bbox else None,
        "strip": schedule_strip,
        "anchor_text": schedule_anchor,
        "method": "ocr keyword match (экспликация помещений) or bare room-entry "
                  "pattern + nearby-line growth + border snap",
    }

    # fallback for the templates in EXCLUDE_BOX_KIND: OCR failed to confirm
    # ANYTHING in their own known exclude box (see that dict's comment), so
    # fall back to the box itself, template-asserted rather than OCR-found.
    name = os.path.basename(image_path)
    kind = next((k for prefix, k in EXCLUDE_BOX_KIND.items() if name.startswith(prefix)), None)
    if kind and not (legend if kind == "legend" else schedule)["present"] and crop[4]:
        ex0, ex1, ey0, ey1 = crop[4][0]
        fallback_bbox = [round(ex0 * w, 1), round(ey0 * h, 1), round(ex1 * w, 1), round(ey1 * h, 1)]
        fallback = {
            "present": True,
            "bbox_px": fallback_bbox,
            "strip": "exclude_0",
            "anchor_text": None,
            "method": "template crop exclude box (known region by template, see "
                      "detect_regions.EXCLUDE_BOX_KIND) -- OCR could not confirm it directly",
        }
        if kind == "legend":
            legend = fallback
        else:
            schedule = fallback

    regions = {
        **guideline_regions,
        "title_block": title_block,
        "building_layout": building_layout,
        "legend": legend,
        "schedule": schedule,
    }
    _resolve_overlaps(regions)

    return {
        "source": image_path,
        "image_size": {"width": w, "height": h},
        "regions": regions,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image", nargs="?", help="docs/PNN_/<name>.* path")
    ap.add_argument("--batch", action="store_true", help="run over every docs/PNN_/P##_Data##.* sheet")
    args = ap.parse_args()

    if args.batch:
        results = {"ok": [], "failed": []}
        for name in sheet_io.sheet_names():
            image_path = sheet_io.find_doc(name)
            if not image_path:
                results["failed"].append((name, "no source file"))
                continue
            try:
                data = detect(image_path)
            except Exception as e:  # noqa: BLE001
                print(f"FAIL {name}: {e}", file=sys.stderr)
                results["failed"].append((name, str(e)))
                continue
            sheet_io.update_sheet(name, source=data["source"], image_size=data["image_size"],
                                   regions=data["regions"])
            r = data["regions"]
            print(f"{name}: legend={r['legend']['present']} schedule={r['schedule']['present']}",
                  file=sys.stderr)
            results["ok"].append(name)
        print(json.dumps({"ok": len(results["ok"]), "failed": results["failed"]}, indent=1))
    else:
        if not args.image:
            ap.error("image is required unless --batch")
        name = sheet_io.name_of(args.image)
        data = detect(args.image)
        sheet_io.update_sheet(name, source=data["source"], image_size=data["image_size"],
                               regions=data["regions"])
        print(json.dumps(data["regions"], indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
