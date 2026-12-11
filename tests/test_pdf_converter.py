"""Integration tests using small, generated exam-result PDFs."""

import base64
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote

import ansibangla
import pymupdf
from ansibangla.bijoy import convert as bijoy_to_unicode
from flask import Flask

from pdf2md.converter import (
    convert_document,
    render_formula_row,
    retina_page_lines,
    script_text,
)
from pdf2md.mathglyph import repair_markdown
from pdf2md.web import create_blueprint
from tools.questions import parse


ROOT = Path(__file__).resolve().parents[1]
BENGALI_FONT = Path(ansibangla.__file__).parent / "fonts" / "NotoSerifBengaliW94-Regular.ttf"
IMAGE_URI = re.compile(r"data:image/(?:png|jpeg);base64,([A-Za-z0-9+/=]+)")


def figure_png(color):
    # A separate alpha mask exercises image reconstruction as well as embedding.
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 5, 5), 1)
    for y in range(5):
        for x in range(5):
            pix.set_pixel(x, y, (*color, 160))
    return pix.tobytes("png")


def add_retina_card(page, y, number=3, status="Correct", yours="B", answer="B",
                    missing_option=None, figure=None, math=False):
    page.insert_text((42, y), f"Question {number}", fontsize=10)
    if status:
        page.insert_text((400, y), status, fontsize=10)
    if math:
        page.insert_font(fontname="bengali", fontfile=str(BENGALI_FONT))
        page.insert_text((42, y + 30), "বাংলা প্রশ্ন:", fontname="bengali", fontsize=12)
        page.insert_text((150, y + 30), "H", fontsize=12)
        page.insert_text((159, y + 33), "2", fontsize=7)
        page.insert_text((164, y + 30), "O", fontsize=12)
        page.insert_text((185, y + 30), "x", fontsize=12)
        page.insert_text((191, y + 24), "2", fontsize=7)
        page.insert_text((215, y + 24), "1", fontsize=8)
        page.draw_line((213, y + 28), (222, y + 28), color=(0, 0, 0), width=0.5)
        page.insert_text((215, y + 37), "2", fontsize=8)
    else:
        page.insert_text((42, y + 30), f"What is answer {number}?", fontsize=12)
    for index, option in enumerate(("Alpha", "Beta", "Gamma", "Delta")):
        letter = "ABCD"[index]
        if letter == missing_option:
            continue
        line_y = y + 75 + index * 27
        page.insert_text((52, line_y), letter, fontsize=8)
        page.insert_text((70, line_y), option, fontsize=12)
    page.insert_text((440, y + 200), f"Your answer: {yours}", fontsize=9)
    page.insert_text((440, y + 215), f"Correct answer: {answer}", fontsize=9)
    page.insert_text((46, y + 235), "Explanation", fontsize=10)
    page.insert_text((46, y + 265), "Because it is correct.", fontsize=12)
    if figure:
        page.insert_image(pymupdf.Rect(46, y + 280, 90, y + 324), stream=figure)


def retina_pdf(path, **kwargs):
    with pymupdf.open() as doc:
        page = doc.new_page(width=595, height=842)
        add_retina_card(page, 100, **kwargs)
        doc.save(path)
    return path


def two_card_retina_pdf(path):
    with pymupdf.open() as doc:
        page = doc.new_page(width=595, height=842)
        add_retina_card(page, 100, number=3, math=True, figure=figure_png((220, 0, 0)))
        add_retina_card(page, 450, number=9, status="Skipped", yours="-", answer="C",
                        figure=figure_png((0, 0, 220)))
        doc.save(path)
    return path


def retina_fraction_pdf(path, *, radical=False):
    """Retina-style stacked choices and an offline unanswered result."""
    with pymupdf.open() as doc:
        page = doc.new_page(width=612, height=792)
        page.insert_text((42, 60), "Question 1", fontsize=8)
        page.insert_text((42, 90), "Choose the fraction.", fontsize=10)
        for index, (letter, y) in enumerate(zip("ABCD", (130, 163, 196, 229))):
            page.insert_text((54, y), letter, fontsize=7.2)
            if index < 2:
                page.insert_text((73, y - 8), "1" if index == 0 else "3", fontsize=10.9)
                page.draw_line((72, y - 3), (81, y - 3), width=0.5)
                page.insert_text((73, y + 7), "4" if index == 0 else "2", fontsize=10.9)
            elif index == 2:
                page.insert_text((81 if radical else 72, y), "x", fontsize=10.9)
                if radical:
                    # Chrome/KaTeX clips a very long vector radical to the
                    # answer's width; its raw path bounds extend off-page.
                    shape = page.new_shape()
                    shape.draw_polyline([(72, y - 3), (73, y - 4), (74, y - 3),
                                         (75, y), (76, y + 1), (77, y - 1),
                                         (78, y - 4), (79, y - 8), (80, y - 11),
                                         (81, y - 12), (2000, y - 12),
                                         (2000, y - 11), (82, y - 11),
                                         (79, y - 3), (77, y + 3), (75, y + 3),
                                         (73, y - 2), (72, y - 3)])
                    shape.finish(fill=(0, 0, 0), color=None)
                    shape.commit()
                    xref = page.get_contents()[-1]
                    stream = doc.xref_stream(xref)
                    clip = f"q 70 {792 - y - 5} 20 22 re W n\n".encode("ascii")
                    doc.update_stream(xref, clip + stream + b"\nQ\n")
            else:
                page.insert_text((72, y), "2", fontsize=9)
                page.insert_text((77, y), "x", fontsize=10.9)
        page.insert_text((42, 260), "Your answer: Not answered", fontsize=7.8)
        page.insert_text((160, 260), "Correct answer: C", fontsize=7.8)
        page.insert_text((50, 285), "Explanation", fontsize=7.8)
        page.insert_text((50, 310), "Because x is correct.", fontsize=9)
        doc.save(path)
    return path


def retina_actualtext_pdf(path):
    """Emulate Chrome's Bengali ActualText across different fonts."""
    with pymupdf.open() as doc:
        page = doc.new_page(width=595, height=842)
        add_retina_card(page, 100)
        page.insert_font(fontname="tiro")
        needle = b"[<5768617420697320616e7377657220333f>]TJ"
        def actual(text, glyphs):
            value = text.encode("utf-16-be").hex().upper().encode("ascii")
            return b"/Span<</ActualText <FEFF" + value + b"> >> BDC " + glyphs + b" EMC "

        replacement = (actual("স্থি", b"<61> Tj /tiro 12 Tf <62> Tj")
                       + actual("র", b"<63> Tj") + b"<20> Tj "
                       + actual("তর", b"<64> Tj <65> Tj")
                       + actual("ঙ্গ", b"<66> Tj <67> Tj"))
        for xref in page.get_contents():
            stream = doc.xref_stream(xref)
            if needle in stream:
                doc.update_stream(xref, stream.replace(needle, replacement))
                break
        else:
            raise AssertionError("synthetic stem not found")
        doc.save(path)
    return path


def udvash_pdf(path, *, multi_page=False, figures=False, stem="evsjv DNA", latin_hint=False,
                wrong_icon=False, vector_tick=False):
    with pymupdf.open() as doc:
        first = doc.new_page(width=595, height=842)
        mj_font = first.insert_font(fontname="cour")
        first.insert_text((30, 100), "Question 7", fontsize=10)
        first.insert_text((400, 100), "Incorrect", fontsize=10)
        first.insert_text((30, 130), stem, fontsize=14, fontname="cour")
        for index, text in enumerate(("first", "second")):
            y = 175 + index * 27
            first.insert_text((36, y), "AB"[index], fontsize=9)
            first.insert_text((55, y), text, fontsize=12)
        if figures:
            first.insert_image(pymupdf.Rect(42, 280, 86, 324), stream=figure_png((220, 0, 0)))
        if multi_page:
            page = doc.new_page(width=595, height=842)
            start_y = 175
        else:
            page = first
            start_y = 229
        for index, text in enumerate(("third", "fourth")):
            y = start_y + index * 27
            page.insert_text((36, y), "CD"[index], fontsize=9)
            page.insert_text((55, y), text, fontsize=12)
        awesome_font = page.insert_font(fontname="tiro")
        if wrong_icon:
            first.insert_text((530, 202), "x", fontsize=10, fontname="tiro", color=(0, 0.5, 0))
            page.insert_text((530, start_y + 27), "x", fontsize=10, fontname="tiro", color=(0.8, 0, 0))
        elif vector_tick:
            y = start_y + 27
            page.draw_line((528, y - 4), (531, y - 1), color=(0, 0.5, 0), width=1)
            page.draw_line((531, y - 1), (538, y - 8), color=(0, 0.5, 0), width=1)
        else:
            page.insert_text((530, start_y + 27), "x", fontsize=10, fontname="tiro")
        page.insert_text((30, 310), "Solution:", fontsize=10)
        page.insert_text((42, 340), "The word biology." if latin_hint else "The solution text.", fontsize=12)
        page.insert_text((42, 370), "[Sample book]", fontsize=12)
        if figures:
            page.insert_image(pymupdf.Rect(42, 390, 86, 434), stream=figure_png((0, 0, 220)))
        # Minimal synthetic fonts emulate the font names used by the real PDF.
        doc.xref_set_key(mj_font, "BaseFont", "/SutonnyMJ")
        doc.xref_set_key(awesome_font, "BaseFont", "/FontAwesome")
        doc.save(path)
    return path


def compact_udvash_pdf(path):
    """Generate a MAP report with compact option grids and a page break."""
    def tick(page, x, y, color=(0, 0.5, 0)):
        page.draw_line((x, y - 6), (x + 3, y - 3), color=color, width=1)
        page.draw_line((x + 3, y - 3), (x + 8, y - 10), color=color, width=1)

    def header(page, y, number, status, stem):
        page.insert_text((16.5, y), f"Question {number}", fontsize=10)
        page.insert_text((525, y), status, fontsize=10)
        page.insert_text((16.5, y + 20), stem, fontname="cour", fontsize=12)

    def options(page, y, two_rows=False, missing=None):
        positions = ((20, 0), (299, 0), (20, 20), (299, 20)) if two_rows else (
            (20, 0), (159, 0), (299, 0), (438, 0))
        for (letter, text), (x, dy) in zip(zip("ABCD", ("Alpha", "Beta", "Gamma", "Delta")), positions):
            if letter == missing:
                continue
            base = y + dy + (1.5 if letter == "D" else 0)
            page.insert_text((x, base), letter, fontsize=7.8)
            page.insert_text((x + 15, base), text, fontsize=10)

    def stats_and_solution(page, y):
        for letter, x in zip("ABCD", (148, 198, 247, 302)):
            page.insert_text((x, y), letter, fontsize=7.8)
            page.insert_text((x + 20, y + 1), "10%", fontsize=10)
        page.insert_text((370, y), "Skipped", fontsize=7.8)
        page.insert_text((24, y + 28), "Solution:", fontsize=10)
        page.insert_text((72, y + 28), "evsjv", fontname="cour", fontsize=12)
        page.insert_text((24, y + 48), "[Sample source]", fontsize=10)

    with pymupdf.open() as doc:
        first = doc.new_page(width=595, height=842)
        first_font = first.insert_font(fontname="cour")
        header(first, 60, 1, "Incorrect", "Nvmdwos DNA")
        options(first, 100)
        tick(first, 75, 100, color=(0.8, 0, 0))  # wrong selection
        tick(first, 495, 101.5)  # correct option D, not C on the same row
        stats_and_solution(first, 120)
        header(first, 780, 2, "Skipped", "evsjv")
        options(first, 820)
        tick(first, 215, 820)

        second = doc.new_page(width=595, height=842)
        second_font = second.insert_font(fontname="cour")
        stats_and_solution(second, 25)  # question 2 continues on the next page
        header(second, 100, 3, "Correct", "Avwg")
        options(second, 140, two_rows=True)
        tick(second, 365, 161.5)
        stats_and_solution(second, 180)
        header(second, 270, 4, "Correct", "GB")
        options(second, 310, missing="D")
        tick(second, 75, 310)
        stats_and_solution(second, 330)
        for font in {first_font, second_font}:
            doc.xref_set_key(font, "BaseFont", "/SutonnyMJ")
        doc.save(path)
    return path


def unsupported_pdf(path, *, looks_like_retina=False):
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((50, 100), "A regular document without a question header.")
        if looks_like_retina:
            page.insert_text((50, 130), "Your answer: B")
            page.insert_text((50, 150), "Correct answer: B")
        doc.save(path)
    return path


class ConverterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_retina_unicode_math_and_images_are_self_contained(self):
        path = two_card_retina_pdf(self.root / "retina.pdf")
        text, warnings, layout = convert_document(path)
        questions = parse(text)[1]
        self.assertEqual(layout, "retina")
        self.assertEqual([q["n"] for q in questions], [3, 9])
        self.assertEqual(questions[0]["stem"], [r"বাংলা প্রশ্ন: $H_{2}O$ $x^{2}$ $\frac{1}{2}$"])
        self.assertEqual(questions[0]["opts"], ["Alpha", "Beta", "Gamma", "Delta"])
        self.assertEqual([q["ans"] for q in questions], ["B", "C"])
        self.assertEqual([q["st"] for q in questions], ["correct", "skipped"])
        self.assertEqual(len(warnings), 2)  # figure placement is flagged for review

        pixels = []
        for question in questions:
            uris = IMAGE_URI.findall(question["exp"])
            self.assertEqual(len(uris), 1)
            pix = pymupdf.Pixmap(base64.b64decode(uris[0]))
            self.assertTrue(pix.alpha)
            pixels.append(pix.pixel(0, 0))
        self.assertGreater(pixels[0][0], pixels[0][2])
        self.assertGreater(pixels[1][2], pixels[1][0])

    def test_retina_stacked_options_and_offline_unanswered_status(self):
        path = retina_fraction_pdf(self.root / "offline.pdf")
        text, warnings, layout = convert_document(path)
        question = parse(text)[1][0]
        self.assertEqual(layout, "retina")
        self.assertEqual(question["stem"], ["Choose the fraction."])
        self.assertEqual(question["opts"], [r"$\frac{1}{4}$", r"$\frac{3}{2}$", "x", "$2x$"])
        self.assertEqual((question["ans"], question["st"]), ("C", "skipped"))
        self.assertFalse(warnings)
        text, warnings, _ = convert_document(path, keep_status=False)
        self.assertEqual(parse(text)[1][0]["st"], "")
        self.assertFalse(warnings)

    def test_retina_clipped_vector_radical_in_option(self):
        path = retina_fraction_pdf(self.root / "radical.pdf", radical=True)
        text, _, _ = convert_document(path)
        self.assertEqual(parse(text)[1][0]["opts"][2], r"$\sqrt{x}$")

    def test_retina_underlined_word_is_preserved(self):
        path = self.root / "underline.pdf"
        with pymupdf.open() as doc:
            page = doc.new_page(width=595, height=842)
            add_retina_card(page, 100)
            start = 42 + pymupdf.get_text_length("What is ", fontsize=12)
            end = start + pymupdf.get_text_length("answer", fontsize=12)
            page.draw_line((start, 132.5), (end, 132.5), width=0.5)
            doc.save(path)
        text, warnings, _ = convert_document(path)
        question = parse(text)[1][0]
        self.assertEqual(question["stem"], ["What is <u>answer</u> 3?"])
        self.assertEqual(question["opts"], ["Alpha", "Beta", "Gamma", "Delta"])
        self.assertFalse(warnings)

    def test_retina_chrome_actualtext_restores_bengali_clusters(self):
        path = retina_actualtext_pdf(self.root / "actualtext.pdf")
        source = path.read_bytes()
        text, warnings, _ = convert_document(path)
        question = parse(text)[1][0]
        self.assertEqual(question["stem"], ["স্থির তরঙ্গ"])
        self.assertEqual(question["opts"], ["Alpha", "Beta", "Gamma", "Delta"])
        self.assertEqual((question["ans"], question["st"]), ("B", "correct"))
        self.assertFalse(warnings)
        self.assertEqual(path.read_bytes(), source)  # Source PDF is never modified.
        with pymupdf.open(path) as doc:
            page = doc[0]
            streams = {xref: doc.xref_stream(xref) for xref in page.get_contents()}
            with patch("pdf2md.converter.page_lines", side_effect=RuntimeError("test failure")), \
                    self.assertRaisesRegex(RuntimeError, "test failure"):
                retina_page_lines(page, 0)
            self.assertEqual({xref: doc.xref_stream(xref) for xref in streams}, streams)

    def test_retina_multi_page_50_question_result(self):
        path = self.root / "fifty-questions.pdf"
        with pymupdf.open() as doc:
            for page_number in range(25):
                page = doc.new_page(width=595, height=842)
                add_retina_card(page, 100, number=page_number * 2 + 1)
                add_retina_card(page, 450, number=page_number * 2 + 2)
            doc.save(path)
        text, warnings, _ = convert_document(path, renumber=True)
        questions = parse(text)[1]
        self.assertEqual([q["n"] for q in questions], list(range(1, 51)))
        self.assertFalse(warnings)
        for question in questions:
            self.assertEqual(question["stem"], [f"What is answer {question['n']}?"])
            self.assertEqual(question["opts"], ["Alpha", "Beta", "Gamma", "Delta"])
            self.assertEqual((question["ans"], question["st"]), ("B", "correct"))

    def test_bijoy_conversion_english_words_and_tick_on_correct_page(self):
        path = udvash_pdf(self.root / "udvash.pdf", multi_page=True, figures=True)
        text, warnings, layout = convert_document(path)
        question = parse(text)[1][0]
        self.assertEqual(layout, "udvash")
        self.assertEqual(question["stem"], ["বাংলা DNA"])
        self.assertEqual(question["opts"], ["first", "second", "third", "fourth"])
        self.assertEqual(question["ans"], "D")  # B is at the same y-coordinate on page 1
        self.assertEqual(question["st"], "incorrect")
        self.assertIn("The solution text.", question["exp"])
        self.assertIn("[Sample book]", question["exp"])
        self.assertEqual(len(IMAGE_URI.findall(question["exp"])), 2)
        self.assertTrue(any("figures appear in the explanation" in warning for warning in warnings))

    def test_red_incorrect_icon_does_not_override_green_correct_tick(self):
        path = udvash_pdf(self.root / "icons.pdf", wrong_icon=True)
        text, _, _ = convert_document(path)
        self.assertEqual(parse(text)[1][0]["ans"], "B")

    def test_green_vector_tick_identifies_the_correct_answer(self):
        path = udvash_pdf(self.root / "vector-tick.pdf", vector_tick=True)
        text, warnings, _ = convert_document(path)
        self.assertEqual(parse(text)[1][0]["ans"], "D")
        self.assertFalse(any("correct answer not found" in warning for warning in warnings))

    def test_short_bijoy_words_are_not_mistaken_for_english(self):
        path = udvash_pdf(self.root / "bangla.pdf", stem="Avwg Avcbvi GB A D DNA Salmonella")
        text, _, _ = convert_document(path)
        self.assertEqual(parse(text)[1][0]["stem"], ["আমি আপনার এই অ উ DNA Salmonella"])

    def test_long_bijoy_words_and_scientific_acronyms(self):
        path = udvash_pdf(self.root / "words.pdf", stem="Nvmdwos Bbwnweb Mjwejxq RMZ DNA PCR")
        text, _, _ = convert_document(path)
        self.assertEqual(parse(text)[1][0]["stem"], ["ঘাসফড়িং ইনহিবিন গলবিলীয় জগত DNA PCR"])

    def test_compact_udvash_grids_ticks_and_page_break(self):
        path = compact_udvash_pdf(self.root / "compact.pdf")
        text, warnings, layout = convert_document(path, keep_status=True)
        questions = parse(text)[1]
        self.assertEqual(layout, "udvash")
        self.assertEqual([q["n"] for q in questions], [1, 2, 3, 4])
        self.assertEqual(questions[0]["stem"], ["ঘাসফড়িং DNA"])
        self.assertEqual([q["ans"] for q in questions], ["D", "B", "D", "A"])
        self.assertEqual([q["st"] for q in questions], ["incorrect", "skipped", "correct", "correct"])
        for question in questions[:3]:
            self.assertEqual(question["opts"], ["Alpha", "Beta", "Gamma", "Delta"])
            self.assertIn("বাংলা", question["exp"])
            self.assertIn("[Sample source]", question["exp"])
        self.assertEqual(questions[3]["opts"], ["Alpha", "Beta", "Gamma", ""])
        self.assertTrue(any("Q4: missing or empty options: D" in warning for warning in warnings))

    def test_fraction_keeps_compound_denominator_and_following_factor_distinct(self):
        numerator = {"id": 0, "text": "1", "size": 8, "x0": 12, "x1": 16, "y0": 2, "y1": 10,
                     "base": 8, "font": "Helvetica", "order": 0}
        denominator = {"id": 1, "text": "2π", "size": 8, "x0": 10, "x1": 20, "y0": 11, "y1": 19,
                       "base": 17, "font": "Helvetica", "order": 1}
        factor = {"id": 2, "text": "x", "size": 10, "x0": 21, "x1": 27, "y0": 4, "y1": 18,
                  "base": 15, "font": "Helvetica", "order": 2}
        bar = pymupdf.Rect(10, 10, 20, 10.5)
        self.assertEqual(render_formula_row([numerator, denominator, factor], [bar], []),
                         "(1/(2π))x")

    def test_small_glyphs_are_translated_in_both_formula_renderers(self):
        main = dict(text="H", size=12, x0=0, x1=8, y0=0, y1=16,
                    base=12, font="Helvetica", order=0)
        sub = dict(text="2", size=7, x0=8, x1=12, y0=8, y1=17,
                   base=15, font="Helvetica", order=1)
        self.assertEqual(script_text([main, sub]), "H₂")
        raised = dict(sub, y0=-3, y1=6, base=5)
        self.assertEqual(script_text([main, raised]), "H²")

    def test_missing_options_and_answer_produce_warnings(self):
        path = retina_pdf(self.root / "incomplete.pdf", missing_option="D", answer="-", status=None)
        text, warnings, _ = convert_document(path)
        self.assertEqual(len(parse(text)[1]), 1)
        self.assertTrue(any("missing or empty options: D" in warning for warning in warnings))
        self.assertTrue(any("correct answer not found" in warning for warning in warnings))

    def test_status_inferred_only_when_known_and_optional(self):
        for yours, answer, expected in (("B", "B", "correct"), ("A", "B", "incorrect"),
                                        ("-", "B", "skipped"), ("unknown", "B", "")):
            with self.subTest(yours=yours):
                path = retina_pdf(self.root / f"status-{yours}.pdf", status=None, yours=yours, answer=answer)
                text, warnings, _ = convert_document(path)
                self.assertEqual(parse(text)[1][0]["st"], expected)
                self.assertEqual(any("answer status not found" in warning for warning in warnings), not bool(expected))
                text, warnings, _ = convert_document(path, keep_status=False, renumber=True)
                question = parse(text)[1][0]
                self.assertEqual(question["n"], 1)
                self.assertEqual(question["st"], "")
                self.assertFalse(any("answer status not found" in warning for warning in warnings))

    def test_protected_latin_words_do_not_leak_between_concurrent_uploads(self):
        protected = udvash_pdf(self.root / "latin.pdf", stem="biology", latin_hint=True)
        bijoy = udvash_pdf(self.root / "bijoy.pdf", stem="biology")
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda p: convert_document(p)[0], [protected, bijoy] * 8))
        expected_bijoy = bijoy_to_unicode("biology")
        self.assertNotEqual(expected_bijoy, "biology")
        for i, text in enumerate(results):
            expected = "biology" if i % 2 == 0 else expected_bijoy
            self.assertEqual(parse(text)[1][0]["stem"], [expected])

    def test_cli_renumber_and_assets_linked_from_output_directory(self):
        path = udvash_pdf(self.root / "input.pdf", multi_page=True, figures=True)
        output = self.root / "output folder" / "test export.md"
        assets = self.root / "shared assets"
        assets.mkdir()
        (assets / "do-not-delete.txt").write_text("keep", encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-m", "pdf2md.converter", str(path), "-o", str(output),
             "--assets", str(assets), "--renumber"],
            cwd=ROOT, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Layout : udvash", result.stdout)
        text = output.read_text(encoding="utf-8")
        self.assertEqual(parse(text)[1][0]["n"], 1)
        links = re.findall(r"!\[Question 1 figure\]\(([^)]+)\)", text)
        self.assertEqual(len(links), 2)
        files = [(output.parent / unquote(link)).resolve() for link in links]
        self.assertNotEqual(*files)
        self.assertTrue(all(file.is_file() and file.parent == assets for file in files))
        self.assertEqual((assets / "do-not-delete.txt").read_text(encoding="utf-8"), "keep")

    def test_invalid_unsupported_empty_and_encrypted_pdfs_are_errors(self):
        invalid = self.root / "invalid.pdf"
        invalid.write_bytes(b"not a PDF")
        unknown = unsupported_pdf(self.root / "unknown.pdf")
        no_questions = unsupported_pdf(self.root / "no-questions.pdf", looks_like_retina=True)
        with pymupdf.open() as doc:
            doc.new_page().insert_text((50, 100), "Password-protected")
            encrypted = self.root / "encrypted.pdf"
            doc.save(encrypted, encryption=pymupdf.PDF_ENCRYPT_AES_256,
                     owner_pw="owner", user_pw="secret")
        for path, message in ((invalid, "not a valid PDF"), (unknown, "Could not recognise"),
                              (no_questions, "No questions found"), (encrypted, "Password-protected"),
                              (self.root / "missing.pdf", "not found")):
            with self.subTest(path=path.name):
                with self.assertRaisesRegex(ValueError, message):
                    convert_document(path)
        result = subprocess.run([sys.executable, "-m", "pdf2md.converter", str(unknown)],
                                cwd=ROOT, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Could not recognise", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(unknown.with_suffix(".md").exists())

    def test_repair_preserves_embedded_image_bytes(self):
        path = retina_pdf(self.root / "figure.pdf", figure=figure_png((123, 20, 0)), math=True)
        markdown, _, _ = convert_document(path)
        before = IMAGE_URI.search(markdown).group(0)
        after = IMAGE_URI.search(repair_markdown(markdown + "\n£ 1s22s22p6")).group(0)
        self.assertEqual(before, after)
        self.assertEqual(base64.b64decode(before.split(",", 1)[1]), base64.b64decode(after.split(",", 1)[1]))


class PdfWebTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.files = {}

        def save_new(name, text):
            if name in self.files:
                raise FileExistsError(name)
            self.files[name] = text
            return "test storage"

        app = Flask(__name__)
        app.register_blueprint(create_blueprint(save_new))
        self.client = app.test_client()

    def tearDown(self):
        self.temp.cleanup()

    def upload(self, pdf, name="R_ON_P_B_1.md", status=None, filename="exam.pdf"):
        form = {"name": name, "pdf": (io.BytesIO(pdf.read_bytes()), filename)}
        if status is not None:
            form["status"] = status
        return self.client.post("/api/pdf-convert", data=form, content_type="multipart/form-data")

    def test_upload_status_switch_and_embedded_figures(self):
        pdf = two_card_retina_pdf(self.root / "exam.pdf")
        response = self.upload(pdf, status="on")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["kind"], "retina")
        self.assertEqual(response.json["questions"], 2)
        self.assertEqual(len(response.json["warnings"]), 2)
        questions = parse(self.files["R_ON_P_B_1.md"])[1]
        self.assertEqual([q["n"] for q in questions], [1, 2])
        self.assertEqual([q["st"] for q in questions], ["correct", "skipped"])
        self.assertEqual(len(IMAGE_URI.findall(self.files["R_ON_P_B_1.md"])), 2)
        response = self.upload(pdf, name="R_ON_P_B_2.md", status="false")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([q["st"] for q in parse(self.files["R_ON_P_B_2.md"])[1]], ["", ""])

    def test_compact_udvash_upload(self):
        pdf = compact_udvash_pdf(self.root / "compact.pdf")
        response = self.upload(pdf, name="U_ON_P_B_7.md", status="on")
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual((response.json["kind"], response.json["questions"]), ("udvash", 4))
        questions = parse(self.files["U_ON_P_B_7.md"])[1]
        self.assertEqual([q["ans"] for q in questions], ["D", "B", "D", "A"])
        self.assertEqual(questions[1]["st"], "skipped")
        self.assertTrue(any("Q4: missing or empty options: D" in warning
                            for warning in response.json["warnings"]))

    def test_model_test_filename_uses_mt(self):
        pdf = retina_pdf(self.root / "model.pdf")
        response = self.upload(pdf, name="U_ON_MT_2.md")
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(len(parse(self.files["U_ON_MT_2.md"])[1]), 1)
        self.assertEqual(self.upload(pdf, name="U_ON_M_1.md").status_code, 400)

    def test_duplicate_name_never_overwrites_existing_progress(self):
        pdf = retina_pdf(self.root / "exam.pdf")
        self.files["R_ON_P_B_1.md"] = "existing progress"
        response = self.upload(pdf)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.files["R_ON_P_B_1.md"], "existing progress")

    def test_invalid_uploads_return_errors_without_saving_or_stopping_app(self):
        invalid = self.root / "invalid.pdf"
        invalid.write_bytes(b"not a PDF")
        unknown = unsupported_pdf(self.root / "unknown.pdf")
        no_questions = unsupported_pdf(self.root / "empty.pdf", looks_like_retina=True)
        for path in (invalid, unknown, no_questions):
            with self.subTest(path=path):
                response = self.upload(path)
                self.assertEqual(response.status_code, 422, response.json)
                self.assertIn("error", response.json)
        self.assertEqual(self.upload(invalid, filename="not-pdf.txt").status_code, 400)
        self.assertEqual(self.upload(invalid, name="wrong-name.md").status_code, 400)
        self.assertEqual(self.files, {})
        self.assertEqual(self.upload(retina_pdf(self.root / "valid.pdf")).status_code, 200)

    def test_warning_response_and_repair_preview_keep_image_intact(self):
        pdf = retina_pdf(self.root / "exam.pdf", missing_option="D", answer="-",
                         figure=figure_png((0, 0, 220)))
        response = self.upload(pdf)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(any("missing or empty options: D" in warning for warning in response.json["warnings"]))
        markdown = self.files["R_ON_P_B_1.md"]
        original_uri = IMAGE_URI.search(markdown).group(0)
        preview = self.client.post("/api/repair-text", json={"text": markdown + " £"})
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(IMAGE_URI.search(preview.json["preview"]).group(0), original_uri)

    def test_full_app_github_save_uses_self_contained_markdown(self):
        # Exercise GitHub-backed wiring without making network requests.
        with patch.dict(os.environ, {"GITHUB_TOKEN": "", "DATA_REPO": ""}):
            import app as main
        pdf = retina_pdf(self.root / "github.pdf", figure=figure_png((220, 0, 0)))
        with patch.object(main.settings, "GH", True), patch.object(main.settings, "GH_BRANCH", "data-test"), \
                patch.object(main.settings, "GH_PATH", "exam-data"), \
                patch.dict(main.GHP, {"q": "exam-data"}), patch.dict(main.cache, {}, clear=True), \
                patch.object(main, "dirty", set()), \
                patch.object(main, "gh_req", return_value={"content": {"sha": "test-sha"}}) as request:
            main.questions.clear_caches()
            client = main.app.test_client()
            response = client.post("/api/pdf-convert", data={
                "name": "R_ON_P_B_9.md", "pdf": (io.BytesIO(pdf.read_bytes()), "exam.pdf"),
            }, content_type="multipart/form-data")
            self.assertEqual(response.status_code, 200, response.json)
            self.assertEqual(response.json["location"], "GitHub data-test/exam-data")
            method, path, payload = request.call_args.args
            self.assertEqual((method, path), ("PUT", "exam-data/R_ON_P_B_9.md"))
            self.assertEqual(payload["branch"], "data-test")
            markdown = base64.b64decode(payload["content"]).decode("utf-8")
            self.assertIsNotNone(IMAGE_URI.search(markdown))
            self.assertEqual(main.cache[("q", "R_ON_P_B_9.md")][0], markdown)
            main.questions.clear_caches()

    def test_full_app_local_save_index_and_status_update(self):
        # Run the real app with isolated local storage rather than a fake save callback.
        with patch.dict(os.environ, {"GITHUB_TOKEN": "", "DATA_REPO": ""}):
            import app as main
        pdf = retina_pdf(self.root / "full-app.pdf")
        with patch.object(main.settings, "GH", False), patch.object(main.settings, "QDIR", str(self.root)), \
                patch.dict(main.LOC, {"q": str(self.root)}):
            main.questions.clear_caches()
            client = main.app.test_client()
            response = client.post("/api/pdf-convert", data={
                "name": "R_ON_P_B_8.md", "pdf": (io.BytesIO(pdf.read_bytes()), "exam.pdf"),
            }, content_type="multipart/form-data")
            self.assertEqual(response.status_code, 200, response.json)
            self.assertTrue((self.root / "R_ON_P_B_8.md").is_file())
            self.assertEqual(client.get("/api/index").json[0]["q"], [[1, ""]])
            question = client.get("/api/file/R_ON_P_B_8.md").json["items"][0]
            self.assertEqual(question["opts"], ["Alpha", "Beta", "Gamma", "Delta"])
            self.assertEqual(question["ans"], 1)
            response = client.post("/api/status", json={"file": "R_ON_P_B_8.md", "n": 1, "status": "correct"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(parse((self.root / "R_ON_P_B_8.md").read_text(encoding="utf-8"))[1][0]["st"], "correct")
            main.questions.clear_caches()


if __name__ == "__main__":
    unittest.main()
