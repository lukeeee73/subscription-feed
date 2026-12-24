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

    @patch("glossary.ai.structured")
    def test_article(self, call):
        from copy import deepcopy
        paragraphs = [{"text": "First. A paper trail reveals the plan."},
                      {"kind": "pre", "text": "some code"}, {"kind": "img", "src": "img"}]
        doc = {"lang": "en-US", "topics": [{"paragraphs": paragraphs}]}
        original = deepcopy(doc)
        call.return_value = {"items": [{"p": 1, "phrase": "paper trail", "ko": "문서 기록"}]}
        glossary.annotate_article(doc)
        self.assertEqual(json.loads(call.call_args.args[2])["sentences"],
                         {"0": "First.", "1": "A paper trail reveals the plan."})
        self.assertEqual(paragraphs[0].pop("sentences")[1]["glosses"][0]["ko"], "문서 기록")
        self.assertEqual(doc["topics"], original["topics"])
        self.assertEqual(doc["textLanguage"], "en")
        self.assertEqual(doc["glossaryUsage"]["failed_groups"], 0)
        call.reset_mock()
        glossary.annotate_article(dict(original, lang="ko"))
        call.assert_not_called()
        call.side_effect = RuntimeError
        glossary.annotate_article(original)
        self.assertEqual(original["glossaryUsage"]["failed_groups"], 1)
        self.assertNotIn("sentences", paragraphs[0])

    @patch("glossary.ai.structured")
    def test_on_demand(self, call):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        def answer(model, prompt, user, schema, effort, limit, usage):
            self.assertIn("detail", schema["properties"]["items"]["items"]["required"])
            usage.update(calls=1, usd=.01)
            return {"items": [{"p": 0, "phrase": "paper trail", "ko": "문서 기록",
                               "detail": "여기서는 사업 초기의 허가 서류를 가리킵니다."}]}

        call.side_effect = answer
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder, name in [("articles", "art-abcdef"), ("transcripts", "ZEheHVY89Iw")]:
                (root / folder).mkdir()
                path = root / folder / (name + ".json")
                row = {"text": "A paper trail."}
                p = row if folder == "articles" else {"sentences": [row]}
                doc = {"lang": "en", "textLanguage": "en", "topics": [{"paragraphs": [p]}]}
                path.write_text(json.dumps(doc))
                glossary.explain_saved(root, name, "test-12345")
                result = json.loads(path.read_text())
                self.assertEqual(result["glossaryRequest"], "test-12345")
                self.assertIn("허가", glossary.sentences(result)[0]["glosses"][0]["detail"])
                with patch("glossary.ai.structured", side_effect=RuntimeError) as failure:
                    glossary.explain_saved(root, name, "test-12345")
                    failure.assert_not_called()
                    with self.assertRaises(RuntimeError):
                        glossary.explain_saved(root, name, "test-12346")
                    self.assertEqual(json.loads(path.read_text()), result)
