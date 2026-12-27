#!/usr/bin/env python3
"""Regenerate kb/legend.json from the `## Legend` sections in kb/images/*.md.

Run from the repo root:
    python3 tools/extract_legend.py

Each caption may have a `## Legend` section, one bullet per symbol:
    - <symbol/color/icon> — <meaning>
(an em dash `—`, en dash `–`, or plain `-`/`:` also works as the separator).
This script just parses that fixed shape — it never looks at the image
itself, so it's safe to rerun any time a caption's `## Legend` section is
added or edited; it always regenerates kb/legend.json from scratch.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMG_DIR = ROOT / "kb" / "images"
OUT = ROOT / "kb" / "legend.json"

SECTION_RE = re.compile(r"^##\s*Legend\s*$", re.IGNORECASE)
BULLET_RE = re.compile(r"^-\s*(.+?)\s*(?:—|–|-{1,2}>|:)\s*(.+)$")


def parse_legend_section(lines: list[str]) -> list[dict]:
    entries = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            break
        m = BULLET_RE.match(line)
        if m:
            entries.append({"symbol": m.group(1).strip(), "meaning": m.group(2).strip()})
        else:
            print(f"  WARNING: unparsed legend line: {line!r}", file=sys.stderr)
    return entries


def extract_from_file(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if SECTION_RE.match(line.strip()):
            section = []
            for following in lines[i + 1:]:
                if following.strip().startswith("##"):
                    break
                section.append(following)
            return parse_legend_section(section)
    return []


def main() -> None:
    rows = []
    for path in sorted(IMG_DIR.glob("*.md")):
        entries = extract_from_file(path)
        if entries:
            rows.append({
                "source": str(path.relative_to(ROOT)),
                "image": f"{path.stem}.jpg",
                "entries": entries,
            })

    OUT.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    total_entries = sum(len(r["entries"]) for r in rows)
    print(f"kb/legend.json: {len(rows)} sheets with a Legend section, "
          f"{total_entries} entries total")


if __name__ == "__main__":
    main()
