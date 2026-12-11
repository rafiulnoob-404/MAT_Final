"""Ensure the web app stays focused on practice, cards, questions and AI."""
import unittest

import app as flask_app


class AppRouteTests(unittest.TestCase):
    def test_core_features_remain_and_pdf_tools_are_disconnected(self):
        routes = {rule.rule for rule in flask_app.app.url_map.iter_rules()}
        for route in (
            "/api/index", "/api/questions", "/api/file/<name>", "/api/status",
            "/api/cards", "/api/template", "/api/question-file",
            "/api/ai/explain", "/api/ai/explanation", "/api/ai/format-card",
        ):
            self.assertIn(route, routes)
        self.assertNotIn("/api/pdf-convert", routes)
        self.assertNotIn("/api/repair-text", routes)


if __name__ == "__main__":
    unittest.main()
