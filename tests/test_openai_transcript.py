import json
import unittest
from types import SimpleNamespace as Obj
from unittest.mock import patch

import classify
import make_transcript as mt
import openai_text as ai
from judge_transcripts import blind


class TranscriptTests(unittest.TestCase):
    @patch("openai_text.client")
    def test_usage(self, client):
        create = client.return_value.responses.create
        create.return_value = Obj(
            model=ai.LUNA, status="completed", output_text='{"ok": true}',
            usage=Obj(input_tokens=1000, output_tokens=200, input_tokens_details=Obj(cached_tokens=500),
                      output_tokens_details=Obj(reasoning_tokens=100)))
        totals = {}
        self.assertEqual(ai.structured(ai.LUNA, "s", "u", {}, "medium", 1000, totals), {"ok": True})
        self.assertEqual(create.call_args.kwargs["reasoning"], {"effort": "medium"})
        self.assertEqual(totals["usd"], 0.000155)
        create.return_value.status = "incomplete"
        create.return_value.incomplete_details = Obj(reason="max_output_tokens")
        self.assertIsNone(ai.structured(ai.LUNA, "s", "u", {}, "medium", 1000, totals))
        self.assertEqual(totals["usd"], 0.000310)

    @patch("openai_text.structured")
    def test_english(self, call):
        call.side_effect = [
            {"speakers": [{"name": "진행자", "role": "진행자"}], "topics": [{"start": 0, "title": "시장"}]},
            {"paragraphs": [{"speaker": "진행자", "sentences": [{"start": 0, "text": "Hello."}]}]},
            {"keyTopics": ["금리"], "category": "경제·투자"}]
        speakers, topics = mt.render_from_captions(
            {"title": "Markets", "channel": "GS"}, {"source": {"language": "en"}, "snippets": [[0, "Hello"]]})
        doc = dict(model=ai.LUNA, speakers=speakers, topics=topics, usage={"usd": 1})
        self.assertEqual(classify.classify(doc)["category"], "경제·투자")
        self.assertEqual(call.call_args_list[1].args[1], mt.ENGLISH_SYSTEM)
        self.assertEqual([c.args[4] for c in call.call_args_list], ["medium"] * 3)
        self.assertNotIn(ai.LUNA, json.dumps(blind(doc)))
        self.assertNotIn("usd", json.dumps(blind(doc)))
