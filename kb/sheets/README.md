# Consolidated per-sheet knowledge

`kb/sheets/<name>.json` holds **everything** this project's automated
pipeline extracts from one `docs/PNN_/<name>.*` floor-plan sheet (113
sheets, 6 prefixes: P01/P21/P41/P61/P81/P99) in a single file: its 4
functional regions, axis-grid calibration, wall/door/window geometry,
title, legend, and room schedule. One file per input file, named after it
(`P01_Data01.jpg` -> `kb/sheets/P01_Data01.json`).

This replaced an earlier layout of one file per TOOL per sheet, scattered
across `kb/regions/`, `kb/geometry/`, `kb/legend/`, `kb/rooms/` — merged
into this single consolidated file so a downstream reader (or a parser
scoped to just one region, e.g. only the schedule bbox for room names)
only has one file to open per sheet, and `tools/sheet_io.py`'s
read-merge-write helper lets every extraction tool update just its own
section without needing to know what order the others ran in.

See `.claude/skills/process-pnn-sheets/SKILL.md` for the full step-by-step
pipeline (which tool populates which key, in what order, and why) and
`tools/sheet_io.py` for the shared I/O helper every tool uses.

## Schema

```jsonc
{
  "source": "docs/PNN_/P21_Data08.jpg",
  "image_size": {"width": 1783, "height": 1233},
  "confidence": "high",                 // all PNN_ sheets are "high" (the validated/tuned template family)
  "coord_space": "...",                 // descriptive string, see tools/extract_geometry.py
  "method": "...",                      // descriptive string, see tools/extract_geometry.py
  "calibration": {                      // tools/calibrate_axis.py, step 1
    "x": {"scale_m_per_px": 0.0667, "origin_px": 149.4, "module_px": 90.0,
          "tick_px": [...], "anchor": {"anchored": true, "sign": -1, "origin_value": 45, ...}},
    "y": {...}
  },
  "title_ru": "I очередь. Блок \"В\"",   // step 3
  "title_en": "Phase I, Block \"V\"",
  "title_source": "kb/images/<name>.md",// historical -- see "Known limitations"
  "regions": {                          // tools/detect_regions.py, step 2
                                         // invariant: no two regions overlap (see below)
    "left_guideline": {"present": true, "bbox_px": [...], "method": "..."},
    "right_guideline": {"present": true, "bbox_px": [...], "method": "..."},
    "top_guideline": {"present": false, "bbox_px": null, "method": "..."},
    "bottom_guideline": {"present": false, "bbox_px": null, "method": "..."},
    "title_block": {"bbox_px": [...], "method": "...", "title_text_bbox_px": [...]},
    "building_layout": {"bbox_px": [...], "method": "..."},
    "legend": {"present": true, "bbox_px": [...], "strip": "...", "anchor_text": "...", "method": "..."},
    "schedule": {"present": false, "bbox_px": null, "strip": null, "anchor_text": null, "method": "..."}
  },
  "walls": [{"p1": [x,y], "p2": [x,y], "p1_m": [...], "p1_m_global": [...], "angle_deg": 0}, ...],
  "openings": [{"p1": [...], "p2": [...], "kind": "door"|"window", "gap_len_px": 23.4}, ...],
  "room_labels": [{"number": "012/4", "p_px": [x,y], "grid": {"x": "37-38", "y": "Е-Ж"},
                   "schedule_match": "012/1-4"|null}, ...],
  "stairs": [{"bbox_px": [...], "run_angle_deg": 0, "tread_count": 12, "room_number": "059/1"|null,
              "grid": {"x": "37-38", "y": "Е-Ж"},
              "confidence": "matched-labeled-room"|"matched-unconfirmed-room"|"tread-pattern-only"}, ...],
  "legend_entries": [{"symbol": "...", "meaning": "...",
                      "meaning_en_gloss": "subzone II, dose rate 2-6.4 mR/h"|null,
                      "en_confidence": "mechanical"|"partial"|"none"}, ...],
  "rooms": [{"number": "059/1", "text_ru": "Лестница \"чистая\"",
             "text_en_gloss": "clean staircase"|null, "en_confidence": "mechanical"|"partial"|"none",
             "locations": [{"p_px": [x,y], "grid": {"x": "37-38", "y": "Е-Ж"}}, ...]}, ...]
             // "locations" only on matched entries
}
```

Every key is first-pass/approximate automated extraction (OCR + computer-
vision line detection on 1990s-era scans), not a verified survey — spot-
check before relying on any of it for anything precise.

`"walls"`/`"openings"` are `tools/extract_geometry.py`'s raw Hough-line
output, immediately cleaned up in place by `tools/clean_geometry.py` (run
right after it, before anything reads these for rendering or DXF merging):
collinear wall pieces on the same physical line get their perpendicular
coordinate snapped to one shared value (fixes visibly crooked/jagged
walls), a wall split into two pieces by a gap that turned out not to be a
real door/window (an artifact of `extract_geometry.py`'s own Hough
fragmentation, see that tool's docstring) gets re-merged into one
continuous wall, and every surviving opening's endpoints get snapped onto
its two neighboring wall endpoints (no rendering gap between a wall and
its door/window). **Exterior walls** (a collinear group running within
~20px of `regions.building_layout`'s own bbox edge) get a much larger gap
bridge than interior walls -- up to ~200px vs. ~55px -- since a real
building's outer envelope essentially never has an unexplained hole, so a
sizeable gap there is almost always a missed wall detection rather than a
genuine opening; interior walls keep the smaller bound (a big gap there
can legitimately just be where the wall ends, e.g. opening into a
hallway). `p1_m`/`p2_m`/`p1_m_global`/`p2_m_global` are recomputed for
everything touched.

`"grid"` (on `room_labels` entries, matched `rooms[].locations` entries, and
`stairs` entries) maps that room/stair to the structural axis grid lines it
sits between -- which column number(s) and row letter(s) bracket its drawn
position (`tools/calibrate_axis.py`'s `grid_ref()`), e.g. `{"x": "37-38",
"y": "Е-Ж"}` for a room between column axes 37/38 and row axes Е/Ж, so a
room can be looked up or cross-referenced by grid position, not just by
number. `null` per axis where that axis isn't OCR-anchored for this sheet
(the "calibration.{x,y}.anchor.anchored" field above) -- and only as
accurate as that anchoring itself, which is a known weak point (see "Known
limitations" below): a wrongly-anchored axis produces a confidently-wrong
grid reference, not a missing one, so treat any "grid" value as a
first-pass hint to verify against the sheet, not a surveyed fact.

## Region invariants

No two `regions` ever overlap -- enforced in `tools/detect_regions.py`, not
just by convention:

- **The 4 page-border `*_guideline` regions** (`left_guideline`,
  `right_guideline`, `top_guideline`, `bottom_guideline`) mark a thin
  drafting-template frame line most sheets are drawn inside, found by
  `find_page_border()` (the column/row within a margin search band nearest
  each edge with the most dark pixels -- reliable even for a dashed line).
  `"present": false` when no line meets `BORDER_CONFIDENCE_MIN` on that
  edge (not drawn on this sheet, or too faint to trust). `building_layout`
  is clamped to never cross any detected guideline (confirmed necessary:
  wall/door detection picked up a sheet's own left-edge border line as a
  false "wall" before this clamp, since that border sat INSIDE
  `building_layout`'s calibrated bbox, not at its edge). `title_block`
  (full page width by construction) is allowed to overlap a guideline when
  nothing else can be done about it -- see the general mechanism below.
- **`title_block` / `building_layout`** share one boundary by construction
  (`title_block` is everything above `building_layout`'s own top edge).
  That boundary is pushed down past the sheet's real printed title text
  (located by OCR word-matching, independent of calibration) whenever
  `building_layout`'s own calibrated top edge comes back too far up --
  confirmed necessary on a sheet where calibration fell back to the raw
  per-template top-fraction crop instead of truly tightening, leaving the
  title text inside what would otherwise be mislabeled `building_layout`.
- **`building_layout` never extends past the sheet's own structural
  grid-line labels** (the circled axis number/letter ticks) by more than
  about one grid module -- `_clamp_to_grid_extent()` caps it to the
  detected tick-position range (`calibration.{x,y}.tick_px`) plus that
  margin (covering the building's real exterior wall just past the
  outermost grid line, not the legend/schedule margin beyond it).
  Confirmed necessary on a sheet where the same fixed-fraction fallback
  left the right edge ~2.6 grid modules past the rightmost detected tick,
  deep into the room-schedule/legend margin -- before this clamp, that
  extra width was wrongly labeled `building_layout` instead of being left
  for `legend`/`schedule` to claim.
- **`legend` / `schedule`** are searched for strictly in the margin strips
  OUTSIDE `building_layout` (`tools/extract_rooms.py`'s `margin_strips()`)
  -- after the fixes above have already tightened `building_layout`, not
  before -- so they structurally cannot overlap it, and a seed-anchor
  barrier (see `tools/detect_regions.py`'s module docstring) keeps them
  from overlapping each other when they share one margin column.
- **A final general pass, `_resolve_overlaps()`**, catches anything the
  mechanisms above don't -- e.g. `title_block` (full page width) overlapping
  a `legend`/`schedule` box that starts higher up the page than
  `building_layout`'s own top edge (common: the margin column often starts
  right at the sheet's top), or a sub-pixel rounding sliver between two
  boxes independently clamped to "the same" shared boundary. Resolved by
  `REGION_PRIORITY` (guidelines, then `building_layout`, then `title_block`,
  then `legend`/`schedule`): a lower-priority region gets shrunk away from
  a higher-priority one by whichever single edge costs the least area (two
  rectangles that don't overlap on one axis can't overlap at all, so
  there's never a need to trim both) -- except when a higher-priority
  guideline is a thin sliver running through the MIDDLE of a wider
  lower-priority region (`title_block` again: no single-edge clamp can cut
  a notch out of the middle of a box), where the overlap is left as-is
  rather than dropping an otherwise-legitimate region over a cosmetic line
  crossing through it. A region that's instead fully contained in a
  non-guideline higher-priority one (and so genuinely unresolvable) is
  dropped (marked absent) rather than left overlapping.

## Known limitations

- **`title_ru`/`title_en`/`title_source` can no longer be refreshed.** They
  were originally copied from a hand-written caption at `kb/images/<name>.md`
  (written by actually viewing the sheet) by `tools/add_title_translation.py`
  — but `kb/images/` (along with the older `kb/geometry/`, `kb/rooms/`,
  `kb/legend/`, `kb/regions/`, `kb/pdf/`) was removed from the repo as part
  of the move to this consolidated layout. The title fields already present
  in `kb/sheets/<name>.json` survived that removal (migrated across before
  it happened), but running `tools/add_title_translation.py` again on a
  sheet that doesn't already have a title will do nothing (no caption left
  to read it from) — it will NOT clear an existing title either (the "no
  caption file" path is a no-op, not a reset). Re-deriving titles for any
  sheet that's missing one would need either restoring `kb/images/` or a
  fresh OCR-based title step (`tools/detect_regions.py`'s own
  `title_text_bbox_px` locates the title text on-sheet already, if `title_ru`
  is already known from elsewhere — it doesn't read it standalone).
- **Anchoring can succeed but still be wrong, not just absent.** Confirmed
  on `P21_Data08`'s own y-axis: `anchored: true` with a plausible-looking
  `sign`/`origin_value`, but the resulting row letters (`"grid"`'s `y`
  values) don't match the sheet's own printed row labels (visually
  confirmed Л/1, Л, К/1, К, И, Ж, Е, Д, Г, В/2, В/1 top-to-bottom, a
  decreasing sequence -- the anchor instead voted `sign: 1`, i.e.
  increasing). Low `n_votes`/`n_ocr_parsed` (3 of 11 ticks, in that case)
  is the tell -- treat a low-vote anchor as unverified even when
  `anchored` is `true`, not just a missing one.
- Everything else inherits the same limitations the earlier per-tool
  READMEs documented (wall/opening recall is incomplete; axis-grid OCR
  anchoring succeeds on both axes for only a minority of sheets; room-
  schedule and legend OCR accuracy is first-pass; stair detection has low
  recall) — those READMEs (`kb/geometry/README.md`, `kb/rooms/README.md`,
  `kb/regions/README.md`, `kb/legend/README.md`) no longer exist on disk,
  but their content is reflected in each tool's own module docstring now
  (see `tools/extract_geometry.py`, `tools/extract_rooms.py`,
  `tools/detect_regions.py`, `tools/extract_legend_region.py`,
  `tools/detect_stairs.py`).
