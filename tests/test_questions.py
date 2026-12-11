"""Question filename and model-test compatibility tests."""

import threading
import unittest

from flask import Flask

from tools.questions import (TEMPLATE, TEMPLATE_EXAMPLE, QuestionService, create_blueprint,
                             name_key, parse, parse_name, serialize)


QUESTION = """### Q 1

Sample question

* First
* Second
* Third
* Fourth

## answer
A

## explanation
Sample explanation.

## status

"""


class KaTeXQuestionTemplateTests(unittest.TestCase):
    def test_example_parses_and_round_trips_in_canonical_layout(self):
        head, questions = parse(TEMPLATE_EXAMPLE)
        self.assertEqual(len(questions), 1)
        question = questions[0]
        self.assertEqual(question["n"], 1)
        self.assertEqual(question["opts"], [
            r"$\dfrac{\pi}{4}$", r"$\dfrac{\pi}{2}$", r"$\pi$", r"2$\pi$",
        ])
        self.assertIn(r"$\frac{\lambda}{4}$", question["exp"])
        self.assertEqual(parse(serialize(head, questions))[1], questions)
        self.assertIn("\n\n* ", serialize(head, questions))

    def test_blank_template_parses_with_answer_and_options(self):
        _, questions = parse(TEMPLATE)
        self.assertEqual(len(questions), 1)
        self.assertEqual(len(questions[0]["opts"]), 4)
        self.assertEqual(questions[0]["ans"], "A")

    def test_template_and_manual_file_routes(self):
        saved = {}
        def save_new(name, text):
            if name in saved:
                raise FileExistsError(name)
            saved[name] = text
            return "test storage"

        service = QuestionService(
            load=lambda name: saved.get(name, ""),
            save=lambda name, text: saved.__setitem__(name, text),
            list_names=lambda: list(saved),
            lock=threading.RLock(),
        )
        app = Flask(__name__)
        app.register_blueprint(create_blueprint(service, save_new))
        client = app.test_client()
        response = client.get("/api/template")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["template"], TEMPLATE)
        response = client.post("/api/question-file", json={
            "name": "U_OFF_P_B_1.md", "text": TEMPLATE_EXAMPLE.rstrip("\n"),
        })
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertTrue(saved["U_OFF_P_B_1.md"].endswith("\n"))
        self.assertIn(r"$\dfrac{\pi}{4}$", saved["U_OFF_P_B_1.md"])
        duplicate = client.post("/api/question-file", json={
            "name": "U_OFF_P_B_1.md", "text": TEMPLATE_EXAMPLE,
        })
        self.assertEqual(duplicate.status_code, 409)
        invalid = TEMPLATE_EXAMPLE.replace("\nC\n\n## explanation", "\nZ\n\n## explanation")
        bad_answer = client.post("/api/question-file", json={
            "name": "U_OFF_P_B_2.md", "text": invalid,
        })
        self.assertEqual(bad_answer.status_code, 400)
        self.assertNotIn("U_OFF_P_B_2.md", saved)


class ModelTestFilenameTests(unittest.TestCase):
    def test_model_test_uses_mt_only(self):
        expected = {"co": "U", "mo": "ON", "ph": "MT", "sb": "", "no": 1}
        for name in ("U_ON_MT_1.md", "u_on_mt_1.MD"):
            with self.subTest(name=name):
                self.assertEqual(parse_name(name), expected)
        self.assertIsNone(parse_name("U_ON_M_1.md"))
        self.assertIsNone(parse_name("U_ON_MT_B_1.md"))
        self.assertIsNone(parse_name("U_ON_MT_1.txt"))

    def test_paper_subject_and_model_names_sort(self):
        names = ["U_ON_MT_4.md", "U_ON_MT_2.md", "U_ON_S_C_1.md", "U_ON_P_B_1.md"]
        self.assertEqual(sorted(names, key=name_key), [
            "U_ON_P_B_1.md", "U_ON_S_C_1.md", "U_ON_MT_2.md", "U_ON_MT_4.md",
        ])

    def test_index_and_status_use_mt_filenames(self):
        storage = {name: QUESTION for name in ("U_ON_MT_1.md", "U_ON_MT_2.md", "U_ON_M_3.md")}
        service = QuestionService(
            load=lambda name: storage.get(name, ""),
            save=lambda name, text: storage.__setitem__(name, text),
            list_names=lambda: list(storage),
            lock=threading.RLock(),
        )
        app = Flask(__name__)
        app.register_blueprint(create_blueprint(service))
        client = app.test_client()

        files = client.get("/api/index").get_json()
        self.assertEqual([item["f"] for item in files], ["U_ON_MT_1.md", "U_ON_MT_2.md"])
        self.assertTrue(all(item["ph"] == "MT" and item["sb"] == "" for item in files))
        for name in ("U_ON_MT_1.md", "U_ON_MT_2.md"):
            with self.subTest(name=name):
                response = client.post("/api/status", json={"file": name, "n": 1, "status": "correct"})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(client.get(f"/api/file/{name}").get_json()["items"][0]["st"], "correct")
        self.assertEqual(client.get("/api/file/U_ON_M_3.md").status_code, 400)


if __name__ == "__main__":
    unittest.main()
