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
material in `docs/`. 10 of the 25 files also carry an automated second pass:
wall/door/window geometry traced from the source sheet images and merged in
as additive `WALLS-AUTO`/`DOORS-AUTO`/`WINDOWS-AUTO` layers (see
`kb/geometry/README.md`).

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
├── images/<name>.md                                   One caption per docs/ image.
├── geometry/<name>.json                                Automated wall/door/window
│   │                                                  geometry traced from each floor-
│   │                                                  plan sheet (pixel + meter space,
│   │                                                  first-pass/approximate). See
│   │                                                  kb/geometry/README.md.
│   └── overlay/<name>.jpg                              The matching docs/ image with the
│                                                      extracted walls (blue)/doors (red)/
│                                                      windows (green) drawn on top, and its
│                                                      printed Russian title replaced with
│                                                      English, for visual QA. Regenerate
│                                                      with tools/render_overlay.py --batch.
├── pdf/<name>.txt                                      Extracted text per docs/ PDF.
└── rooms/<name>.json                                   Automated room-number -> Russian
                                                        name -> mechanical English gloss,
                                                        read off each sheet's room-
                                                        schedule table (OCR, first-pass/
                                                        approximate). See kb/rooms/README.md.
tools/
├── build_kb.py                                         (Re)builds kb/catalog.json;
│                                                      re-extracts PDF text when a
│                                                      source file's hash changes.
├── extract_geometry.py                                 Traces wall/door/window geometry
│                                                      out of one docs/ floor-plan sheet
│                                                      (OpenCV line detection), writing
│                                                      a kb/geometry/<name>.json + an
│                                                      overlay image for QA.
├── calibrate_axis.py                                   Calibrates a sheet's pixel
│                                                      coordinates to meters from its
│                                                      own axis-grid tick circles, and
│                                                      OCR-anchors them to the sheet's
│                                                      real axis-number/letter labels;
│                                                      used by extract_geometry.py.
├── batch_extract_geometry.py                           Runs extract_geometry.py over
│                                                      every floor-plan-sheet image
│                                                      captioned in kb/images/.
├── merge_geometry_into_dxf.py                          Merges one sheet's extracted
│                                                      geometry into an existing dxf/
│                                                      file as new WALLS-AUTO/DOORS-
│                                                      AUTO/WINDOWS-AUTO layers.
├── add_title_translation.py                            Copies each sheet's RU/EN title
│                                                      (already translated in its
│                                                      kb/images/ caption) into its
│                                                      kb/geometry/<name>.json.
├── render_overlay.py                                   Renders kb/geometry/overlay/*.jpg:
│                                                      extracted geometry drawn over the
│                                                      source image, with its Russian
│                                                      title OCR-located and replaced by
│                                                      title_en. Run after the two tools
│                                                      above (needs title_en to exist).
├── extract_rooms.py                                    OCRs each sheet's room-schedule
│                                                      table (outside the calibrated
│                                                      plan outline) into
│                                                      kb/rooms/<name>.json.
├── extract_room_labels.py                              OCRs each sheet's in-plan room-
│                                                      number labels, matching them to
│                                                      kb/rooms/ schedule entries by
│                                                      number; adds "room_labels" to
│                                                      kb/geometry/<name>.json and
│                                                      "locations" to matched
│                                                      kb/rooms/<name>.json entries.
└── detect_stairs.py                                    Finds stair-hatch symbols (tread
                                                        comb patterns) in the plan
                                                        geometry; adds "stairs" to
                                                        kb/geometry/<name>.json. Low
                                                        recall/imperfect precision --
                                                        see kb/rooms/README.md.
docs/
├── P01_Data*.jpg, P21_Data*.jpg, P41_Data*.jpg,
│   P61_Data*.jpg, P81_Data*.jpg, P99_Data*.jpg   Scanned/exported drawing sheet sets.
│                                                   The P<nn> prefix groups sheets by
│                                                   source drawing/level set; Data## is
│                                                   the sheet index within that set.
├── General Plant Layout.html (+ _files/)           Saved copy of a plant-layout page
│                                                   (interactive site map / panoramas).
├── map_ph1_chnpp1*.jpg, chnpp_phase_ii_map_raw2*.jpg  Phase 1 / Phase 2 site maps.
├── *.webp, *.gif, *.avif, image*.jpg               Photos of rooms, corridors,
│                                                   control rooms, turbine hall, etc.,
│                                                   used to cross-check drawings against
│                                                   real spaces.
├── 21020362.pdf, 22204763445.pdf, e5-4-1.pdf,
│   half_an_hour_after_the_beginning_of_the_accident.pdf
│                                                   Official/technical reference
│                                                   documents (plant description,
│                                                   licensing, accident account).
└── sites.txt                                       Source links used for research.
```

## Knowledge base

`kb/` holds what's already been extracted from `docs/`, so a future session can
answer "what's in this file" by reading `kb/` instead of re-viewing 183 images
and re-parsing 4 PDFs:

- **`kb/catalog.json`** — one row per `docs/` file: `path`, `kind` (`image` /
  `pdf` / `other`), `bytes`, `sha256`, and `kb_ref` (path to its extracted
  knowledge file, or `null` if not done).
- **`kb/images/<name>.md`** — a caption per image, written by actually viewing
  it: what it depicts, any legible text/room numbers/labels (Cyrillic
  transliterated and glossed), and, for drawing sheets, which building
  block/elevation/system it appears to show. All 183 images in `docs/` are
  captioned.
  When a sheet has a visible legend/key box ("Условные обозначения",
  room-color coding, instrument-icon key, etc.), the caption also includes a
  structured `## Legend` section, one bullet per symbol:
  `- <symbol/color/icon> — <meaning (Cyrillic original, English gloss)>`,
  e.g. `- red room number — Помещ. I подзоны Ку>6.4 мР/ч (subzone I, dose
  rate >6.4 mR/h)`. This is in addition to, not instead of, describing the
  legend in prose elsewhere in the caption. Keeping it in this fixed shape
  lets `tools/extract_legend.py` regenerate `kb/legend.json` (all legend
  entries across every sheet) straight from the captions, without
  re-viewing any image — rerun it after adding or editing a `## Legend`
  section.
- **`kb/pdf/<name>.txt`** — plain text extracted from each PDF with
  `pdftotext -layout`. All 4 PDFs have usable text layers, so none needed OCR.
- **`kb/geometry/<name>.json`** — automated wall/door/window geometry traced
  out of each of the 143 floor-plan-sheet images, in both pixel and
  (per-sheet-local) meter coordinates, via OpenCV line detection
  (`tools/extract_geometry.py`) and axis-grid calibration
  (`tools/calibrate_axis.py`). Each file also carries the sheet's own title
  in Russian and English (`title_ru`/`title_en`, copied from its
  `kb/images/` caption by `tools/add_title_translation.py`). First-pass/
  approximate, like the captions — see `kb/geometry/README.md` for method,
  confidence tiers, and limitations.
  These tools need a venv (`python3 -m venv .venv && .venv/bin/pip install
  -r tools/requirements.txt`, plus a system `tesseract` with its `rus`
  language data — see `kb/geometry/README.md` for the exact commands).
- **`kb/rooms/<name>.json`** — OCR'd room-number → Russian name → mechanical
  English gloss, read off each sheet's room-schedule table
  (`tools/extract_rooms.py`). Lower yield/accuracy than the geometry
  calibration above (dense small text is a harder OCR target than isolated
  axis digits) — see `kb/rooms/README.md` for method and limitations.
  Separately, `tools/extract_room_labels.py` OCRs the (large, bold, easy)
  room-number labels drawn *inside* the floor plan itself (1152 found
  across 143 sheets) and spatially matches each to a `kb/rooms/` schedule
  entry by number, adding a `"locations"` (pixel position) list to the
  167 schedule entries that matched — see `kb/rooms/README.md` "In-plan
  room labels and spatial matching" for what this does and doesn't cover
  (a position, not a room boundary/footprint). Also separately,
  `tools/detect_stairs.py` looks for the stair-hatch tread pattern directly
  in the plan geometry, adding a `"stairs"` array (footprint, size, run
  orientation) to `kb/geometry/<name>.json` — a much rougher first pass
  (8 flights found across all 143 sheets, roughly half confirmed real on a
  spot check) — see `kb/rooms/README.md` "Stair detection".

Run `python3 tools/build_kb.py` to refresh `kb/catalog.json`: it re-hashes every
file in `docs/`, re-extracts a PDF's text only if its hash changed, and leaves
existing image captions alone (captioning an image means actually looking at
it, so it's not something the script can redo on its own — write/update
`kb/images/<name>.md` by hand or via an agent, then rerun the script to pick it
up in the catalog).

Captioning surfaced some things worth knowing before using `docs/` directly:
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
- [x] Extract first-pass wall/door/window geometry (`kb/geometry/`) from every
      floor-plan sheet via automated line detection.
- [x] Calibrate `kb/geometry/` pixel coordinates to real-world meters
      (per-sheet-local frame) using each sheet's own axis grid.
- [x] Anchor sheets to their own axis-grid labels (OCR'd column numbers/row
      letters, 36/143 sheets anchored on both axes so far) and merge
      extracted wall/door/window geometry into 10 of 25 `dxf/` files as new
      `WALLS-AUTO`/`DOORS-AUTO`/`WINDOWS-AUTO` layers (additive; existing
      layers untouched). See `kb/geometry/README.md` "Merging into dxf/".
- [ ] Fix column-axis tick detection on the low-res `i-have-floor-plans-*`
      sheet family (the only available source for the remaining 15 of 25
      `dxf/` files), then merge them; see `kb/geometry/README.md`.
- [x] Extract first-pass room-number → name → English gloss (`kb/rooms/`)
      from each sheet's room-schedule table via OCR (1369 entries across
      143 sheets so far; yield/accuracy vary a lot by sheet, see
      `kb/rooms/README.md`).
- [x] OCR in-plan room-number labels and spatially match them to `kb/rooms/`
      schedule entries by number (1152 labels, 167 schedule entries matched
      with a drawn pixel position). Room *boundaries/footprints* (not just a
      position) would need much more complete wall detection than today's
      first pass has — tried via flood fill, abandoned, see
      `kb/rooms/README.md`.
- [x] Locate stairs (position, footprint size, run orientation) via a
      stair-hatch detector (`kb/geometry/` "stairs"). Rough first pass: only
      8 flight candidates found across all 143 sheets (vs. ~65 schedule
      entries tagged "Лестница"), and a spot-check found roughly half of
      those 8 to be real stairs rather than other periodic hatch patterns
      (equipment racks, facade columns) — see `kb/rooms/README.md` "Stair
      detection". Direction of travel (which way is up) is not determined.
- [ ] Verify each reconstructed elevation against the photos and documents in
      `docs/`/`kb/` to confirm room/system identification is accurate.
- [ ] Reconstruct DXFs for Block Г, Block ВСРО, and Здание ХТО (see "Other
      building blocks found") — currently only known from `kb/`, not yet in `dxf/`.
- [ ] Fill in elevations/blocks not yet covered by a DXF file.
- [ ] Produce a combined output (e.g. a stitched section view across elevations,
      or a viewer) from the per-elevation DXFs.
