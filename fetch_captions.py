"""유튜브 자막만 받아 파일로 남긴다. 집 노트북(self-hosted runner)에서 돈다.

사용: python3 fetch_captions.py <video_id> <저장할 파일>
결과: {"source": {...}, "snippets": [[시작 초, 텍스트], ...]}
      자막이 없거나 받지 못하면 종료 코드 1 (워크플로가 Gemini 방식으로 넘어간다)

유튜브는 GitHub 서버(클라우드 IP)의 자막 요청을 막지만, 집 인터넷에서는 막지 않는다.
API 키는 쓰지 않는다. 번역은 GitHub 서버에서 Claude가 한다.
macOS 기본 python3(3.9)에서도 돌게 쓴다.
"""
import json
import re
import sys

from youtube_transcript_api import YouTubeTranscriptApi

VID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def fetch(video_id):
    tlist = YouTubeTranscriptApi().list(video_id)
    tracks = list(tlist)
    if not tracks:
        raise RuntimeError("이 영상에는 자막이 없습니다.")
    # 자동 자막의 언어 = 실제로 말한 언어. 그 언어의 사람 자막이 있으면 우선 쓴다.
    spoken = next((t.language_code for t in tracks if t.is_generated), None)
    langs = [spoken] if spoken else []
    langs += [l for l in ("en", "en-US", "en-GB", "ko") if l not in langs]
    try:
        track = tlist.find_transcript(langs)
    except Exception:
        track = tracks[0]
    fetched = track.fetch()
    snippets = [[round(s.start, 2), s.text] for s in fetched.snippets if s.text and s.text.strip()]
    if not snippets:
        raise RuntimeError("자막이 비어 있습니다.")
    kind = "자동" if track.is_generated else "사람"
    print(f"자막: {track.language} ({track.language_code}, {kind}) {len(snippets)}줄")
    source = {"language": track.language_code, "languageName": track.language,
              "generated": track.is_generated, "via": "captions"}
    return {"source": source, "snippets": snippets}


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
