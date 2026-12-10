"""저장한 영상·글에 핵심 주제와 카테고리를 붙인다. 피드의 저장함에서 묶어 보는 데만 쓴다 (위키로는 보내지 않는다).

- 핵심 주제(keyTopics): AI가 자유롭게 고른 1~5개, 중요한 순서. 이름에 제한이 없다.
- 카테고리(category): 1순위 핵심 주제가 들어갈 칸을 아래 고정 목록에서 하나 고른다.

make_transcript.py(대본을 만든 뒤)와 fetch_article.py(본문을 가져온 뒤)가 부른다. 실패해도 대본·본문은 그대로 저장된다.

이미 만든 대본·글을 한꺼번에 채울 때:
  python3 classify.py            카테고리가 없는 transcripts/·articles/ 파일만
  python3 classify.py --all      전부 다시
  python3 classify.py <id> ...   지정한 것만

환경 변수: ANTHROPIC_API_KEY (필수), TRANSCRIPT_MODEL (기본 claude-sonnet-5-5)
"""
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
CATEGORIES = ["AI", "경제·투자", "비즈니스·창업", "과학·수학", "커리어·교육", "사회·철학", "기타"]
MODEL = os.environ.get("TRANSCRIPT_MODEL") or "claude-sonnet-5-5"
MAX_CHARS = 12000   # 보내는 본문 분량. 소제목마다 앞부분만 골라 이 안에 맞춘다

SCHEMA = {
    "type": "object",
    "properties": {
        "keyTopics": {"type": "array", "items": {"type": "string"}},
        "category": {"type": "string", "enum": CATEGORIES},
    },
    "required": ["keyTopics", "category"], "additionalProperties": False,
}

SYSTEM = f"""You label a saved YouTube video or web article for a Korean reader's reading list.

keyTopics
- 1 to 5 core topics of the whole piece, most central first. Rank by how much of the piece is actually about it, not by what the title promises.
- Each is a short Korean noun phrase of 2–12 characters (e.g. AI, 반도체, 금리, 창업, 진로 선택, 수학 교육). Keep the usual form for names (OpenAI, RSI).

category
- Exactly one of: {", ".join(CATEGORIES)}.
- Pick the category that fits the FIRST key topic. Other topics do not change it.
- AI covers AI research, AI products and companies, AGI and AI's effect on society or jobs when AI is the main subject.
- Use 기타 only when nothing else fits."""


def outline(doc, limit=MAX_CHARS):
    """대본·글 JSON에서 소제목과 각 소제목의 앞부분을 골라 한 덩어리 글로 만든다."""
    topics = doc.get("topics") or []
    per = max(300, limit // max(1, len(topics)))
    out, n = [], 0
    for t in topics:
        body = " ".join(p.get("text", "") for p in t.get("paragraphs", []))[:per]
        chunk = (f"## {t['title']}\n" if t.get("title") else "") + body
        if n + len(chunk) > limit:   # 넘치면 소제목만 남긴다 (흐름은 보이게)
            chunk = f"## {t['title']}" if t.get("title") else ""
        out.append(chunk)
        n += len(chunk)
    return "\n\n".join(out)


def classify(doc):
    """대본·글 JSON → {"keyTopics": [...], "category": "..."}"""
    import anthropic
    head = (f"Title: {doc.get('title') or '(none)'}\n"
            f"{'Site' if doc.get('articleId') else 'Channel'}: {doc.get('channel') or doc.get('site') or '(none)'}\n"
            f"Kind: {'article' if doc.get('articleId') else 'video transcript (Korean)'}\n")
    if doc.get("excerpt"):
        head += f"Description: {doc['excerpt']}\n"
    with anthropic.Anthropic(max_retries=5).messages.stream(
        model=MODEL, max_tokens=2000, system=SYSTEM,
        messages=[{"role": "user", "content": head + "\nContent (section titles and the start of each section):\n" + outline(doc)}],
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
    ) as stream:
        msg = stream.get_final_message()
    if msg.stop_reason != "end_turn":
        raise RuntimeError(f"분류 응답이 끝나지 않았습니다 ({msg.stop_reason})")
    out = json.loads(next(b.text for b in msg.content if b.type == "text"))
    topics = []
    for t in out["keyTopics"]:
        t = " ".join(t.split())
        if t and t not in topics:
            topics.append(t)
    cat = out["category"] if out["category"] in CATEGORIES else "기타"
    return {"keyTopics": topics[:5], "category": cat}


def label(doc):
    """doc에 keyTopics·category를 붙인다. 실패하면 붙이지 않고 이유만 알린다 (대본·본문 저장을 막지 않는다)."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("카테고리: ANTHROPIC_API_KEY가 없어 건너뜁니다.")
        return doc
    try:
        doc.update(classify(doc))
        print(f"카테고리: {doc['category']} · 핵심 주제 {', '.join(doc['keyTopics'])}")
    except Exception as e:
        print(f"카테고리를 못 붙였습니다 (대본·본문은 그대로 저장): {e}")
    return doc


def main():
    args = [a for a in sys.argv[1:] if a != "--all"]
    redo = "--all" in sys.argv[1:]
    paths = sorted(glob.glob(os.path.join(ROOT, "transcripts", "*.json")) + glob.glob(os.path.join(ROOT, "articles", "*.json")))
    if args:
        paths = [p for p in paths if os.path.basename(p)[:-5] in args]
    done = 0
    for p in paths:
        doc = json.load(open(p, encoding="utf-8"))
        if doc.get("category") and not (redo or args):
            continue
        print(os.path.relpath(p, ROOT), "-", doc.get("title", ""))
        label(doc)
        if doc.get("category"):
            with open(p, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False, indent=1)
            done += 1
    print(f"완료: {done}개")


if __name__ == "__main__":
    main()
