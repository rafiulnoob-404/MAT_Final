"""Custom TTF discovery and safe serving tests."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app as flask_app
from tools import settings


class CustomFontTests(unittest.TestCase):
    def test_lists_and_serves_ttf_files_from_fonts_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            font_dir = Path(tmp) / "fonts"
            font_dir.mkdir()
            (font_dir / "Bangla Study.ttf").write_bytes(b"mock font bytes")
            (font_dir / "ignored.otf").write_bytes(b"not listed")
            with patch.object(settings, "BASE", tmp):
                client = flask_app.app.test_client()
                listed = client.get("/api/fonts")
                self.assertEqual(listed.status_code, 200)
                self.assertEqual([item["filename"] for item in listed.json], ["Bangla Study.ttf"])
                self.assertEqual(listed.json[0]["name"], "Bangla Study")
                response = client.get(listed.json[0]["url"])
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "font/ttf")
            self.assertEqual(response.data, b"mock font bytes")
            response.close()

    def test_rejects_non_ttf_font_urls(self):
        client = flask_app.app.test_client()
        self.assertEqual(client.get("/fonts/not-a-font.woff").status_code, 404)


if __name__ == "__main__":
    unittest.main()
