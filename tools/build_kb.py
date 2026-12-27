#!/usr/bin/env python3
"""Build/refresh kb/catalog.json from docs/ and kb/images/*.md, kb/pdf/*.txt.

Run from the repo root:
    python3 tools/build_kb.py

What it does:
- Walks docs/ (skips the saved-webpage asset folder), hashing every file.
- For each .pdf, extracts text with `pdftotext -layout` into kb/pdf/<stem>.txt
  (skipped if the source file's hash hasn't changed since the last run).
- For each image, looks for a hand-written caption at kb/images/<stem>.md
  (written separately, since captioning an image requires actually looking at
  it) and records whether one exists yet.
- Writes kb/catalog.json: one row per docs/ file with path, sha256, size,
  kind, and a pointer to its kb/ knowledge file (or null if not extracted
  yet), so a future session can look up what's already known about a file
  without re-reading or re-interpreting it.
"""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
KB = ROOT / "kb"
PDF_OUT = KB / "pdf"
IMG_OUT = KB / "images"
CATALOG = KB / "catalog.json"

SKIP_DIR_NAMES = {"General Plant Layout_files"}

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".avif", ".gif"}
PDF_EXTS = {".pdf"}


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_pdf_text(path: Path, out_path: Path) -> None:
    result = subprocess.run(
        ["pdftotext", "-layout", str(path), "-"],
        capture_output=True,
    )
    text = result.stdout.decode("utf-8", "replace")
    if len(text.strip()) < 20:
        print(f"  WARNING: {path.name} has little/no text layer; OCR it manually "
              f"(pdftoppm + tesseract) and save the result to {out_path}", file=sys.stderr)
        return
    out_path.write_text(text, encoding="utf-8")


def load_existing_catalog() -> dict:
    if CATALOG.exists():
        return {row["path"]: row for row in json.loads(CATALOG.read_text())}
    return {}


def main() -> None:
    PDF_OUT.mkdir(parents=True, exist_ok=True)
    IMG_OUT.mkdir(parents=True, exist_ok=True)

    existing = load_existing_catalog()
    rows = []

    for path in sorted(DOCS.rglob("*")):
        if path.is_dir():
            continue
        if any(part in SKIP_DIR_NAMES for part in path.relative_to(DOCS).parts):
            continue

        rel = str(path.relative_to(ROOT))
        ext = path.suffix.lower()
        digest = sha256_of(path)
        prev = existing.get(rel)
        stem = path.stem

        if ext in PDF_EXTS:
            kind = "pdf"
            kb_file = PDF_OUT / f"{stem}.txt"
            kb_ref = str(kb_file.relative_to(ROOT))
            if not kb_file.exists() or not prev or prev.get("sha256") != digest:
                print(f"extracting text: {rel}")
                extract_pdf_text(path, kb_file)
            has_kb = kb_file.exists()
        elif ext in IMAGE_EXTS:
            kind = "image"
            kb_file = IMG_OUT / f"{stem}.md"
            kb_ref = str(kb_file.relative_to(ROOT))
            has_kb = kb_file.exists()
        else:
            kind = "other"
            kb_ref = None
            has_kb = False

        rows.append({
            "path": rel,
            "kind": kind,
            "bytes": path.stat().st_size,
            "sha256": digest,
            "kb_ref": kb_ref if has_kb else None,
        })

    CATALOG.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    total = len(rows)
    captioned = sum(1 for r in rows if r["kind"] == "image" and r["kb_ref"])
    images = sum(1 for r in rows if r["kind"] == "image")
    pdf_extracted = sum(1 for r in rows if r["kind"] == "pdf" and r["kb_ref"])
    pdfs = sum(1 for r in rows if r["kind"] == "pdf")
    print(f"catalog.json: {total} files "
          f"({captioned}/{images} images captioned, {pdf_extracted}/{pdfs} PDFs extracted)")


if __name__ == "__main__":
    main()
