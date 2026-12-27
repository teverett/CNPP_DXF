# CNPP DXF

Reverse engineering of DXF floor-plan/elevation drawings for the Chornobyl Nuclear
Power Plant (ChNPP / CNPP), with a focus on reconstructing the building layout of
Units 3/4 (and the New Safe Confinement / Shelter area over Unit 4) level by level.

This repo is currently a **source-material collection**: reference drawings, photos,
and documents gathered before any DXF parsing/extraction code is written. No DXF
files or tooling exist in the repo yet — everything below documents what has been
collected and what it's for, as a starting point for the actual reverse-engineering
work.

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

- [ ] Obtain actual DXF source files for the plant drawings.
- [ ] Write parsing/extraction tooling (layers, blocks, text labels) once DXFs are
      available.
- [ ] Translate/normalize Cyrillic block and room labels.
- [ ] Cross-reference each elevation against the photos and documents in `docs/`
      to confirm room/system identification.
- [ ] Produce a cleaned, annotated output (per-elevation plans, and/or a combined
      3D/section view).
