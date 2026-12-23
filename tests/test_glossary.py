import json
import unittest
from unittest.mock import patch

import glossary


class GlossaryTest(unittest.TestCase):
    @patch("glossary.ai.structured")
    def test_feedback_and_boundaries(self, call):
        row = {"text": "Her epistemic humility was striking."}
        doc = {"textLanguage": "en", "topics": [{"paragraphs": [{"sentences": [row]}]}]}
        entries = [{"text": "epistemic", "known": False, "sentence": "epistemic risk"},
                   {"text": "humility", "known": True, "meaning": "겸손"},
                   {"text": "risk", "del": True}]
        call.return_value = {"items": [
            {"p": 0, "phrase": w, "ko": k} for w, k in
            [("epistemic", "지식에 관한"), ("humility", "겸손"), ("stem", "줄기"), ("absent", "없는")]
        ]}
        with patch("glossary.Path.read_text", return_value=json.dumps({"items": entries})):
            glossary.annotate(doc)
        data = json.loads(call.call_args.args[2])
        self.assertEqual(data["learning"], [["epistemic", "", "epistemic risk"]])
        self.assertEqual(data["known"], [["humility", "겸손", ""]])
        self.assertEqual(row["glosses"], [{"word": "epistemic", "ko": "지식에 관한"}])
        self.assertEqual(row["text"], "Her epistemic humility was striking.")

    @patch("glossary.ai.structured", side_effect=RuntimeError)
    def test_optional(self, call):
        glossary.annotate({"textLanguage": "ko"})
        call.assert_not_called()
        row = {"text": "Test."}
        glossary.annotate({"textLanguage": "en", "topics": [{"paragraphs": [{"sentences": [row]}]}]})
        self.assertEqual(row, {"text": "Test."})
