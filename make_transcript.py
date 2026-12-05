"""영상 하나를 Gemini가 직접 듣고, 군말을 걷어 낸 한국어 전문으로 옮겨 주제별로 나눈다.

사용: python3 make_transcript.py <video_id>
결과: transcripts/<video_id>.json  (페이지가 그대로 읽는다)

순서
  1. 영상 URL을 20분씩 잘라 Gemini에 넘긴다. Gemini가 듣고 바로 한국어로 옮긴다.  (구간마다 1회, 동시에 4개)
     - 요약하지 않는다. 군말·말 더듬기·반복만 걷어 내고, 긴 말은 읽기 쉬운 짧은 문장으로 나눈다.
     - 문장마다 시작 시간을 붙인다 (재생 중인 문장을 굵게 표시하는 데 쓴다).
     - 원래 한국어로 말한 영상은 번역하지 않고 같은 규칙으로 다듬기만 한다.
  2. 옮긴 한국어 전문 전체를 한 번 더 보내 화자 이름과 주제 경계를 정한다.          (1회)
     구간을 따로 옮겼으므로, 주제는 여기서 영상 전체를 보고 정해야 구간 경계에서 끊기지 않는다.

유튜브 자막은 쓰지 않는다 (GitHub 서버에서는 유튜브가 자막 요청을 막고, 구글은 영상을 직접 읽으므로 막히지 않는다).

환경 변수
  GEMINI_API_KEY      필수 (Google AI Studio 키)
  GEMINI_MODEL        기본 gemini-4-neon
  TRANSCRIPT_MAX_SEC  시험용. 이 초까지만 만든다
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
MODEL = os.environ.get("GEMINI_MODEL", "gemini-4-neon")
CLIP = 1200        # 한 번에 보내는 길이 (초)
WORKERS = 4        # 동시에 보내는 구간 수
SEGMENT_THINKING = os.environ.get("SEGMENT_THINKING", "low")   # 주제 나누기는 쉬운 일이라 생각을 적게
MAX_LEN = int(os.environ.get("TRANSCRIPT_MAX_SEC", 12 * 3600))   # 시험용: 앞부분만 만들 때
PRICE_IN, PRICE_OUT = 3.0, 15.0   # Gemini 4 Neon, 100만 토큰당 달러 (생각 토큰은 출력으로 청구)

usage_total = {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "calls": 0}


class PastEnd(Exception):
    pass


# ---------- Gemini 호출 ----------

def gemini(parts, schema, max_tokens=65536, media=False, thinking=None):
    gen = {"responseMimeType": "application/json", "responseSchema": schema, "maxOutputTokens": max_tokens}
    if thinking:
        gen["thinkingConfig"] = {"thinkingLevel": thinking}
    if media:
        gen["mediaResolution"] = "MEDIA_RESOLUTION_LOW"
    body = {"contents": [{"parts": parts}], "generationConfig": gen}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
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


# ---------- 1. 구간별로 듣고 한국어로 옮기기 ----------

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
    print(f"{MODEL}로 듣고 옮기기: {CLIP // 60}분씩, 동시에 {WORKERS}개")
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


# ---------- 2. 화자와 주제 나누기 ----------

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
    if len(sys.argv) != 2 or not VID.match(sys.argv[1]):
        raise SystemExit("사용: python3 make_transcript.py <11자리 영상 ID>")
    if not os.environ.get("GEMINI_API_KEY"):
        raise SystemExit("GEMINI_API_KEY가 없습니다.")
    video_id = sys.argv[1]
    meta = video_meta(video_id)
    print(f"영상: {meta['title'] or video_id} / {meta['channel']}")

    lang, paras = render_video(meta, video_id)
    speakers, topics = segment(meta, paras)
    print(f"화자 {len(speakers)}명, 주제 {len(topics)}개, 문단 {len(paras)}개")

    cost = usage_total["input_tokens"] / 1e6 * PRICE_IN + usage_total["output_tokens"] / 1e6 * PRICE_OUT
    usage_total["usd"] = round(cost, 3)
    out = {
        "videoId": video_id,
        "title": meta["title"],
        "channel": meta["channel"],
        "published": meta["published"],
        "source": {"language": lang, "languageName": LANG_NAMES.get(lang, lang) + " 음성", "generated": False, "via": "video"},
        "model": MODEL,
        "createdAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "speakers": speakers,
        "topics": [{"id": f"t{n + 1}", **t} for n, t in enumerate(topics)],
        "usage": usage_total,
    }
    os.makedirs(os.path.join(ROOT, "transcripts"), exist_ok=True)
    path = os.path.join(ROOT, "transcripts", f"{video_id}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"완료: {path}  호출 {usage_total['calls']}회, 입력 {usage_total['input_tokens']:,} / "
          f"출력 {usage_total['output_tokens']:,} 토큰(생각 {usage_total['thinking_tokens']:,} 포함), "
          f"약 ${cost:.2f} ({MODEL} 정가 기준)")


if __name__ == "__main__":
    main()
