"""
Shared per-sheet consolidated JSON I/O.

kb/sheets/<name>.json holds EVERY tool's output for one docs/P##_Data##.*
sheet in a single file -- regions, calibration, geometry (walls/openings),
title, legend, room schedule -- instead of one file per tool per sheet
scattered across kb/regions/, kb/geometry/, kb/legend/, kb/rooms/ (the
earlier layout). Each tool loads the existing file (if any), updates just
its own top-level key(s), and writes the whole thing back, so tools can run
in any order except where one tool's OWN section depends on another's (see
.claude/skills/process-pnn-sheets/SKILL.md for that order).

Schema (keys populated by which tool, see SKILL.md step numbers):
{
  "source": "docs/<name>.*",                    # every tool, set once
  "image_size": {"width", "height"},             # step 1 (extract_geometry.py)
  "confidence": "high"|"low",                    # step 1 (batch_extract_geometry.py)
  "coord_space": "...", "method": "...",         # step 1 (extract_geometry.py)
  "calibration": {"x": {...}, "y": {...}},       # step 1 (extract_geometry.py)
  "title_ru": "...", "title_en": "...",
  "title_source": "kb/images/<name>.md",         # step 3 (add_title_translation.py)
  "regions": {"title_block", "building_layout",
              "legend", "schedule"},             # step 2 (detect_regions.py)
  "walls": [...], "openings": [...],             # step 6 (extract_geometry.py)
  "room_labels": [...],                          # step 6 (extract_room_labels.py)
  "stairs": [...],                               # step 6 (detect_stairs.py)
  "legend_entries": [...],                       # step 4 (extract_legend_region.py)
  "rooms": [{"number", "text_ru", "text_en_gloss",
             "en_confidence", "locations"}, ...] # step 5 + step 6 (extract_rooms.py,
                                                  # extract_room_labels.py adds "locations")
}
"""
import glob
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHEETS_DIR = os.path.join(ROOT, "kb/sheets")
# All 113 docs/P##_Data##.* sheets live under this subdirectory (docs/ also
# has fp/ -- the Reddit-sourced composite family -- and misc/ -- everything
# else: PDFs, photos, site maps -- neither in this pipeline's scope, see
# SKILL.md "Scope").
DOCS_DIR = os.path.join(ROOT, "docs/PNN_")


def name_of(image_path):
    return os.path.splitext(os.path.basename(image_path))[0]


def sheet_path(name):
    return os.path.join(SHEETS_DIR, name + ".json")


def find_doc(name):
    """The sheet's own docs/PNN_/<name>.* path, relative to the repo root
    (matching how every tool here has always recorded "source"), or None."""
    matches = glob.glob(os.path.join(DOCS_DIR, name + ".*"))
    return os.path.relpath(matches[0], ROOT) if matches else None


def load_sheet(name):
    path = sheet_path(name)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_sheet(name, data):
    os.makedirs(SHEETS_DIR, exist_ok=True)
    with open(sheet_path(name), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)


def update_sheet(name, **fields):
    """Load the existing consolidated file (if any), overwrite just the
    given top-level keys, and save it back -- the standard read-merge-write
    pattern every tool in this pipeline uses."""
    data = load_sheet(name)
    data.update(fields)
    save_sheet(name, data)
    return data


def sheet_names():
    """Every docs/PNN_/P##_Data##.* basename (no extension) -- the scope
    this project's tooling covers, see SKILL.md "Scope"."""
    return sorted(
        name_of(p) for p in glob.glob(os.path.join(DOCS_DIR, "P[0-9][0-9]_Data*"))
    )
