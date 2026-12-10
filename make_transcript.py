"""영상 하나를 군말을 걷어 낸 한국어 전문으로 옮겨 주제별로 나눈다. 길은 두 가지다.

사용: python3 make_transcript.py <video_id> [자막 파일]
결과: transcripts/<video_id>.json  (페이지가 그대로 읽는다)

A. 자막 파일이 있을 때 (기본): 집 노트북이 받은 유튜브 자막 → Claude
  1. 자막 전체를 한 번 보내 화자와 주제 경계를 정한다.            (Claude 1회)
  2. 주제마다(긴 주제는 잘라서) 한국어 전문으로 옮긴다.            (Claude 여러 회, 동시에 4개)
  자막은 fetch_captions.py가 집 노트북(GitHub self-hosted runner)에서 받는다.
  GitHub 서버에서는 유튜브가 자막 요청을 막기 때문이다.

B. 자막 파일이 없을 때 (노트북이 꺼져 있거나 자막이 없는 영상): Gemini가 영상을 직접 듣는다
  1. 영상 URL을 20분씩 잘라 Gemini에 넘긴다. Gemini가 듣고 바로 한국어로 옮긴다.  (구간마다 1회, 동시에 4개)
  2. 옮긴 한국어 전문 전체를 한 번 더 보내 화자 이름과 주제 경계를 정한다.          (1회)
     구간을 따로 옮겼으므로, 주제는 여기서 영상 전체를 보고 정해야 구간 경계에서 끊기지 않는다.

끝으로 classify.py가 핵심 주제와 카테고리를 붙인다 (피드 저장함에서만 쓴다, Claude 1회, ANTHROPIC_API_KEY가 있을 때).

두 길 모두 요약하지 않는다. 군말·말 더듬기·반복만 걷어 내고, 문장마다 시작 시간을 붙인다
(재생 중인 문장을 굵게 표시하는 데 쓴다). 원래 한국어로 말한 영상은 번역하지 않고 다듬기만 한다.
A에서 자막이 영어면 번역하지 않고 영어 그대로 다듬는다 (영어로 읽고, 모르는 대목은 기기 번역으로 본다).
화자 이름과 주제 제목은 한국어로 둔다. 결과의 textLanguage가 본문 언어다 (en 또는 ko).

환경 변수
  ANTHROPIC_API_KEY   A에 필수
  TRANSCRIPT_MODEL    A의 모델, 기본 claude-opus-5-5 (claude-sonnet-5-5로 바꾸면 절반 값)
  SEGMENT_EFFORT      A의 주제 나누기 effort, 기본 high
  TRANSLATE_EFFORT    A의 번역 effort, 기본 medium
  GEMINI_API_KEY      B에 필수 (Google AI Studio 키)
  GEMINI_MODEL        B의 모델, 기본 gemini-4-neon
  TRANSCRIPT_MAX_SEC  B 시험용. 이 초까지만 만든다
  TRANSCRIPT_OUT      결과 파일 경로를 바꿀 때 (모델 비교용). 기본 transcripts/<video_id>.json
"""
import concurrent.futures
import datetime
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
VID = re.compile(r"^[A-Za-z0-9_-]{11}$")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-4-neon")
CLIP = 1200        # 한 번에 보내는 길이 (초)
WORKERS = 4        # 동시에 보내는 구간 수
SEGMENT_THINKING = os.environ.get("SEGMENT_THINKING", "low")   # 주제 나누기는 쉬운 일이라 생각을 적게
MAX_LEN = int(os.environ.get("TRANSCRIPT_MAX_SEC", 12 * 3600))   # 시험용: 앞부분만 만들 때
PRICE_IN, PRICE_OUT = 3.0, 15.0   # Gemini 4 Neon, 100만 토큰당 달러 (생각 토큰은 출력으로 청구)

usage_total = {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "calls": 0}


class PastEnd(Exception):
    pass


# ========== B. Gemini가 영상을 직접 듣기 ==========

# ---------- Gemini 호출 ----------

def gemini(parts, schema, max_tokens=65536, media=False, thinking=None):
    gen = {"responseMimeType": "application/json", "responseSchema": schema, "maxOutputTokens": max_tokens}
    if thinking:
        gen["thinkingConfig"] = {"thinkingLevel": thinking}
    if media:
        gen["mediaResolution"] = "MEDIA_RESOLUTION_LOW"
    body = {"contents": [{"parts": parts}], "generationConfig": gen}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={
        "Content-Type": "application/json", "x-goog-api-key": os.environ["GEMINI_API_KEY"]})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=900) as r:
                d = json.load(r)
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "replace")
            # 시작 지점이 영상 길이를 넘으면 400 "empty ... media" 가 온다 = 영상 끝
            if e.code == 400 and media and "empty" in msg.lower():
                raise PastEnd()
            if e.code in (429, 500, 502, 503, 504) and attempt < 4:
                time.sleep(20 * (attempt + 1))
                continue
            raise RuntimeError(f"Gemini 오류 {e.code}: {msg[:300]}")
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < 4:
                time.sleep(20 * (attempt + 1))
                continue
            raise RuntimeError(f"Gemini 연결 실패: {e}")
        u = d.get("usageMetadata", {})
        usage_total["calls"] += 1
        usage_total["input_tokens"] += u.get("promptTokenCount", 0)
        usage_total["thinking_tokens"] += u.get("thoughtsTokenCount", 0)
        usage_total["output_tokens"] += u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0)
        cand = (d.get("candidates") or [{}])[0]
        text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []) if not p.get("thought"))
        if cand.get("finishReason") == "MAX_TOKENS":
            raise RuntimeError("Gemini 응답이 너무 길어 잘렸습니다.")
        if not text:
            if attempt < 4:
                time.sleep(10)
                continue
            raise RuntimeError(f"Gemini가 빈 응답을 줬습니다 (finishReason={cand.get('finishReason')})")
        return json.loads(text)


# ---------- B-1. 구간별로 듣고 한국어로 옮기기 ----------

CLIP_SCHEMA = {
    "type": "object",
    "properties": {
        "language": {"type": "string"},
        "paragraphs": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "speaker": {"type": "string"},
                "sentences": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"time": {"type": "string"}, "text": {"type": "string"}},
                    "required": ["time", "text"]}}},
            "required": ["speaker", "sentences"]}},
    },
    "required": ["language", "paragraphs"],
}


def clip_prompt(meta, start):
    hms = f"{start // 3600}:{start % 3600 // 60:02d}:{start % 60:02d}"
    return f"""Video: {meta['title']} — {meta['channel']}
Description: {(meta.get('desc') or '(none)')[:1500]}

Listen to this clip of the video and write it out as Korean text that a Korean reader can read comfortably instead of watching.

Content
- This is a full rendering, not a summary. Keep every point, claim, example, number, name, joke and caveat. If unsure whether something matters, keep it.
- Remove only fillers and hesitations, false starts, stutters, words repeated by accident, and noises such as music or laughter.
- If the speech is not Korean, translate it directly from the audio into Korean. If it is Korean, do not translate; clean it with the same rules.

Readability
- Write natural, easy-to-read Korean in the '-습니다/-요' register that fits each speaker.
- Prefer short sentences. Split long spoken run-on sentences into several. Avoid stiff translationese.
- Use the common Korean term for technical words. Add English in parentheses only when the Korean term would be unclear, and at most once per term.
- Keep company, product and paper names in their usual form.

Structure
- speaker: the person's name written in Korean if it is stated, shown or clear from the title or description (e.g. 드와케시 파텔). Otherwise a stable label such as 화자A, 화자B.
- Start a new paragraph whenever the speaker changes, and otherwise every 2–5 sentences at a natural break.
- time: for each sentence, where its content starts, as H:MM:SS measured from the start of the FULL video (this clip starts at {hms}). Times never go backwards.
- language: the ISO 639-1 code of the main spoken language.

If there is no speech, return an empty paragraphs list."""


def parse_time(t):
    nums = [int(x) for x in re.findall(r"\d+", str(t or ""))][-3:]
    sec = 0
    for n in nums:
        sec = sec * 60 + n
    return sec


def render_clip(meta, video_id, start):
    parts = [{"file_data": {"file_uri": f"https://www.youtube.com/watch?v={video_id}"},
              "video_metadata": {"start_offset": f"{start}s", "end_offset": f"{start + CLIP}s", "fps": 0.05}},
             {"text": clip_prompt(meta, start)}]
    out = gemini(parts, CLIP_SCHEMA, media=True)
    paras = [p for p in out.get("paragraphs", []) if any((s.get("text") or "").strip() for s in p.get("sentences", []))]
    times = [parse_time(s["time"]) for p in paras for s in p["sentences"]]
    # 구간 기준 시간으로 답한 경우 보정
    shift = start if start > 0 and times and max(times) < CLIP and min(times) < start else 0
    res, last = [], start
    for p in paras:
        sents = []
        for s in p["sentences"]:
            text = re.sub(r"\s+", " ", s.get("text") or "").strip()
            if not text:
                continue
            t = min(max(parse_time(s["time"]) + shift, start), start + CLIP)
            t = max(t, last)
            last = t
            sents.append({"start": t, "text": text})
        if sents:
            res.append({"start": sents[0]["start"], "speaker": (p.get("speaker") or "").strip() or "화자",
                        "text": " ".join(x["text"] for x in sents), "sentences": sents})
    return out.get("language", ""), res


def render_video(meta, video_id):
    print(f"{GEMINI_MODEL}로 듣고 옮기기: {CLIP // 60}분씩, 동시에 {WORKERS}개")
    paras, lang, start, done = [], "", 0, False
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        while not done and start < MAX_LEN:
            starts = [x for x in (start + i * CLIP for i in range(WORKERS)) if x < MAX_LEN]
            futs = {s: pool.submit(render_clip, meta, video_id, s) for s in starts}
            for s in starts:
                try:
                    l, ps = futs[s].result()
                except PastEnd:
                    done = True
                    continue
                if done:            # 앞 구간에서 영상이 끝났으면 뒤는 버린다
                    continue
                print(f"  {fmt(s)}~ : 문단 {len(ps)}개")
                if not ps and s > 0:
                    done = True
                    continue
                lang = lang or l
                if paras and ps and ps[0]["start"] < paras[-1]["sentences"][-1]["start"]:
                    for p in ps:     # 앞 구간보다 시간이 앞서지 않게
                        for x in p["sentences"]:
                            x["start"] = max(x["start"], paras[-1]["sentences"][-1]["start"])
                        p["start"] = p["sentences"][0]["start"]
                paras += ps
            start += WORKERS * CLIP
    if not paras:
        raise SystemExit("Gemini가 옮긴 결과가 비었습니다.")
    return lang, paras


# ---------- B-2. 화자와 주제 나누기 ----------

SEGMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "speakers": {"type": "array", "items": {
            "type": "object",
            "properties": {"label": {"type": "string"}, "name": {"type": "string"}, "role": {"type": "string"}},
            "required": ["label", "name", "role"]}},
        "topics": {"type": "array", "items": {
            "type": "object",
            "properties": {"start": {"type": "integer"}, "title": {"type": "string"}},
            "required": ["start", "title"]}},
    },
    "required": ["speakers", "topics"],
}


def segment_prompt(meta, paras, labels):
    total = paras[-1]["sentences"][-1]["start"]
    body = "\n".join(f"[{p['start']}] ({p['speaker']}) {p['text']}" for p in paras)
    return f"""You prepare a Korean transcript of a YouTube video for a reader who will read the full text, topic by topic, and write notes under each topic.

Video: {meta['title']} — {meta['channel']}
Length: about {fmt(total)}
Description:
{(meta.get('desc') or '(none)')[:3000]}

The transcript was made in separate 20-minute pieces, so the same person may appear under different labels.

Speakers
- For every label used in the transcript ({', '.join(labels)}), give label (exactly as written), name and role.
- name: the name a Korean reader would recognise, written in Korean (e.g. 드와케시 파텔). Give the same name to labels that are the same person. If a name is not stated anywhere, use a role such as 게스트.
- role: one short Korean phrase (진행자, 게스트, 패널 …).

Topics
- Split the whole video into consecutive sections where the conversation moves to a new subject. A section should be something a reader would want to write one note about.
- start: the integer in square brackets of the paragraph where the section begins. The first section starts at the first paragraph.
- title: a specific Korean title of 8–30 characters that says what is discussed (not "도입", "질문 1").
- Aim for sections of roughly 4–15 minutes. A 2-hour interview usually has 10–20 sections; a 15-minute video 3–6.

Transcript (each paragraph starts with [seconds] and (speaker label)):
{body}"""


def segment(meta, paras):
    labels = list(dict.fromkeys(p["speaker"] for p in paras))
    out = gemini([{"text": segment_prompt(meta, paras, labels)}], SEGMENT_SCHEMA, thinking=SEGMENT_THINKING)
    names = {s["label"].strip(): s["name"].strip() for s in out["speakers"] if s.get("name", "").strip()}
    speakers, seen = [], set()
    for s in out["speakers"]:
        n = s.get("name", "").strip()
        if n and n not in seen:
            seen.add(n)
            speakers.append({"name": n, "role": s.get("role", "").strip()})
    for p in paras:
        p["speaker"] = names.get(p["speaker"], p["speaker"])
        if p["speaker"] not in seen:
            seen.add(p["speaker"])
            speakers.append({"name": p["speaker"], "role": ""})
    # 많이 말한 순서로
    talk = {}
    for p in paras:
        talk[p["speaker"]] = talk.get(p["speaker"], 0) + len(p["text"])
    speakers.sort(key=lambda s: -talk.get(s["name"], 0))
    speakers = [s for s in speakers if talk.get(s["name"])]

    starts = [p["start"] for p in paras]
    topics, used = [], set()
    for t in sorted(out["topics"], key=lambda t: t["start"]):
        s = min(starts, key=lambda x: abs(x - t["start"]))   # 문단 시작에 맞춘다
        if s not in used:
            used.add(s)
            topics.append({"start": s, "title": t["title"].strip()})
    if not topics or topics[0]["start"] != starts[0]:
        topics.insert(0, {"start": starts[0], "title": "시작"})
    bounds = [t["start"] for t in topics] + [10 ** 9]
    for i, t in enumerate(topics):
        t["paragraphs"] = [p for p in paras if bounds[i] <= p["start"] < bounds[i + 1]]
    return speakers, [t for t in topics if t["paragraphs"]]


# ========== A. 집 노트북이 받은 자막 → Claude ==========

CLAUDE_MODEL = os.environ.get("TRANSCRIPT_MODEL") or "claude-opus-5-5"
SEGMENT_EFFORT = os.environ.get("SEGMENT_EFFORT") or "high"
TRANSLATE_EFFORT = os.environ.get("TRANSLATE_EFFORT") or "medium"
CHUNK_WORDS = 1800        # 번역 한 번에 보내는 원문 분량 (영어 단어 기준, 대략 12분)
# 100만 토큰당 달러 (입력, 출력). 생각 토큰은 출력으로 청구된다.
CLAUDE_PRICES = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.1, 0.5)}
# 거절되면 서버가 다른 모델로 다시 돌린다. Haiku에는 이 기능이 없다.
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}

_client = None
usage_hook = None   # experiment.py가 호출마다 쓴 토큰을 구간별로 따로 셀 때 건다


def claude_client():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic(max_retries=5)
    return _client


def ask(system, user, schema, effort, max_tokens):
    """구조화된 JSON 한 개를 받는다. 응답이 max_tokens에 걸려 잘리면 None (호출한 쪽이 더 잘게 나눈다)."""
    extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"} if CLAUDE_MODEL in FALLBACK_MODELS else {}
    with claude_client().beta.messages.stream(
        model=CLAUDE_MODEL,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        **extra,
    ) as stream:
        msg = stream.get_final_message()
    usage_total["calls"] += 1
    usage_total["input_tokens"] += msg.usage.input_tokens
    usage_total["output_tokens"] += msg.usage.output_tokens
    if usage_hook:
        usage_hook(msg)
    if any(getattr(e, "type", "") == "fallback_message" for e in (getattr(msg.usage, "iterations", None) or [])):
        usage_total["fallbacks"] = usage_total.get("fallbacks", 0) + 1
        print(f"  (거절 후 대체 모델 {msg.model}가 처리)")
    if msg.stop_reason == "refusal":
        cat = getattr(getattr(msg, "stop_details", None), "category", None)
        raise RuntimeError(f"모델이 거절했습니다 (분류: {cat})")
    if msg.stop_reason == "max_tokens":
        return None
    text = next(b.text for b in msg.content if b.type == "text")
    return json.loads(text)


def to_lines(snippets):
    """짧은 자막 조각을 5~12초 단위 줄로 묶는다. 각 줄은 (시작 초, 텍스트).
    줄이 짧을수록 번역문의 문장마다 붙는 시간이 정확해진다."""
    lines, start, buf = [], None, []
    for t, text in snippets:
        text = re.sub(r"\s+", " ", text.replace("\n", " ")).strip()
        if not text:
            continue
        if start is None:
            start = t
        buf.append(text)
        joined = " ".join(buf)
        if t - start >= 12 or (t - start >= 5 and re.search(r"[.?!。]$", text)) or len(joined) > 300:
            lines.append((int(start), joined))
            start, buf = None, []
    if buf:
        lines.append((int(start), " ".join(buf)))
    return lines


def words(text):
    # 한국어는 띄어쓰기 단위가 영어 단어보다 길어서 1.5배로 친다
    n = len(text.split())
    return int(n * 1.5) if re.search(r"[가-힣]", text) else n


def render_lines(lines):
    return "\n".join(f"[{s}] {t}" for s, t in lines)


# ---------- A-1. 화자와 주제 나누기 ----------

CLAUDE_SEGMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "speakers": {"type": "array", "items": {
            "type": "object",
            "properties": {"name": {"type": "string"}, "role": {"type": "string"}},
            "required": ["name", "role"], "additionalProperties": False}},
        "topics": {"type": "array", "items": {
            "type": "object",
            "properties": {"start": {"type": "integer"}, "title": {"type": "string"}},
            "required": ["start", "title"], "additionalProperties": False}},
    },
    "required": ["speakers", "topics"], "additionalProperties": False,
}

CLAUDE_SEGMENT_SYSTEM = """You prepare long-form YouTube transcripts for a Korean reader who will read the full text, topic by topic, and write their own notes under each topic.

Your job in this step is only to find the speakers and the topic boundaries. You will not translate here.

Speakers
- List everyone who talks, in order of how much they talk. Use the name a Korean reader would recognise, written in Korean (e.g. 드와케시 파텔). If a guest's name is not stated anywhere, use a role such as 게스트.
- role: one short Korean phrase (진행자, 게스트, 패널 …).

Topics
- Split the whole video into consecutive sections where the conversation moves to a new subject. A section should be something a reader would want to write one note about.
- start: the integer in square brackets at the start of the transcript line where the section begins. The first section starts at the first line.
- title: a specific Korean title of 8–30 characters that says what is discussed (not "도입", "질문 1"). Use the speakers' own terms where they matter.
- Aim for sections of roughly 4–15 minutes. A 2-hour interview usually has 10–20 sections; a 15-minute video 3–6."""


def claude_segment(meta, lines):
    total = lines[-1][0] if lines else 0
    user = (f"Title: {meta['title']}\nChannel: {meta['channel']}\nLength: about {fmt(total)}\n"
            f"Description:\n{(meta.get('desc') or '(none)')[:3000]}\n\nTranscript (each line starts with [seconds]):\n"
            f"{render_lines(lines)}")
    out = ask(CLAUDE_SEGMENT_SYSTEM, user, CLAUDE_SEGMENT_SCHEMA, SEGMENT_EFFORT, 32000)
    if out is None:
        raise RuntimeError("주제 나누기 응답이 너무 길어 잘렸습니다.")
    starts = [s for s, _ in lines]
    topics, seen = [], set()
    for t in sorted(out["topics"], key=lambda t: t["start"]):
        s = min(starts, key=lambda x: abs(x - t["start"]))   # 줄 시작에 맞춘다
        if s not in seen:
            seen.add(s)
            topics.append({"start": s, "title": t["title"].strip()})
    if not topics or topics[0]["start"] != starts[0]:
        topics.insert(0, {"start": starts[0], "title": "시작"})
    speakers = [{"name": s["name"].strip(), "role": s["role"].strip()} for s in out["speakers"] if s["name"].strip()]
    return speakers, topics


# ---------- A-2. 주제별 한국어 전문 ----------

TRANSLATE_SCHEMA = {
    "type": "object",
    "properties": {
        "paragraphs": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "speaker": {"type": "string"},
                "sentences": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"start": {"type": "integer"}, "text": {"type": "string"}},
                    "required": ["start", "text"], "additionalProperties": False}},
            },
            "required": ["speaker", "sentences"], "additionalProperties": False}},
    },
    "required": ["paragraphs"], "additionalProperties": False,
}

TRANSLATE_SYSTEM = """You turn one part of a YouTube transcript into clean, complete Korean text that a Korean reader can read comfortably instead of watching.

Content
- This is a full rendering, not a summary. Keep every point, claim, example, number, name, joke and caveat. If unsure whether something matters, keep it.
- Remove only fillers and hesitations (um, uh, like, you know, I mean, sort of when used as filler; 음, 어, 그, 뭐, 이제 when used as filler), false starts, stutters, words repeated by accident, and caption noise such as [Music], [Laughter], [Applause].
- Do not merge, shorten or reorder the actual content.
- Auto-captions contain mishearings. Fix obvious ones from context (names, technical terms).

Language and readability
- If the source is not Korean, translate it into Korean. If it is Korean, do not translate; clean it with the same rules.
- Write natural, easy-to-read Korean in the '-습니다/-요' register that fits each speaker.
- Prefer short sentences. Split long spoken run-on sentences into several. Avoid stiff translationese.
- Use the common Korean term for technical words. Add English in parentheses only when the Korean term would be unclear, and at most once per term in this part, e.g. 강화학습(RL).
- Keep company, product and paper names in their usual form.

Speakers and paragraphs
- Auto-captions have no speaker labels. Decide who is speaking from context (questions usually come from the host). speaker must be exactly one of the names given.
- Start a new paragraph whenever the speaker changes, and otherwise every 2–5 sentences at a natural break.
- Give each paragraph as a list of sentences. A sentence is one Korean sentence as a reader would punctuate it.
- start: for each sentence, the integer in square brackets of the source line where that sentence's content begins. Starts never go backwards. Several sentences may share one start when they come from the same line.

Lines under "Context" are only there so you know what was just said. Do not render them."""


# 영어 자막: 번역하지 않고 영어 그대로 다듬는다. '>>'는 자동 자막이 화자가 바뀌는 곳에 찍는 표시다
# (exp1에서 Sonnet이 이걸 알려 주면 화자 전환을 거의 다 잡았다).
ENGLISH_SYSTEM = """You turn one part of an English YouTube auto-caption transcript into a clean, complete English transcript that a reader can read comfortably instead of watching.

Content
- This is a full transcript, not a summary. Keep every point, claim, example, number, name, joke and caveat, in the speaker's own words and order.
- Remove only fillers and hesitations (um, uh, like, you know, I mean, sort of when used as filler), false starts, stutters, words repeated by accident, and caption noise such as [Music], [Laughter], [Applause].
- Fix broken or misheard caption words from context (names, technical terms, words split or merged by the captioner). Do not otherwise rephrase; keep the speaker's vocabulary and style.
- Add normal punctuation and capitalisation. Split long spoken run-on sentences into readable sentences.
- Do not translate. The text stays in English.

Speakers and paragraphs
- Auto-captions do not name the speakers, but '>>' in the source marks the point where the speaker changes. Use every '>>' as a speaker boundary and decide from context who it is (questions usually come from the host; a short reply such as 'Yeah.' between two '>>' belongs to the other person). If the lines contain no '>>', decide from context alone. speaker must be exactly one of the names given.
- Start a new paragraph whenever the speaker changes, and otherwise every 2–5 sentences at a natural break.
- Give each paragraph as a list of sentences. A sentence is one English sentence as a reader would punctuate it.
- start: for each sentence, the integer in square brackets of the source line where that sentence's content begins. Starts never go backwards. Several sentences may share one start when they come from the same line.

Lines under "Context" are only there so you know what was just said. Do not render them."""


def text_language(source):
    """대본 본문의 언어. 영어 자막이면 영어로 다듬고, 그 밖에는 한국어로 옮긴다."""
    return "en" if str(source.get("language", "")).lower().startswith("en") else "ko"


def render_part(meta, speakers, topic_title, context, part, system=None):
    names = ", ".join(f"{s['name']} ({s['role']})" for s in speakers) or "(unknown)"
    user = (f"Video: {meta['title']} — {meta['channel']}\nSpeakers: {names}\nCurrent topic: {topic_title}\n\n"
            f"Context (do not render):\n{render_lines(context) or '(start of video)'}\n\n"
            f"Render these lines:\n{render_lines(part)}")
    system = system or TRANSLATE_SYSTEM   # experiment.py가 TRANSLATE_SYSTEM을 바꿔 끼우므로 부를 때 읽는다
    out = ask(system, user, TRANSLATE_SCHEMA, TRANSLATE_EFFORT, 32000)
    if out is None:
        if len(part) < 2:
            raise RuntimeError("한 줄도 번역 응답에 담기지 않습니다.")
        mid = len(part) // 2
        print(f"  {fmt(part[0][0])} 구간이 길어 둘로 나눠 다시 보냅니다")
        return (render_part(meta, speakers, topic_title, context, part[:mid], system) +
                render_part(meta, speakers, topic_title, part[max(0, mid - 3):mid], part[mid:], system))
    valid = {s["name"] for s in speakers}
    default = speakers[0]["name"] if speakers else "화자"
    lo, hi = part[0][0], part[-1][0]
    paras, last = [], lo
    for p in out["paragraphs"]:
        sents = []
        for x in p["sentences"]:
            text = re.sub(r"\s+", " ", x["text"]).strip()
            if not text:
                continue
            st = int(x["start"])
            st = last if st < last or st > hi else st   # 구간 밖이거나 거꾸로 가면 앞 문장 시간으로
            last = st
            sents.append({"start": st, "text": text})
        if sents:
            paras.append({"start": sents[0]["start"], "speaker": p["speaker"] if p["speaker"] in valid else default,
                          "text": " ".join(x["text"] for x in sents), "sentences": sents})
    return paras


def split_parts(lines):
    parts, cur, n = [], [], 0
    for line in lines:
        w = words(line[1])
        if cur and n + w > CHUNK_WORDS:
            parts.append(cur)
            cur, n = [], 0
        cur.append(line)
        n += w
    if cur:
        parts.append(cur)
    return parts


def render_from_captions(meta, captions):
    """자막 → (speakers, topics). topics마다 paragraphs가 채워져 있다."""
    lines = to_lines(captions["snippets"])
    if not lines:
        raise SystemExit("자막 파일이 비어 있습니다.")
    english = text_language(captions.get("source", {})) == "en"
    system = ENGLISH_SYSTEM if english else None
    print(f"{CLAUDE_MODEL}로 주제 나누기 → {'영어 다듬기' if english else '한국어 전문'} (자막 {len(lines)}줄)")
    speakers, topics = claude_segment(meta, lines)
    print(f"화자 {len(speakers)}명, 주제 {len(topics)}개")

    bounds = [t["start"] for t in topics] + [10 ** 9]
    jobs = []
    for i, t in enumerate(topics):
        tl = [l for l in lines if bounds[i] <= l[0] < bounds[i + 1]]
        t["paragraphs"] = []
        for k, part in enumerate(split_parts(tl)):
            first = lines.index(part[0])
            jobs.append((i, k, lines[max(0, first - 4):first], part))

    results = {}
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        futs = {pool.submit(render_part, meta, speakers, topics[i]["title"], ctx, part, system): (i, k)
                for i, k, ctx, part in jobs}
        for f in concurrent.futures.as_completed(futs):
            i, k = futs[f]
            results[(i, k)] = f.result()
            print(f"  [{len(results)}/{len(jobs)}] {topics[i]['title']}")
    for (i, k) in sorted(results):
        topics[i]["paragraphs"] += results[(i, k)]
    return speakers, [t for t in topics if t["paragraphs"]]


# ---------- 메타데이터 ----------

def fmt(sec):
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def video_meta(video_id):
    meta = {"title": "", "channel": "", "published": "", "desc": ""}
    feed = os.path.join(ROOT, "feed.json")
    if os.path.exists(feed):
        data = json.load(open(feed, encoding="utf-8"))
        chans = {c["key"]: c["name"] for c in data.get("channels", [])}
        for v in data.get("videos", []) + data.get("saved", []):
            if v["id"] == video_id and not meta["title"]:
                meta.update(title=v.get("title", ""), channel=chans.get(v.get("ch"), "") or v.get("channel", ""),
                            published=v.get("published", ""), desc=v.get("desc", ""))
    if not meta["title"]:
        url = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(
            f"https://www.youtube.com/watch?v={video_id}")
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
                                        timeout=20) as r:
                o = json.load(r)
            meta.update(title=o.get("title", ""), channel=o.get("author_name", ""))
        except Exception as e:
            print(f"제목을 못 가져왔습니다: {e}")
    return meta


LANG_NAMES = {"en": "영어", "ko": "한국어", "ja": "일본어", "zh": "중국어", "de": "독일어", "fr": "프랑스어", "es": "스페인어"}


def main():
    if len(sys.argv) not in (2, 3) or not VID.match(sys.argv[1]):
        raise SystemExit("사용: python3 make_transcript.py <11자리 영상 ID> [자막 파일]")
    video_id = sys.argv[1]
    captions_path = sys.argv[2] if len(sys.argv) == 3 else ""
    use_captions = bool(captions_path) and os.path.exists(captions_path)
    if use_captions and not os.environ.get("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY가 없습니다 (Actions 시크릿 CLAUDE_API_KEY).")
    if not use_captions and not os.environ.get("GEMINI_API_KEY"):
        raise SystemExit("GEMINI_API_KEY가 없습니다.")
    meta = video_meta(video_id)
    print(f"영상: {meta['title'] or video_id} / {meta['channel']}")

    if use_captions:
        captions = json.load(open(captions_path, encoding="utf-8"))
        source = captions["source"]
        lang = text_language(source)
        speakers, topics = render_from_captions(meta, captions)
        model = CLAUDE_MODEL
        price_in, price_out = CLAUDE_PRICES.get(CLAUDE_MODEL, (0.0, 0.0))
        usage_total.pop("thinking_tokens", None)   # Claude는 생각 토큰을 출력에 합쳐서만 알려 준다
    else:
        if captions_path:
            print("자막 파일이 없어 Gemini가 영상을 직접 듣습니다.")
        spoken, paras = render_video(meta, video_id)
        speakers, topics = segment(meta, paras)
        lang = "ko"
        source = {"language": spoken, "languageName": LANG_NAMES.get(spoken, spoken) + " 음성", "generated": False, "via": "video"}
        model = GEMINI_MODEL
        price_in, price_out = PRICE_IN, PRICE_OUT
    print(f"화자 {len(speakers)}명, 주제 {len(topics)}개, 문단 {sum(len(t['paragraphs']) for t in topics)}개")
    if not topics:
        raise SystemExit("옮긴 결과가 비었습니다.")

    cost = usage_total["input_tokens"] / 1e6 * price_in + usage_total["output_tokens"] / 1e6 * price_out
    usage_total["usd"] = round(cost, 3)
    out = {
        "videoId": video_id,
        "title": meta["title"],
        "channel": meta["channel"],
        "published": meta["published"],
        "source": source,
        "textLanguage": lang,   # 본문 언어. 없으면 ko (예전 대본)
        "model": model,
        "createdAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "speakers": speakers,
        "topics": [{"id": f"t{n + 1}", **t} for n, t in enumerate(topics)],
        "usage": usage_total,
    }
    # 피드 저장함에서 묶어 보기 위한 핵심 주제·카테고리 (위키로는 보내지 않는다). 실패해도 대본은 저장한다
    if not os.environ.get("TRANSCRIPT_OUT"):
        from classify import label
        label(out)
    # TRANSCRIPT_OUT: 모델 비교처럼 페이지가 읽는 대본을 덮지 않고 다른 곳에 남길 때
    path = os.environ.get("TRANSCRIPT_OUT") or os.path.join(ROOT, "transcripts", f"{video_id}.json")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    thinking = f"(생각 {usage_total['thinking_tokens']:,} 포함)" if "thinking_tokens" in usage_total else "(생각 포함)"
    print(f"완료: {path}  호출 {usage_total['calls']}회, 입력 {usage_total['input_tokens']:,} / "
          f"출력 {usage_total['output_tokens']:,} 토큰{thinking}, 약 ${cost:.2f} ({model} 정가 기준)")


if __name__ == "__main__":
    main()
