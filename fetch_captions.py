"""유튜브 자막만 받아 파일로 남긴다. 집 노트북(self-hosted runner)에서 돈다.

사용: python3 fetch_captions.py <video_id> <저장할 파일>
결과: {"source": {...}, "snippets": [[시작 초, 텍스트], ...], "words": [[시작 밀리초, 단어], ...]}
      자막이 없거나 받지 못하면 종료 코드 1 (워크플로가 Gemini 방식으로 넘어간다)

유튜브는 GitHub 서버(클라우드 IP)의 자막 요청을 막지만, 집 인터넷에서는 막지 않는다.
API 키는 쓰지 않는다. 번역은 GitHub 서버에서 OpenAI가 한다.
macOS 기본 python3(3.9)에서도 돌게 쓴다.
"""
import json
import re
import sys
import urllib.parse
import urllib.request

from youtube_transcript_api import YouTubeTranscriptApi

VID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def title_of(video_id):
    url = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(
        f"https://www.youtube.com/watch?v={video_id}")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=20) as r:
            return json.load(r).get("title", "")
    except Exception:
        return ""


def pick(tracks, title=""):
    """고르는 순서: 사람이 단 영어·한국어 → 자동 영어·한국어 → 다른 사람 자막 → 첫 자동 자막.
    자동 더빙이 켜진 영상은 아랍어 같은 더빙 언어의 자동 자막이 먼저 나와서,
    '첫 자동 자막 = 원래 말한 언어'로 고르면 더빙 대사를 다시 번역하게 된다.
    제목에 한글이 있으면 한국어 영상으로 보고 한국어를 영어보다 먼저 고른다."""
    preferred = ("ko", "en", "en-US", "en-GB") if re.search(r"[가-힣]", title) else ("en", "en-US", "en-GB", "ko")
    for generated in (False, True):
        for lang in preferred:
            for t in tracks:
                if t.is_generated == generated and t.language_code == lang:
                    return t
    human = [t for t in tracks if not t.is_generated]
    return human[0] if human else tracks[0]


def timed_words(data):
    """JSON3의 실제 시작 시각만 사용한다. 줄 전체에 시각 하나뿐이면 건너뛴다."""
    words = []
    for event in data.get("events", []):
        segs = event.get("segs", [])
        if not any(s.get("tOffsetMs", 0) > 0 for s in segs):
            continue
        for i, seg in enumerate(segs):
            token = seg.get("utf8", "").strip()
            if len(token.split()) != 1 or (i and "tOffsetMs" not in seg):
                continue
            start = event["tStartMs"] + seg.get("tOffsetMs", 0)
            if start >= 0 and (not words or start > words[-1][0]):
                words.append([start, token])
    return words


def fetch_words(track, tracks):
    lang = track.language_code.split("-")[0]
    if lang not in ("en", "ko"):
        return []
    # 사람이 쓴 자막은 본문에 유지하고 같은 언어의 자동 자막에서 시각만 보충한다.
    candidates = [track] + [t for t in tracks if t is not track and t.is_generated
                            and t.language_code.split("-")[0] == lang]
    for t in candidates:
        try:
            # youtube-transcript-api 1.2.5의 fetch()는 단어별 오프셋을 버린다.
            response = t._http_client.get(t._url, params={"fmt": "json3"}, timeout=20)
            response.raise_for_status()
            result = timed_words(response.json())
            if result:
                return result
        except Exception as exc:
            print(f"단어 시각 요청 실패: {type(exc).__name__}")
    return []


def fetch(video_id):
    tlist = YouTubeTranscriptApi().list(video_id)
    tracks = list(tlist)
    if not tracks:
        raise RuntimeError("이 영상에는 자막이 없습니다.")
    print("자막 목록: " + ", ".join(f"{t.language_code}({'자동' if t.is_generated else '사람'})" for t in tracks))
    track = pick(tracks, title_of(video_id))
    fetched = track.fetch()
    snippets = [[round(s.start, 2), s.text] for s in fetched.snippets if s.text and s.text.strip()]
    if not snippets:
        raise RuntimeError("자막이 비어 있습니다.")
    kind = "자동" if track.is_generated else "사람"
    print(f"자막: {track.language} ({track.language_code}, {kind}) {len(snippets)}줄")
    source = {"language": track.language_code, "languageName": track.language,
              "generated": track.is_generated, "via": "captions"}
    words = fetch_words(track, tracks)
    print(f"단어 시각 {len(words)}개")
    return {"source": source, "snippets": snippets, "words": words}


def main():
    if len(sys.argv) != 3 or not VID.match(sys.argv[1]):
        raise SystemExit("사용: python3 fetch_captions.py <11자리 영상 ID> <저장할 파일>")
    try:
        out = fetch(sys.argv[1])
    except Exception as e:
        print(f"자막을 못 받았습니다: {type(e).__name__}: {str(e)[:300]}")
        raise SystemExit(1)
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)


if __name__ == "__main__":
    main()
