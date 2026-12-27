# CNPP DXF

Reverse engineering of DXF floor-plan/elevation drawings for the Chornobyl Nuclear
Power Plant (ChNPP / CNPP), with a focus on reconstructing the building layout of
Units 3/4 (and the New Safe Confinement / Shelter area over Unit 4) level by level.

The repo has two parts: `docs/`, a collection of reference drawings, photos, and
documents used as source material, and `dxf/`, the reconstructed output — DXF
files, one per building block/elevation, generated with the `ezdxf` Python
library and containing axis grid lines plus room numbers and (transliterated)
room-function labels pulled from the source material in `docs/`.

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
├── ML20234E914.pdf, 21020362.pdf, 22204763445.pdf,
│   e5-4-1.pdf, half_an_hour_after_the_beginning_of_the_accident.pdf
│                                                   Official/technical reference
│                                                   documents (plant description,
│                                                   licensing, accident account).
└── sites.txt                                       Source links used for research.
```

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

## Source links

See `docs/sites.txt` for the external references used so far:
- World Nuclear Association — Chernobyl accident overview
- `sredmash.wixsite.com/obektukritie` — Shelter/NSC object reference material

## Status / next steps

- [x] Reconstruct a first-pass DXF per block/elevation (`dxf/`), with grid lines,
      room numbers, and transliterated room labels.
- [ ] Verify each reconstructed elevation against the photos and documents in
      `docs/` to confirm room/system identification is accurate.
- [ ] Fill in elevations/blocks not yet covered by a DXF file.
- [ ] Produce a combined output (e.g. a stitched section view across elevations,
      or a viewer) from the per-elevation DXFs.
