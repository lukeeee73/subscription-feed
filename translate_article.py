"""위키에 넣은 글(raw/web/…md)을 Gemini로 문단마다 한국어로 옮기고, 어려운 영어 표현을 뽑는다.

사용: python3 translate_article.py <글 ID>
  BRAIN_DIR       luke-brain을 받아 둔 폴더 (필수: 원문을 읽고 번역본을 넣는다)
  GEMINI_API_KEY  필수
  GEMINI_MODEL    기본 gemini-4-neon

결과
  luke-brain raw/web/<원문 이름>.ko.md   한국어 번역. 문단마다 <!-- b:N --> 로 원문의 N번째 문단을 가리킨다
                                          (읽기 화면이 한국어 문단을 누르면 같은 번호의 영어 문단을 보여 준다)
  articles/<ID>.json 의 ko                번역본 경로 (공개 저장소에는 경로만 남는다)

규칙: 요약하거나 빼지 않는다. 전문 용어는 처음 나올 때 '정렬(alignment)'처럼 영어를 괄호에 둔다.
회사·모델·사람 이름은 원문 그대로. 코드·이미지·쪽 표시는 옮기지 않고 그대로 둔다.
원본은 고치지 않는 위키 규칙대로, 번역본도 새 파일로 넣고 다시 옮기면 .ko-2.md 로 새로 넣는다.
"""
import concurrent.futures
import hashlib
import json
import os
import re
import sys

from fetch_article import STATUS_DIR, AID, brain_push, kst_date, now_iso
from make_transcript import MODEL, gemini, usage_total, PRICE_IN, PRICE_OUT

CHUNK = 9000       # 한 번에 보내는 원문 글자 수
WORKERS = 4


def split_blocks(body):
    """빈 줄로 문단을 나눈다 (``` 코드 안의 빈 줄은 무시). read.html의 splitBlocks와 똑같아야 한다."""
    blocks, cur, fence = [], [], False
    for line in body.replace("\r\n", "\n").split("\n"):
        if line.lstrip().startswith("```"):
            fence = not fence
        if not fence and not line.strip():
            if cur:
                blocks.append("\n".join(cur).strip())
                cur = []
            continue
        cur.append(line)
    if cur:
        blocks.append("\n".join(cur).strip())
    return [b for b in blocks if b]


def translatable(b):
    if b.startswith("```") or re.fullmatch(r"<!--.*?-->", b) or re.fullmatch(r"(---|\*\*\*|___)", b):
        return False
    rest = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", b)
    return bool(re.search(r"[A-Za-z]{2,}", rest))


def split_raw(text):
    """위키 원본 = 머리(# 제목, - 원문: …) + '---' + 본문."""
    cut = text.find("\n---\n")
    if not text.startswith("# ") or cut < 0:
        return "", {}, text
    head = {}
    for line in text[:cut].split("\n"):
        m = re.match(r"- ([^:]+): (.*)$", line)
        if m:
            head[m.group(1).strip()] = m.group(2).strip()
    return text[2:text.index("\n")].strip(), head, text[cut + 5:]


SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "blocks": {"type": "array", "items": {"type": "object", "properties": {
            "i": {"type": "integer"}, "ko": {"type": "string"}}, "required": ["i", "ko"]}},
        "glossary": {"type": "array", "items": {"type": "object", "properties": {
            "term": {"type": "string"}, "ko": {"type": "string"}, "note": {"type": "string"}},
            "required": ["term", "ko", "note"]}},
    },
    "required": ["blocks", "glossary"],
}


def prompt(title, items, first):
    return (
        "다음은 영어 글의 문단들입니다. 한국어 독자가 원문 대신 읽을 수 있게 문단마다 한국어로 옮겨 주세요.\n"
        "독자는 AI 연구소가 공개한 모델·연구·정책 글을 주로 읽고, 영어는 읽지만 어려운 단어와 표현에서 막힙니다.\n\n"
        "옮기는 규칙\n"
        "- 요약하거나 빼거나 덧붙이지 말고 문단 전체를 옮깁니다. 문장 수와 논리 순서를 유지합니다.\n"
        "- 직역투를 피하고 자연스러운 한국어로 쓰되, 원문의 단정·유보·조건(may, likely, we believe 등)의 강도는 그대로 살립니다.\n"
        "- 전문 용어와 정책 용어는 처음 나올 때 '정렬(alignment)', '책임 있는 확장 정책(Responsible Scaling Policy)'처럼 영어를 괄호에 둡니다.\n"
        "- 회사·모델·제품·사람·기관 이름은 원문 그대로 둡니다 (Anthropic, Claude, GPT-5, OpenAI, EU AI Act 등).\n"
        "- 마크다운은 유지합니다: 제목(#), 목록(-, 1.), 인용(>), 표(|), 굵게, 링크 [글](주소)의 주소는 그대로.\n"
        "- 숫자·단위·날짜는 그대로 옮깁니다.\n"
        "- 이미 한국어인 문단은 그대로 둡니다.\n"
        "- 결과의 blocks에는 받은 문단 번호 i마다 하나씩, 빠짐없이 ko를 씁니다.\n\n"
        "glossary: 이 문단들에서 영어를 어느 정도 읽는 한국인이 막힐 만한 단어·표현을 고릅니다.\n"
        "- 분야 용어(AI 안전·평가·학습·정책·규제), 관용구, 뜻이 여럿인데 여기서 특별한 뜻으로 쓴 단어 위주. 쉬운 단어는 넣지 않습니다.\n"
        "- term은 원문에 나온 모양 그대로, ko는 짧은 뜻, note는 이 글에서 어떤 뜻으로 쓰였는지 한 줄.\n"
        "- 많아야 15개.\n"
        + (f"\ntitle: 글 제목 '{title}'을 한국어로 옮깁니다.\n" if first else "\ntitle은 빈 문자열로 둡니다.\n")
        + "\n문단 (JSON):\n" + json.dumps([{"i": i, "text": t} for i, t in items], ensure_ascii=False)
    )


def chunks(items):
    out, cur, n = [], [], 0
    for it in items:
        if cur and n + len(it[1]) > CHUNK:
            out.append(cur)
            cur, n = [], 0
        cur.append(it)
        n += len(it[1])
    if cur:
        out.append(cur)
    return out


def run_chunk(title, part, first):
    want = {i for i, _ in part}
    for attempt in range(2):
        out = gemini([{"text": prompt(title, part, first)}], SCHEMA, thinking="low")
        got = {b["i"]: b["ko"].strip() for b in out.get("blocks", []) if b.get("i") in want and b.get("ko", "").strip()}
        if len(got) == len(want) or attempt == 1:
            return out.get("title", "").strip(), got, out.get("glossary", [])
        print(f"  문단 {len(want) - len(got)}개가 빠져 다시 보냄")


def translate(title, blocks):
    items = [(i, b) for i, b in enumerate(blocks) if translatable(b)]
    parts = chunks(items)
    print(f"{MODEL}로 옮기기: 문단 {len(items)}개 / {len(blocks)}개, {len(parts)}번에 나눠 (동시에 {WORKERS}개)")
    ko, gloss, ko_title = {}, [], ""
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as ex:
        futs = [ex.submit(run_chunk, title, p, k == 0) for k, p in enumerate(parts)]
        for k, f in enumerate(futs):
            t, got, g = f.result()
            ko.update(got)
            gloss += g
            if k == 0:
                ko_title = t
    seen, glossary = set(), []
    for g in gloss:
        key = g.get("term", "").strip().lower()
        if key and key not in seen:
            seen.add(key)
            glossary.append(g)
    missing = [i for i, _ in items if i not in ko]
    return ko_title, ko, glossary, missing


def ko_markdown(title, ko_title, head, raw_path, blocks, ko, glossary, missing):
    L = ["# " + (ko_title or title), "",
         "- 원문: " + raw_path.removeprefix("raw/") + (" (" + head["원문"] + ")" if head.get("원문", "").startswith("http") else ""),
         "- 원제: " + title,
         f"- 번역: {MODEL}가 문단마다 옮김 — 요약 없음 ({kst_date(now_iso())})",
         "- 문단 앞의 b:N은 원문의 N번째 문단", ""]
    if missing:
        L.insert(-1, f"- 옮기지 못한 문단 {len(missing)}개는 원문 그대로 둠")
    L += ["---", ""]
    for i, b in enumerate(blocks):
        L += [f"<!-- b:{i} -->", ko.get(i, b), ""]
    if glossary:
        L += ["<!-- glossary -->", "## 어려운 표현", ""]
        for g in glossary:
            note = (" — " + g["note"].strip()) if g.get("note", "").strip() else ""
            L.append(f"- **{g['term'].strip()}**: {g['ko'].strip()}{note}")
        L.append("")
    return "\n".join(L)


def main():
    if len(sys.argv) != 2 or not AID.match(sys.argv[1]):
        sys.exit("사용: python3 translate_article.py <12자리 글 ID>")
    aid = sys.argv[1]
    brain = os.environ.get("BRAIN_DIR", "")
    if not brain or not os.path.isdir(os.path.join(brain, ".git")):
        sys.exit("BRAIN_DIR(luke-brain)이 없습니다. 이 레포 Actions 비밀값 BRAIN_TOKEN을 확인하세요.")
    spath = os.path.join(STATUS_DIR, aid + ".json")
    st = json.load(open(spath, encoding="utf-8"))
    if st.get("status") != "ok" or not st.get("raw"):
        sys.exit("아직 본문이 없는 글입니다")
    text = open(os.path.join(brain, st["raw"]), encoding="utf-8").read()
    title, head, body = split_raw(text)
    blocks = split_blocks(body)
    ko_title, ko, glossary, missing = translate(title or st.get("title", ""), blocks)
    if not ko:
        sys.exit("번역 결과가 비었습니다")
    md = ko_markdown(title or st.get("title", ""), ko_title, head, st["raw"], blocks, ko, glossary, missing)
    # 원본은 고치지 않는다: 같은 이름이 있으면 .ko-2.md, .ko-3.md …
    base = st["raw"].removesuffix(".md")
    name, k = base + ".ko.md", 2
    while os.path.exists(os.path.join(brain, name)):
        name, k = f"{base}.ko-{k}.md", k + 1
    data = md.encode("utf-8")
    with open(os.path.join(brain, name), "wb") as f:
        f.write(data)
    man = os.path.join(brain, "raw.sha256")
    lines = [x for x in open(man, encoding="utf-8").read().splitlines() if x.strip()] if os.path.exists(man) else []
    lines.append(f"{hashlib.sha256(data).hexdigest()}  {name.removeprefix('raw/')}")
    with open(man, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    if not brain_push(brain, "web 번역: " + (ko_title or title)[:60]):
        sys.exit("위키에 올리지 못했습니다 (push 실패)")
    st.update(ko=name, koTitle=ko_title, koAt=now_iso(), koModel=MODEL, koTerms=len(glossary))
    with open(spath, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
        f.write("\n")
    u = usage_total
    cost = u["input_tokens"] / 1e6 * PRICE_IN + u["output_tokens"] / 1e6 * PRICE_OUT
    print(f"완료: {name} (문단 {len(ko)}개, 어려운 표현 {len(glossary)}개, 못 옮긴 문단 {len(missing)}개)")
    print(f"Gemini {u['calls']}회, 입력 {u['input_tokens']:,} · 출력 {u['output_tokens']:,} 토큰, 약 ${cost:.3f} ({MODEL} 정가 기준)")


if __name__ == "__main__":
    main()
