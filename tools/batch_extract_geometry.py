#!/usr/bin/env python3
"""
Run tools/extract_geometry.py over every docs/ sheet captioned as a
floor-plan-sheet in kb/images/*.md (see kb/geometry/README.md), writing
kb/geometry/<name>.json (+ an overlay PNG for visual QA) for each.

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
            names.append(os.path.splitext(os.path.basename(path))[0])
    return names


def find_doc(name):
    matches = glob.glob(os.path.join(ROOT, "docs", name + ".*"))
    return matches[0] if matches else None


def main():
    names = floorplan_names()
    out_dir = os.path.join(ROOT, "kb/geometry")
    overlay_dir = os.path.join(out_dir, "overlay")
    os.makedirs(overlay_dir, exist_ok=True)

    results = {"ok": [], "failed": [], "missing": []}
    for name in names:
        src = find_doc(name)
        if src is None:
            results["missing"].append(name)
            continue
        out_json = os.path.join(out_dir, name + ".json")
        out_overlay = os.path.join(overlay_dir, name + ".jpg")
        cmd = [
            sys.executable, os.path.join(ROOT, "tools/extract_geometry.py"),
            src, out_json, "--overlay", out_overlay,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            results["failed"].append((name, proc.stderr.strip()[-500:]))
            print(f"FAIL {name}: {proc.stderr.strip()[-200:]}", file=sys.stderr)
            continue
        # tag confidence: the 113 official P##_Data## scans are the
        # validated/tuned template family; everything else (web photos,
        # screenshots, alternate color-coded reprints) is unverified.
        confidence = "high" if P_PREFIX_RE.match(name) else "low"
        with open(out_json) as f:
            data = json.load(f)
        data["confidence"] = confidence
        with open(out_json, "w") as f:
            json.dump(data, f, indent=1)
        results["ok"].append(name)
        print(proc.stderr.strip(), file=sys.stderr)

    print(json.dumps({k: (len(v) if k != "failed" else v) for k, v in results.items()}, indent=1))
    with open(os.path.join(out_dir, "_batch_report.json"), "w") as f:
        json.dump(results, f, indent=1)


if __name__ == "__main__":
    main()
