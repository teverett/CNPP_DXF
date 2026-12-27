#!/usr/bin/env python3
"""
Merge auto-extracted wall/door/window geometry (kb/geometry/<sheet>.json)
into an existing dxf/<file>.dxf reconstruction, as new additive layers
(WALLS-AUTO / DOORS-AUTO / WINDOWS-AUTO) -- the existing GRID/ROOM-LABELS/
etc. layers are left untouched.

Registration: a geometry sheet's OCR-anchored "global" meters
(p1_m_global/p2_m_global in the JSON -- axis_number*6.0 / row-letter-
sequence-index*6.0, see tools/calibrate_axis.py) are only "canonical" in the
sense of using the sheet's own real axis labels; they are NOT already in the
target dxf file's local coordinate frame (every dxf/*.dxf here uses its own
arbitrary offset -- see README "Known elevations"). So for each target dxf:

  1. Read its GRID layer TEXT entities: these are (label, x, y) triples in
     the dxf's own local frame. Split into "column" labels (axis numbers,
     clustered at ~constant y) and "row" labels (letters, clustered at
     ~constant x).
  2. Column (x) registration: match column labels (plain digits) directly
     against the sheet's canonical column values; least-squares fit
     dxf_x = a*global_x_m + b (a should come out close to +-1 m/m).
  3. Row (y) registration: transliterate each dxf row label back to
     Cyrillic (LAT_TO_CYR) and look it up in ROW_LETTER_SEQUENCE; fit
     dxf_y = a*global_y_m + b the same way. Some dxf files (block V here)
     use a synthetic row-naming scheme that won't match any real letter --
     for those, `--y-from-sibling <other.dxf>` reuses a sibling file's
     already-fitted Y affine (valid when both came from the same source
     sheet, which shares one Y datum across the whole sheet width).
  4. Only wall/opening endpoints whose global_x falls within (or just past)
     this dxf's own column-label range are kept -- a sheet typically spans
     two blocks (e.g "Block A, V" side by side) and each dxf should only
     get its own side.
  5. Transformed geometry is written as LWPOLYLINE (walls) / LINE (doors,
     windows) entities on the new layers, and the file is re-saved in place.

This is a first-pass, additive merge -- it does not touch or validate the
existing hand/AI-authored ROOM-LABELS/EQUIPMENT content, and the result
should be spot-checked (e.g. open the dxf and compare WALLS-AUTO against the
existing GRID/ROOM-LABELS for gross misalignment) before being trusted.
"""
import argparse
import json
import sys

import ezdxf

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from calibrate_axis import ROW_LETTER_SEQUENCE
import sheet_io

LAT_TO_CYR = {
    "A": "А", "B": "Б", "V": "В", "G": "Г", "D": "Д", "E": "Е", "ZH": "Ж",
    "Z": "З", "I": "И", "K": "К", "L": "Л", "M": "М", "N": "Н", "O": "О",
    "P": "П", "R": "Р", "S": "С", "T": "Т", "U": "У",
}


def load_geometry(path):
    with open(path) as f:
        return json.load(f)


def grid_labels(dxf_path):
    doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    texts = [(t.dxf.text, float(t.dxf.insert.x), float(t.dxf.insert.y))
             for t in msp.query("TEXT") if t.dxf.layer == "GRID"]
    if not texts:
        return [], []
    # columns cluster at ~constant y (the bottom axis-number row); rows
    # cluster at ~constant x (the side row-letter column).
    from collections import Counter
    y_counts = Counter(round(y, 0) for _, _, y in texts)
    x_counts = Counter(round(x, 0) for _, x, _ in texts)
    col_y = y_counts.most_common(1)[0][0]
    row_x = x_counts.most_common(1)[0][0]
    cols = [(label, x) for label, x, y in texts if round(y, 0) == col_y and label.lstrip("-").isdigit()]
    rows = [(label, y) for label, x, y in texts if round(x, 0) == row_x]
    return cols, rows


def fit_affine(pairs):
    """pairs: [(source_value, target_value), ...] -> (a, b) s.t. target = a*source + b,
    least squares; None if fewer than 2 pairs."""
    if len(pairs) < 2:
        return None
    import numpy as np
    src = np.array([p[0] for p in pairs], dtype=float)
    tgt = np.array([p[1] for p in pairs], dtype=float)
    a, b = np.polyfit(src, tgt, 1)
    return float(a), float(b)


def register_columns(dxf_cols, canonical_values_by_label):
    pairs = []
    for label, x in dxf_cols:
        v = canonical_values_by_label.get(label)
        if v is not None:
            pairs.append((v * 6.0, x))
    return fit_affine(pairs), len(pairs)


def register_rows(dxf_rows):
    pairs = []
    for label, y in dxf_rows:
        cyr = LAT_TO_CYR.get(label.upper())
        if cyr and cyr in ROW_LETTER_SEQUENCE:
            idx = ROW_LETTER_SEQUENCE.index(cyr)
            pairs.append((idx * 6.0, y))
    return fit_affine(pairs), len(pairs)


def column_range_m(dxf_cols, canonical_values_by_label, pad_modules=0.5):
    vals = [canonical_values_by_label[label] for label, _ in dxf_cols if label in canonical_values_by_label]
    if not vals:
        return None
    lo, hi = min(vals) * 6.0, max(vals) * 6.0
    pad = pad_modules * 6.0
    return lo - pad, hi + pad


def build_canonical_lookup(geometry):
    """label -> integer axis-number value, from the sheet's own OCR anchor
    (its x-axis is always digit labels in every sheet seen so far)."""
    anchor = geometry["calibration"]["x"]["anchor"]
    if not anchor.get("anchored"):
        return {}
    return {str(v): v for v in anchor["values"]}


def transform_point(gx, gy, x_fit, y_fit):
    mx = x_fit[0] * gx + x_fit[1] if (x_fit and gx is not None) else None
    my = y_fit[0] * gy + y_fit[1] if (y_fit and gy is not None) else None
    return mx, my


def merge(geometry_path, dxf_path, out_path=None, y_from_sibling=None):
    geometry = load_geometry(geometry_path)
    cal = geometry["calibration"]
    if not (cal.get("x") and cal["x"].get("anchor", {}).get("anchored")):
        return {"ok": False, "reason": "sheet x-axis not OCR-anchored"}

    canonical = build_canonical_lookup(geometry)
    dxf_cols, dxf_rows = grid_labels(dxf_path)
    if not dxf_cols:
        return {"ok": False, "reason": "no GRID column labels in dxf"}

    x_fit, n_x = register_columns(dxf_cols, canonical)
    if x_fit is None:
        return {"ok": False, "reason": f"could not register x axis ({n_x} label matches)"}

    if y_from_sibling is not None:
        y_fit = y_from_sibling
        n_y = -1
    else:
        y_fit, n_y = register_rows(dxf_rows)

    x_range = column_range_m(dxf_cols, canonical)

    def in_range(gx):
        return x_range is None or (x_range[0] <= gx <= x_range[1])

    doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    for name, color in (("WALLS-AUTO", 5), ("DOORS-AUTO", 1), ("WINDOWS-AUTO", 3)):
        if name not in doc.layers:
            doc.layers.add(name, color=color)

    n_walls = n_doors = n_windows = 0
    for w in geometry["walls"]:
        gx1, gy1 = w["p1_m_global"]
        gx2, gy2 = w["p2_m_global"]
        if gx1 is None or gx2 is None or not (in_range(gx1) and in_range(gx2)):
            continue
        x1, y1 = transform_point(gx1, gy1, x_fit, y_fit)
        x2, y2 = transform_point(gx2, gy2, x_fit, y_fit)
        if y1 is None or y2 is None:
            continue
        msp.add_lwpolyline([(x1, y1), (x2, y2)], dxfattribs={"layer": "WALLS-AUTO"})
        n_walls += 1

    for o in geometry["openings"]:
        gx1, gy1 = o["p1_m_global"]
        gx2, gy2 = o["p2_m_global"]
        if gx1 is None or gx2 is None or not (in_range(gx1) and in_range(gx2)):
            continue
        x1, y1 = transform_point(gx1, gy1, x_fit, y_fit)
        x2, y2 = transform_point(gx2, gy2, x_fit, y_fit)
        if y1 is None or y2 is None:
            continue
        layer = "DOORS-AUTO" if o["kind"] == "door" else "WINDOWS-AUTO"
        msp.add_line((x1, y1), (x2, y2), dxfattribs={"layer": layer})
        if o["kind"] == "door":
            n_doors += 1
        else:
            n_windows += 1

    doc.saveas(out_path or dxf_path)
    return {
        "ok": True, "n_walls": n_walls, "n_doors": n_doors, "n_windows": n_windows,
        "x_fit": x_fit, "y_fit": y_fit, "n_x_matches": n_x, "n_y_matches": n_y,
        "x_range_m": x_range,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("name", help="sheet name (e.g. P61_Data04) or a path to a "
                                  "geometry JSON file directly")
    ap.add_argument("dxf_file")
    ap.add_argument("--out")
    ap.add_argument("--y-from", help="another dxf path whose fitted Y affine to reuse")
    args = ap.parse_args()

    geometry_path = args.name if args.name.endswith(".json") else sheet_io.sheet_path(args.name)

    y_sibling = None
    if args.y_from:
        # re-derive the sibling's y_fit quickly (cheap, avoids a stateful cache file)
        _, dxf_rows = grid_labels(args.y_from)
        y_sibling, _ = register_rows(dxf_rows)

    result = merge(geometry_path, args.dxf_file, args.out, y_from_sibling=y_sibling)
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
