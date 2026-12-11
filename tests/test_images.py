"""Legacy Markdown image URL serving tests."""
import base64
import tempfile
import urllib.error
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import app as flask_app
from tools import settings


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/pWQAAAAASUVORK5CYII="
)


class LegacyImageRouteTests(unittest.TestCase):
    def test_serves_old_images_folder_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "images" / "Medical_Final_Touch" / "q1_sol1.png"
            image.parent.mkdir(parents=True)
            image.write_bytes(PNG)
            with patch.object(settings, "BASE", tmp), patch.object(settings, "QDIR", str(Path(tmp) / "questions")), \
                    patch.object(settings, "GH", False):
                response = flask_app.app.test_client().get("/images/Medical_Final_Touch/q1_sol1.png")
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.mimetype.startswith("image/png"))
            self.assertEqual(response.data, PNG)
            response.close()

    def test_serves_assets_from_questions_images_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            qdir = Path(tmp) / "questions"
            image = qdir / "images" / "Final_Model_Test_Live_Exam_05" / "q100_sol1.png"
            image.parent.mkdir(parents=True)
            image.write_bytes(PNG)
            with patch.object(settings, "BASE", tmp), patch.object(settings, "QDIR", str(qdir)), patch.object(settings, "GH", False):
                response = flask_app.app.test_client().get(
                    "/images/Final_Model_Test_Live_Exam_05/q100_sol1.png")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data, PNG)
            response.close()

    def test_github_fallback_reads_images_inside_data_question_folder(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        response.read.return_value = PNG
        not_found = urllib.error.HTTPError("url", 404, "not found", {}, None)
        with (
            patch.object(settings, "BASE", "/nonexistent"),
            patch.object(settings, "QDIR", "/nonexistent/questions"),
            patch.object(settings, "GH", True),
            patch.object(settings, "GH_REPO", "owner/data"),
            patch.object(settings, "GH_BRANCH", "data"),
            patch.object(settings, "GH_PATH", "questions"),
            patch("app.urllib.request.urlopen", side_effect=[not_found, response]) as fetch,
        ):
            result = flask_app.app.test_client().get(
                "/images/Final_Model_Test_Live_Exam_05/q100_sol1.png")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.data, PNG)
        self.assertIn("/contents/questions/images/Final_Model_Test_Live_Exam_05/q100_sol1.png", fetch.call_args.args[0].full_url)
        result.close()

    def test_rejects_traversal_and_unsupported_files(self):
        client = flask_app.app.test_client()
        self.assertEqual(client.get("/images/../app.py").status_code, 404)
        self.assertEqual(client.get("/images/question.md").status_code, 404)


if __name__ == "__main__":
    unittest.main()
