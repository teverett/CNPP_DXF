# CNPP DXF

Reverse engineering of DXF floor-plan/elevation drawings for the Chornobyl Nuclear
Power Plant (ChNPP / CNPP), with a focus on reconstructing the building layout of
Units 3/4 (and the New Safe Confinement / Shelter area over Unit 4) level by level.

The repo has three parts: `docs/`, a collection of reference drawings, photos,
and documents used as source material; `kb/`, a knowledge-base cache of what's
already been extracted/interpreted from each file in `docs/` (so images and
PDFs don't need to be re-read and re-interpreted every session); and `dxf/`,
the reconstructed output — DXF files, one per building block/elevation,
generated with the `ezdxf` Python library and containing axis grid lines plus
room numbers and (transliterated) room-function labels pulled from the source
material in `docs/`. 10 of the 27 files also carry an automated second pass:
wall/door/window geometry traced from the source sheet images and merged in
as additive `WALLS-AUTO`/`DOORS-AUTO`/`WINDOWS-AUTO` layers (see
`kb/sheets/README.md` and `tools/merge_geometry_into_dxf.py`).

The DXF reconstruction in `dxf/` (block/elevation identification, room-label
transliteration, and file generation) was produced by Claude (Anthropic),
working from the source material in `docs/`, not hand-drafted from original
plant drawings. Treat it as a first-pass AI reconstruction to be verified
against primary sources, not an authoritative copy of the original drawings.

## Goal

Original CNPP architectural/structural drawings use Cyrillic block labels and
Soviet-era conventions that aren't self-explanatory out of context. The goal of this
project is to:

1. Collect and cross-reference available floor plans, elevation drawings, photos,
   and official documents for the plant.
2. Use them to identify what each DXF layer/block/elevation actually represents
   (room function, system, block designation).
3. Produce a clean, annotated reconstruction (ideally back out to DXF/CAD) of the
   plant's levels, usable for visualization and research.

## Repo layout

```
dxf/                                                  Reconstructed output. One DXF
│                                                      per building block + elevation,
│                                                      e.g. chernobyl_block_a_el0_00.dxf,
│                                                      chernobyl_deaerator_mezzanine_el27_00.dxf.
│                                                      Generated with ezdxf; contains axis
│                                                      grid lines, room numbers, and
│                                                      transliterated room-function labels.
│                                                      10 files also have WALLS-AUTO/DOORS-
│                                                      AUTO/WINDOWS-AUTO layers merged in
│                                                      from kb/geometry/ (see below). Each
│                                                      *_blueprint.jpg preview was rendered
│                                                      before that merge, so it's stale for
│                                                      those 10 — regenerate before trusting
│                                                      it as a preview of current content.
kb/                                                    Knowledge-base cache. See
│                                                      "Knowledge base" below.
├── catalog.json                                       Index: every docs/ file with its
│                                                      hash, kind, and a pointer to its
│                                                      extracted knowledge (or null).
│                                                      Predates the docs/ reorg below;
│                                                      due for a rebuild (tools/build_kb.py).
└── sheets/<name>.json                                  One consolidated file per
                                                        docs/PNN_/P##_Data##.* sheet (113
                                                        sheets): axis-grid calibration,
                                                        4 functional regions, title,
                                                        legend, room schedule, wall/door/
                                                        window geometry, room numbers
                                                        (each mapped to its grid-line
                                                        position), stairs. First-pass/
                                                        approximate. See
                                                        kb/sheets/README.md and
                                                        .claude/skills/process-pnn-
                                                        sheets/SKILL.md for the full
                                                        pipeline that builds it.
tools/
├── build_kb.py                                         (Re)builds kb/catalog.json;
│                                                      re-extracts PDF text when a
│                                                      source file's hash changes.
├── sheet_io.py                                         Shared read-merge-write I/O
│                                                      helper for kb/sheets/<name>.json --
│                                                      every tool below that touches a
│                                                      PNN_ sheet uses it.
├── calibrate_axis.py                                   Library (no CLI): calibrates a
│                                                      sheet's pixel coordinates to
│                                                      meters from its own axis-grid
│                                                      tick circles, OCR-anchors them to
│                                                      the sheet's real axis-number/
│                                                      letter labels, and maps any pixel
│                                                      position to the grid line(s) it
│                                                      sits between (grid_ref()). Used by
│                                                      extract_geometry.py and others.
├── detect_regions.py                                   Finds each sheet's 4 functional
│                                                      region bboxes (title block,
│                                                      building layout, legend,
│                                                      schedule) -> kb/sheets/<name>.json
│                                                      "regions".
├── extract_geometry.py                                 Traces wall/door/window geometry
│                                                      out of one docs/PNN_/ floor-plan
│                                                      sheet (OpenCV line detection) ->
│                                                      kb/sheets/<name>.json "walls"/
│                                                      "openings" (+ "calibration"/
│                                                      "image_size"). Also supports a
│                                                      legacy explicit-output mode for
│                                                      the broader non-PNN_ set (see
│                                                      batch_extract_geometry.py).
├── clean_geometry.py                                    Straightens jagged wall
│                                                      endpoints, bridges spurious
│                                                      gaps between wall pieces that
│                                                      should be one continuous run,
│                                                      and closes any gap between a
│                                                      wall and its adjoining door/
│                                                      window -- run right after
│                                                      extract_geometry.py, before
│                                                      render_kb.py.
├── batch_extract_geometry.py                           Runs extract_geometry.py's
│                                                      legacy mode over every floor-
│                                                      plan-sheet image captioned in
│                                                      kb/images/ EXCEPT PNN_ sheets
│                                                      (which go through
│                                                      extract_geometry.py --batch
│                                                      directly) -- writes plain
│                                                      kb/geometry/<name>.json, not
│                                                      consolidated. Currently finds
│                                                      nothing to run on: its caption-
│                                                      type lookup needs kb/images/,
│                                                      which no longer exists (same
│                                                      gap as add_title_translation.py).
├── merge_geometry_into_dxf.py                          (Optional/manual) Merges one
│                                                      sheet's extracted geometry into
│                                                      an existing dxf/ file as new
│                                                      WALLS-AUTO/DOORS-AUTO/WINDOWS-
│                                                      AUTO layers.
├── add_title_translation.py                            Copies each sheet's RU/EN title
│                                                      from its (now-removed) kb/images/
│                                                      caption -- currently a no-op, see
│                                                      kb/sheets/README.md.
├── extract_legend.py                                    Legacy: regenerates
│                                                      kb/legend.json from the now-
│                                                      removed kb/images/*.md captions'
│                                                      "## Legend" sections -- currently
│                                                      a no-op, superseded by
│                                                      extract_legend_region.py below.
├── render_overlay.py                                    Legacy: final QA overlay (walls/
│                                                      doors/windows + title translation)
│                                                      for the pre-consolidation
│                                                      kb/geometry/ layout -- superseded
│                                                      by render_kb.py below for
│                                                      docs/PNN_/ sheets.
├── extract_legend_region.py                             OCRs each sheet's own legend
│                                                      box (its region bbox from
│                                                      detect_regions.py) ->
│                                                      kb/sheets/<name>.json
│                                                      "legend_entries", each with a
│                                                      mechanical English gloss.
├── extract_rooms.py                                    OCRs each sheet's room-schedule
│                                                      table (outside the calibrated
│                                                      plan outline) ->
│                                                      kb/sheets/<name>.json "rooms".
├── extract_room_labels.py                              OCRs each sheet's in-plan room-
│                                                      number labels, matching them to
│                                                      "rooms" schedule entries by
│                                                      number; adds "room_labels" (each
│                                                      with a "grid" position) and
│                                                      "locations" to matched entries.
├── detect_stairs.py                                    Finds stair-hatch symbols (tread
│                                                      comb patterns) in the plan
│                                                      geometry; adds "stairs" (each with
│                                                      a "grid" position) to
│                                                      kb/sheets/<name>.json. Low
│                                                      recall/imperfect precision.
└── render_kb.py                                        Renders kb/sheets/<name>.json's
                                                        extracted data over a faded copy
                                                        of the source image, for visual
                                                        QA -> render/<name>.jpg. The only
                                                        render step (a prior pixel-level
                                                        overlay step was removed).
docs/
├── PNN_/P01_Data*.jpg .. P99_Data*.jpg              The 113 scanned/exported drawing
│                                                   sheets this pipeline covers. The
│                                                   P<nn> prefix groups sheets by source
│                                                   drawing/level set; Data## is the
│                                                   sheet index within that set.
├── fp/i-have-floor-plans-*.webp                     Reddit-sourced composite "Block
│                                                   B+V+A" sheets -- a separate, lower-
│                                                   resolution family, out of this
│                                                   pipeline's scope.
└── misc/                                            Everything else: site maps,
                                                    photos, PDFs, the saved "General
                                                    Plant Layout.html" page, sites.txt.
```

## Knowledge base

`kb/` holds what's already been extracted from `docs/`, so a future session can
answer "what's in this file" by reading `kb/` instead of re-viewing images and
re-parsing PDFs:

- **`kb/catalog.json`** — one row per `docs/` file: `path`, `kind` (`image` /
  `pdf` / `other`), `bytes`, `sha256`, and `kb_ref` (path to its extracted
  knowledge file, or `null` if not done). Predates the `docs/` reorg into
  `PNN_/`/`fp/`/`misc/` below and the `kb/sheets/` consolidation — due for a
  rebuild (`python3 tools/build_kb.py`).
- **`kb/sheets/<name>.json`** — for each of the 113 `docs/PNN_/P##_Data##.*`
  sheets, everything the automated pipeline has extracted in one
  consolidated file: axis-grid calibration (pixel-to-meter scale + the
  structural grid lines' own number/letter labels), the sheet's 4
  functional regions (title block, building layout, legend, room
  schedule), its title in Russian and English, wall/door/window geometry
  (pixel + per-sheet-local meter coordinates), the room schedule (OCR'd
  room-number -> name, mechanically glossed to English), in-plan room
  labels and stair flights (each mapped to the grid line(s) it sits
  between). First-pass/approximate throughout — see `kb/sheets/README.md`
  for the full schema, method, and known limitations, and
  `.claude/skills/process-pnn-sheets/SKILL.md` for the step-by-step
  pipeline that builds it (also covers running it from scratch, incl. the
  venv/`tesseract` setup these tools need).
  An earlier layout (one file per tool per sheet, in `kb/images/`,
  `kb/pdf/`, `kb/geometry/`, `kb/rooms/`, `kb/legend/`, `kb/regions/`) was
  superseded by this consolidation and removed from the repo; a couple of
  things from that layout can no longer be regenerated as a result (see
  `kb/sheets/README.md`'s "Known limitations" — notably, sheet titles can
  no longer be refreshed from a caption, since none exists anymore).

Captioning (back when `kb/images/` existed) surfaced some things worth
knowing before using `docs/` directly:
- A few filenames are misleading, e.g. `map_ph1_chnpp1.jpg` is actually a
  corridor photo, not a site map.
- Several files are exact duplicates under different names (the three
  `chnpp_phase_ii_map_raw2*.jpg`, the two `main-qimg-*.webp`, some of the
  `i-have-floor-plans-*.webp`).
- Some images are press photos (credited to RFE/RL), not technical drawings.
- The `P99_Data*` sheets depict the destroyed Unit 4 building post-accident
  (collapse/rubble annotations, the "МАМОНТ" beam supports).
- Several `Screenshot *.png` files are captures of an interactive bilingual
  (RU/EN) ChNPP floor-plan viewer — useful as a translation cross-reference.

## Drawing sheet naming convention

The scanned sheets in `docs/` follow a `P<nn>_Data<mm>.jpg` pattern, e.g.
`P41_Data07-2.jpg`:

- **`P<nn>`** — groups sheets into batches of 20: `P01`, `P21`, `P41`, `P61`,
  `P81`. Read as a starting page number, each batch picks up where the last left
  off (`P01` = pages 1–20, `P21` = pages 21–40, and so on), consistent with a
  scanner/export tool batching a single long document. `P99` breaks the clean
  +20 progression (it has only 12 sheets, not 20) and looks like a final,
  overlapping batch covering the tail end of the source document rather than a
  fresh one starting at page 99. This page-batch reading is inferred from the
  filenames, not confirmed against the original source document.
- **`Data<mm>`** — the sheet's index within its batch (`01`–`20`, or `01`–`12`
  for `P99`), not a page or sheet number in the original drawing set.
- **`-2` / `_2` suffix** — seen on the entire `P41` batch (plus one stray
  `P41_Data17_2.jpg` using an underscore instead of a hyphen). Most likely a
  second export/rescan pass of that batch; until compared byte-for-byte against
  a hypothetical un-suffixed `P41_Data*.jpg` batch, treat it as the only copy of
  those sheets, not necessarily a duplicate.

## Known elevations (Units 3/4 block structure)

Working notes on what each elevation in the drawing set corresponds to, built up
from cross-referencing the sheets above. Blocks Б (B), В (V), and А (A) are the
standard ChNPP building-block designations (reactor block, auxiliary/deaerator
block, and the А block housing shared services/control for the unit pair).

| Elevation            | What it turned out to be |
|-----------------------|---------------------------|
| 0.00 m                | Blocks Б, В, А (ground floor — gas circuits, bubbler pool, water treatment, dosimetry room, elevators) |
| 3.00 m                | Blocks Б, В, А — mostly continuing 0.00 m's shafts; А only partly mirrors here |
| 6.00 m                | Blocks Б, В, А — А genuinely diverges (own unit-specific process systems, vertical core) |
| 9.00 m                | Blocks Б, В, А — under-reactor-vessel hall, spent-fuel-channel disposal unit |
| 13.50 m               | Block Б, separate auxiliary spine, Block А — MCP motor floor, decon suite |
| 27.00 m               | Deaerator mezzanine — SKALA computer gallery + Tibr panels ringing both reactor shafts, hot-chamber shaft |
| 29.50 / 31.50 / 31.80 m | Twin-reactor mezzanine (both reactor wells visible) + vent annex |
| 35.50 m               | Blocks Б, В, А — central-hall level, circular reactor/shield projection |
| 39.50 m               | Blocks Б, А — shared roof/central-hall-top, operator room, elevator machine room |
| 43.00 m               | Ventilation center — iodine-filter stacks, serves both units |
| 48.95 m               | Twin-wing vent-plant building |

## Other building blocks found

The elevation table above covers Blocks Б/В/А (the reactor/auxiliary/shared
core of the Unit 3-4 pair). Captioning the `docs/` drawing sheets (see
"Knowledge base") turned up several more buildings in the sheet sets that
aren't in that table yet:

| Block / building | Sheets | What it is |
|---|---|---|
| Block Г (turbine/machine hall) | `P21_Data15-20`, `P81_Data03-13` | Machine hall (Машинный зал) and deaerator rack/bay (Деаэраторная этажерка), mirrored Section 1/2 turbogenerator halls for the two units, elevations roughly -4.80 m to +31.60 m — includes cable galleries, switchgear, main control room (ЦЩУ), control boards (БЩУ), and the BRU-K/deaerator equipment floor. |
| Block ВСРО (water treatment / special systems) | `P61_Data12-19` | Bubbler-pool/ECCS water treatment, main-circulation-pump oil systems, radiochemistry labs, and I&C/metrology repair shops referencing RBMK monitoring systems (Скала, Горбач, Шторм, СУЗ, КГО), elevations -6.00 m to +16.70 m. |
| Здание ХТО (liquid/solid radwaste treatment) | `P81_Data14-20` | Large circular waste tanks (ХО1-ХО6) on lower floors, solid-waste sorting boxes above, topped by an operational hall with cranes, elevations 0.00 m to +18.00 m. |
| Phase II Block А,В (Shelter-adjoining) | `P41_Data13-19` | Directly borders Объект «Укрытие» (the Shelter/sarcophagus over the destroyed Unit 4 reactor). Includes the reactor shaft itself (room 504, Шахта реактора), the spent-fuel pool (room 505, Бассейн выдержки), hot-cell facilities, and SUZ control-rod repair rooms, elevations 0.00 m to +24.00 m. Likely the most relevant sheet range for locating the reactor cavity/sarcophagus boundary. |

These haven't been folded into per-elevation DXF files yet (see Status below)
— the table above is what's known from the sheets, not yet reconstructed
output.

## Source links

See `docs/sites.txt` for the external references used so far:
- World Nuclear Association — Chernobyl accident overview
- `sredmash.wixsite.com/obektukritie` — Shelter/NSC object reference material

## Status / next steps

- [x] Reconstruct a first-pass DXF per block/elevation (`dxf/`), with grid lines,
      room numbers, and transliterated room labels.
- [x] Build a knowledge-base cache (`kb/`) of every `docs/` file so images and
      PDFs don't need to be re-interpreted each session.
- [x] Extract first-pass wall/door/window geometry (`kb/sheets/<name>.json`
      "walls"/"openings") from every `docs/PNN_/` floor-plan sheet via
      automated line detection.
- [x] Calibrate those pixel coordinates to real-world meters
      (per-sheet-local frame) using each sheet's own axis grid.
- [x] Anchor sheets to their own axis-grid labels (OCR'd column numbers/row
      letters, 35/113 sheets anchored on both axes so far) and merge
      extracted wall/door/window geometry into 10 of 27 `dxf/` files as new
      `WALLS-AUTO`/`DOORS-AUTO`/`WINDOWS-AUTO` layers (additive; existing
      layers untouched). See `kb/sheets/README.md` "Merging into dxf/".
- [ ] Fix column-axis tick detection on the low-res `i-have-floor-plans-*`
      sheet family (the only available source for the remaining 17 of 27
      `dxf/` files), then merge them; see `kb/sheets/README.md`.
- [x] Extract first-pass room-number → name → English gloss (consolidated
      into `kb/sheets/<name>.json` "rooms") from each sheet's room-schedule
      table via OCR (1406 entries across 108 of 113 sheets so far;
      yield/accuracy vary a lot by sheet, see `kb/sheets/README.md`).
- [x] OCR in-plan room-number labels and spatially match them to the
      "rooms" schedule entries by number (974 labels, 96 schedule entries
      matched with a drawn pixel position). Room *boundaries/footprints*
      (not just a position) would need much more complete wall detection
      than today's first pass has — tried via flood fill, abandoned, see
      `kb/sheets/README.md`.
- [x] Locate stairs (position, footprint size, run orientation) via a
      stair-hatch detector (`kb/sheets/<name>.json` "stairs"). Rough first
      pass: only 6 flight candidates found across all 113 sheets (vs. 58
      schedule entries tagged "Лестница"), and a spot-check found roughly
      half of those to be real stairs rather than other periodic hatch
      patterns (equipment racks, facade columns) — see
      `kb/sheets/README.md` "Stair detection". Direction of travel (which
      way is up) is not determined.
- [ ] Verify each reconstructed elevation against the photos and documents in
      `docs/`/`kb/` to confirm room/system identification is accurate.
- [ ] Reconstruct DXFs for Block Г, Block ВСРО, and Здание ХТО (see "Other
      building blocks found") — currently only known from `kb/`, not yet in `dxf/`.
- [ ] Fill in elevations/blocks not yet covered by a DXF file.
- [ ] Produce a combined output (e.g. a stitched section view across elevations,
      or a viewer) from the per-elevation DXFs.
