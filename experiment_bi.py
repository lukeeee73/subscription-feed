"""영어 대본 + 문장별 한국어 번역 실험: 지금 파이프라인(한국어만)과 비용·시간을 견준다.

exp1과 같은 구간(passages.json: 영상 5개 × 4분 구간 4개 = 20구간)을 그대로 쓴다.
화자 이름과 주제는 exp1에서 정한 것을 그대로 주므로 차이는 옮기는 단계에서만 나온다.

  python3 experiment_bi.py <passages.json> <조건 이름> <결과 파일>

조건 이름: <haiku|sonnet|opus>-<low|medium|high>-<ko|bi>
  ko  지금 운영 중인 지시문 그대로 (한국어 전문만). 대조군
  en  영어 원문을 다듬기만 한다 (번역 없음)
  bi  영어 원문을 다듬어(화자 구분, 군말·깨진 단어 걷기) 문장마다 한국어 번역을 짝지어 낸다
"""
import concurrent.futures
import json
import re
import sys
import threading
import time

import make_transcript as mt

MODELS = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5"}
CONDITION = re.compile(r"^(haiku|sonnet|opus)-(low|medium|high)-(ko|bi|en)$")
WORKERS = 3
MODE = "bi"

BI_SCHEMA = {
    "type": "object",
    "properties": {
        "paragraphs": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "speaker": {"type": "string"},
                "sentences": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"start": {"type": "integer"}, "en": {"type": "string"}, "ko": {"type": "string"}},
                    "required": ["start", "en", "ko"], "additionalProperties": False}},
            },
            "required": ["speaker", "sentences"], "additionalProperties": False}},
    },
    "required": ["paragraphs"], "additionalProperties": False,
}

BI_SYSTEM = """You turn one part of an English YouTube auto-caption transcript into a clean English transcript that a learner reads in English, with a Korean translation of every sentence that they can reveal when they get stuck.

English text (what the reader reads first)
- This is a full transcript, not a summary. Keep every point, claim, example, number, name, joke and caveat, in the speaker's own words and order.
- Remove only fillers and hesitations (um, uh, like, you know, I mean, sort of when used as filler), false starts, stutters, words repeated by accident, and caption noise such as [Music], [Laughter], [Applause].
- Fix broken or misheard caption words from context (names, technical terms, words split or merged by the captioner). Do not otherwise rephrase; keep the speaker's vocabulary and style.
- Add normal punctuation and capitalisation. Split long spoken run-on sentences into readable sentences.

Korean translation (shown when the reader taps a sentence)
- ko is a faithful, natural Korean translation of that one English sentence only, in the '-습니다/-요' register that fits the speaker. Do not add or drop content, and do not borrow from neighbouring sentences.
- Use the common Korean term for technical words. Keep company, product and paper names in their usual form.

Speakers and paragraphs
- Auto-captions do not name the speakers, but '>>' in the source marks the point where the speaker changes. Use every '>>' as a speaker boundary and decide from context who it is (questions usually come from the host; a short reply such as 'Yeah.' between two '>>' belongs to the other person). If the lines contain no '>>', decide from context alone. speaker must be exactly one of the names given.
- Start a new paragraph whenever the speaker changes, and otherwise every 2–5 sentences at a natural break.
- start: for each sentence, the integer in square brackets of the source line where that sentence's content begins. Starts never go backwards. Several sentences may share one start when they come from the same line.

Lines under "Context" are only there so you know what was just said. Do not render them."""


EN_SCHEMA = json.loads(json.dumps(BI_SCHEMA))
_s = EN_SCHEMA["properties"]["paragraphs"]["items"]["properties"]["sentences"]["items"]
del _s["properties"]["ko"]
_s["required"] = ["start", "en"]

EN_SYSTEM = (BI_SYSTEM
             .replace(", with a Korean translation of every sentence that they can reveal when they get stuck", "")
             .split("Korean translation (shown")[0]
             + "Speakers and paragraphs" + BI_SYSTEM.split("Speakers and paragraphs", 1)[1])


def render_bi(meta, speakers, topic_title, context, part):
    names = ", ".join(f"{s['name']} ({s['role']})" for s in speakers) or "(unknown)"
    user = (f"Video: {meta['title']} — {meta['channel']}\nSpeakers: {names}\nCurrent topic: {topic_title}\n\n"
            f"Context (do not render):\n{mt.render_lines(context) or '(start of video)'}\n\n"
            f"Render these lines:\n{mt.render_lines(part)}")
    sysp, schema = (EN_SYSTEM, EN_SCHEMA) if MODE == "en" else (BI_SYSTEM, BI_SCHEMA)
    out = mt.ask(sysp, user, schema, mt.TRANSLATE_EFFORT, 64000)
    if out is None:
        raise RuntimeError("응답이 잘렸습니다")
    valid = {s["name"] for s in speakers}
    default = speakers[0]["name"] if speakers else "화자"
    hi, last, paras = part[-1][0], part[0][0], []
    for p in out["paragraphs"]:
        sents = []
        for x in p["sentences"]:
            en, ko = re.sub(r"\s+", " ", x["en"]).strip(), re.sub(r"\s+", " ", x.get("ko", "")).strip()
            if not en:
                continue
            st = int(x["start"])
            st = last if st < last or st > hi else st
            last = st
            sents.append({"start": st, "en": en, "ko": ko})
        if sents:
            paras.append({"start": sents[0]["start"], "speaker": p["speaker"] if p["speaker"] in valid else default,
                          "sentences": sents})
    return paras


def run(passages_path, name, out_path):
    m = CONDITION.match(name)
    if not m:
        raise SystemExit(f"조건 이름이 틀렸습니다: {name}")
    global MODE
    model, effort, mode = MODELS[m.group(1)], m.group(2), m.group(3)
    MODE = mode
    data = json.load(open(passages_path, encoding="utf-8"))
    videos = {v["id"]: v for v in data["videos"]}
    mt.CLAUDE_MODEL, mt.TRANSLATE_EFFORT = model, effort
    if mode == "ko":    # 운영과 똑같이 (max_tokens 32000, 잘리면 둘로 나눠 다시)
        render = mt.render_part
    else:
        render = render_bi

    local = threading.local()

    def hook(msg):
        u = local.usage
        u["calls"] += 1
        u["input_tokens"] += msg.usage.input_tokens
        u["output_tokens"] += msg.usage.output_tokens
    mt.usage_hook = hook

    def one(p):
        local.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}
        v = videos[p["video"]]
        t0 = time.time()
        res = {"pid": p["pid"]}
        try:
            res["paragraphs"] = render({"title": v["title"], "channel": v["channel"]}, v["speakers"], p["topic"],
                                       [tuple(l) for l in p["context"]], [tuple(l) for l in p["lines"]])
        except Exception as e:
            res["error"] = f"{type(e).__name__}: {e}"
        u = local.usage
        pin, pout = mt.CLAUDE_PRICES[model]
        u["usd"] = round(u["input_tokens"] / 1e6 * pin + u["output_tokens"] / 1e6 * pout, 5)
        res["usage"], res["seconds"] = u, round(time.time() - t0, 1)
        return res

    print(f"{name}: {model}, effort {effort}, {mode}, 구간 {len(data['passages'])}개")
    t0 = time.time()
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(one, data["passages"]))
    wall = round(time.time() - t0, 1)
    for r in results:
        print(f"  {r['pid']}: {r.get('error') or str(len(r['paragraphs'])) + '문단'}, "
              f"출력 {r['usage']['output_tokens']:,}토큰, ${r['usage']['usd']:.4f}, {r['seconds']}초")
    total = {k: sum(r["usage"][k] for r in results) for k in ("calls", "input_tokens", "output_tokens")}
    total["usd"] = round(sum(r["usage"]["usd"] for r in results), 4)
    total["seconds"] = round(sum(r["seconds"] for r in results), 1)
    total["wall_seconds"] = wall
    out = {"condition": name, "model": model, "effort": effort, "mode": mode, "usage": total,
           "errors": sum(1 for r in results if "error" in r), "results": results}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"완료: 입력 {total['input_tokens']:,} / 출력 {total['output_tokens']:,} 토큰, ${total['usd']:.3f}, "
          f"구간 합계 {total['seconds']}초, 실제 {wall}초, 실패 {out['errors']}개")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    run(*sys.argv[1:])
