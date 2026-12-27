#!/usr/bin/env python3
"""
Extract the room-schedule table (Экспликация помещений: room number -> name)
from a floor-plan sheet into kb/rooms/<name>.json, with a best-effort
mechanical English gloss per entry.

Unlike the axis-grid digit/letter OCR in tools/calibrate_axis.py, this reads
full Cyrillic words, which gives tesseract far more context -- accuracy is
noticeably better, though still imperfect (see kb/rooms/README.md).

Method:
  1. Find the sheet's own building outline using its calibrated axis-grid
     tick extent (tools/calibrate_axis.py) -- tighter than the (deliberately
     generous, "only ever shrinks") plan bbox tools/extract_geometry.py uses
     for wall detection. There, including a sliver of real table content
     inside "the plan" barely matters (table text fails the wall/line-length
     filters anyway); here it would discard real table rows outright, which
     matters a lot more than the reverse (treating a sliver of real plan as
     "outside" just means scanning a bit of empty margin -- plan content
     essentially never matches the room-entry regex below).
  2. OCR each margin strip outside that outline SEPARATELY (right column,
     bottom band, left/top margin -- whichever are non-trivial; the table
     sits in one of these on every template seen) rather than the whole
     sheet in one pass: tesseract segments a narrow or distant region far
     more reliably on its own than competing with the busy plan content for
     layout analysis in a single full-page pass (confirmed empirically --
     accuracy on a side-column table in particular). Group words into lines
     via tesseract's own (block, par, line).
  3. A table row reads as "NNN<description>NNN<description>..." on one
     physical line when the table has multiple side-by-side column groups
     (common on these sheets) -- split each kept line on repeated
     `<room-number-pattern> <text>` segments instead of assuming one entry
     per line.
  4. Gloss each entry's Russian text with a hand-built dictionary of
     recurring architectural/technical terms seen across this project
     (whole phrases first, then word-by-word for the remainder) -- this is
     mechanical substitution, NOT fluent translation; many entries will
     come out as a rough, part-English/part-Russian gloss. Flagged as such
     in the output (`en_confidence`).

Usage:
  python3 tools/extract_rooms.py docs/P21_Data09.jpg kb/rooms/P21_Data09.json
"""
import argparse
import glob
import json
import os
import re
import sys

import cv2
import pytesseract

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extract_geometry import crop_for  # noqa: E402
from calibrate_axis import calibrate  # noqa: E402

NUMBER = r"\d{2,4}(?:/[\d,\-]+)?"
SEGMENT_RE = re.compile(rf"({NUMBER})\s+(.+?)(?=\s{NUMBER}\s|$)")
# a prefilter only -- the line doesn't need to START this way (full-page OCR
# sometimes merges a stray leading fragment from an adjacent column/stamp
# box onto an otherwise-good table row), just contain it somewhere.
LINE_HAS_ENTRY_RE = re.compile(rf"{NUMBER}\s+[А-ЯЁ]")

# Mechanical RU->EN gloss dictionary: longer phrases first so they match
# before their component words do. Covers recurring architectural/technical
# vocabulary seen across this project's sheets (corridors, shafts, labs,
# pump/electrical rooms, sanitary rooms, stairs, etc.) -- NOT exhaustive,
# and NOT fluent: unmatched words are left in Russian rather than guessed.
PHRASES = [
    ("электрокабельная шахта", "electrical cable shaft"),
    ("кабельная шахта", "cable shaft"),
    ("шахта коммуникаций", "utility shaft"),
    ("монтажно-демонтажная шахта", "assembly/disassembly shaft"),
    ("монтажно демонтажная шахта", "assembly/disassembly shaft"),
    ("щитовое помещение", "panel room"),
    ("насосная станция", "pump station"),
    ("насосная уплотнения", "seal pump room"),
    ("умывальник мужского санузла", "men's washroom"),
    ("умывальник женского санузла", "women's washroom"),
    ("санузел мужской", "men's restroom"),
    ("санузел женский", "women's restroom"),
    ("санузел \"грязный\"", "restroom (\"dirty\" zone)"),
    ("санузел \"чистый\"", "restroom (\"clean\" zone)"),
    ("коридор \"чистый\"", "corridor (\"clean\" zone)"),
    ("коридор \"грязный\"", "corridor (\"dirty\" zone)"),
    ("коридор условно \"грязный\"", "corridor (conditionally \"dirty\" zone)"),
    ("коридор обслуживания", "service corridor"),
    ("коридор трубопроводов", "pipe corridor"),
    ("транспортный коридор", "transport corridor"),
    ("шинный коридор", "busbar corridor"),
    ("лестница \"грязная\"", "stairs (\"dirty\" zone)"),
    ("лестница \"чистая\"", "stairs (\"clean\" zone)"),
    ("сухой саншлюз", "dry sanitary airlock"),
    ("помещение резервное", "spare room"),
    ("резервное помещение", "spare room"),
    ("экспресс-лаборатория", "express laboratory"),
    ("лаборатория газовая", "gas laboratory"),
    ("лаборатория малосолевых проб", "low-salinity sample laboratory"),
    ("помещение датчиков", "sensor room"),
    ("помещение щитовой", "panel room"),
    ("помещение пробоотбора", "sampling room"),
    ("пом. пробоотбора", "sampling room"),
    ("вентильная камера", "valve chamber"),
    ("бокс компрессоров", "compressor bay"),
    ("бокс насоса", "pump bay"),
    ("бокс фильтров", "filter bay"),
    ("бокс выпарных аппаратов", "evaporator bay"),
    ("бассейн выдержки", "holding pool"),
    ("бассейн барботера", "bubbler pool"),
    ("шахта реактора", "reactor shaft"),
    ("шахта электрокабелей", "electrical cable shaft"),
    ("шахта труб", "pipe shaft"),
    ("помещение приводов", "actuator room"),
    ("дозиметрии", "dosimetry"),
    ("помещение дозиметрии", "dosimetry room"),
    ("электрощитовая", "electrical switchboard room"),
    ("насосная станция пожаротушения", "fire-pump station"),
    ("насосная станция пожаротуш", "fire-pump station"),
]

WORDS = {
    "помещение": "room",
    "помещ": "room",
    "коридор": "corridor",
    "лестница": "stairs",
    "лифт": "elevator",
    "шахта": "shaft",
    "насосная": "pump room",
    "насос": "pump",
    "насосов": "pumps",
    "бокс": "box/bay",
    "кладовая": "storeroom",
    "санузел": "restroom",
    "умывальник": "washroom",
    "электрощитовая": "switchboard room",
    "лаборатория": "laboratory",
    "вентиляция": "ventilation",
    "вентильная": "valve",
    "вентиляционная": "ventilation",
    "камера": "chamber",
    "фильтров": "filters",
    "фильтр": "filter",
    "компрессоров": "compressors",
    "компрессор": "compressor",
    "трубопроводов": "pipelines",
    "трубопроводный": "pipeline",
    "электрокабельная": "electrical cable",
    "кабельная": "cable",
    "кабельный": "cable",
    "кабельное": "cable",
    "коммуникаций": "utilities",
    "грязная": "dirty",
    "грязный": "dirty",
    "чистая": "clean",
    "чистый": "clean",
    "резервное": "spare",
    "резервная": "spare",
    "резервный": "spare",
    "обслуживания": "service",
    "управления": "control",
    "газовая": "gas",
    "мужской": "men's",
    "женский": "women's",
    "мужского": "men's",
    "женского": "women's",
    "монтажная": "assembly",
    "демонтажная": "disassembly",
    "щитовое": "panel",
    "щитовая": "panel",
    "гардероб": "locker room",
    "душевая": "shower room",
    "душевые": "showers",
    "тамбур": "vestibule",
    "приямок": "pit",
    "сборки": "assembly",
    "ремонта": "repair",
    "ремонтного": "repair",
    "контактного": "contact",
    "аппарата": "apparatus",
    "конденсаторов": "condensers",
    "теплообменной": "heat-exchanger",
    "теплообменников": "heat exchangers",
    "охлаждения": "cooling",
    "охлаждающей": "cooling",
    "расхолаживания": "cooldown",
}


# A tightened plan bbox (see tight_plan_bbox) can let the symbol legend
# ("Условные обозначения") and/or the corner credits/stamp box into the OCR
# scan region alongside the real room-schedule table, and since those often
# sit on the same physical row as a table entry, tesseract merges them onto
# one "line" together -- truncate at the first recognizable fragment of
# either rather than reject the whole (otherwise-good) entry.
STOP_PHRASES_RE = re.compile(
    "|".join([
        r"подзон", r"мр\s*/?\s*ч", r"\bфд\b", r"бдмг", r"бдаб", r"бад\b",
        r"блок\s*бс[рл]", r"условн\w*\s+обозначен", r"компьютерн\w*\s+разработ",
        r"союзтехэнерго", r"дэс\s*цщкрб", r"шигера", r"выполнил\s+на\s+основе",
        r"©\s*\d{4}",
    ]),
    re.IGNORECASE,
)


def clean_description(desc):
    m = STOP_PHRASES_RE.search(desc)
    if m:
        desc = desc[:m.start()]
    return desc.strip(" -—_`'\"")


def gloss(text_ru):
    s = text_ru.lower()
    hits = []
    for ru, en in PHRASES:
        if ru in s:
            hits.append(en)
            s = s.replace(ru, " ")
    leftover_words = []
    for tok in re.findall(r"[а-яё\"']+", s):
        tok_clean = tok.strip("\"'")
        if tok_clean in WORDS:
            hits.append(WORDS[tok_clean])
        elif len(tok_clean) > 1:
            leftover_words.append(tok_clean)
    if not hits:
        return None, "none"
    confidence = "partial" if leftover_words else "mechanical"
    return " / ".join(dict.fromkeys(hits)), confidence


def ocr_lines(gray, x_off=0, y_off=0):
    """OCR one (sub-)image, grouping words into lines via tesseract's own
    (block, par, line) numbering; returned box coordinates are offset back
    into the ORIGINAL full-image frame the caller cropped `gray` out of."""
    data = pytesseract.image_to_data(gray, lang="rus", config="--psm 6",
                                      output_type=pytesseract.Output.DICT)
    n = len(data["text"])
    lines = {}
    for i in range(n):
        txt = data["text"][i].strip()
        if not txt:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
        lines.setdefault(key, {"words": [], "boxes": []})
        lines[key]["words"].append(txt)
        lines[key]["boxes"].append((x + x_off, y + y_off, w, h))
    return list(lines.values())


def margin_strips(bbox, shape, min_size=40):
    """Up to 4 crop rectangles (x0,y0,x1,y1) for whatever lies outside
    `bbox` on each side -- the room-schedule table sits in one of these on
    every template seen (right column, full-width bottom band, top-left
    box, ...). OCR'd separately per strip (see module docstring for why:
    tesseract segments a narrow/distant region far more reliably when it
    isn't competing with the busy plan content in the same single pass)."""
    h, w = shape
    if bbox is None:
        return [(0, 0, w, h)]
    x0, y0, x1, y1 = (int(v) for v in bbox)
    strips = []
    if w - x1 >= min_size:
        strips.append((x1, 0, w, h))
    if x0 >= min_size:
        strips.append((0, 0, x0, h))
    if h - y1 >= min_size:
        strips.append((0, y1, w, h))
    if y0 >= min_size:
        strips.append((0, 0, w, y0))
    return strips


def tight_plan_bbox(cal, shape):
    """A tighter building-outline estimate than extract_geometry.py's own
    refine_plan_bbox: uses the calibrated tick extent and band_center
    directly on whichever axes are OCR-anchored, without comparing against
    (and falling back to the laxer of) the fixed per-template crop fraction.
    See the module docstring for why that trade (tighter, but with no safety
    net against a bad calibration) is the right one for text extraction."""
    h, w = shape
    cx = cal.get("x") if cal else None
    cy = cal.get("y") if cal else None
    has_cx = cx and cx.get("tick_px") and cx.get("anchor", {}).get("anchored")
    has_cy = cy and cy.get("tick_px") and cy.get("anchor", {}).get("anchored")
    if not (has_cx or has_cy):
        return None

    x0, y0, x1, y1 = 0, 0, w, h
    if has_cx:
        m = cx["module_px"]
        x0 = max(x0, min(cx["tick_px"]) - m)
        x1 = min(x1, max(cx["tick_px"]) + m)
        band = cx["band_center"]
        if band <= h / 2:
            y0 = max(y0, band - m * 0.5)
        else:
            y1 = min(y1, band + m * 0.5)
    if has_cy:
        m = cy["module_px"]
        y0 = max(y0, min(cy["tick_px"]) - m)
        y1 = min(y1, max(cy["tick_px"]) + m)
        band = cy["band_center"]
        if band <= w / 2:
            x0 = max(x0, band - m * 0.5)
        else:
            x1 = min(x1, band + m * 0.5)
    return x0, y0, x1, y1


def extract(image_path):
    bgr = cv2.imread(image_path)
    if bgr is None:
        raise SystemExit(f"could not read {image_path}")
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    crop = crop_for(image_path)
    cal = calibrate(gray, crop)
    bbox = tight_plan_bbox(cal, gray.shape)
    h, w = gray.shape

    strips = margin_strips(bbox, gray.shape)
    # BATCH_CROPS' own "excludes" boxes (tools/extract_geometry.py) are
    # known-non-plan regions by template regardless of whether calibration
    # succeeded on this particular sheet (e.g. P99's top-left schedule-table
    # box) -- always scan those too, not just the calibration-derived margins.
    for (ex0, ex1, ey0, ey1) in crop[4]:
        strips.append((int(ex0 * w), int(ey0 * h), int(ex1 * w), int(ey1 * h)))

    lines = []
    for (sx0, sy0, sx1, sy1) in strips:
        lines.extend(ocr_lines(gray[sy0:sy1, sx0:sx1], x_off=sx0, y_off=sy0))

    entries = []
    seen = set()
    for line in lines:
        text = " ".join(line["words"])
        text = re.sub(r"[|_`]", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        if not LINE_HAS_ENTRY_RE.search(text):
            continue
        for m in SEGMENT_RE.finditer(text):
            number = m.group(1)
            desc = m.group(2).strip(" -—_`'\"")
            desc = re.sub(r"\s+", " ", desc)
            desc = clean_description(desc)
            # drop pure OCR noise: require at least one real (3+ letter)
            # Cyrillic word, not just stray single-letter fragments
            if not re.search(r"[а-яёА-ЯЁ]{3,}", desc):
                continue
            dedupe_key = (number, desc)
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            en, conf = gloss(desc)
            entries.append({
                "number": number,
                "text_ru": desc,
                "text_en_gloss": en,
                "en_confidence": conf,
            })
    return entries


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("out_json")
    ap.add_argument("--batch", action="store_true")
    args = ap.parse_args()

    if args.batch:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        out_dir = os.path.join(root, "kb/rooms")
        os.makedirs(out_dir, exist_ok=True)
        n_ok = n_fail = 0
        for geom_path in sorted(glob.glob(os.path.join(root, "kb/geometry/*.json"))):
            name = os.path.splitext(os.path.basename(geom_path))[0]
            if name == "_batch_report":
                continue
            matches = glob.glob(os.path.join(root, "docs", name + ".*"))
            if not matches:
                n_fail += 1
                continue
            try:
                entries = extract(matches[0])
            except Exception as e:  # noqa: BLE001
                print(f"FAIL {name}: {e}", file=sys.stderr)
                n_fail += 1
                continue
            out_path = os.path.join(out_dir, name + ".json")
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump({"source": matches[0], "rooms": entries}, f, indent=1, ensure_ascii=False)
            print(f"{name}: {len(entries)} room entries", file=sys.stderr)
            n_ok += 1
        print(json.dumps({"ok": n_ok, "failed": n_fail}))
    else:
        entries = extract(args.image)
        with open(args.out_json, "w", encoding="utf-8") as f:
            json.dump({"source": args.image, "rooms": entries}, f, indent=1, ensure_ascii=False)
        print(f"{args.image}: {len(entries)} room entries", file=sys.stderr)


if __name__ == "__main__":
    main()
