#!/usr/bin/env python3
"""PDF question paper -> Markdown converter.

Two layouts are detected automatically:
  * Retina LMS  (Unicode Bangla; "Question N", "Your answer", "Correct answer")
  * Udvash      (SutonnyMJ/Bijoy; "Question N", "Solution:", green tick)

Usage:
    python -m pdf2md.converter input.pdf
    python -m pdf2md.converter input.pdf -o output.md --assets assets
    python -m pdf2md.converter input.pdf --renumber  # Q 1, Q 2, ...

Install:
    pip install pymupdf ansibangla
"""

from __future__ import annotations

import argparse
import base64
import os
import re
import sys
import threading
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

import pymupdf

try:  # PDFium decodes Chrome "Type3" Bangla fonts correctly; PyMuPDF does not.
    import pypdfium2 as pdfium
    from pypdfium2 import raw as pdfium_raw
except Exception:  # pragma: no cover
    pdfium = None

try:
    from .mathglyph import repair_markdown
except ImportError:  # pragma: no cover
    from pdf2md.mathglyph import repair_markdown

try:
    from ansibangla.bijoy import convert as bijoy_to_unicode, set_latin_keep
except Exception as exc:  # pragma: no cover
    raise SystemExit(
        "ansibangla is required for Bijoy/SutonnyMJ PDFs.\n"
        "Install it with:  pip install pymupdf ansibangla"
    ) from exc


def collect_latin_words(doc) -> list[str]:
    """English words typed inside SutonnyMJ runs.

    SutonnyMJ stores Bangla on Latin codepoints, so plain ASCII words are
    ambiguous. Protect words also seen in a real Latin font, plus a few
    high-confidence English shapes such as DNA and Bioluminescence. Short
    title-case Bijoy words like Avwg and GB must still be converted.
    """
    latin_font_words = set()
    mj_words = []
    for page in doc:
        for block in page.get_text("dict")["blocks"]:
            if block["type"] != 0:
                continue
            for line in block.get("lines", []):
                for sp in line["spans"]:
                    words = re.findall(r"[A-Za-z][A-Za-z0-9]*", sp["text"])
                    if is_mj(sp["font"]):
                        mj_words.extend(words)
                    else:
                        latin_font_words.update(words)
    # Do not protect single-letter answer labels (A/B/C/D): those same
    # characters can represent Bengali vowels in a Bijoy span.
    mj_seen = set(mj_words)
    keep = {word for word in latin_font_words
            if len(word) > 2 or (len(word) == 2 and word not in mj_seen)}
    for word in mj_words:
        # Bijoy words such as Nvmdwos (ঘাসফড়িং) can look title-cased. A
        # single vowel is not enough evidence that the word is English.
        long_english_name = (len(word) >= 7 and re.fullmatch(r"[A-Z][a-z]+", word)
                             and sum(char in "aeiou" for char in word[1:]) >= 2)
        acronym = (len(word) >= 3 and word.isupper()
                   and (any(char in "AEIOU" for char in word) or word in {"PCR", "RBC", "WBC"}))
        if acronym or long_english_name or word == "pH":
            keep.add(word)
    return sorted(keep)

BN = re.compile(r"[\u0980-\u09ff]")
_PDFIUM = {}   # page number -> [(char, x0, y0, x1, y1)] in PyMuPDF coordinates


def load_pdfium_chars(path):
    """Real (non-generated) characters per page, in logical order."""
    if pdfium is None:
        return {}
    out = {}
    pdf = pdfium.PdfDocument(str(path))
    try:
        for index in range(len(pdf)):
            page = pdf[index]
            height = page.get_height()
            tp = page.get_textpage()
            chars = []
            for k in range(tp.count_chars()):
                if pdfium_raw.FPDFText_IsGenerated(tp.raw, k):
                    continue
                c = tp.get_text_range(k, 1)
                if not c or c in "\r\n":
                    continue
                left, bottom, right, top = tp.get_charbox(k)
                chars.append((c, left, height - top, right, height - bottom))
            out[index] = chars
    finally:
        pdf.close()
    return out


def apply_pdfium_text(page_no, lines):
    """Replace the text of Bangla spans with PDFium's (correct) decoding."""
    chars = _PDFIUM.get(page_no)
    if not chars:
        return
    spans = [sp for ln in lines for sp in ln.spans]
    fixable = [sp for sp in spans if BN.search(sp["text"])]
    if not fixable:
        return
    fixable_ids = {id(sp) for sp in fixable}

    def inside(sp, cx, cy):
        bx0, by0, bx1, by1 = sp["bbox"]
        return bx0 - 0.6 <= cx <= bx1 + 0.6 and by0 - 0.5 <= cy <= by1 + 0.5

    def area(sp):
        bx0, by0, bx1, by1 = sp["bbox"]
        return (bx1 - bx0) * (by1 - by0)

    got = {}
    for item in chars:
        c, x0, y0, x1, y1 = item
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        bangla = bool(BN.search(c)) or c in "\u200c\u200d"
        pool = fixable if bangla else spans
        hits = [sp for sp in pool if inside(sp, cx, cy)]
        best = min(hits, key=area) if hits else None
        if best is None and bangla:
            dist = 12.0
            for sp in fixable:
                bx0, by0, bx1, by1 = sp["bbox"]
                if abs(cy - (by0 + by1) / 2) > 0.6 * max(by1 - by0, 6):
                    continue
                d = max(bx0 - cx, cx - bx1, 0)
                if d < dist:
                    best, dist = sp, d
        if best is not None and id(best) in fixable_ids:
            if not bangla and ord(c[0]) > 127 and c not in best["text"]:
                continue
            got.setdefault(id(best), []).append(item)

    for sp in fixable:
        items = got.get(id(sp))
        if not items:
            continue
        items = [i for i in items if i[0].strip() or True]
        bx0, by0, bx1, by1 = sp["bbox"]
        # Word spaces inside a span are real glyphs in the PDF; put them back
        # where the original text had them (PDFium reports them as generated).
        spaces = [(c["bbox"][0] + c["bbox"][2]) / 2 for c in sp.get("chars", []) if c["c"] == " "]
        pieces = list(items)
        for sx in sorted(spaces, reverse=True):
            at = next((k for k, i in enumerate(pieces)
                       if i[0] != " " and (i[1] + i[3]) / 2 >= sx), len(pieces))
            if 0 < at < len(pieces) and pieces[at - 1][0] != " ":
                pieces.insert(at, (" ", sx, by0, sx, by1))
        text = "".join(i[0] for i in pieces)
        if not BN.search(text):
            continue
        base = sp["origin"][1] if "origin" in sp else by1
        sp["text"] = text
        sp["chars"] = [{"c": c, "bbox": (min(max(x0, bx0), bx1), y0, min(max(x1, bx0), bx1), y1),
                        "origin": (min(max(x0, bx0), bx1), base)}
                       for c, x0, y0, x1, y1 in pieces]


LETTERS = "ABCD"
STATUSES = {"Correct", "Incorrect", "Skipped"}
# PyMuPDF is not thread-safe and ansibangla's Latin-word protection is global.
# Serialize conversions so concurrent uploads cannot interfere with each other.
_CONVERSION_LOCK = threading.RLock()
ZW = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2061\ufeff"), None)
ZW_CHARS = set("\u200b\u200c\u200d\u2061\ufeff")


@dataclass
class Line:
    page: int
    base: float
    x0: float
    x1: float
    y0: float
    y1: float
    spans: list

    @property
    def pos(self):
        return self.page, self.base

    @property
    def raw(self):
        return "".join(s["text"] for s in self.spans)

    @property
    def size(self):
        return max((s["size"] for s in self.spans if s["text"].strip()), default=0.0)


@dataclass
class Question:
    number: int
    status: str = ""
    stem: list = field(default_factory=list)
    options: dict = field(default_factory=dict)
    answer: str = ""
    explanation: list = field(default_factory=list)
    source: list = field(default_factory=list)
    images: list = field(default_factory=list)
    image_warnings: list = field(default_factory=list)
    header: Line | None = None
    first_option: Line | None = None
    solution: Line | None = None


def clean(text: str) -> str:
    """Whitespace cleanup that does not destroy Bangla spacing/conjuncts."""
    text = text.translate(ZW)
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"[ \t\r\n]+", " ", text)
    text = re.sub(r"\s+([।?!,.;:])", r"\1", text)
    text = re.sub(r"\(\s+", "(", text)
    text = re.sub(r"\s+\)", ")", text)
    return text.strip()


SUB = str.maketrans("0123456789+-=()nkm", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₙₖₘ")
SUP = str.maketrans("0123456789+-=()ni", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ")
MATH_CHARS = set(
    "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "+-=*/×÷^_()[]{}<>.,;:!?|√πλμωαβγθΔΣΩ∞→⇒⟶∝≈≠≤≥±°′″"
    "₀₁₂₃₄₅₆₇₈₉⁰¹²³⁴⁵⁶⁷⁸⁹"
)


def drawing_features(page):
    """Thin rules (fraction bars) and radical/vinculum paths on a page."""
    bars, radicals = [], []
    for drawing in page.get_drawings():
        rect = drawing["rect"]
        if rect.width < 1 or rect.height > 20:
            continue
        if rect.height <= 1.6 and 2 <= rect.width <= 150:
            bars.append(rect)
        elif rect.height > 2 and rect.width > 5 and len(drawing["items"]) > 10:
            # Radicals are stroked/filled paths, not simple rectangles.  Keep
            # the full path; a vinculum may extend well past the radical head.
            if any(item[0] in ("c", "l") for item in drawing["items"]):
                radicals.append(rect)
    return bars, radicals


def math_like(text: str, font: str) -> bool:
    if not text.strip() or set(text) <= ZW_CHARS:
        return False
    if any("\u0980" <= ch <= "\u09ff" for ch in text):
        return False
    if any(name in font for name in ("Cambria", "Arial", "Times")):
        return True
    return all(ch in MATH_CHARS or ch.isspace() or ch in ZW_CHARS for ch in text)


def main_metrics(units, size_hint=None):
    """Dominant font size and baseline for a visual row.

    Whitespace-only spans are ignored.  When *size_hint* is supplied, only
    glyphs at that size vote for the baseline; this prevents a group of small
    subscript glyphs from outvoting the actual main-size formula glyphs.
    """
    sizes = {}
    for unit in units:
        if unit["text"].strip() and not set(unit["text"]) <= ZW_CHARS:
            sizes[unit["size"]] = sizes.get(unit["size"], 0) + max(unit["x1"] - unit["x0"], 0.1)
    if size_hint is None:
        size_hint = max(sizes, key=sizes.get)
    bases = {}
    for unit in units:
        if (unit["text"].strip() and not set(unit["text"]) <= ZW_CHARS
                and abs(unit["size"] - size_hint) < 0.2):
            bases[unit["base"]] = bases.get(unit["base"], 0) + max(unit["x1"] - unit["x0"], 0.1)
    main_base = max(bases, key=bases.get) if bases else max(u["base"] for u in units)
    return size_hint, main_base


def local_script_kind(unit, units):
    """Classify one glyph as superscript/subscript from nearby main glyphs.

    A local reference is more reliable than a row-wide font vote: a run of
    three subscript digits must not make the main formula size look small.
    """
    if (not unit["text"].strip() or set(unit["text"]) <= ZW_CHARS
            or not math_like(unit["text"], unit["font"])
            or unit["text"].strip() in set("=\u2260<>\u2264\u2265\u21cc\u2192\u27f6\u00d7")):
        return None
    nearby = []
    for other in units:
        if other is unit or not other["text"].strip() or set(other["text"]) <= ZW_CHARS:
            continue
        if other["size"] < unit["size"] * 1.1:
            continue
        if not any(ch.isalnum() or ch in ")]" for ch in other["text"]):
            continue
        distance = max(other["x0"] - unit["x1"], unit["x0"] - other["x1"], 0)
        if distance <= 45:
            nearby.append(other)
    if not nearby:
        return None
    ref_size = max(other["size"] for other in nearby)
    refs = [other for other in nearby if abs(other["size"] - ref_size) < 0.2]
    if unit["size"] > ref_size * 0.92:
        return None
    ref = min(refs, key=lambda other: abs((other["x0"] + other["x1"]) / 2
                                          - (unit["x0"] + unit["x1"]) / 2))
    ref_center = (ref["y0"] + ref["y1"]) / 2
    center = (unit["y0"] + unit["y1"]) / 2
    if center < ref_center - 0.8:
        return "sup"
    if center > ref_center + 0.4:
        return "sub"
    return None


SUPS, SUPE, SUBS, SUBE = "\ue008", "\ue009", "\ue00a", "\ue00b"
FRS, FRM, FRE, RAD = "\ue000", "\ue001", "\ue002", "\ue003"
STK_A, STK_B, STK_E = "\ue005", "\ue006", "\ue007"


def script_run(items):
    """items: [(text, kind, x0, x1)] -> text with sub/superscript markers."""
    items = sorted(items, key=lambda i: i[2])
    sup = [i for i in items if i[1] == "sup"]
    sub = [i for i in items if i[1] == "sub"]
    if sup and sub:
        sx0, sx1 = min(i[2] for i in sup), max(i[3] for i in sup)
        bx0, bx1 = min(i[2] for i in sub), max(i[3] for i in sub)
        if min(sx1, bx1) - max(sx0, bx0) > 0.5 * min(sx1 - sx0, bx1 - bx0):
            return (STK_A + "".join(i[0] for i in sup) + STK_B
                    + "".join(i[0] for i in sub) + STK_E)
    out, cur = [], None
    for text, kind, _, _ in items:
        if kind == "sub" and cur and cur[1] == "sup" and len(text) == 1 and text.isalpha():
            out.append(cur)
            cur = [text, "plain"]
            continue
        if cur and cur[1] == kind:
            cur[0] += text
        else:
            if cur:
                out.append(cur)
            cur = [text, kind]
    if cur:
        out.append(cur)
    return "".join((SUPS + t + SUPE) if k == "sup" else (SUBS + t + SUBE) if k == "sub" else t
                   for t, k in out)


def script_text(units):
    """Render small raised/lowered glyphs with script markers."""
    units = [u for u in units if u["text"] != "" and not set(u["text"]) <= ZW_CHARS]
    out, run = [], []
    for unit in sorted(units, key=lambda u: (u["x0"], u["order"])):
        kind = local_script_kind(unit, units)
        if kind:
            run.append((unit["text"], kind, unit["x0"], unit["x1"]))
        else:
            if run:
                out.append(script_run(run)); run = []
            out.append(unit["text"])
    if run:
        out.append(script_run(run))
    return "".join(out)


def render_formula_row(units, bars, radicals):
    """Reading-order renderer for one visual row, including math geometry."""
    units = [u for u in units if u["text"] != "" and not set(u["text"]) <= ZW_CHARS]
    kept = []
    for unit in units:
        if not unit["text"].strip():
            covered = False
            for other in units:
                if other is unit or not other["text"].strip() or BN.search(other["text"]):
                    continue
                ox = min(unit["x1"], other["x1"]) - max(unit["x0"], other["x0"])
                oy = min(unit["y1"], other["y1"]) - max(unit["y0"], other["y0"])
                if ox > 0.5 * min(unit["x1"] - unit["x0"], other["x1"] - other["x0"]) and oy > 0:
                    covered = True
                    break
            if covered:
                continue
        kept.append(unit)
    units = kept
    if not units:
        return ""

    main_size, main_base = main_metrics(units)
    row_y0 = min(u["y0"] for u in units)
    row_y1 = max(u["y1"] for u in units)

    fractions, used = [], set()
    for bar in sorted(bars, key=lambda r: r.x0):
        bar_mid = (bar.y0 + bar.y1) / 2
        if not (row_y0 - 1 <= bar_mid <= row_y1 + 1):
            continue
        if bar.x1 < min(u["x0"] for u in units) or bar.x0 > max(u["x1"] for u in units):
            continue
        max_width = max(bar.width * 3, 20)
        num = [u for u in units if u["id"] not in used
               and bar.x0 - 1 <= (u["x0"] + u["x1"]) / 2 <= bar.x1 + 1
               and (u["y0"] + u["y1"]) / 2 < bar_mid
               and (u["x1"] - u["x0"]) <= max_width]
        den = [u for u in units if u["id"] not in used
               and bar.x0 - 1 <= (u["x0"] + u["x1"]) / 2 <= bar.x1 + 1
               and (u["y0"] + u["y1"]) / 2 > bar_mid
               and (u["x1"] - u["x0"]) <= max_width]
        if not num or not den:
            continue
        for unit in num + den:
            used.add(unit["id"])
        radical = any(
            bar.x0 - 18 <= r.x0 <= bar.x0 + 2
            and r.y0 <= bar.y0 + 2 and r.y1 >= bar.y1 - 0.5
            for r in radicals
        )
        fractions.append({
            "mid": bar_mid,
            "x": min([bar.x0] + [u["x0"] for u in num + den]),
            "x1": max([bar.x1] + [u["x1"] for u in num + den]),
            "num": num, "den": den, "radical": radical,
        })

    items = []
    for unit in units:
        if unit["id"] in used:
            continue
        items.append({"x": unit["x0"], "x1": unit["x1"], "order": unit["order"],
                      "unit": unit, "kind": local_script_kind(unit, units)})
    for frac in fractions:
        items.append({"x": frac["x"], "x1": frac["x1"], "order": -1,
                      "fraction": frac, "kind": None})
    items.sort(key=lambda item: (item["x"], item["order"]))

    out, run, previous = [], [], None

    def flush():
        nonlocal run
        if run:
            out.append(script_run(run))
            run = []

    for pos, item in enumerate(items):
        if "fraction" in item:
            flush()
            frac = item["fraction"]
            text = ((RAD if frac["radical"] else "") + FRS + script_text(frac["num"])
                    + FRM + script_text(frac["den"]) + FRE)
            if (frac["mid"] < main_base - 0.55 * main_size and out and out[-1]
                    and out[-1][-1].isalnum()):
                text = SUPS + text + SUPE
        else:
            unit, kind = item["unit"], item["kind"]
            if kind and not run:
                base_ok = (previous is not None and out and not previous.get("forced")
                           and item["x"] - previous["x1"] < 0.6 * main_size
                           and (previous.get("kind") or previous.get("fraction")
                                or (out[-1] and (out[-1][-1].isalnum() or out[-1][-1] in ")]\u2032\u00b0"))))
                if not base_ok:
                    # nuclear notation: scripts sit left of the element symbol
                    nxt = next((o for o in items[pos + 1:] if "unit" in o and not o["kind"] and o["unit"]["text"].strip()), None)
                    base_ok = bool(nxt and nxt["unit"]["text"].strip()[:1].isupper()
                                   and nxt["x"] - item["x1"] < 1.5 * main_size
                                   and (previous is None or not previous.get("forced")
                                        or True))
                if not base_ok:
                    kind = None
                    item["forced"] = True
            if kind:
                run.append((unit["text"], kind, unit["x0"], unit["x1"]))
                previous = item
                continue
            flush()
            text = unit["text"]
        if out and previous is not None:
            prev_text = out[-1]
            gap = item["x"] - previous["x1"]
            limit = (0.5 if previous.get("kind") else 0.22) * main_size
            if (gap > limit and prev_text and not prev_text[-1].isspace() and text
                    and not text[0].isspace() and not (BN.search(prev_text[-1]) and BN.search(text[0]))
                    and not (prev_text.endswith(STK_E) and text[0].isalpha())):
                out.append(" ")
        out.append(text)
        previous = item
    flush()
    text = "".join(out)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\s+([\u0964?!,.;:])", r"\1", text)
    text = re.sub(r"\s+([\u2032\u00b0])", r"\1", text)
    text = re.sub(r"\b([A-Z][a-z]?(?:" + SUBS + r"[^" + SUBE + r"]*" + SUBE + r")?)\s+([A-Z][a-z]?)", r"\1\2", text)
    return text.strip()


def merge_fraction_rows(rows, bars):
    """A fraction's numerator and denominator are separate visual rows; join them."""
    for bar in bars:
        mid = (bar.y0 + bar.y1) / 2

        def hit(unit, above):
            cx, cy = (unit["x0"] + unit["x1"]) / 2, (unit["y0"] + unit["y1"]) / 2
            return (unit["text"].strip() and math_like(unit["text"], unit["font"])
                    and bar.x0 - 1 <= cx <= bar.x1 + 1
                    and ((mid - 16 <= cy < mid) if above else (mid < cy <= mid + 16)))

        up = [i for i, r in enumerate(rows) if any(hit(u, True) for u in r)]
        dn = [i for i, r in enumerate(rows) if any(hit(u, False) for u in r)]
        if not up or not dn:
            continue
        lo, hi = min(up + dn), max(up + dn)
        if hi > lo and hi - lo <= 3:
            rows[lo:hi + 1] = [[u for r in rows[lo:hi + 1] for u in r]]
    return rows


def split_around_inline(units):
    """Cut a Bangla span where a non-Bangla glyph (alpha, beta, ...) sits inside it."""
    changed = True
    while changed:
        changed = False
        for unit in list(units):
            if not BN.search(unit["text"]) or len(unit["chars"]) < 2:
                continue
            for other in units:
                if (other is unit or BN.search(other["text"]) or not other["text"].strip()
                        or not unit["x0"] + 1 < other["x0"] < unit["x1"] - 1
                        or other["x1"] > unit["x1"] + 0.5
                        or min(unit["y1"], other["y1"]) - max(unit["y0"], other["y0"]) <= 0):
                    continue
                k = next((i for i, c in enumerate(unit["chars"])
                          if (c["bbox"][0] + c["bbox"][2]) / 2 >= other["x0"] - 0.3), None)
                if not k:
                    continue
                left, right = unit["chars"][:k], unit["chars"][k:]
                for part, order in ((left, unit["order"]), (right, unit["order"] + 0.5)):
                    pass
                a = dict(unit, chars=left, text="".join(c["c"] for c in left),
                         x0=min(c["bbox"][0] for c in left), x1=max(c["bbox"][2] for c in left))
                b = dict(unit, chars=right, text="".join(c["c"] for c in right),
                         x0=min(c["bbox"][0] for c in right), x1=max(c["bbox"][2] for c in right),
                         order=unit["order"] + 0.5)
                units.remove(unit)
                units.extend([a, b])
                changed = True
                break
            if changed:
                break
    for new_id, unit in enumerate(units):
        unit["id"] = new_id
    return units


def region_text(lines, page_no, top, bottom, x_min=0.0, x_max=575.0, page=None) -> str:
    """Text in a visual region, in reading order.

    When *page* is supplied, formula glyphs are reconstructed from their
    coordinates: PDF draw order is not reading order for subscripts,
    superscripts, fractions, or radicals.  Ordinary Bangla spans are kept
    intact so conjuncts are not damaged.
    """
    units = []
    order = 0
    for line in lines:
        if line.page != page_no:
            continue
        for span in line.spans:
            chars = []
            for char in span.get("chars", []):
                x0, y0, x1, y1 = char["bbox"]
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                if top <= cy < bottom and x_min <= cx < x_max:
                    chars.append(char)
            if not chars:
                continue
            x0 = min(c["bbox"][0] for c in chars)
            x1 = max(c["bbox"][2] for c in chars)
            y0 = min(c["bbox"][1] for c in chars)
            y1 = max(c["bbox"][3] for c in chars)
            base = max((c["origin"][1] for c in chars if c["c"].strip()), default=0.0)
            units.append({
                "id": len(units), "chars": chars,
                "text": "".join(c["c"] for c in chars),
                "x0": x0, "x1": x1, "y0": y0, "y1": y1, "base": base,
                "size": span["size"], "font": span["font"], "order": order,
            })
            order += 1
    if not units:
        return ""

    units = split_around_inline(units)
    units.sort(key=lambda u: (u["y0"], u["x0"], u["order"]))
    rows = []
    for unit in units:
        if rows:
            row = rows[-1]
            y0 = min(x["y0"] for x in row)
            y1 = max(x["y1"] for x in row)
            overlap = min(y1, unit["y1"]) - max(y0, unit["y0"])
            if overlap >= 0.45 * min(y1 - y0, unit["y1"] - unit["y0"]):
                row.append(unit)
                continue
        rows.append([unit])

    bars, radicals = drawing_features(page) if page is not None else ([], [])
    if page is not None:
        rows = merge_fraction_rows(rows, bars)
    rendered = []
    for row in rows:
        for new_id, unit in enumerate(row):
            unit["id"] = new_id
        dominant = max(row, key=lambda u: u["x1"] - u["x0"])
        split_ids = set()
        if page is not None:
            has_script = any(
                math_like(u["text"], u["font"]) and u["text"].strip()
                and (abs(u["base"] - dominant["base"]) >= 0.5
                     or abs(u["size"] - dominant["size"]) >= 0.3)
                for u in row
            )
            for unit in row:
                char_bases = {round(c["origin"][1], 2) for c in unit.get("chars", [])}
                embedded_script = len(char_bases) > 1
                if embedded_script:
                    split_ids.add(unit["id"])
                    continue
                if not math_like(unit["text"], unit["font"]):
                    continue
                differs = (abs(unit["base"] - dominant["base"]) >= 0.5
                           or abs(unit["size"] - dominant["size"]) >= 0.3)
                if differs or (has_script and unit["size"] <= dominant["size"] * 1.25):
                    split_ids.add(unit["id"])
        row_units = []
        for unit in row:
            if unit["id"] not in split_ids:
                row_units.append(unit)
                continue
            for char in unit["chars"]:
                x0, y0, x1, y1 = char["bbox"]
                row_units.append({
                    "id": len(row_units), "text": char["c"],
                    "x0": x0, "x1": x1, "y0": y0, "y1": y1,
                    "base": char["origin"][1], "size": unit["size"],
                    "font": unit["font"], "order": unit["order"],
                })
        # Rebuild ids again after splitting: split glyph ids and unsplit
        # span ids may otherwise collide.
        for new_id, unit in enumerate(row_units):
            unit["id"] = new_id
        if page is None:
            row_units.sort(key=lambda u: (u["x0"], u["order"]))
            rendered.append("".join(u["text"] for u in row_units))
        else:
            rendered.append(render_formula_row(row_units, bars, radicals))
    return clean(" ".join(text for text in rendered if text))


def is_mj(font: str) -> bool:
    name = (font or "").lower().replace(" ", "").replace("-", "")
    return "mj" in name or "sutonny" in name


def span_text(span, bijoy: bool) -> str:
    text = span["text"]
    if bijoy and is_mj(span["font"]):
        try:
            return bijoy_to_unicode(text)
        except Exception:
            return text
    return text


def line_text(line: Line, bijoy: bool = False) -> str:
    return clean("".join(span_text(s, bijoy) for s in sorted(line.spans, key=lambda s: s["bbox"][0])))


def page_lines(page, page_no: int) -> list[Line]:
    """Text lines in top-to-bottom order, with font information kept per span.

    rawdict is used (rather than dict) so formula reconstruction can inspect
    individual glyph positions for subscripts and superscripts.
    """
    result = []
    for block in page.get_text("rawdict")["blocks"]:
        if block["type"] != 0:
            continue
        for raw in block.get("lines", []):
            spans = []
            for sp in raw["spans"]:
                chars = sp.get("chars", [])
                text = "".join(c["c"] for c in chars)
                if not text:
                    continue
                item = dict(sp)
                item["text"] = text
                spans.append(item)
            if not any(s["text"].strip() for s in spans):
                continue
            base = max(s["origin"][1] for s in spans if s["text"].strip())
            result.append(Line(
                page_no, base, raw["bbox"][0], raw["bbox"][2],
                raw["bbox"][1], raw["bbox"][3], spans
            ))
    apply_pdfium_text(page_no, result)
    result.sort(key=lambda ln: (round(ln.base / 1.5), ln.x0))
    return result


def same_baseline(a: Line, b: Line, tolerance=3.0) -> bool:
    return a.page == b.page and abs(a.base - b.base) <= tolerance


def between(line: Line, start, end) -> bool:
    """start <= line < end, where start/end are (page, baseline) tuples."""
    return start <= line.pos < end


def find_status(lines: list[Line], header: Line) -> str:
    for line in lines:
        if same_baseline(line, header, 2.0):
            text = line.raw.strip()
            if text in STATUSES:
                return text
    return ""


def answer_icon_priority(span):
    """Prefer check marks/green icons; never mistake a red cross for the answer."""
    text = span["text"]
    check = any(mark in text for mark in ("\uf00c", "✓", "✔"))
    cross = any(mark in text for mark in ("\uf00d", "✗", "✘"))
    if cross or not (check or "fontawesome" in span["font"].lower()):
        return 0
    color = span.get("color", 0)
    red, green, blue = (color >> 16) & 255, (color >> 8) & 255, color & 255
    if red >= 64 and red > green * 1.3 and red > blue * 1.3:
        return 0
    if check:
        return 3
    if green >= 48 and green > red * 1.3 and green > blue * 1.3:
        return 2
    return 1  # Some PDFs do not preserve the icon's color or glyph mapping.


def _image_data(doc, xref):
    """Extract a browser-readable image, including a separate PDF alpha mask."""
    image = doc.extract_image(xref)
    ext = image.get("ext", "png").lower()
    if image.get("smask") or ext not in {"png", "jpg", "jpeg", "gif", "webp"}:
        pix = pymupdf.Pixmap(doc, xref)
        if pix.colorspace and pix.colorspace.n > 3:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        if image.get("smask"):
            pix = pymupdf.Pixmap(pix, pymupdf.Pixmap(doc, image["smask"]))
        return pix.tobytes("png"), "png"
    return image["image"], ext


def find_images(doc, page_no: int, assets_dir: Path | None, stem: str, qno: int,
                start=None, end=None, problems=None):
    """Return (bbox, Markdown target) for figures in this question's region.

    With assets_dir=None, targets are data URIs, so the web app can store a
    self-contained Markdown file without leaving links to temporary files.
    """
    found = []
    page = doc[page_no]
    seen = set()
    for image in page.get_images(full=True):
        xref = image[0]
        if xref in seen:
            continue
        seen.add(xref)
        try:
            rects = page.get_image_rects(xref)
        except Exception:
            if problems is not None:
                problems.append(f"Could not locate a figure on page {page_no + 1}.")
            continue
        for rect in rects:
            if rect.is_empty or rect.is_infinite:
                continue
            # Header logos are not question figures.
            if rect.y1 < 70 or (rect.x0 > 520 and rect.y0 < 90):
                continue
            pos = (page_no, rect.y0)
            if (start is not None and pos < start) or (end is not None and pos >= end):
                continue
            try:
                data, ext = _image_data(doc, xref)
                if assets_dir is None:
                    mime = "jpeg" if ext == "jpg" else ext
                    target = f"data:image/{mime};base64," + base64.b64encode(data).decode("ascii")
                else:
                    assets_dir.mkdir(parents=True, exist_ok=True)
                    name = f"{stem}_q{qno}_p{page_no + 1}_{len(found) + 1}.{ext}"
                    (assets_dir / name).write_bytes(data)
                    target = f"{assets_dir.name}/{name}"
                found.append((rect, target))
            except Exception:
                if problems is not None:
                    problems.append(f"Could not extract a figure on page {page_no + 1}.")
    return found


def add_question_images(doc, question, end, stem, assets_dir):
    for page_no in range(question.header.page, min(end[0], len(doc) - 1) + 1):
        images = find_images(doc, page_no, assets_dir, stem, question.number,
                             start=question.header.pos, end=end, problems=question.image_warnings)
        question.images.extend(target for _, target in images)


def detect_layout(doc) -> str:
    fonts = set()
    text_sample = []
    for page in doc:
        text_sample.append(page.get_text())
        for block in page.get_text("dict")["blocks"]:
            if block["type"] == 0:
                for line in block.get("lines", []):
                    for span in line["spans"]:
                        fonts.add(span["font"])
    text = "\n".join(text_sample)
    if any(is_mj(f) for f in fonts) and "Solution:" in text:
        return "udvash"
    if "Your answer:" in text and "Correct answer:" in text:
        return "retina"
    raise ValueError(
        "Could not recognise this PDF layout. Supported layouts are Retina 'Question N' "
        "results and Udvash/SutonnyMJ results."
    )


# ---------------------------------------------------------------------------
# Retina LMS
# ---------------------------------------------------------------------------

def parse_retina(doc, stem: str, assets_dir: Path):
    pages = [page_lines(p, i) for i, p in enumerate(doc)]
    lines = [ln for page in pages for ln in page]

    headers = []
    for ln in lines:
        m = re.fullmatch(r"Question\s+(\d+)", ln.raw.strip())
        if m and 35 <= ln.x0 <= 50:
            headers.append((int(m.group(1)), ln))
    headers.sort(key=lambda item: item[1].pos)

    questions = []
    for idx, (number, header) in enumerate(headers):
        end = headers[idx + 1][1].pos if idx + 1 < len(headers) else (len(doc), 10**9)
        q = Question(number=number, header=header)
        q.status = find_status(lines, header)

        # Option letters in this card.
        labels = []
        for ln in lines:
            if between(ln, header.pos, end) and 48 <= ln.x0 <= 62 and ln.raw.strip() in LETTERS:
                if 6.0 <= ln.size <= 8.5:
                    labels.append(ln)
        labels.sort(key=lambda ln: ln.pos)
        q.first_option = labels[0] if labels else None

        # Question stem.  Select complete text lines inside the card region,
        # rather than a clip (a clip also pulls in neighbouring labels when
        # their bounding boxes touch).
        stem_top = header.y1 - 0.5
        # Option labels sit ~2.4pt below their text; start below the stem.
        stem_bottom = q.first_option.y0 - 13 if q.first_option else header.y1 + 45
        text = region_text(lines, header.page, stem_top, stem_bottom, x_min=38, page=doc[header.page])
        q.stem = [text] if text else []

        # Option text. The right-hand "Your/Correct answer" labels are outside
        # the x range, so only the answer itself is captured.
        for j, label in enumerate(labels):
            letter = label.raw.strip()
            top = label.y0 - 13
            if j + 1 < len(labels):
                bottom = labels[j + 1].y0 - 13
            else:
                answer_y = [
                    ln.y0 for ln in lines
                    if ln.page == label.page and ln.y0 > label.y0
                    and ln.raw.strip().startswith(("Your answer:", "Correct answer:"))
                ]
                bottom = (min(answer_y) - 2) if answer_y else label.y1 + 25
            q.options[letter] = region_text(
                lines, label.page, top, bottom, x_min=65, x_max=435,
                page=doc[label.page],
            )

        # Answer summary.
        card_text = " ".join(
            ln.raw for ln in lines if between(ln, header.pos, end)
        )
        m = re.search(r"Correct answer:\s*([A-D])", card_text)
        if m:
            q.answer = m.group(1)
        if not q.status:
            yours = re.search(r"Your answer:\s*(.*?)(?=\s*Correct answer:|$)", card_text)
            if yours:
                value = yours.group(1).strip()
                if value in ("", "-", "–", "—"):
                    q.status = "Skipped"
                elif re.fullmatch(r"[A-D]", value) and q.answer:
                    q.status = "Correct" if value == q.answer else "Incorrect"

        # Explanation until the next question / page footer.
        exp_label = next(
            (ln for ln in lines if between(ln, header.pos, end) and ln.raw.strip() == "Explanation"),
            None,
        )
        if exp_label:
            next_header = [
                h.y0 for _, h in headers
                if h.page == exp_label.page and h.y0 > exp_label.y1
            ]
            bottom = min(next_header) - 1 if next_header else 740
            bottom = min(bottom, 740)
            text = region_text(
                lines, exp_label.page, exp_label.y1 + 0.5, bottom, x_min=45,
                page=doc[exp_label.page],
            )
            if text:
                q.explanation = [text]
        add_question_images(doc, q, end, stem, assets_dir)
        questions.append(q)

    # The last question on a page can continue in the next page's unused space.
    # Not needed for the sample exports, but keeps a safe lower bound.
    return questions


# ---------------------------------------------------------------------------
# Udvash (SutonnyMJ/Bijoy)
# ---------------------------------------------------------------------------

def parse_compact_udvash(doc, lines, headers, stem: str, assets_dir: Path):
    """Parse MAP reports whose options are arranged in two or four columns."""
    questions = []
    for index, (number, header) in enumerate(headers):
        end = headers[index + 1][1].pos if index + 1 < len(headers) else (len(doc), 10**9)
        card = [line for line in lines if header.pos < line.pos < end]
        q = Question(number=number, header=header, status=find_status(lines, header))
        q.solution = next((line for line in card if line.raw.strip().startswith("Solution:")), None)

        # A separate statistics bar repeats A–D. Stop before it, so a missing
        # option is reported instead of being mistaken for a percentage label.
        stats = next((line for line in card if line.raw.strip() == "Skipped"
                      and sum(1 for other in card if same_baseline(line, other, 3)
                              and re.fullmatch(r"\s*\d+(?:\.\d+)?\s*%\s*", other.raw)) >= 2), None)
        stop = min([end] + [line.pos for line in (stats, q.solution) if line])
        labels = []
        seen = set()
        for line in card:
            letter = line.raw.strip()
            if (line.pos < stop and len(letter) == 1 and letter in LETTERS
                    and 6 <= line.size <= 10 and letter not in seen):
                labels.append(line)
                seen.add(letter)
        labels.sort(key=lambda line: (line.page, line.base, line.x0))
        q.first_option = labels[0] if labels else None

        if q.first_option:
            first_page = min(line.page for line in labels)
            first_base = min(line.base for line in labels if line.page == first_page)
            q.stem = [line for line in card if line.size >= 9
                      and (line.page > header.page or line.base >= header.base + 4)
                      and (line.page < first_page or
                           (line.page == first_page and line.base < first_base - 4))]

        # For each option, restrict text to its row and column. This also
        # supports two rows of two options and unequal text baselines.
        for label in labels:
            row = [other for other in labels if same_baseline(label, other, 4)]
            right = min((other.x0 for other in row if other.x0 > label.x0 + 1),
                        default=doc[label.page].rect.width)
            lower = [other.base for other in labels
                     if other.page == label.page and other.base > label.base + 4]
            for boundary in (stats, q.solution):
                if boundary and boundary.page == label.page and boundary.base > label.base:
                    lower.append(boundary.base)
            if end[0] == label.page:
                lower.append(end[1])
            bottom = min(lower, default=doc[label.page].rect.height) - 4
            pieces = []
            for line in card:
                if line.page != label.page or not label.base - 4 <= line.base < bottom:
                    continue
                spans = [span for span in line.spans
                         if label.x1 < span["bbox"][0] < right
                         and "fontawesome" not in span["font"].lower()]
                text = clean("".join(span_text(span, True)
                                     for span in sorted(spans, key=lambda span: span["bbox"][0])))
                if text:
                    pieces.append((line.base, line.x0, text))
            pieces.sort()
            q.options[label.raw.strip()] = clean(" ".join(piece[2] for piece in pieces))

        # The green check is normally after the text of its option. Match by
        # both row and column; nearest baseline alone confuses adjacent options.
        def matching_label(page_no, x, y):
            candidates = [label for label in labels if label.page == page_no
                          and abs(label.base - y) <= 10 and label.x0 <= x + 1]
            if not candidates:
                return None
            nearest = min(abs(label.base - y) for label in candidates)
            same_row = [label for label in candidates if abs(label.base - y) <= nearest + 3]
            return max(same_row, key=lambda label: label.x0).raw.strip()

        ticks = []
        for line in card:
            for span in line.spans:
                priority = answer_icon_priority(span)
                if priority:
                    label = matching_label(line.page, span["bbox"][0], line.base)
                    if label:
                        ticks.append((priority, label))
        for page_no in range(header.page, min(end[0], len(doc) - 1) + 1):
            for drawing in doc[page_no].get_drawings():
                rect = drawing["rect"]
                color = drawing.get("color") or drawing.get("fill")
                if not color or len(color) != 3 or rect.width > 20 or rect.height > 20:
                    continue
                red, green, blue = color
                if green < 0.35 or green < red + 0.25 or green < blue + 0.25:
                    continue
                y = (rect.y0 + rect.y1) / 2
                if not header.pos <= (page_no, y) < end:
                    continue
                label = matching_label(page_no, rect.x0, y)
                if label:
                    ticks.append((2, label))
        if ticks:
            priority = max(tick[0] for tick in ticks)
            answers = {letter for rank, letter in ticks if rank == priority}
            if len(answers) == 1:
                q.answer = answers.pop()

        if q.solution:
            first = re.sub(r"^Solution:\s*", "", line_text(q.solution, True)).strip()
            parts = [first] if first else []
            parts.extend(line_text(line, True) for line in card
                         if line is not q.solution and same_baseline(line, q.solution, 2)
                         and line.x0 >= q.solution.x1)
            parts.extend(line_text(line, True) for line in card
                         if line.pos > (q.solution.page, q.solution.base + 3)
                         and abs(line.x0 - q.solution.x0) <= 5 and line.size >= 9)
            source = False
            for part in parts:
                if not part:
                    continue
                source = source or part.startswith("[")
                (q.source if source else q.explanation).append(part)
        add_question_images(doc, q, end, stem, assets_dir)
        questions.append(q)
    return questions


def parse_udvash(doc, stem: str, assets_dir: Path):
    pages = [page_lines(p, i) for i, p in enumerate(doc)]
    lines = [ln for page in pages for ln in page]

    headers, compact_headers = [], []
    for ln in lines:
        m = re.fullmatch(r"Question\s+(\d+)\s*", ln.raw)
        if m and 25 <= ln.x0 <= 35:
            headers.append((int(m.group(1)), ln))
        elif m and 0 <= ln.x0 < 25:
            compact_headers.append((int(m.group(1)), ln))
    headers.sort(key=lambda item: item[1].pos)
    compact_headers.sort(key=lambda item: item[1].pos)
    if compact_headers:
        if headers:
            raise ValueError("This PDF mixes incompatible Udvash layouts.")
        return parse_compact_udvash(doc, lines, compact_headers, stem, assets_dir)

    questions = []
    for idx, (number, header) in enumerate(headers):
        end = headers[idx + 1][1].pos if idx + 1 < len(headers) else (len(doc), 10**9)
        q = Question(number=number, header=header)
        q.status = find_status(lines, header)

        labels = []
        for ln in lines:
            if not between(ln, header.pos, end):
                continue
            if 33 <= ln.x0 <= 39 and ln.raw.strip() in LETTERS and 8.0 <= ln.size <= 9.8:
                labels.append(ln)
        labels.sort(key=lambda ln: ln.pos)
        # One label per letter, in reading order.
        unique = []
        seen = set()
        for label in labels:
            letter = label.raw.strip()
            if letter not in seen:
                unique.append(label)
                seen.add(letter)
        labels = unique
        q.first_option = labels[0] if labels else None
        questions.append(q)

    # Stem lines that belong to a card (between its header and first option).
    assigned = set()
    for idx, q in enumerate(questions):
        end = questions[idx + 1].header.pos if idx + 1 < len(questions) else (len(doc), 10**9)
        if not q.first_option:
            continue
        for ln in lines:
            if not between(ln, q.header.pos, q.first_option.pos):
                continue
            if 25 <= ln.x0 <= 35 and ln.size >= 12 and not ln.raw.startswith("Question"):
                q.stem.append(ln)
                assigned.add(id(ln))

    # A page break can put the next question's stem just before its header
    # (question 70 in the sample).  Attach such orphan lines to the next header.
    for ln in lines:
        if id(ln) in assigned or not (25 <= ln.x0 <= 35) or ln.size < 12:
            continue
        if ln.raw.startswith("Question"):
            continue
        next_q = next((q for q in questions if q.header.pos > ln.pos), None)
        if next_q is not None:
            next_q.stem.append(ln)
            assigned.add(id(ln))
    for q in questions:
        q.stem.sort(key=lambda ln: ln.pos)

    # Option text and green correct-answer tick.
    for idx, q in enumerate(questions):
        end = questions[idx + 1].header.pos if idx + 1 < len(questions) else (len(doc), 10**9)
        labels = []
        for ln in lines:
            if between(ln, q.header.pos, end) and 33 <= ln.x0 <= 39 and ln.raw.strip() in LETTERS and 8.0 <= ln.size <= 9.8:
                labels.append(ln)
        labels.sort(key=lambda ln: ln.pos)
        unique = []
        seen = set()
        for label in labels:
            if label.raw.strip() not in seen:
                unique.append(label)
                seen.add(label.raw.strip())
        labels = unique

        for label in labels:
            letter = label.raw.strip()
            spans = []
            for other in lines:
                if not same_baseline(other, label, 3.0):
                    continue
                for sp in other.spans:
                    x0 = sp["bbox"][0]
                    if 50 <= x0 < 540 and sp["size"] >= 10 and "FontAwesome" not in sp["font"]:
                        spans.append(sp)
            spans.sort(key=lambda sp: sp["bbox"][0])
            text = clean("".join(span_text(sp, True) for sp in spans))
            q.options[letter] = text

        ticks = []
        for ln in lines:
            if not between(ln, q.header.pos, end):
                continue
            page_labels = [label for label in labels if label.page == ln.page]
            if not page_labels:
                continue
            for sp in ln.spans:
                priority = answer_icon_priority(sp)
                if not priority:
                    continue
                nearest = min(page_labels, key=lambda lb: abs(lb.base - ln.base))
                if abs(nearest.base - ln.base) <= 6:
                    ticks.append((priority, nearest.raw.strip()))
        # Some Udvash/MAP exports draw the green tick as paths, not text.
        for page_no in range(q.header.page, min(end[0], len(doc) - 1) + 1):
            page_labels = [label for label in labels if label.page == page_no]
            if not page_labels:
                continue
            for drawing in doc[page_no].get_drawings():
                rect = drawing["rect"]
                color = drawing.get("color") or drawing.get("fill")
                if not color or len(color) != 3 or rect.width > 20 or rect.height > 20 or rect.x0 < 50:
                    continue
                red, green, blue = color
                if green < 0.35 or green < red + 0.25 or green < blue + 0.25:
                    continue
                center = (rect.y0 + rect.y1) / 2
                if not (q.header.pos <= (page_no, center) < end):
                    continue
                nearest = min(page_labels, key=lambda lb: abs(lb.base - center))
                if abs(nearest.base - center) <= 8:
                    ticks.append((2, nearest.raw.strip()))
        if ticks:
            best = max(priority for priority, _ in ticks)
            answers = {letter for priority, letter in ticks if priority == best}
            if len(answers) == 1:
                q.answer = answers.pop()

        # Solution body/source.
        q.solution = next(
            (ln for ln in lines if between(ln, q.header.pos, end) and ln.raw.strip() == "Solution:"),
            None,
        )
        if q.solution:
            # Collect the complete solution body, including text that follows
            # page-footer material on the next page.  Statistics lines and the
            # "Past Exam" badge are outside the x/size profile and are ignored.
            body = [
                ln for ln in lines
                if q.solution.pos < ln.pos < end
                and 40 <= ln.x0 <= 45 and ln.size >= 11
            ]
            body.sort(key=lambda ln: ln.pos)
            source_at = next(
                (i for i, ln in enumerate(body) if line_text(ln, True).startswith("[")),
                len(body),
            )
            q.explanation = body[:source_at]
            q.source = body[source_at:]

        # Images inside the card (usually part of the solution).
        add_question_images(doc, q, end, stem, assets_dir)
    return questions


def as_text(item, bijoy=False) -> str:
    return line_text(item, bijoy) if isinstance(item, Line) else str(item)


def render(questions, renumber=False, bijoy=False, keep_status=True):
    out = []
    for i, q in enumerate(questions, 1):
        number = i if renumber else q.number
        stem = clean(" ".join(as_text(x, bijoy) for x in q.stem))
        out.append(f"### Q {number}")
        out.append(stem)
        out.append("")
        for letter in LETTERS:
            out.append(f"* {clean(q.options.get(letter, ''))}")
        out.append("")
        out.append("## answer")
        out.append(q.answer)
        out.append("")
        out.append("## explanation")
        explanation = clean(" ".join(as_text(x, bijoy) for x in q.explanation))
        if explanation:
            out.append(explanation)
        for image in q.images:
            out.append(f"![Question {number} figure]({image})")
        source = clean(" ".join(as_text(x, bijoy) for x in q.source))
        if source:
            if explanation or q.images:
                out.append("")
            out.append(source)
        out.append("")
        out.append("## status")
        out.append(q.status if keep_status else "")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


# ---------------------------------------------------------------------------
# KaTeX output
# ---------------------------------------------------------------------------

_UNI_SUP = dict(zip("\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u207a\u207b\u207c\u207d\u207e\u207f\u2071", "0123456789+-=()ni"))
_UNI_SUB = dict(zip("\u2080\u2081\u2082\u2083\u2084\u2085\u2086\u2087\u2088\u2089\u208a\u208b\u208c\u208d\u208e\u2099\u2096\u2098", "0123456789+-=()nkm"))
_GREEK = {"\u03b1": "alpha", "\u03b2": "beta", "\u03b3": "gamma", "\u03b4": "delta", "\u03b5": "epsilon",
          "\u03b8": "theta", "\u03bb": "lambda", "\u03bc": "mu", "\u03bd": "nu", "\u03c0": "pi",
          "\u03c1": "rho", "\u03c3": "sigma", "\u03c4": "tau", "\u03c6": "phi", "\u03c9": "omega",
          "\u0394": "Delta", "\u03a3": "Sigma", "\u03a9": "Omega", "\u03a6": "Phi", "\u0398": "Theta",
          "\u039b": "Lambda", "\u03a0": "Pi", "\u03c8": "psi", "\u03b7": "eta", "\u03ba": "kappa"}
_SYMS = {"\u00d7": r"\times", "\u00f7": r"\div", "\u2192": r"\rightarrow", "\u27f6": r"\longrightarrow",
         "\u21d2": r"\Rightarrow", "\u21cc": r"\rightleftharpoons", "\u2265": r"\geq", "\u2264": r"\leq",
         "\u2260": r"\neq", "\u221e": r"\infty", "\u00b1": r"\pm", "\u221d": r"\propto",
         "\u2248": r"\approx", "\u2211": r"\sum", "\u222b": r"\int", "\u2212": "-"}
_NOSPACE = {"-"}
_DEG = "\u00b0\u2218"
_W = "[A-Za-z0-9()\\[\\]" + "".join(_GREEK) + "]"
_S = (r"(?:\ue008[^\ue009]*\ue009|\ue00a[^\ue00b]*\ue00b|\ue005[^\ue007]*\ue007"
      r"|\ue003?\ue000[^\ue002]*\ue002)")
_CLUSTER = re.compile(rf"(?:{_W}*{_S}+)+{_W}*")


def _tex_chars(s, bare=False):
    s = s.replace(STK_A, "{}^{").replace(STK_B, "}_{").replace(STK_E, "}")
    s = s.replace(SUPS, "^{").replace(SUBS, "_{").replace(SUPE, "}").replace(SUBE, "}")
    s = re.sub("\ue003\ue000([^\ue001]*)\ue001([^\ue002]*)\ue002", r"\\sqrt{\\frac{\1}{\2}}", s)
    s = re.sub("\ue000([^\ue001]*)\ue001([^\ue002]*)\ue002", r"\\frac{\1}{\2}", s)
    out = []
    for ch in s:
        if ch in _GREEK:
            out.append("\\" + _GREEK[ch] + " ")
        elif ch in _SYMS:
            out.append(_SYMS[ch] + ("" if _SYMS[ch] in _NOSPACE else " "))
        elif ch in _DEG:
            out.append("{}^\\circ " if bare else "\\circ ")
        elif ch == "\u2032":
            out.append("\\prime ")
        elif ch == "\u2033":
            out.append("\\prime\\prime ")
        else:
            out.append(ch)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _texify_plain(text):
    text = re.sub(r"[" + "".join(_UNI_SUP) + "]+",
                  lambda m: SUPS + "".join(_UNI_SUP[c] for c in m.group(0)) + SUPE, text)
    text = re.sub(r"[" + "".join(_UNI_SUB) + "]+",
                  lambda m: SUBS + "".join(_UNI_SUB[c] for c in m.group(0)) + SUBE, text)
    text = _CLUSTER.sub(lambda m: "$" + _tex_chars(m.group(0)) + "$", text)
    parts = re.split(r"(\$[^$\n]*\$)", text)
    for i in range(0, len(parts), 2):
        part = re.sub(rf"(\d+(?:\.\d+)?)\s?[{_DEG}]", lambda m: "$" + m.group(1) + "^\\circ$", parts[i])
        part = re.sub("[" + "".join(list(_GREEK) + list(_SYMS) + list(_DEG)) + "]",
                      lambda m: "$" + _tex_chars(m.group(0), True) + "$", part)
        parts[i] = part
    text = "".join(parts)
    return re.sub("[\ue000-\ue00b]", "", text).replace("$$", " ")


def texify(text):
    """Convert sub/superscripts, fractions and symbols to $...$ (KaTeX) math."""
    pieces = re.split(r"(!\[[^\]]*\]\(data:image/[^)]*\)|\$[^$\n]*\$)", text)
    text = "".join(piece if i % 2 else _texify_plain(piece) for i, piece in enumerate(pieces))
    return text.replace("$$", " ")


def fix_ions(text):
    """Ion charges that the PDF stores as broken math glyphs / flattened text."""
    # NotoSansMath glyph 0x02 stands for a charge sign or digit: n glyphs = "+", "2+", "3+"
    text = re.sub(r"(?<=[A-Za-z)\]])\x02+",
                  lambda m: "$^{" + {1: "+", 2: "2+", 3: "3+"}.get(len(m.group(0)), "+") + "}$", text)
    text = text.replace("\x02", "").replace("\x01", "")
    text = re.sub(r"\b(SO|NO|PO|CO|ClO)(\d?)- ?(\d)\b",
                  lambda m: f"${m.group(1)}_{{{m.group(3)}}}^{{{m.group(2)}-}}$", text)
    text = re.sub(r"\b([A-Z][a-z]?)(\d?)\+(?![\w+])",
                  lambda m: f"${m.group(1)}^{{{m.group(2)}+}}$", text)
    return text.replace("}$$^{", "}^{").replace("$$", " ")


def convert_document(input_pdf, *, assets_dir=None, stem="question", output_dir=None,
                     renumber=False, keep_status=True):
    """Return (Markdown, warnings, layout) without writing the Markdown file.

    Images are embedded as data URIs when assets_dir is None. The standalone
    converter instead supplies an asset directory and writes ordinary links.
    """
    with _CONVERSION_LOCK:
        assets_dir = Path(assets_dir) if assets_dir is not None else None
        try:
            doc = pymupdf.open(input_pdf)
        except pymupdf.FileDataError as exc:
            raise ValueError("The file is not a valid PDF.") from exc
        except pymupdf.FileNotFoundError as exc:
            raise ValueError(f"PDF file not found: {input_pdf}") from exc

        with doc:
            if doc.needs_pass:
                raise ValueError("Password-protected PDFs are not supported.")
            layout = detect_layout(doc)
            global _PDFIUM
            _PDFIUM = load_pdfium_chars(input_pdf) if layout == "retina" else {}
            set_latin_keep(collect_latin_words(doc) if layout == "udvash" else [])
            try:
                if layout == "retina":
                    questions = parse_retina(doc, stem, assets_dir)
                else:
                    questions = parse_udvash(doc, stem, assets_dir)
                if not questions:
                    raise ValueError("No questions found in this PDF.")

                if assets_dir is not None and output_dir is not None:
                    for question in questions:
                        question.images = [
                            quote(Path(os.path.relpath(assets_dir / Path(target).name, output_dir)).as_posix(),
                                  safe="/")
                            for target in question.images
                        ]

                warnings = []
                for index, question in enumerate(questions, 1):
                    number = index if renumber else question.number
                    if not any(as_text(part, layout == "udvash").strip() for part in question.stem):
                        warnings.append(f"Q{number}: question text not found; check the PDF.")
                    missing = [letter for letter in LETTERS if not question.options.get(letter, "").strip()]
                    if missing:
                        warnings.append(f"Q{number}: missing or empty options: {', '.join(missing)}.")
                    if not question.answer:
                        warnings.append(f"Q{number}: correct answer not found.")
                    if keep_status and not question.status:
                        warnings.append(f"Q{number}: answer status not found.")
                    if question.images:
                        warnings.append(f"Q{number}: extracted figures appear in the explanation; check their placement.")
                    warnings.extend(f"Q{number}: {message}" for message in question.image_warnings)
                text = render(questions, renumber, bijoy=(layout == "udvash"), keep_status=keep_status)
                if layout == "udvash":
                    had_charges = "\x02" in text
                    text = repair_markdown(text)   # Bijoy symbol-font glyphs
                    text = fix_ions(text)
                    if had_charges:
                        warnings.append("Ion charges (e.g. Ca²⁺, Na⁺) were reconstructed from broken "
                                        "PDF glyphs; verify them against the PDF.")
                text = texify(text)
            finally:
                set_latin_keep([])
                _PDFIUM = {}
    return text, warnings, layout


def convert(input_pdf, output_md=None, assets_dir=None, renumber=False):
    """Convert one PDF to a Markdown file, as in the standalone script."""
    input_pdf = Path(input_pdf)
    output_md = Path(output_md) if output_md else input_pdf.with_suffix(".md")
    assets_dir = Path(assets_dir) if assets_dir else output_md.parent / f"{output_md.stem}_assets"
    text, warnings, layout = convert_document(
        input_pdf, assets_dir=assets_dir, stem=output_md.stem, output_dir=output_md.parent,
        renumber=renumber,
    )
    output_md.parent.mkdir(parents=True, exist_ok=True)
    output_md.write_text(text, encoding="utf-8")
    print(f"Layout : {layout}")
    print(f"Output : {output_md}")
    print(f"Found  : {text.count('### Q ')} questions")
    for warning in warnings:
        print(f"Warning: {warning}", file=sys.stderr)
    return output_md


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("pdf", help="input PDF")
    parser.add_argument("-o", "--output", help="output .md file (default: PDF name with .md)")
    parser.add_argument("--assets", help="folder for extracted figures")
    parser.add_argument("--renumber", action="store_true", help="number Q 1, Q 2, ... instead of source numbers")
    args = parser.parse_args()
    try:
        convert(args.pdf, args.output, args.assets, args.renumber)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Error: {exc}\n")


if __name__ == "__main__":
    main()
