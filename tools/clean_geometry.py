#!/usr/bin/env python3
"""
Clean up one sheet's extracted wall/opening geometry
(tools/extract_geometry.py's raw "walls"/"openings") before rendering:
straighten jagged wall endpoints, bridge spurious gaps between wall pieces
that should be one continuous run, and close any gap between a wall and
its adjoining door/window.

Root causes fixed (confirmed on a spot-checked sheet, P01_Data01: 59 of 201
walls had off-axis endpoints, and several collinear wall pairs had an
unexplained ~10-20px gap with no opening recorded in it):

  1. "Crooked/jagged" walls -- a wall's own `angle_deg` bucket (0/45/90/135)
     is Hough-bucketing metadata, but its reported p1/p2 pixel endpoints are
     whichever raw detected points ended up farthest apart along the run,
     never snapped to a single consistent perpendicular coordinate -- so
     two walls on "the same" physical line can differ by 1-3px, reading as
     a slightly crooked/jagged line once rendered. Fixed by re-snapping
     every wall's perpendicular coordinate to its own collinear group's
     shared average.
  2. "Discontinuous" walls -- tools/extract_geometry.py's own
     classify_openings() correctly discards a candidate "opening" that
     turns out to be full wall thickness all the way across (a Hough-
     fragmentation artifact, not a real door/window) -- but the wall LIST
     itself was already split into two pieces at that gap by
     group_and_merge(), and nothing re-joins them afterward. Fixed by
     re-merging any two collinear, same-bucket wall pieces whose gap (at
     most OPENING_GAP_MAX, same bound extract_geometry.py itself uses to
     tell "a gap" from "the wall just ends here") has no real surviving
     opening inside it.
  3. Wall/opening gaps -- after the above, snaps each surviving door/
     window's own endpoints to exactly touch its two neighboring (now-
     straightened) wall endpoints, so there's never a rendering gap
     between a wall and an adjoining opening.

Meter coordinates (p1_m/p2_m/p1_m_global/p2_m_global) are recomputed from
the sheet's own calibration for every wall/opening touched, same as
tools/extract_geometry.py's own _add_meter_coords.

Exterior walls (any collinear wall group running within EXTERIOR_EDGE_TOL
of the sheet's own wall-derived exterior bbox edge, see _wall_derived_bbox())
get a much more aggressive gap bridge than interior walls: ANY gap with no
real opening in it is bridged, regardless of size -- a real building's
outer envelope can't have an unexplained hole in it, so an apparent large
gap there is a missed wall detection, not a genuine opening of that size.
Interior walls keep the smaller GAP_BRIDGE_MAX bound (a big gap there
really can just be where the wall ends, e.g. opening into a hallway).

Every wall also gets `"exterior"` (true/false). Exterior walls additionally
get `"exterior_edge"` (which exterior-bbox edge it belongs to: "left"/
"right"/"top"/"bottom") and `"outward_normal_px"` (a unit vector in pixel
space pointing from the building's interior straight out through that
wall, e.g. [-1, 0] for a wall on the left edge) -- i.e. which side of THIS
wall is outside vs. inside, deliberately scoped to exterior walls only: an
interior (partition) wall has no "outside" at all, both its sides are
inside the building, and telling which ROOM is on each side would need
closed room polygons this pipeline doesn't have (flood-fill was tried and
abandoned for exactly this, see kb/rooms/README.md's history -- wall
detection recall isn't gap-free enough for it to work).

Usage:
  python3 tools/clean_geometry.py docs/PNN_/P21_Data08.jpg
  python3 tools/clean_geometry.py --batch
"""
import argparse
import math
import sys

import sheet_io
from calibrate_axis import to_meters, to_canonical_meters  # noqa: E402

ANGLE_BUCKETS = (0, 45, 90, 135)
COLLINEAR_PERP_TOL = 4    # px, same physical wall line
GAP_BRIDGE_MAX = 55       # px, extract_geometry.OPENING_GAP_MAX -- a bigger
                          # gap means the wall really does just end there
OPENING_SNAP_MAX = 15     # px, how close an opening endpoint must already
                          # be to a wall endpoint to snap to it
PAIR_THICKNESS_MIN = 3    # px, closer than this and it's the same line, not
                          # two parallel faces of one wall
PAIR_THICKNESS_MAX = 40   # px, farther than this and they're two unrelated
                          # walls (e.g. a corridor's opposite walls), not
                          # one wall's two drawn faces
PAIR_SPAN_OVERLAP_FRAC = 0.4  # the two faces' overall along-extents must
                          # overlap by at least this fraction of the
                          # shorter one's own length to count as a pair
EXTERIOR_EDGE_TOL = 20    # px, how close to the wall-derived exterior bbox edge
                          # a wall group has to sit to count as "exterior"
EXTERIOR_GAP_BRIDGE_MAX = 200  # exterior walls: bridge a much bigger unprotected
                          # gap than interior walls get (GAP_BRIDGE_MAX) --
                          # a real building's outer envelope essentially
                          # never has an unexplained hole, so a sizeable gap
                          # there is almost always a missed detection, not a
                          # genuine opening. NOT unbounded, though: confirmed
                          # necessary -- an unbounded bridge merged two
                          # unrelated noise fragments ~250px apart near a
                          # sheet's bottom edge into one fake wall. This cap
                          # (~2-3 structural grid bays) still comfortably
                          # covers a real missed wall/door section.


def _rotate(x, y, bucket):
    theta = -math.radians(bucket)
    c, s = math.cos(theta), math.sin(theta)
    return x * c - y * s, x * s + y * c


def _perp_along(x, y, bucket):
    """Matches tools/extract_geometry.py's own group_and_merge() convention
    exactly (perp = the SECOND component of _rotate(x, y, bucket), along =
    the first) -- same rotation, so a wall's/opening's own group_and_merge-
    assigned perpendicular offset and this one agree."""
    rx, ry = _rotate(x, y, bucket)
    return ry, rx  # (perp, along)


def _unrotate(perp, along, bucket):
    """Inverse of _perp_along: (along, perp) is (rx, ry) = _rotate(x, y,
    bucket); recovering (x, y) is the same rotation run backward, i.e.
    _rotate(..., -bucket) applied to (rx, ry)."""
    return _rotate(along, perp, -bucket)


def _group_collinear(items, bucket):
    """items: list of (perp, along_lo, along_hi, orig_index). Returns list
    of (group_perp, [orig_index, ...]) -- same clustering approach as
    tools/extract_geometry.py's group_and_merge (sort by perp, chain
    adjacent-within-tolerance)."""
    order = sorted(range(len(items)), key=lambda i: items[i][0])
    groups = []
    cur = [order[0]] if order else []
    for a in range(1, len(order)):
        i, j = order[a - 1], order[a]
        if items[j][0] - items[i][0] <= COLLINEAR_PERP_TOL:
            cur.append(order[a])
        else:
            groups.append(cur)
            cur = [order[a]]
    if cur:
        groups.append(cur)
    return groups


# which exterior-bbox edge a wall sits near -> the unit vector
# pointing from the building's interior OUT through that edge (pixel
# space: +x right, +y down, same convention as every p1/p2 here).
OUTWARD_NORMAL = {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}


def _nearest_building_edge(x, y, building_bbox):
    """Which of the wall-derived exterior bbox's own 4 edges (x0/x1/y0/y1) sits
    closest to real point (x, y), and how far -- using real (x, y), not the
    rotated perp/along values directly (whose sign/axis mapping depends on
    the wall's own angle bucket and is easy to get backwards; comparing
    real coordinates against a real bbox sidesteps that entirely). Returns
    (None, inf) when there's no exterior bbox to compare against."""
    if building_bbox is None:
        return None, float("inf")
    bx0, by0, bx1, by1 = building_bbox
    candidates = [("left", abs(x - bx0)), ("right", abs(x - bx1)),
                  ("top", abs(y - by0)), ("bottom", abs(y - by1))]
    return min(candidates, key=lambda c: c[1])


def _exterior_edge(items, group, b, building_bbox):
    """The exterior-bbox edge name this wall group counts as "exterior"
    for (within EXTERIOR_EDGE_TOL of it), or None if it's an interior wall
    (or there's no exterior bbox to compare against)."""
    group_perp = sum(items[gi][0] for gi in group) / len(group)
    los = [items[gi][1] for gi in group]
    his = [items[gi][2] for gi in group]
    mid_along = (min(los) + max(his)) / 2
    x, y = _unrotate(group_perp, mid_along, b)
    edge, dist = _nearest_building_edge(x, y, building_bbox)
    return edge if dist <= EXTERIOR_EDGE_TOL else None


def _span_overlap_frac(items, ga, gb):
    """How much of the shorter group's own along-extent overlaps the
    other's, as a fraction -- used to tell "these two parallel lines run
    alongside each other" (one wall's two drawn faces) from "these two
    parallel lines just happen to share a perpendicular offset by
    coincidence" (unrelated walls elsewhere on the sheet)."""
    a_lo = min(items[gi][1] for gi in ga)
    a_hi = max(items[gi][2] for gi in ga)
    b_lo = min(items[gi][1] for gi in gb)
    b_hi = max(items[gi][2] for gi in gb)
    overlap = max(0, min(a_hi, b_hi) - max(a_lo, b_lo))
    shorter = min(a_hi - a_lo, b_hi - b_lo)
    return overlap / shorter if shorter > 0 else 0


def _robust_extent(values, k=3):
    """The k-th smallest/largest value, not the absolute min/max -- trims
    off a lone outlier wall endpoint (noise) while staying tight to the
    real cluster of wall endpoints at each side."""
    sv = sorted(values)
    lo = sv[min(k, len(sv) - 1)]
    hi = sv[max(0, len(sv) - 1 - k)]
    return lo, hi


def _wall_derived_bbox(walls):
    """The building's real exterior envelope, grounded directly in the
    walls' OWN pixel coordinates -- not `regions.building_layout`'s bbox,
    which is calibration-derived and confirmed to disagree with where the
    walls actually are by anywhere from a few px to 200+px, sheet to sheet
    (axis-grid OCR anchoring/tightening is approximate, same as everywhere
    else in this project -- see kb/sheets/README.md's "Known limitations").
    Using THIS bbox for exterior-wall classification instead means "is this
    wall exterior" no longer depends on that separate, independently
    error-prone estimate at all.

    The x-extent is taken ONLY from bucket-90 (vertical) walls, and the
    y-extent ONLY from bucket-0 (horizontal) walls -- only a vertical wall
    can actually BE a left/right exterior boundary, so a horizontal wall's
    own endpoint x-coordinate (e.g. a corridor/room that happens to extend
    a bit further right than the building's own right-hand wall) has
    nothing to do with where that boundary really is and would otherwise
    skew it outward. Confirmed necessary: one sheet's real right wall sat
    at a consistent x=1584 across many wall segments, but a horizontal
    wall's own endpoint reached x=1667 -- using the mixed extent put the
    "right" edge 83px past where the wall actually is, well outside
    EXTERIOR_EDGE_TOL, so the real right wall was never classified as
    exterior at all."""
    if not walls:
        return None
    vxs = [p for w in walls if w["angle_deg"] == 90 for p in (w["p1"][0], w["p2"][0])]
    hys = [p for w in walls if w["angle_deg"] == 0 for p in (w["p1"][1], w["p2"][1])]
    if not vxs or not hys:
        return None
    x0, x1 = _robust_extent(vxs)
    y0, y1 = _robust_extent(hys)
    return (x0, y0, x1, y1)


def clean(sheet):
    walls = sheet.get("walls") or []
    openings = sheet.get("openings") or []
    cal = sheet.get("calibration") or {}
    building_bbox = _wall_derived_bbox(walls)
    if not walls:
        return sheet

    by_bucket = {b: [] for b in ANGLE_BUCKETS}
    for i, w in enumerate(walls):
        b = w["angle_deg"]
        if b in by_bucket:
            by_bucket[b].append(i)

    def perp_along_pt(x, y, b):
        return _perp_along(x, y, b)

    new_walls = []
    for b in ANGLE_BUCKETS:
        idxs = by_bucket[b]
        if not idxs:
            continue
        items = []
        for i in idxs:
            w = walls[i]
            p1, a1 = perp_along_pt(w["p1"][0], w["p1"][1], b)
            p2, a2 = perp_along_pt(w["p2"][0], w["p2"][1], b)
            perp = (p1 + p2) / 2
            items.append((perp, min(a1, a2), max(a1, a2), i))

        groups = _group_collinear(items, b)
        group_perps = [sum(items[gi][0] for gi in g) / len(g) for g in groups]
        group_edges = [_exterior_edge(items, g, b, building_bbox) for g in groups]

        # Pair up exterior groups that look like the two drawn faces of one
        # physical wall (double-line convention: inner + outer face, a few
        # px to a few tens of px apart, running alongside each other) --
        # these get combined below into ONE wall with a "thickness_px"
        # instead of two separate thin parallel lines. Greedy nearest-
        # perpendicular-distance matching; a group with no match within
        # PAIR_THICKNESS_MIN/MAX and enough span overlap is left single.
        paired = {}  # group index -> partner group index
        exterior_idxs = [gi for gi in range(len(groups)) if group_edges[gi]]
        used = set()
        for gi in exterior_idxs:
            if gi in used:
                continue
            best_gj, best_d = None, None
            for gj in exterior_idxs:
                if gj == gi or gj in used or group_edges[gj] != group_edges[gi]:
                    continue
                d = abs(group_perps[gj] - group_perps[gi])
                if not (PAIR_THICKNESS_MIN <= d <= PAIR_THICKNESS_MAX):
                    continue
                if _span_overlap_frac(items, groups[gi], groups[gj]) < PAIR_SPAN_OVERLAP_FRAC:
                    continue
                if best_d is None or d < best_d:
                    best_gj, best_d = gj, d
            if best_gj is not None:
                paired[gi] = (best_gj, best_d)
                paired[best_gj] = (gi, best_d)
                used.add(gi)
                used.add(best_gj)

        done = set()
        for gi, group in enumerate(groups):
            if gi in done:
                continue
            exterior_edge = group_edges[gi]
            thickness_px = None
            if gi in paired:
                gj, thickness_px = paired[gi]
                group = group + groups[gj]  # combine both faces' raw segments
                group_perp = (group_perps[gi] + group_perps[gj]) / 2  # centerline
                done.add(gj)
            else:
                group_perp = group_perps[gi]
            done.add(gi)

            spans = sorted((items[g][1], items[g][2]) for g in group)
            gap_bridge_max = EXTERIOR_GAP_BRIDGE_MAX if exterior_edge else GAP_BRIDGE_MAX
            # same-bucket openings whose perp sits within this group's line,
            # used to decide which gaps are real doors/windows (protected,
            # not bridged) vs. spurious fragmentation (bridged)
            op_spans = []
            for o in openings:
                if o.get("angle_deg") != b:
                    continue
                op1, oa1 = perp_along_pt(o["p1"][0], o["p1"][1], b)
                op2, oa2 = perp_along_pt(o["p2"][0], o["p2"][1], b)
                if abs((op1 + op2) / 2 - group_perp) <= COLLINEAR_PERP_TOL * 2:
                    op_spans.append((min(oa1, oa2), max(oa1, oa2)))

            merged = [spans[0]]
            for lo, hi in spans[1:]:
                plo, phi = merged[-1]
                gap = lo - phi
                if gap <= 0:
                    merged[-1] = (plo, max(phi, hi))
                    continue
                protected = any(lo - 2 <= os_hi and os_lo <= phi + 2 for os_lo, os_hi in op_spans)
                if gap <= gap_bridge_max and not protected:
                    merged[-1] = (plo, hi)
                else:
                    merged.append((lo, hi))

            for lo, hi in merged:
                x1, y1 = _unrotate(group_perp, lo, b)
                x2, y2 = _unrotate(group_perp, hi, b)
                p1, p2 = [round(x1), round(y1)], [round(x2), round(y2)]
                # bucket 0/90 is exactly axis-aligned by definition -- round
                # trip through sin/cos (never exactly 0/1 in floating point)
                # can round the shared perpendicular coordinate to two
                # different integers a hair on either side of .5, 1px off
                # from "straight" for no real reason; force it identical.
                if b == 0:
                    p2[1] = p1[1]
                elif b == 90:
                    p2[0] = p1[0]
                wall = {"p1": p1, "p2": p2, "angle_deg": b}
                if thickness_px is not None:
                    wall["thickness_px"] = round(thickness_px, 1)
                if exterior_edge:
                    wall["exterior"] = True
                    wall["exterior_edge"] = exterior_edge
                    wall["outward_normal_px"] = list(OUTWARD_NORMAL[exterior_edge])
                else:
                    wall["exterior"] = False
                new_walls.append(wall)

    # snap each surviving opening's endpoints to the nearest (now-
    # straightened) wall endpoint within OPENING_SNAP_MAX, closing any
    # rendering gap between a wall and its adjoining door/window
    wall_endpoints = [tuple(p) for w in new_walls for p in (w["p1"], w["p2"])]

    def snap(pt):
        best, best_d = None, OPENING_SNAP_MAX
        for wp in wall_endpoints:
            d = math.hypot(pt[0] - wp[0], pt[1] - wp[1])
            if d < best_d:
                best, best_d = wp, d
        return list(best) if best else pt

    new_openings = []
    for o in openings:
        o = dict(o)
        o["p1"] = snap(o["p1"])
        o["p2"] = snap(o["p2"])
        new_openings.append(o)

    for item in new_walls + new_openings:
        mx1, my1 = to_meters(*item["p1"], cal)
        mx2, my2 = to_meters(*item["p2"], cal)
        item["p1_m"] = [None if mx1 is None else round(mx1, 3), None if my1 is None else round(my1, 3)]
        item["p2_m"] = [None if mx2 is None else round(mx2, 3), None if my2 is None else round(my2, 3)]
        gx1, gy1 = to_canonical_meters(*item["p1"], cal)
        gx2, gy2 = to_canonical_meters(*item["p2"], cal)
        item["p1_m_global"] = [None if gx1 is None else round(gx1, 3), None if gy1 is None else round(gy1, 3)]
        item["p2_m_global"] = [None if gx2 is None else round(gx2, 3), None if gy2 is None else round(gy2, 3)]

    sheet["walls"] = new_walls
    sheet["openings"] = new_openings
    return sheet


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image", nargs="?", help="docs/PNN_/<name>.* path")
    ap.add_argument("--batch", action="store_true", help="run over every docs/PNN_/P##_Data##.* sheet")
    args = ap.parse_args()

    names = sheet_io.sheet_names() if args.batch else [sheet_io.name_of(args.image)]
    n_ok = n_fail = 0
    for name in names:
        try:
            sheet = sheet_io.load_sheet(name)
            before = len(sheet.get("walls") or [])
            sheet = clean(sheet)
            sheet_io.save_sheet(name, sheet)
            after = len(sheet["walls"])
        except Exception as e:  # noqa: BLE001
            print(f"FAIL {name}: {e}", file=sys.stderr)
            n_fail += 1
            continue
        print(f"{name}: {before} -> {after} walls", file=sys.stderr)
        n_ok += 1
    print(f'{{"ok": {n_ok}, "failed": {n_fail}}}')


if __name__ == "__main__":
    main()
