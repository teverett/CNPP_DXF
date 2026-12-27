#!/usr/bin/env python3
"""
Render each PNN_ sheet's extracted kb/sheets/<name>.json knowledge on a
faded copy of its own source image, so it can be visually compared against
the original -- this is the ONLY render step in the pipeline (the former
kb/geometry/overlay/<name>.jpg, drawn directly over the full-resolution
source for pixel-level QA, was removed -- not wanted anymore).

The backdrop is the sheet's own source image, heavily faded to light gray --
NOT blank -- so the render still reads as a floor plan at a glance; the
extracted geometry is drawn on top in saturated color so it's immediately
visible which of the real printed lines were actually captured (colored)
vs missed (only visible in the faint gray backdrop, not retraced in color).
A blank-canvas version was tried first and looked like a scatter of
disconnected line fragments with nothing recognizable as a building --
technically an accurate picture of the raw wall-segment data (real gaps:
see kb/geometry/README.md "recall is incomplete"), but not a usable
comparison tool, which is the actual point of this script.

Draws, from kb/sheets/<name>.json:
  - title (title_en, falling back to title_ru)
  - the structural axis grid (dashed lines at every calibrated tick
    position, labeled with the real axis number/row letter where that axis
    anchored -- tools/calibrate_axis.py)
  - walls (blue), openings (red=door, green=window, orange=unclassified
    opening)
  - stair flights (magenta/orange boxes, see tools/detect_stairs.py)
  - in-plan room-number labels (small text at each OCR'd position), green
    if matched to a "rooms" schedule entry, red if not
  - the sheet's own 4 regions (tools/detect_regions.py's "regions" key),
    as labeled boxes drawn last/on top: title_block (amber),
    building_layout (gray), legend (magenta), schedule (yellow) -- skipped
    per-region where that region's own "bbox_px" is null/"present" is false

Only covers docs/PNN_/ sheets (the real floor-plan sheet sets); other
docs/ files (site maps, photos, screenshots) have no comparable structured
geometry to render.

Usage:
  python3 tools/render_kb.py docs/PNN_/P41_Data13-2.jpg
  python3 tools/render_kb.py --batch
"""
import argparse
import json
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extract_geometry import draw_geometry  # noqa: E402
from calibrate_axis import ROW_LETTER_SEQUENCE  # noqa: E402
import sheet_io  # noqa: E402

GRID_COLOR = (180, 120, 0)  # dark cyan-blue, distinct from walls(blue)/doors(red)/etc.

STAIR_COLORS = {"tread-pattern-only": (0, 140, 255), "matched-unconfirmed-room": (180, 0, 180),
                "matched-labeled-room": (255, 0, 255)}

# tools/detect_regions.py's regions -- drawn last so their outlines sit on
# top of everything else, in colors distinct from walls(blue)/doors(red)/
# windows(green)/stairs(magenta-orange) above.
REGION_COLORS = {
    "title_block": (0, 215, 255),       # amber
    "building_layout": (160, 160, 160), # gray (usually near the whole canvas)
    "legend": (255, 0, 255),            # magenta
    "schedule": (0, 255, 255),          # yellow
    "left_guideline": (0, 128, 255),    # orange
    "right_guideline": (255, 128, 0),   # azure
    "top_guideline": (128, 220, 128),   # light green
    "bottom_guideline": (160, 0, 160),  # purple
}


def _wrap_text(text, max_width, font, scale, thickness):
    words = text.split()
    lines, cur = [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        (tw, _), _ = cv2.getTextSize(trial, font, scale, thickness)
        if tw > max_width and cur:
            lines.append(cur)
            cur = w
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


FADE_TOWARD_WHITE = 0.80  # 0 = original image, 1 = blank white


def _faded_backdrop(source_path, h, w):
    bgr = cv2.imread(source_path) if source_path and os.path.exists(source_path) else None
    if bgr is None:
        return np.full((h, w, 3), 255, np.uint8)
    if bgr.shape[:2] != (h, w):
        bgr = cv2.resize(bgr, (w, h))
    gray = cv2.cvtColor(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    white = np.full_like(gray, 255)
    return cv2.addWeighted(gray, 1 - FADE_TOWARD_WHITE, white, FADE_TOWARD_WHITE, 0).astype(np.uint8)


def _dashed_line(canvas, p1, p2, color, thickness=1, dash=6, gap=6):
    x1, y1 = p1
    x2, y2 = p2
    length = max(abs(x2 - x1), abs(y2 - y1))
    if length == 0:
        return
    steps = int(length // (dash + gap)) + 1
    for i in range(steps):
        t0 = i * (dash + gap)
        t1 = min(t0 + dash, length)
        if t0 >= length:
            break
        fx0, fy0 = x1 + (x2 - x1) * t0 / length, y1 + (y2 - y1) * t0 / length
        fx1, fy1 = x1 + (x2 - x1) * t1 / length, y1 + (y2 - y1) * t1 / length
        cv2.line(canvas, (int(fx0), int(fy0)), (int(fx1), int(fy1)), color, thickness, cv2.LINE_AA)


def _axis_value(axis_cal, i):
    """The real printed value at tick index `i` from calibration's own
    OCR-anchored values (a column's is the axis NUMBER directly; a row's is
    an index into ROW_LETTER_SEQUENCE, converted by the caller) -- `None`
    if this axis never anchored (see kb/sheets/README.md's "Known
    limitations")."""
    anchor = (axis_cal or {}).get("anchor") or {}
    return anchor["values"][i] if anchor.get("anchored") else None


def _draw_grid(canvas, cal, h, w):
    """Draws the sheet's own structural axis grid (tools/calibrate_axis.py's
    detected tick positions) as full-span dashed lines, each labeled with
    its real printed axis number/letter when that axis anchored (OCR'd) --
    just the tick position (no label) otherwise, since the line's position
    is still useful even when we don't know what it's actually called."""
    cx, cy = (cal or {}).get("x"), (cal or {}).get("y")
    if cx and cx.get("tick_px"):
        for i, x in enumerate(cx["tick_px"]):
            x = int(round(x))
            _dashed_line(canvas, (x, 0), (x, h), GRID_COLOR, 1)
            v = _axis_value(cx, i)
            if v is not None:
                cv2.putText(canvas, str(v), (x + 3, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.4,
                            GRID_COLOR, 1, cv2.LINE_AA)
    if cy and cy.get("tick_px"):
        for i, y in enumerate(cy["tick_px"]):
            y = int(round(y))
            _dashed_line(canvas, (0, y), (w, y), GRID_COLOR, 1)
            v = _axis_value(cy, i)
            if v is not None:
                letter = ROW_LETTER_SEQUENCE[v] if 0 <= v < len(ROW_LETTER_SEQUENCE) else str(v)
                cv2.putText(canvas, letter, (3, y - 3), cv2.FONT_HERSHEY_SIMPLEX, 0.4,
                            GRID_COLOR, 1, cv2.LINE_AA)


def render(sheet, root):
    h, w = sheet["image_size"]["height"], sheet["image_size"]["width"]
    source_path = os.path.join(root, sheet["source"]) if sheet.get("source") else None
    canvas = _faded_backdrop(source_path, h, w)

    title = sheet.get("title_en") or sheet.get("title_ru")
    if title:
        font = cv2.FONT_HERSHEY_SIMPLEX
        lines = _wrap_text(title, w - 20, font, 0.7, 2)[:2]
        cv2.rectangle(canvas, (0, 0), (w, 10 + 28 * len(lines)), (255, 255, 255), -1)
        y = 28
        for line in lines:
            cv2.putText(canvas, line, (10, y), font, 0.7, (0, 0, 0), 2, cv2.LINE_AA)
            y += 28

    _draw_grid(canvas, sheet.get("calibration"), h, w)

    canvas = draw_geometry(canvas, sheet.get("walls") or [], sheet.get("openings") or [])

    for fl in sheet.get("stairs") or []:
        x0, y0, x1, y1 = [int(v) for v in fl["bbox_px"]]
        color = STAIR_COLORS.get(fl.get("confidence"), (0, 140, 255))
        cv2.rectangle(canvas, (x0, y0), (x1, y1), color, 2)
        label = fl.get("room_number") or f"stair x{fl.get('tread_count', '?')}"
        cv2.putText(canvas, label, (x0, max(12, y0 - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA)

    schedule_by_number = {r["number"] for r in (sheet.get("rooms") or [])}
    for rl in sheet.get("room_labels") or []:
        px, py = rl["p_px"]
        matched = bool(rl.get("schedule_match")) and rl["schedule_match"] in schedule_by_number
        color = (0, 130, 0) if matched else (0, 0, 200)
        cv2.circle(canvas, (int(px), int(py)), 2, color, -1)
        cv2.putText(canvas, rl["number"], (int(px) + 3, int(py) - 3),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.32, color, 1, cv2.LINE_AA)

    for region_name, region in (sheet.get("regions") or {}).items():
        if region.get("bbox_px") is None or region.get("present") is False:
            continue
        x0, y0, x1, y1 = [int(v) for v in region["bbox_px"]]
        color = REGION_COLORS.get(region_name, (0, 0, 0))
        cv2.rectangle(canvas, (x0, y0), (x1, y1), color, 2)
        cv2.putText(canvas, region_name, (x0 + 4, max(14, y0 + 16)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 2, cv2.LINE_AA)

    return canvas


def process(name, out_path, root):
    sheet = sheet_io.load_sheet(name)
    canvas = render(sheet, root)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    cv2.imwrite(out_path, canvas)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image", nargs="?", help="docs/PNN_/<name>.* path")
    ap.add_argument("--out", help="defaults to render/<name>.jpg")
    ap.add_argument("--batch", action="store_true", help="run over every docs/PNN_/P##_Data##.* sheet")
    args = ap.parse_args()

    root = sheet_io.ROOT

    if args.batch:
        n_ok = n_fail = 0
        for name in sheet_io.sheet_names():
            out_path = os.path.join(root, "render", name + ".jpg")
            try:
                process(name, out_path, root)
            except Exception as e:  # noqa: BLE001
                print(f"FAIL {name}: {e}", file=sys.stderr)
                n_fail += 1
                continue
            print(f"{name}: rendered", file=sys.stderr)
            n_ok += 1
        print(json.dumps({"ok": n_ok, "failed": n_fail}))
    else:
        if not args.image:
            ap.error("image is required unless --batch")
        name = sheet_io.name_of(args.image)
        out_path = args.out or os.path.join(root, "render", name + ".jpg")
        process(name, out_path, root)
        print(f"{out_path}: rendered", file=sys.stderr)


if __name__ == "__main__":
    main()
