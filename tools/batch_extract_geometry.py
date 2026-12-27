#!/usr/bin/env python3
"""
Run tools/extract_geometry.py (legacy explicit-output mode) over every
docs/ sheet captioned as a floor-plan-sheet in kb/images/*.md (see
kb/geometry/README.md) EXCEPT the docs/PNN_/P##_Data##.* sheets -- those go
through tools/extract_geometry.py --batch directly now, into the
consolidated kb/sheets/<name>.json (see tools/sheet_io.py and
.claude/skills/process-pnn-sheets/SKILL.md). This script covers the
remaining, broader floor-plan-sheet-captioned set (docs/fp/'s Reddit-
sourced composites, a handful of docs/misc/ site-map/photo files) into the
older, per-tool kb/geometry/<name>.json -- those were never part of the
PNN_ pipeline's scope and aren't consolidated.

Usage: python3 tools/batch_extract_geometry.py
"""
import glob
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

P_PREFIX_RE = re.compile(r"^P\d{2}_Data")


def floorplan_names():
    names = []
    for path in sorted(glob.glob(os.path.join(ROOT, "kb/images/*.md"))):
        with open(path, encoding="utf-8") as f:
            head = f.read(400)
        if "**Type:** floor-plan-sheet" in head:
            name = os.path.splitext(os.path.basename(path))[0]
            if not P_PREFIX_RE.match(name):  # PNN_ sheets: see module docstring
                names.append(name)
    return names


def find_doc(name):
    matches = glob.glob(os.path.join(ROOT, "docs/*", name + ".*"))
    return matches[0] if matches else None


def main():
    names = floorplan_names()
    out_dir = os.path.join(ROOT, "kb/geometry")
    os.makedirs(out_dir, exist_ok=True)

    results = {"ok": [], "failed": [], "missing": []}
    for name in names:
        src = find_doc(name)
        if src is None:
            results["missing"].append(name)
            continue
        out_json = os.path.join(out_dir, name + ".json")
        cmd = [sys.executable, os.path.join(ROOT, "tools/extract_geometry.py"), src, out_json]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            results["failed"].append((name, proc.stderr.strip()[-500:]))
            print(f"FAIL {name}: {proc.stderr.strip()[-200:]}", file=sys.stderr)
            continue
        # tag confidence: these are all non-PNN_ (see floorplan_names above),
        # i.e. the unverified set (web photos, screenshots, alternate
        # color-coded reprints) -- PNN_ sheets are tagged "high" directly by
        # tools/extract_geometry.py --batch instead.
        with open(out_json) as f:
            data = json.load(f)
        data["confidence"] = "low"
        with open(out_json, "w") as f:
            json.dump(data, f, indent=1)
        results["ok"].append(name)
        print(proc.stderr.strip(), file=sys.stderr)

    print(json.dumps({k: (len(v) if k != "failed" else v) for k, v in results.items()}, indent=1))
    with open(os.path.join(out_dir, "_batch_report.json"), "w") as f:
        json.dump(results, f, indent=1)


if __name__ == "__main__":
    main()
