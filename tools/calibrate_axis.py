#!/usr/bin/env python3
"""
Calibrate a floor-plan sheet's pixel coordinates to meters using its axis
grid: the small circled numbers/letters along the sheet margins that mark
the building's structural column grid (e.g. "41","40",...,"24" along the
bottom, "T","C","P",... along the side). These are spaced one grid module
apart; the established convention in this repo's dxf/ reconstructions is a
uniform 6.0 m module (see README "Known elevations"), so finding the
module's PIXEL spacing gives a meters-per-pixel scale.

Method, per axis (independently for the horizontal/column grid and the
vertical/row grid):
  1. Auto-search for the margin band holding the tick circles: slide a strip
     across the top+bottom margin (for the column grid) or left+right margin
     (for the row grid), running a Hough circle transform on each strip,
     restricted in the other coordinate to the sheet's own plan-area extent
     (its BATCH_CROPS, so legend/table circles -- which are NOT uniformly
     spaced on the real-world 6 m module -- don't compete for the band).
  2. For the strip with the most circle detections, de-duplicate
     near-identical detections, then fit an arithmetic progression
     (origin + k*module) to the tick positions via a small RANSAC-style
     search: estimate the module from the mode of consecutive gaps, then
     pick the origin (one of the detected points) maximizing the count of
     other points landing close to origin + k*module for integer k.
  3. Accept the calibration only if enough inliers were found (>=6); this
     threshold is what "confidence" in the output is based on.

Output is a local, per-sheet, per-axis affine map: meters = (pixel - origin_px) * scale.
Not a shared absolute coordinate system across sheets/blocks (neither is
this repo's existing dxf/ output -- each file there uses its own local
offset too); only the 6.0 m module and relative spacing are meaningful.
"""
import math
import re
from collections import Counter

import cv2
import numpy as np
import pytesseract

MODULE_M = 6.0  # established project convention; see README

# Standard Russian/Soviet architectural axis-row lettering: sequential
# letters skipping the ones conventionally dropped because they're easily
# confused with digits or other letters (mirrors the Latin-alphabet
# surveying convention of skipping I/O/Q). Observed directly in this sheet
# set's row sequences (..., Е,Ж,И,К,Л,М,Н,П,Р,С,Т,У, ... -- skips Ё,З,Й,О).
ROW_LETTER_SEQUENCE = "АБВГДЕЖИКЛМНПРСТУФХЦЧШЩЭЮЯ"


def _dedupe(coords, min_sep):
    coords = sorted(coords)
    out = [coords[0]]
    for v in coords[1:]:
        if v - out[-1] > min_sep:
            out.append(v)
    return np.array(out, dtype=float)


def _estimate_module(coords, lo=35, hi=180):
    gaps = np.diff(coords)
    gaps = gaps[(gaps >= lo) & (gaps <= hi)]
    if len(gaps) < 3:
        return None
    bins = np.round(gaps / 3).astype(int)
    vals, counts = np.unique(bins, return_counts=True)
    mode_bin = vals[np.argmax(counts)] * 3
    near = gaps[np.abs(gaps - mode_bin) < 6]
    return float(np.median(near)) if len(near) else float(mode_bin)


def _fit_progression(coords, module, tol_frac=0.15):
    best = None
    for origin in coords:
        k = np.round((coords - origin) / module)
        resid = np.abs((coords - origin) - k * module)
        inliers = resid < tol_frac * module
        n = int(inliers.sum())
        if best is None or n > best[0]:
            best = (n, origin, inliers)
    return best


def _band_starts(total, band_frac, strip_size, step):
    """Start positions for the "near 0" and "near `total`" margin bands,
    clamped so the range is never empty/inverted on a short/small image
    (e.g. total < strip_size/band_frac, as happens on the lower-resolution
    sheets) -- always includes at least one band touching each edge."""
    last = max(0, total - strip_size)
    near_zero = list(range(0, min(int(total * band_frac), last) + 1, step)) or [0]
    near_end_start = max(0, min(int(total * (1 - band_frac)), last))
    near_end = list(range(near_end_start, last + 1, step)) or [last]
    return sorted(set(near_zero + near_end))


def find_tick_positions(gray, orientation, plan_lo, plan_hi, expected_module=None,
                         band_frac=0.32, step=12, strip_size=75):
    """orientation 'cols': scan horizontal strips near top/bottom margin,
    return x positions of detected ticks (restricted to x in [plan_lo,plan_hi]).
    orientation 'rows': scan vertical strips near left/right margin, return y
    positions (restricted to y in [plan_lo,plan_hi]).

    `expected_module`, when given (from the other axis -- these plots are
    orthographic/undistorted, so the module should be ~isotropic), is used to
    prefer a candidate band whose fitted module agrees with it, over one that
    merely has more raw inlier hits (a dense, very regular but WRONG pattern
    -- e.g. room-schedule table row dividers -- can out-count the real,
    sparser axis-tick row otherwise)."""
    h, w = gray.shape
    candidates = []  # (n_inliers, origin, module, tick_coords, band_pos)
    if orientation == "cols":
        band_ranges = _band_starts(h, band_frac, strip_size, step)
        for y0 in band_ranges:
            y1 = y0 + strip_size
            strip = gray[y0:y1, int(plan_lo):int(plan_hi)]
            circles = _hough(strip)
            if circles is None:
                continue
            xs = circles[:, 0] + plan_lo
            xs = _dedupe(xs, 15)
            if len(xs) < 6:
                continue
            m = _estimate_module(xs)
            if m is None:
                continue
            n, origin, inliers = _fit_progression(xs, m)
            if n < 6:
                continue
            candidates.append((n, origin, m, sorted(xs[inliers]), y0 + strip_size / 2))
    else:
        band_ranges = _band_starts(w, band_frac, strip_size, step)
        for x0 in band_ranges:
            x1 = x0 + strip_size
            strip = gray[int(plan_lo):int(plan_hi), x0:x1]
            circles = _hough(strip)
            if circles is None:
                continue
            ys = circles[:, 1] + plan_lo
            ys = _dedupe(ys, 15)
            if len(ys) < 6:
                continue
            m = _estimate_module(ys)
            if m is None:
                continue
            n, origin, inliers = _fit_progression(ys, m)
            if n < 6:
                continue
            candidates.append((n, origin, m, sorted(ys[inliers]), x0 + strip_size / 2))

    if not candidates:
        return None
    if expected_module:
        agreeing = [c for c in candidates if abs(c[2] - expected_module) < 0.25 * expected_module]
        if agreeing:
            agreeing.sort(key=lambda c: -c[0])
            return agreeing[0]
    candidates.sort(key=lambda c: -c[0])
    return candidates[0]


def _hough(strip_gray, param2=15, min_r=9, max_r=24):
    if strip_gray.shape[0] < 5 or strip_gray.shape[1] < 5:
        return None
    strip = cv2.medianBlur(strip_gray, 3)
    circles = cv2.HoughCircles(
        strip, cv2.HOUGH_GRADIENT, dp=1.2, minDist=30,
        param1=60, param2=param2, minRadius=min_r, maxRadius=max_r,
    )
    return None if circles is None else circles[0]


def _crop_patch(gray, cx, cy, pad=18, upscale=6):
    h, w = gray.shape
    x0, x1 = max(0, int(cx - pad)), min(w, int(cx + pad))
    y0, y1 = max(0, int(cy - pad)), min(h, int(cy + pad))
    if x1 - x0 < 6 or y1 - y0 < 6:
        return None
    patch = gray[y0:y1, x0:x1]
    return cv2.resize(patch, (patch.shape[1] * upscale, patch.shape[0] * upscale),
                       interpolation=cv2.INTER_CUBIC)


def _ocr_digit_tick(patch):
    """Read a 2-digit axis number out of a small circled-number patch. Only
    accepts a clean 2-digit parse (partial/garbled OCR tends to yield 1 or
    3+ digits) -- the caller's voting step tolerates the rest being None."""
    for psm in (11, 6):
        txt = pytesseract.image_to_string(
            patch, config=f"--psm {psm} -c tessedit_char_whitelist=0123456789")
        digits = re.sub(r"\D", "", txt)
        if len(digits) == 2:
            return int(digits)
    return None


def _ocr_letter_tick(patch):
    """Read a single Cyrillic row-axis letter out of a small circled-letter
    patch; returns its index in ROW_LETTER_SEQUENCE, or None."""
    txt = pytesseract.image_to_string(
        patch, lang="rus", config=f"--psm 10 -c tessedit_char_whitelist={ROW_LETTER_SEQUENCE}")
    letters = [ch for ch in txt.strip() if ch in ROW_LETTER_SEQUENCE]
    if not letters:
        return None
    return ROW_LETTER_SEQUENCE.index(letters[0])


def _vote_anchor(parsed, min_votes=3):
    """parsed: [(tick_index, parsed_value), ...], where parsed_value is
    expected to equal A + sign*tick_index for the sheet's true (sign, A).
    Finds the (sign, A) hypothesis with the most agreeing ticks -- robust to
    a high per-tick OCR error rate, since bad reads scatter across many
    different (sign, A) guesses while correct ones cluster on the true one."""
    votes = Counter()
    for sign in (1, -1):
        for idx, val in parsed:
            votes[(sign, val - sign * idx)] += 1
    if not votes:
        return None
    (sign, origin_value), n = votes.most_common(1)[0]
    if n < min_votes:
        return None
    return sign, origin_value, n


def _refine_tick_center(gray, x_est, y_est, x_win, y_win):
    """The band-level center estimate is often off by 10-20px from a given
    tick's actual circle center; re-find it precisely with a local Hough
    search in a small window, or OCR fails on a badly-off-center crop."""
    h, w = gray.shape
    x0, x1 = max(0, int(x_est - x_win)), min(w, int(x_est + x_win))
    y0, y1 = max(0, int(y_est - y_win)), min(h, int(y_est + y_win))
    strip = gray[y0:y1, x0:x1]
    if strip.shape[0] < 10 or strip.shape[1] < 10:
        return x_est, y_est
    circles = _hough(strip, param2=13)
    if circles is None:
        return x_est, y_est
    # pick the detection closest to the band estimate
    best = min(circles, key=lambda c: abs((c[0] + x0) - x_est) + abs((c[1] + y0) - y_est))
    return float(best[0] + x0), float(best[1] + y0)


def _anchor_axis(gray, tick_px, other_center, kind, origin_px, module_px):
    """kind: 'col' (digit labels) or 'row' (Cyrillic letter labels). Returns
    {"anchored": True, "sign":, "origin_value":, "n_votes":, "values": [...]}
    (one canonical value per tick) or {"anchored": False}.

    Each tick's axis-grid step count is its TRUE module index -- how many
    whole `module_px` steps it sits from `origin_px` (the pixel `_fit_
    progression` picked as k=0) -- not its position in `tick_px`. `tick_px`
    is only the ticks that survived Hough detection AND the RANSAC inlier
    check; a missed/rejected tick anywhere in the sequence (common -- e.g.
    a faint or partly-obscured circle) leaves a gap, after which list
    position and true module index permanently diverge. The old code used
    `enumerate(tick_px)` as the step count directly: with a gap, it voted a
    self-consistent but wrong (sign, origin_value) hypothesis -- confirmed
    on real sheets, where list position disagreed with the pixel-derived
    true index for up to 100% of a sheet's own ticks -- silently anchoring
    every downstream canonical coordinate on that axis off by whole
    multiples of the 6m module."""
    parsed = []
    for p in tick_px:
        if kind == "col":
            cx, cy = _refine_tick_center(gray, p, other_center, 25, 40)
        else:
            cx, cy = _refine_tick_center(gray, other_center, p, 40, 25)
        patch = _crop_patch(gray, cx, cy)
        if patch is None:
            continue
        val = _ocr_digit_tick(patch) if kind == "col" else _ocr_letter_tick(patch)
        if val is not None:
            k = round((p - origin_px) / module_px)
            parsed.append((k, val))
    vote = _vote_anchor(parsed)
    if vote is None:
        return {"anchored": False, "n_ocr_parsed": len(parsed)}
    sign, origin_value, n_votes = vote
    values = [origin_value + sign * round((p - origin_px) / module_px) for p in tick_px]
    return {"anchored": True, "sign": sign, "origin_value": origin_value,
            "n_votes": n_votes, "n_ocr_parsed": len(parsed), "values": values}


def calibrate(gray, crop):
    """crop: (top_frac, bottom_frac, right_frac, left_frac, excludes) as used
    for plan-region cropping (tools/extract_geometry.py BATCH_CROPS) -- reused
    here as the plan's own extent, to keep margin-tick detection from being
    confused by legend/table circles on the other axis."""
    h, w = gray.shape
    top_frac, bottom_frac, right_frac, left_frac = crop[0], crop[1], crop[2], crop[3]

    # column-axis ticks sit right at the top/bottom sheet edge in every
    # template seen so far, so a tight margin band avoids locking onto an
    # unrelated but also-very-regular pattern deeper inside the plan (e.g.
    # a reactor-hall storage-rack/fuel-channel grid); row-axis ticks can sit
    # well inside the plan's right edge (just before the schedule table), so
    # that search needs a wider band.
    cols = find_tick_positions(gray, "cols", left_frac * w, right_frac * w, band_frac=0.14)
    expected_module = cols[2] if cols else None
    rows = find_tick_positions(gray, "rows", top_frac * h, bottom_frac * h,
                                expected_module=expected_module, band_frac=0.32)

    result = {"x": None, "y": None}
    if cols is not None:
        n, origin, module, ticks, other_center = cols
        anchor = _anchor_axis(gray, ticks, other_center, "col", origin, module)
        result["x"] = {
            "scale_m_per_px": float(MODULE_M / module),
            "origin_px": float(origin),
            "module_px": float(module),
            "n_ticks": int(n),
            "tick_px": [round(float(t), 1) for t in ticks],
            "band_center": float(other_center),
            "anchor": anchor,
        }
    if rows is not None:
        n, origin, module, ticks, other_center = rows
        anchor = _anchor_axis(gray, ticks, other_center, "row", origin, module)
        result["y"] = {
            "scale_m_per_px": float(MODULE_M / module),
            "origin_px": float(origin),
            "module_px": float(module),
            "n_ticks": int(n),
            "tick_px": [round(float(t), 1) for t in ticks],
            "band_center": float(other_center),
            "anchor": anchor,
        }
    return result


def to_meters(px, py, calibration):
    """Local meter coords: +X follows image left->right, +Y follows
    image bottom->top (flipped from pixel-Y-down to CAD-style Y-up)."""
    cx, cy = calibration.get("x"), calibration.get("y")
    mx = (px - cx["origin_px"]) * cx["scale_m_per_px"] if cx else None
    my = -(py - cy["origin_px"]) * cy["scale_m_per_px"] if cy else None
    return mx, my


def _canonical_value(p, axis_cal):
    """axis label value (axis number, or row-letter sequence index) at pixel
    position p, extrapolated from the anchor's origin_value/sign.

    Anchored relative to `origin_px` (the pixel `_fit_progression` itself
    picked as module-index 0), not `tick_px[0]` -- the first entry of the
    detected-tick list is only the true index-0 tick when every tick up to
    it was actually detected; a missed leading tick (not rare -- see
    `_anchor_axis`) otherwise makes tick_px[0] some other, nonzero true
    index, silently offsetting every canonical value on the axis."""
    anchor = axis_cal.get("anchor")
    if not anchor or not anchor.get("anchored"):
        return None
    return anchor["origin_value"] + anchor["sign"] * (p - axis_cal["origin_px"]) / axis_cal["module_px"]


def grid_ref(px, py, calibration):
    """Which structural grid line(s) a pixel position sits between, on each
    axis -- e.g. {"x": "37-38", "y": "Е-Ж"} for a point between column axes
    37/38 and row axes Е/Ж, or a single label (e.g. "38") when it lands
    exactly on one. `None` per axis where that axis isn't OCR-anchored.

    Reuses `_canonical_value`'s continuous (fractional) axis-label value --
    e.g. 37.4 -- rather than re-deriving a bracket from `tick_px`/`values`
    directly: the continuous value already extrapolates correctly past the
    detected tick range and already has `sign`/`origin_value` baked in, so
    its own floor/ceil in VALUE space is the bracket, independent of
    whether the axis numbers increase or decrease left-to-right/top-to-
    bottom on this particular sheet."""
    cx, cy = calibration.get("x"), calibration.get("y")

    def col_label(v):
        if v is None:
            return None
        lo, hi = math.floor(v), math.ceil(v)
        return str(lo) if lo == hi else f"{lo}-{hi}"

    def row_label(v):
        if v is None:
            return None
        lo, hi = math.floor(v), math.ceil(v)

        def letter(i):
            return ROW_LETTER_SEQUENCE[i] if 0 <= i < len(ROW_LETTER_SEQUENCE) else "?"
        return letter(lo) if lo == hi else f"{letter(lo)}-{letter(hi)}"

    vx = _canonical_value(px, cx) if cx else None
    vy = _canonical_value(py, cy) if cy else None
    return {"x": col_label(vx), "y": row_label(vy)}


def to_canonical_meters(px, py, calibration):
    """Global/shared meter coords, anchored to the sheet's own axis-grid
    labels (axis number * 6.0 m for x, row-letter sequence index * 6.0 m for
    y) rather than an arbitrary per-sheet origin -- so this frame IS directly
    comparable/mergeable across different sheets of the same building axis
    grid, unlike to_meters()'s local frame. None where OCR anchoring failed."""
    cx, cy = calibration.get("x"), calibration.get("y")
    vx = _canonical_value(px, cx) if cx else None
    vy = _canonical_value(py, cy) if cy else None
    mx = vx * MODULE_M if vx is not None else None
    my = vy * MODULE_M if vy is not None else None
    return mx, my
