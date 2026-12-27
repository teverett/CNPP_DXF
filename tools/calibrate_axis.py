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
import cv2
import numpy as np


MODULE_M = 6.0  # established project convention; see README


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
        band_ranges = list(range(0, int(h * band_frac), step)) + \
                      list(range(int(h * (1 - band_frac)), max(1, h - strip_size), step))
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
            candidates.append((n, origin, m, sorted(xs[inliers]), y0))
    else:
        band_ranges = list(range(0, int(w * band_frac), step)) + \
                      list(range(int(w * (1 - band_frac)), max(1, w - strip_size), step))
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
            candidates.append((n, origin, m, sorted(ys[inliers]), x0))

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


def calibrate(gray, crop):
    """crop: (top_frac, bottom_frac, right_frac, left_frac, excludes) as used
    for plan-region cropping (tools/extract_geometry.py BATCH_CROPS) -- reused
    here as the plan's own extent, to keep margin-tick detection from being
    confused by legend/table circles on the other axis."""
    h, w = gray.shape
    top_frac, bottom_frac, right_frac, left_frac = crop[0], crop[1], crop[2], crop[3]

    cols = find_tick_positions(gray, "cols", left_frac * w, right_frac * w)
    expected_module = cols[2] if cols else None
    rows = find_tick_positions(gray, "rows", top_frac * h, bottom_frac * h,
                                expected_module=expected_module)

    result = {"x": None, "y": None}
    if cols is not None:
        n, origin, module, ticks, band_pos = cols
        result["x"] = {
            "scale_m_per_px": float(MODULE_M / module),
            "origin_px": float(origin),
            "module_px": float(module),
            "n_ticks": int(n),
            "tick_px": [round(float(t), 1) for t in ticks],
        }
    if rows is not None:
        n, origin, module, ticks, band_pos = rows
        result["y"] = {
            "scale_m_per_px": float(MODULE_M / module),
            "origin_px": float(origin),
            "module_px": float(module),
            "n_ticks": int(n),
            "tick_px": [round(float(t), 1) for t in ticks],
        }
    return result


def to_meters(px, py, calibration):
    """Local meter coords: +X follows image left->right, +Y follows
    image bottom->top (flipped from pixel-Y-down to CAD-style Y-up)."""
    cx, cy = calibration.get("x"), calibration.get("y")
    mx = (px - cx["origin_px"]) * cx["scale_m_per_px"] if cx else None
    my = -(py - cy["origin_px"]) * cy["scale_m_per_px"] if cy else None
    return mx, my
