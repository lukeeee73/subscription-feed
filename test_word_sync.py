import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import make_transcript

from fetch_captions import timed_words
from make_transcript import align_words


class WordSyncTest(unittest.TestCase):
    def test_pause_and_removed_filler(self):
        data = {"events": [
            {"tStartMs": 145, "segs": [{"utf8": "Hello"}, {"utf8": " world", "tOffsetMs": 330},
                                       {"utf8": " um", "tOffsetMs": 900}]},
            {"tStartMs": 5100, "segs": [{"utf8": "Let's"}, {"utf8": " go", "tOffsetMs": 220}]}
        ]}
        captions = {"source": {"language": "en-US"}, "words": timed_words(data)}
        sentences = [{"start": 0, "text": "Hello, world!"}, {"start": 0, "text": "Let’s go."}]
        topics = [{"paragraphs": [{"sentences": sentences}]}]
        self.assertEqual(align_words(topics, captions, "ko"), 0)
        self.assertEqual(align_words(topics, captions, "en"), 4)
        self.assertEqual(sentences[0]["wordStarts"], [0.145, 0.475])
        self.assertEqual(sentences[1]["wordStarts"], [5.1, 5.32])

    def test_only_first_generation_gets_word_times(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = "abcdefghijk"
            path = Path(tmp, "transcripts", video + ".json")
            caps = Path(tmp, "captions.json")
            caps.write_text(json.dumps({"source": {"language": "ko"}, "words": [[0, "오늘은"], [860, "맑아요"]]}))
            meta = dict(title="test", channel="", published="")
            with patch.object(make_transcript, "ROOT", tmp), patch.object(make_transcript, "video_meta", return_value=meta), \
                    patch("sys.argv", ["make_transcript.py", video, str(caps)]), \
                    patch.dict(os.environ, OPENAI_API_KEY="test", TRANSCRIPT_OUT=str(path), COMPARE_CLASSIFY=""):
                for first in (True, False):
                    sentence = {"start": 0, "text": "오늘은 맑아요."}
                    topics = [{"paragraphs": [{"sentences": [sentence]}]}]
                    with patch.dict(make_transcript.usage_total, usd=0), patch.object(make_transcript, "render_from_captions", return_value=([], topics)):
                        make_transcript.main()
                    saved = json.loads(path.read_text())["topics"][0]["paragraphs"][0]["sentences"][0]
                    self.assertEqual("wordStarts" in saved, first)

    def test_no_invented_offsets(self):
        self.assertEqual(timed_words({"events": [{"tStartMs": 5, "segs": [
            {"utf8": "단어별 시간이 없는 자막"}]}]}), [])
        captions = {"source": {"language": "ko"}, "words": [[0, "오늘"], [880, "좋네요"]]}
        sentence = {"start": 0, "text": "오늘 날씨가 좋네요."}
        topics = [{"paragraphs": [{"sentences": [sentence]}]}]
        self.assertEqual(align_words(topics, captions, "ko"), 0)
        self.assertNotIn("wordStarts", sentence)


if __name__ == "__main__":
    unittest.main()
