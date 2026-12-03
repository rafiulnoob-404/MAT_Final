"""Convert an uploaded exam PDF and save it as a Practice Hub question file."""
import tempfile
from pathlib import Path

from flask import Blueprint, jsonify, request
from tools.questions import parse, parse_name
from pdf2md.converter import convert_document
from pdf2md.mathglyph import repair_markdown


def create_blueprint(save_new, repair_existing=None):
    bp = Blueprint("pdf_converter", __name__)

    @bp.post("/api/repair-text")
    def repair_text():
        """Repair garbled math glyphs in stored question/card files."""
        body = request.get_json(silent=True) or {}
        if not body.get("apply"):
            return jsonify(ok=True, preview=repair_markdown(body.get("text", "")))
        if not repair_existing:
            return jsonify(error="Repair is not available."), 501
        return jsonify(ok=True, **repair_existing())

    @bp.post("/api/pdf-convert")
    def pdf_convert():
        file = request.files.get("pdf")
        name = request.form.get("name", "").strip()
        if not file or not file.filename or not file.filename.lower().endswith(".pdf"):
            return jsonify(error="Choose a PDF file."), 400
        if not parse_name(name):
            return jsonify(error="Invalid question filename. Use a name such as U_OFF_P_B_1.md."), 400
        try:
            with tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / "upload.pdf"
                file.save(path)
                keep_status = request.form.get("status", "").strip().lower() in {"on", "1", "true", "yes"}
                # Embed extracted figures so they survive temporary-file cleanup
                # and work with both local and GitHub-backed storage.
                text, warnings, kind = convert_document(path, renumber=True, keep_status=keep_status)
            count = len(parse(text)[1])
            location = save_new(name, text)
            return jsonify(ok=True, filename=name, kind=kind, questions=count,
                           warnings=warnings, location=location)
        except FileExistsError:
            return jsonify(error=f"{name} already exists. Choose a different number; existing files are not overwritten."), 409
        except ValueError as exc:
            return jsonify(error=str(exc)), 422
        except Exception as exc:
            return jsonify(error=f"Could not convert or save PDF: {exc}"), 500

    return bp
