"""Flashcard storage edge cases, including legacy duplicate IDs."""
import threading
import unittest

from flask import Flask

from tools.cards import CardService, create_blueprint, serialize_cards


class DuplicateCardIdTests(unittest.TestCase):
    def setUp(self):
        self.storage = {
            "B.md": serialize_cards([{"id": 4, "color": "#fff3a3", "body": "Biology card"}]),
            "C.md": serialize_cards([{"id": 4, "color": "#fff3a3", "body": "Chemistry card"}]),
        }
        self.service = CardService(
            load=lambda name: self.storage.get(name, ""),
            save=lambda name, text: self.storage.__setitem__(name, text),
            lock=threading.RLock(),
        )

    def test_edit_and_delete_are_scoped_to_subject(self):
        edited = self.service.edit(4, body="Updated biology", source_subject="B")
        self.assertEqual(edited["body"], "Updated biology")
        cards = self.service.list()
        self.assertEqual({c["subject"]: c["body"] for c in cards}, {
            "B": "Updated biology", "C": "Chemistry card",
        })
        self.service.delete(4, subject="C")
        cards = self.service.list()
        self.assertEqual([(c["subject"], c["body"]) for c in cards], [("B", "Updated biology")])

    def test_ambiguous_delete_requires_subject_and_preserves_data(self):
        with self.assertRaisesRegex(ValueError, "subject is required"):
            self.service.delete(4)
        self.assertEqual(len(self.service.list()), 2)

    def test_delete_api_returns_clear_error_for_ambiguous_id(self):
        app = Flask(__name__)
        app.register_blueprint(create_blueprint(self.service))
        response = app.test_client().delete("/api/cards/4")
        self.assertEqual(response.status_code, 400)
        self.assertIn("subject is required", response.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
