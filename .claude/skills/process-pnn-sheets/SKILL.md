---
description: 'Process a P##_Data## (Pxx) floor-plan sheet end to end: calibrate its axis grid, detect its 4 functional regions, read the title/legend/room-schedule, extract wall/door/window geometry and room numbers (mapped to grid position), then render a QA image -- all into one consolidated kb/sheets/<name>.json per input file. Use when the user asks to (re)process, extract, or regenerate knowledge for one or more docs/PNN_/P##_Data##.* sheets, or asks "how do I process a Pxx sheet".'
---

# Processing a P##_Data## sheet

This project's `docs/PNN_/P01_Data##.*` .. `docs/PNN_/P99_Data##.*` files
(113 sheets total, 6 prefixes: P01/P21/P41/P61/P81/P99) are scanned/
exported ChNPP floor-plan sheets. Each one gets reduced to a single
consolidated knowledge file, `kb/sheets/<name>.json`, through a fixed
pipeline, one script per concern, so later work (DXF reconstruction,
cross-sheet room lookups, rendering) reads that one file instead of
re-deriving anything from the image. See `kb/sheets/README.md` for the full
schema and `tools/sheet_io.py` for the shared read-merge-write I/O helper
every tool in this pipeline uses (each tool loads the existing consolidated
file, updates just its own key(s), and saves it back).

All tools are Python; run them from a venv with `tools/requirements.txt`
installed and the system `tesseract` binary + its `rus` language data
(`brew install tesseract`, then fetch the Russian model:
`curl -fsSL -o "$(brew --prefix)/share/tessdata/rus.traineddata" https://github.com/tesseract-ocr/tessdata_fast/raw/main/rus.traineddata`).
Every tool below takes a single `docs/PNN_/<name>.*` image path and
supports `--batch` to run over every sheet at once — use `--batch` unless
you're iterating on one sheet.

Everything this pipeline produces is a **first-pass, automated, approximate
extraction** — OCR and computer-vision line detection on 1990s-era scans,
not a verified survey. Spot-check before relying on any of it for anything
precise; `kb/sheets/README.md`'s "Known limitations" covers this in detail,
including a confirmed case of an axis anchoring that reports `anchored:
true` while still being wrong (not just a missing/absent case) — low
`n_votes`/`n_ocr_parsed` is the tell.

## Scope

This pipeline applies **only** to `docs/PNN_/P##_Data##.*` files (113
sheets, glob `docs/PNN_/P[0-9][0-9]_Data*`). `docs/` also has `fp/` (the
Reddit-sourced `i-have-floor-plans-*` composite family) and `misc/`
(everything else: PDFs, photos, site maps) — neither is in scope here.
`tools/batch_extract_geometry.py` (not part of this pipeline, see its own
docstring) separately covers that broader `fp/`+`misc/` floor-plan-sheet-
captioned set into the older, non-consolidated `kb/geometry/<name>.json`
format. Running a single-sheet CLI form against something outside the Pxx
scope isn't meaningful (there's no `building_layout`/axis grid/legend/
schedule to find) and several tools will simply error or produce empty
output.

## Where RU->EN translation happens

Two steps produce English text, each a different mechanism/reliability:

| Step | Field | Mechanism |
|---|---|---|
| 4. Legend | `meaning_en_gloss` | Mechanical keyword match against ~8 fixed, recurring phrases (`GLOSS_PATTERNS` in `tools/extract_legend_region.py`) — not a general translator. `null` when nothing in that small vocabulary matches. |
| 5. Schedule | `text_en_gloss` | Mechanical phrase/word substitution against a larger hand-built architectural-vocabulary dictionary (`PHRASES` in `extract_rooms.py`) — still not fluent translation; unmatched words are left in Russian. |

`title_en` (step 3) is a historical exception: it was originally copied
from a hand-written caption, not mechanically glossed — but that caption
source (`kb/images/`) no longer exists in this repo, so `title_en` can only
be as good as whatever was already migrated into `kb/sheets/<name>.json`;
see that file's README for why. Neither step 4 nor 5's gloss is a general-
purpose translator — each is scoped to that region's own recurring
vocabulary. `en_confidence` on their entries says how much of that entry
matched known vocabulary vs. was left untranslated/unmatched.

## The 8 steps (7 routine + 1 optional)

### 1. Calibrate scale & axis grid (page size, pixel-to-meter scale, numbered/lettered grid-line labels)

**Tool:** `tools/calibrate_axis.py` — a **library module, no standalone
CLI/`--batch`**: it's called internally by `tools/extract_geometry.py`,
`tools/detect_regions.py`, and `tools/extract_rooms.py` (each imports
`calibrate()`), not run on its own. Its output only gets *saved* via step
6's `tools/extract_geometry.py`, into `kb/sheets/<name>.json`'s
`image_size`/`calibration` keys; `detect_regions.py` and `extract_rooms.py`
recompute it in-memory each time they run (same inputs, same result) but
don't persist it a second time.

Many of these sheets print a structural reference grid across the whole
building: dashed lines running the full width/height, each tagged with a
circled number (columns, e.g. 45, 44, 43...) or letter (rows, e.g. Л, К,
И...) right where it meets the sheet's edge. This step is what finds those
tick circles, OCRs the number/letter actually printed on each one, and
saves both:
- `image_size` (`{"width", "height"}` in pixels — the sheet's own page
  size; also recorded independently by `detect_regions.py` for its own
  `regions` key, since both tools `cv2.imread` the same file).
- `calibration.x` / `calibration.y` — per axis: `scale_m_per_px`, the
  fitted pixel `origin_px`/`module_px`/`tick_px` (the detected grid-line
  tick positions), and `anchor` (the OCR'd real axis number/letter labels
  matched to those ticks, with `anchored: true/false`, a vote count, and
  `values` — the actual label value at each tick) — see `kb/sheets/README.md`'s
  schema for the full field list and "Known limitations" for anchoring's
  real success/accuracy rate (142/143 sheets calibrate at all; only 36/143
  anchor on both axes to real printed labels — and even an `anchored: true`
  result can still be wrong on a low-vote sheet, confirmed on `P21_Data08`).

This is the foundation everything else in this pipeline sits on: the
`building_layout` bbox (step 2), wall/opening pixel-to-meter conversion and
each room's grid-line mapping (step 6), and the room-schedule margin-strip
search (step 5) all depend on calibration having succeeded (and, for grid
mapping specifically, having anchored CORRECTLY) for that sheet. A sheet
where `anchor.anchored` is `false` on both axes still gets walls/openings
in local pixel/meter space, just not ones comparable across sheets
(`p1_m_global`/`p2_m_global` come back `null`), and no grid-line labels at
all (`"grid": {"x": null, "y": null}`).

### 2. Identify the sheet's regions

**Tool:** `tools/detect_regions.py`
**Writes:** `regions` key in `kb/sheets/<name>.json`

```
python3 tools/detect_regions.py docs/PNN_/P21_Data08.jpg
python3 tools/detect_regions.py --batch        # every sheet
```

Finds every pixel bbox everything else in this pipeline is scoped to:
`title_block`, `building_layout` (the actual blueprint), `legend`
("Условные обозначения"), `schedule` ("Экспликация помещений"), plus 4
page-border markers — `left_guideline`/`right_guideline`/`top_guideline`/
`bottom_guideline` — for the thin drafting-template frame line most sheets
are drawn inside (so wall/door detection, scoped to `building_layout`,
never picks up that line itself as a false wall — confirmed necessary).
`legend`/`schedule`/the 4 guidelines all carry `"present": false` /
`"bbox_px": null` when the sheet genuinely has none (a section/elevation
drawing, or no detectable border line) or detection missed them (see
`kb/sheets/README.md`'s "Known limitations" before trusting an absence).
No two regions ever overlap (see that file's "Region invariants"). Run
this first — every later step either reads one of its bboxes directly, or
(for `building_layout`) reuses the same calibration this step is itself
built on.

### 3. Read the title bar (title_block region)

**Tool:** `tools/add_title_translation.py`
**Writes:** `title_ru` / `title_en` / `title_source` keys in
`kb/sheets/<name>.json`

```
python3 tools/add_title_translation.py          # always runs over every sheet, no args
```

**This step is currently a no-op for every sheet** — its source,
`kb/images/<name>.md` (a hand-written caption), no longer exists in this
repo (removed when the project moved to this consolidated layout). It
won't clear an existing `title_ru`/`title_en` either (a missing caption is
a skip, not a reset) — whatever's already in `kb/sheets/<name>.json` from
before that removal is what you get. See `kb/sheets/README.md`'s "Known
limitations" for what re-deriving titles would need.

### 4. Read the legend (legend region)

**Tool:** `tools/extract_legend_region.py`
**Reads:** that sheet's own `regions.legend` bbox (step 2 must run first)
**Writes:** `legend_entries` key in `kb/sheets/<name>.json` —
`[{"symbol", "meaning", "meaning_en_gloss", "en_confidence"}, ...]`

```
python3 tools/extract_legend_region.py docs/PNN_/P21_Data08.jpg
python3 tools/extract_legend_region.py --batch
```

OCRs exactly the `legend` bbox from step 2 and parses each
`<symbol/color code> - <meaning>` row (e.g. `"NNN - Помещ. I подзоны
Ку>6,4 мР/ч"`, `"ФД - 02"`). Writes an empty list (not a failure) when
step 2 marked `legend.present: false`.

**Translation (RU->EN):** each entry also gets a `meaning_en_gloss` +
`en_confidence`, same idea as step 5's `text_en_gloss` but matched against
this legend's own small, near-fixed vocabulary (the 3 radiation-subzone
definitions + 5 sensor-icon codes that recur almost verbatim on every
sheet) rather than a general dictionary. `null` when nothing in that fixed
vocabulary matched (heavy OCR noise, or a genuinely non-standard row).

This is the per-sheet, region-scoped counterpart to the older
`tools/extract_legend.py`, which instead parses the ONE shared `## Legend`
section that used to be hand-written into `kb/images/*.md` captions (now
gone, see step 3) — that one was global (not per-sheet) and never touched
the image at all.

### 5. Read the room schedule (schedule region)

**Tool:** `tools/extract_rooms.py`
**Writes:** `rooms` key in `kb/sheets/<name>.json` — `[{"number",
"text_ru", "text_en_gloss", "en_confidence"}, ...]`

```
python3 tools/extract_rooms.py docs/PNN_/P21_Data09.jpg
python3 tools/extract_rooms.py --batch
```

OCRs the room-schedule table (room number -> room name) and mechanically
glosses each entry's Russian into English (word/phrase substitution, not
fluent translation). Note this tool currently re-derives its own candidate
region internally (margin strips outside its own tight calibrated plan
bbox) rather than reading step 2's `regions.schedule` bbox directly — the
two should usually agree, but if you need them reconciled exactly, step 2's
bbox is the more recent, cross-checked-against-`legend` definition.

### 6. Extract walls/doors/windows and room numbers (mapped to grid position)

**Tools, in order:**

1. `tools/extract_geometry.py` — **writes** `walls`, `openings` (with
   `kind`: `door`/`window`/`opening`), plus `image_size`/`calibration`
   (step 1) into `kb/sheets/<name>.json`, scoped to the sheet's own
   calibrated `building_layout` area (the same bbox step 2 reports).
   ```
   python3 tools/extract_geometry.py docs/PNN_/P21_Data08.jpg
   python3 tools/extract_geometry.py --batch        # every PNN_ sheet
   ```
2. `tools/clean_geometry.py` — **reads/rewrites** that same sheet's `walls`/
   `openings` in place, fixing two defects straight out of
   `extract_geometry.py`: (a) **crooked/jagged walls** — a wall's reported
   endpoints are whichever raw Hough points ended up farthest apart along
   its run, never snapped to one shared perpendicular coordinate, so two
   walls on the same physical line can differ by 1-3px; re-snapped to each
   collinear group's average. (b) **discontinuous walls** — when
   `extract_geometry.py`'s own `classify_openings()` correctly decides a
   candidate gap is full wall thickness (not a real door/window) and
   discards it, the wall list itself was already split into two pieces at
   that gap and nothing re-joined them; bridged back into one wall whenever
   no real (surviving) opening actually occupies the gap — **exterior**
   walls (within ~20px of the building's own WALL-DERIVED exterior bbox
   edge, computed from the walls' own pixel coordinates — NOT
   `regions.building_layout`'s bbox, confirmed to disagree with where the
   walls actually are by up to 200+px sheet to sheet, which on one
   spot-checked sheet left all but one wall on the whole page
   unclassified) get a much larger gap allowance here than interior ones
   (~200px vs. ~55px), since a real building's outer envelope essentially
   never has an unexplained hole, so a sizeable gap there is almost always
   a missed detection, not a genuine opening. Also snaps every surviving
   door/window's own endpoints
   onto its two neighboring (now-straightened) wall endpoints, so there's
   never a rendering gap between a wall and its opening. Confirmed on a
   spot-checked sheet: 59 of 201 walls had off-axis endpoints before this
   step, 0 after. Run this right after step 6's `extract_geometry.py`,
   before step 7's render.
   ```
   python3 tools/clean_geometry.py docs/PNN_/P21_Data08.jpg
   python3 tools/clean_geometry.py --batch
   ```
   **Inside/outside, scoped to exterior walls only:** every wall also gets
   `"exterior"` (true/false — same wall-derived-exterior-bbox edge test as
   the gap allowance above). An exterior wall additionally gets
   `"exterior_edge"` (which exterior-bbox edge it belongs to: "left"/
   "right"/"top"/"bottom") and `"outward_normal_px"` (a unit vector in
   pixel space pointing from the building's interior straight out through
   that wall, e.g. `[-1, 0]` for a wall on the left edge) — i.e. which side
   of THAT wall is outside vs. inside. Deliberately not attempted for
   interior (partition) walls: both their sides are inside the building, so
   the meaningful question there is "which ROOM is on each side," which
   would need closed room polygons this pipeline doesn't have (flood-fill
   was tried and abandoned for exactly this — wall-detection recall isn't
   gap-free enough for it to work, see `kb/rooms/README.md`'s history).
3. `tools/extract_room_labels.py` — OCRs each in-plan room-number label,
   matches it to a `rooms` entry (step 5) by number, and adds `room_labels`
   (one entry per OCR'd label: `{"number", "p_px", "grid", "schedule_match"}`)
   plus a `locations` array (`[{"p_px", "grid"}, ...]`) on each matched
   `rooms` entry — run after step 5.
   ```
   python3 tools/extract_room_labels.py docs/PNN_/P21_Data08.jpg
   python3 tools/extract_room_labels.py --batch
   ```
   **Grid mapping:** each label's/location's `"grid"` (e.g. `{"x": "37-38",
   "y": "Е-Ж"}`) is `tools/calibrate_axis.py`'s `grid_ref()` — which
   column number(s) and row letter(s) (from step 1's calibration) bracket
   that room's drawn position — so a room can be found or cross-referenced
   by grid position, not just by number. `null` per axis where that axis
   isn't anchored (step 1); otherwise only as reliable as that anchoring
   (see step 1's caveat about a confidently-wrong anchor).
4. `tools/detect_stairs.py` — adds a `stairs` array (stair-flight
   footprints, each also carrying a `"grid"` field the same way) to
   `kb/sheets/<name>.json`, optionally matched to a room number. Low
   recall — see its own module docstring.
   ```
   python3 tools/detect_stairs.py docs/PNN_/P21_Data08.jpg
   python3 tools/detect_stairs.py --batch
   ```

### 7. Generate a render

**Tool:** `tools/render_kb.py` — **reads** `kb/sheets/<name>.json`;
**writes** `render/<name>.jpg` — the extracted data (walls/openings/title/
stairs/room labels/the structural axis grid/the 4 detected regions) drawn
over a faded copy of the source image, so it can be visually compared
against the original. Includes the sheet's own axis grid (step 1's
calibration), as dashed lines at every calibrated tick position, labeled
with the real axis number/row letter wherever that axis anchored (OCR'd).
This is now the ONLY render step — the former
`kb/geometry/overlay/<name>.jpg` (drawn directly over the full-resolution
source via `tools/render_overlay.py` for pixel-level QA) was removed from
the pipeline; not wanted anymore. (`render_overlay.py` still exists as a
file only because `detect_regions.py` imports its `find_title_bbox()`
helper — it is not otherwise run.)

```
python3 tools/render_kb.py docs/PNN_/P21_Data08.jpg
python3 tools/render_kb.py --batch
```

### 8. (Optional) Merge geometry into dxf/

**Tool:** `tools/merge_geometry_into_dxf.py`
**Reads:** that sheet's `kb/sheets/<name>.json` (step 6's walls/openings +
their `p1_m_global`/`p2_m_global`, which need calibration's
`anchor.anchored` to be `true` — see step 1) and the target `dxf/<file>.dxf`'s
own `GRID` layer
**Writes:** the target `dxf/<file>.dxf` in place, adding `WALLS-AUTO` /
`DOORS-AUTO` / `WINDOWS-AUTO` layers (every existing layer/entity is left
untouched — purely additive)

```
python3 tools/merge_geometry_into_dxf.py P61_Data04 dxf/block_a_el39_50.dxf
python3 tools/merge_geometry_into_dxf.py P41_Data13-2 dxf/block_v_el0_00.dxf --y-from dxf/block_a_el0_00.dxf
```

(The first argument is the sheet NAME, e.g. `P61_Data04` — resolved to
`kb/sheets/P61_Data04.json` — or a direct path to any geometry JSON file
ending in `.json`, for the non-PNN_ scope.)

**Optional and manual, unlike steps 1-7** — this is NOT part of either
`--batch` pipeline above and has no `--batch` mode of its own. Reasons:

- A sheet's `p1_m_global`/`p2_m_global` use ITS OWN OCR-anchored real axis
  labels, but each pre-existing `dxf/*.dxf` file uses its own arbitrary
  local coordinate offset for those same labels — so this tool has to
  re-register (least-squares fit) column/row labels between the two for
  every target file, by reading the dxf's own `GRID` layer `TEXT` entities.
  That registration can fail or need a manual nudge: a dxf whose row labels
  use a synthetic naming scheme instead of real transliterated Cyrillic
  letters (seen on `block_v` files) needs `--y-from <sibling.dxf>` to reuse
  a sibling's already-fitted Y affine instead (valid only when both came
  from the same source sheet).
- One sheet typically covers 2 blocks side by side (e.g. "Block A, V"), so
  each dxf file only wants its own half of a sheet's geometry — the tool
  filters by the target dxf's own column-label range, but which sheet
  pairs with which dxf file(s) is a judgment call, not automatic discovery.
- Only sheets with good OCR x-axis anchoring are safe to merge at all (see
  step 1's "Known limitations") — of the 113 sheets, this has so far only
  been done for 10 of the 25 pre-existing `dxf/*.dxf` files: `block_a`/
  `block_v` at elevations 0.00/3.00/6.00/9.00 (from `P41_Data13-19.jpg`),
  `block_a_el39_50` (from `P61_Data04.jpg`), `block_b_el20_20` (from
  `P21_Data01.jpg`).
- The result is a first-pass additive merge, not validated against the
  dxf's existing hand/AI-authored content — spot-check by rendering
  (`ezdxf.addons.drawing`) and comparing the new `WALLS-AUTO` layer against
  the existing `GRID`/`ROOM-LABELS` before trusting it.

## Full pipeline, one sheet

```bash
img=docs/PNN_/P21_Data08.jpg

python3 tools/detect_regions.py "$img"
python3 tools/extract_geometry.py "$img"
python3 tools/clean_geometry.py "$img"
python3 tools/add_title_translation.py                # all sheets, idempotent, currently a no-op (see step 3)
python3 tools/extract_legend_region.py "$img"
python3 tools/extract_rooms.py "$img"
python3 tools/extract_room_labels.py "$img"
python3 tools/detect_stairs.py "$img"
python3 tools/render_kb.py "$img"
```

## Full pipeline, every sheet (batch)

```bash
python3 tools/detect_regions.py --batch
python3 tools/extract_geometry.py --batch
python3 tools/clean_geometry.py --batch
python3 tools/add_title_translation.py
python3 tools/extract_legend_region.py --batch
python3 tools/extract_rooms.py --batch
python3 tools/extract_room_labels.py --batch
python3 tools/detect_stairs.py --batch
python3 tools/render_kb.py --batch
```

## Output summary

All outputs land in exactly one file per sheet, `kb/sheets/<name>.json`,
plus one render image:

| Step | Tool(s) | Key(s) written |
|---|---|---|
| 1. Calibration (page size, scale, grid-line labels) | `calibrate_axis.py` (library, persisted by step 6) | `image_size`, `calibration` |
| 2. Regions | `detect_regions.py` | `regions` |
| 3. Title | `add_title_translation.py` (currently a no-op, see step 3) | `title_ru`, `title_en`, `title_source` |
| 4. Legend | `extract_legend_region.py` | `legend_entries` |
| 5. Schedule | `extract_rooms.py` | `rooms` |
| 6. Geometry + room numbers + grid mapping | `extract_geometry.py`, `clean_geometry.py`, `extract_room_labels.py`, `detect_stairs.py` | `walls`, `openings` (straightened/gap-bridged by `clean_geometry.py`), `room_labels` (each with `grid`), `stairs` (each with `grid`); `locations` (each with `grid`) added to matched `rooms` entries |
| 7. Render | `render_kb.py` | `render/<name>.jpg` (separate file, not a `kb/sheets/` key) |
| 8. Merge into dxf/ (optional, manual) | `merge_geometry_into_dxf.py` | `WALLS-AUTO`/`DOORS-AUTO`/`WINDOWS-AUTO` layers in the target `dxf/<file>.dxf` (separate file) |

See `kb/sheets/README.md` for the full schema with example values.
