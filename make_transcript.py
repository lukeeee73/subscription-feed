"""영상 하나의 자막을 받아 주제별로 나누고, 군말을 걷어 낸 한국어 전문으로 옮긴다.

사용: python3 make_transcript.py <video_id>
결과: transcripts/<video_id>.json  (페이지가 그대로 읽는다)

순서
  1. 자막 받기 (youtube-transcript-api). 사람이 단 자막이 있으면 그것, 없으면 자동 자막.
  2. 전체 자막을 한 번에 보내 화자와 주제 경계를 정한다.        (Claude 1회)
  3. 주제마다(긴 주제는 잘라서) 한국어 전문으로 옮긴다.          (Claude 여러 회, 동시에 4개)
     - 요약하지 않는다. 숨소리·"음"·"어"·"you know"·말 더듬기·반복만 걷어 낸다.
     - 원문이 한국어면 번역 없이 같은 규칙으로 다듬기만 한다.

환경 변수
  ANTHROPIC_API_KEY   필수 (Actions에서는 secrets.CLAUDE_API_KEY를 넣는다)
  TRANSCRIPT_MODEL    기본 claude-opus-5-5
  SEGMENT_EFFORT      주제 나누기 effort, 기본 high
  TRANSLATE_EFFORT    번역 effort, 기본 medium
  YT_PROXY_URL        선택. 유튜브가 Actions IP를 막을 때 쓸 프록시 (http://user:pass@host:port)
"""
import concurrent.futures
import datetime
import json
import os
import re
import sys
import urllib.parse
import urllib.request

import anthropic
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api.proxies import GenericProxyConfig

ROOT = os.path.dirname(os.path.abspath(__file__))
VID = re.compile(r"^[A-Za-z0-9_-]{11}$")
MODEL = os.environ.get("TRANSCRIPT_MODEL", "claude-opus-5-5")
SEGMENT_EFFORT = os.environ.get("SEGMENT_EFFORT", "high")
TRANSLATE_EFFORT = os.environ.get("TRANSLATE_EFFORT", "medium")
BETAS = ["server-side-fallback-2026-07-01"]
CHUNK_WORDS = 1800        # 번역 한 번에 보내는 원문 분량 (영어 단어 기준, 대략 12분)
WORKERS = 4

client = anthropic.Anthropic(max_retries=5)
usage_total = {"input_tokens": 0, "output_tokens": 0, "calls": 0, "fallbacks": 0}


# ---------- 1. 자막 ----------

def fetch_captions(video_id):
    proxy = os.environ.get("YT_PROXY_URL")
    api = YouTubeTranscriptApi(proxy_config=GenericProxyConfig(http_url=proxy, https_url=proxy) if proxy else None)
    tlist = api.list(video_id)
    tracks = list(tlist)
    if not tracks:
        raise SystemExit("이 영상에는 자막이 없습니다.")
    # 자동 자막의 언어 = 실제로 말한 언어. 그 언어의 사람 자막이 있으면 우선 쓴다.
    spoken = next((t.language_code for t in tracks if t.is_generated), None)
    langs = [spoken] if spoken else []
    langs += [l for l in ("en", "en-US", "en-GB", "ko") if l not in langs]
    try:
        track = tlist.find_transcript(langs)
    except Exception:
        track = tracks[0]
    fetched = track.fetch()
    snippets = [(s.start, s.text) for s in fetched.snippets if s.text and s.text.strip()]
    print(f"자막: {track.language} ({track.language_code}, {'자동' if track.is_generated else '사람'}) {len(snippets)}줄")
    return {"language": track.language_code, "languageName": track.language, "generated": track.is_generated}, snippets


def to_lines(snippets):
    """짧은 자막 조각을 15~30초 단위 줄로 묶는다. 각 줄은 (시작 초, 텍스트)."""
    lines, start, buf = [], None, []
    for t, text in snippets:
        text = re.sub(r"\s+", " ", text.replace("\n", " ")).strip()
        if start is None:
            start = t
        buf.append(text)
        joined = " ".join(buf)
        if t - start >= 30 or (t - start >= 15 and re.search(r"[.?!。]$", text)) or len(joined) > 600:
            lines.append((int(start), joined))
            start, buf = None, []
    if buf:
        lines.append((int(start), " ".join(buf)))
    return lines


def words(text):
    # 한국어는 띄어쓰기 단위가 영어 단어보다 길어서 1.5배로 친다
    n = len(text.split())
    return int(n * 1.5) if re.search(r"[가-힣]", text) else n


def fmt(sec):
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def render_lines(lines):
    return "\n".join(f"[{s}] {t}" for s, t in lines)


# ---------- Claude 호출 ----------

def ask(system, user, schema, effort, max_tokens):
    """구조화된 JSON 한 개를 받는다. 거절되면 서버가 대체 모델로 다시 돌린다(fallbacks=default)."""
    with client.beta.messages.stream(
        model=MODEL,
        max_tokens=max_tokens,
        betas=BETAS,
        fallbacks="default",
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    ) as stream:
        msg = stream.get_final_message()
    usage_total["calls"] += 1
    usage_total["input_tokens"] += msg.usage.input_tokens
    usage_total["output_tokens"] += msg.usage.output_tokens
    if any(getattr(e, "type", "") == "fallback_message" for e in (getattr(msg.usage, "iterations", None) or [])):
        usage_total["fallbacks"] += 1
        print(f"  (거절 후 대체 모델 {msg.model}가 처리)")
    if msg.stop_reason == "refusal":
        cat = getattr(getattr(msg, "stop_details", None), "category", None)
        raise RuntimeError(f"모델이 거절했습니다 (분류: {cat})")
    if msg.stop_reason == "max_tokens":
        return None  # 호출한 쪽이 더 잘게 나눠 다시 보낸다
    text = next(b.text for b in msg.content if b.type == "text")
    return json.loads(text)


# ---------- 2. 화자와 주제 나누기 ----------

SEGMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "speakers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"name": {"type": "string"}, "role": {"type": "string"}},
                "required": ["name", "role"], "additionalProperties": False,
            },
        },
        "topics": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"start": {"type": "integer"}, "title": {"type": "string"}},
                "required": ["start", "title"], "additionalProperties": False,
            },
        },
    },
    "required": ["speakers", "topics"], "additionalProperties": False,
}

SEGMENT_SYSTEM = """You prepare long-form YouTube transcripts for a Korean reader who will read the full text, topic by topic, and write their own notes under each topic.

Your job in this step is only to find the speakers and the topic boundaries. You will not translate here.

Speakers
- List everyone who talks, in order of how much they talk. Use the name a Korean reader would recognise, written in Korean (e.g. 드와케시 파텔). If a guest's name is not stated anywhere, use a role such as 게스트.
- role: one short Korean phrase (진행자, 게스트, 패널 …).

Topics
- Split the whole video into consecutive sections where the conversation moves to a new subject. A section should be something a reader would want to write one note about.
- start: the integer in square brackets at the start of the transcript line where the section begins. The first section starts at the first line.
- title: a specific Korean title of 8–30 characters that says what is discussed (not "도입", "질문 1"). Use the speakers' own terms where they matter.
- Aim for sections of roughly 4–15 minutes. A 2-hour interview usually has 10–20 sections; a 15-minute video 3–6."""


def segment(meta, lines):
    total = lines[-1][0] if lines else 0
    user = (f"Title: {meta['title']}\nChannel: {meta['channel']}\nLength: about {fmt(total)}\n"
            f"Description:\n{meta.get('desc') or '(none)'}\n\nTranscript (each line starts with [seconds]):\n"
            f"{render_lines(lines)}")
    out = ask(SEGMENT_SYSTEM, user, SEGMENT_SCHEMA, SEGMENT_EFFORT, 32000)
    if out is None:
        raise RuntimeError("주제 나누기 응답이 너무 길어 잘렸습니다.")
    starts = [s for s, _ in lines]
    topics, seen = [], set()
    for t in sorted(out["topics"], key=lambda t: t["start"]):
        # 줄 시작 시간에 딱 맞지 않으면 가장 가까운 줄로 맞춘다
        s = min(starts, key=lambda x: abs(x - t["start"]))
        if s not in seen:
            seen.add(s)
            topics.append({"start": s, "title": t["title"].strip()})
    if not topics or topics[0]["start"] != starts[0]:
        topics.insert(0, {"start": starts[0], "title": "시작"})
    return out["speakers"], topics


# ---------- 3. 주제별 한국어 전문 ----------

TRANSLATE_SCHEMA = {
    "type": "object",
    "properties": {
        "paragraphs": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start": {"type": "integer"},
                    "speaker": {"type": "string"},
                    "text": {"type": "string"},
                },
                "required": ["start", "speaker", "text"], "additionalProperties": False,
            },
        }
    },
    "required": ["paragraphs"], "additionalProperties": False,
}

TRANSLATE_SYSTEM = """You turn one part of a YouTube transcript into clean, complete Korean text that a reader can read instead of watching.

This is a full rendering, not a summary. Every claim, example, number, name, joke and caveat in the source must appear in your output. If you are unsure whether something matters, keep it.

Remove only what a careful transcript editor would remove so the text reads smoothly:
- fillers and hesitations (um, uh, like, you know, I mean, sort of when used as filler; 음, 어, 그, 뭐, 이제 when used as filler)
- false starts, stutters, and words repeated by accident
- caption noise such as [Music], [Laughter], [Applause]
Do not merge, shorten or reorder the actual content.

Language
- If the source is not Korean, translate it into natural, written Korean (평서체 '-다' is not required; keep a natural spoken register such as '-습니다/-요' that fits each speaker). Keep technical terms readable: write the common Korean term and, the first time a less familiar term appears in this part, add the English in parentheses, e.g. 강화학습(RL). Keep product, company and paper names in their usual form.
- If the source is Korean, do not translate. Clean it with the same rules and fix obvious auto-caption mistakes from context.

Speakers and paragraphs
- Auto-captions have no speaker labels. Decide who is speaking from context (questions usually come from the host). speaker must be exactly one of the names given.
- Start a new paragraph whenever the speaker changes, and otherwise every 3–6 sentences at a natural break.
- start: the integer in square brackets of the source line where the paragraph begins.

Lines under "Context" are only there so you know what was just said. Do not render them."""


def render_part(meta, speakers, topic_title, context, part):
    names = ", ".join(f"{s['name']} ({s['role']})" for s in speakers) or "(unknown)"
    user = (f"Video: {meta['title']} — {meta['channel']}\nSpeakers: {names}\nCurrent topic: {topic_title}\n\n"
            f"Context (do not render):\n{render_lines(context) or '(start of video)'}\n\n"
            f"Render these lines:\n{render_lines(part)}")
    out = ask(TRANSLATE_SYSTEM, user, TRANSLATE_SCHEMA, TRANSLATE_EFFORT, 32000)
    if out is None:
        if len(part) < 2:
            raise RuntimeError("한 줄도 번역 응답에 담기지 않습니다.")
        mid = len(part) // 2
        print(f"  {fmt(part[0][0])} 구간이 길어 둘로 나눠 다시 보냅니다")
        return (render_part(meta, speakers, topic_title, context, part[:mid]) +
                render_part(meta, speakers, topic_title, part[max(0, mid - 3):mid], part[mid:]))
    valid = {s["name"] for s in speakers}
    default = speakers[0]["name"] if speakers else ""
    paras = []
    for p in out["paragraphs"]:
        text = p["text"].strip()
        if text:
            paras.append({"start": int(p["start"]), "speaker": p["speaker"] if p["speaker"] in valid else default,
                          "text": text})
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


# ---------- 메타데이터 ----------

def video_meta(video_id):
    meta = {"title": "", "channel": "", "published": "", "desc": ""}
    feed = os.path.join(ROOT, "feed.json")
    if os.path.exists(feed):
        data = json.load(open(feed, encoding="utf-8"))
        chans = {c["key"]: c["name"] for c in data.get("channels", [])}
        for v in data.get("videos", []):
            if v["id"] == video_id:
                meta.update(title=v["title"], channel=chans.get(v["ch"], ""), published=v["published"],
                            desc=v.get("desc", ""))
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


def main():
    if len(sys.argv) != 2 or not VID.match(sys.argv[1]):
        raise SystemExit("사용: python3 make_transcript.py <11자리 영상 ID>")
    video_id = sys.argv[1]
    meta = video_meta(video_id)
    print(f"영상: {meta['title'] or video_id} / {meta['channel']}")

    source, snippets = fetch_captions(video_id)
    lines = to_lines(snippets)

    speakers, topics = segment(meta, lines)
    print(f"화자 {len(speakers)}명, 주제 {len(topics)}개")

    # 주제별로 줄을 나누고, 긴 주제는 다시 자른다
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
        futs = {pool.submit(render_part, meta, speakers, topics[i]["title"], ctx, part): (i, k)
                for i, k, ctx, part in jobs}
        for f in concurrent.futures.as_completed(futs):
            i, k = futs[f]
            results[(i, k)] = f.result()
            print(f"  [{len(results)}/{len(jobs)}] {topics[i]['title']}")
    for (i, k) in sorted(results):
        topics[i]["paragraphs"] += results[(i, k)]

    out = {
        "videoId": video_id,
        "title": meta["title"],
        "channel": meta["channel"],
        "published": meta["published"],
        "source": source,
        "model": MODEL,
        "createdAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "speakers": speakers,
        "topics": [{"id": f"t{n + 1}", **t} for n, t in enumerate(topics) if t["paragraphs"]],
        "usage": usage_total,
    }
    os.makedirs(os.path.join(ROOT, "transcripts"), exist_ok=True)
    path = os.path.join(ROOT, "transcripts", f"{video_id}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    cost = usage_total["input_tokens"] / 1e6 * 4 + usage_total["output_tokens"] / 1e6 * 20
    print(f"완료: {path}  호출 {usage_total['calls']}회, 입력 {usage_total['input_tokens']:,} / "
          f"출력 {usage_total['output_tokens']:,} 토큰, 약 ${cost:.2f} (Opus 5.5 정가 기준)")


if __name__ == "__main__":
    main()
