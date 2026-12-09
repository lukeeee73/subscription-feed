"""번역 모델·추론 수준 실험: 같은 영어 자막 구간을 조건마다 옮겨 비용과 품질을 견준다.

대본 만들기(make_transcript.py)의 번역 단계만 떼어 쓴다. 화자 이름과 주제는 한 번만 정해
모든 조건에 똑같이 주므로, 결과의 차이는 번역 단계의 모델·추론 수준·지시문에서만 나온다.

  python3 experiment.py prepare <자막 폴더> <준비 폴더>
      자막 폴더의 <영상ID>.json마다 화자·주제를 정하고(Sonnet 1회) 구간을 무작위로 뽑는다.
      결과: <준비 폴더>/passages.json
  python3 experiment.py run <준비 폴더> <조건 이름> <결과 파일>
      조건 하나로 모든 구간을 옮긴다. 구간마다 쓴 토큰·비용·시간을 함께 남긴다.

조건 이름: <haiku|sonnet|opus>-<low|medium|high|xhigh|max>[-old][-r2 …]
  old  '>>' 설명이 없는 지금 지시문 그대로 (대조군). 없으면 '>>'를 알려 주는 새 지시문
  rN   같은 조건을 한 번 더 돌릴 때 붙이는 꼬리표 (결과가 얼마나 흔들리는지 본다)

환경 변수
  ANTHROPIC_API_KEY   필수
  EXP_SEED            구간을 뽑는 난수 씨앗, 기본 20261209
  EXP_PASSAGES        영상마다 뽑는 구간 수, 기본 4
  EXP_MINUTES         구간 길이(분), 기본 4
"""
import concurrent.futures
import json
import os
import random
import re
import sys
import threading
import time

import make_transcript as mt

MODELS = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5"}
EFFORTS = ("low", "medium", "high", "xhigh", "max")
CONDITION = re.compile(r"^(haiku|sonnet|opus)-(low|medium|high|xhigh|max)(-old)?(-r\d)?$")
SEGMENT_MODEL = "claude-sonnet-5-5"
SKIP_HEAD, SKIP_TAIL = 120, 30     # 맨 앞 예고편 짜깁기와 맨 끝 인사는 뽑지 않는다
MAX_TOKENS = 64000                 # 추론을 길게 해도 답이 잘리지 않게 (모든 조건 같음)
WORKERS = 3

OLD_SPEAKER_RULE = ("- Auto-captions have no speaker labels. Decide who is speaking from context "
                    "(questions usually come from the host). speaker must be exactly one of the names given.")
NEW_SPEAKER_RULE = ("- Auto-captions do not name the speakers, but '>>' in the source marks the point where the "
                    "speaker changes. Use every '>>' as a speaker boundary and decide from context who it is "
                    "(questions usually come from the host; a short reply such as 'Yeah.' between two '>>' "
                    "belongs to the other person). If the lines contain no '>>', decide from context alone. "
                    "speaker must be exactly one of the names given.")


def cost(model, tin, tout):
    pin, pout = mt.CLAUDE_PRICES[model]
    return tin / 1e6 * pin + tout / 1e6 * pout


# ---------- 준비: 화자·주제 정하기, 구간 뽑기 ----------

def pick_passages(video_id, lines, n, seconds, seed):
    """영상을 n등분하고 등분마다 무작위 지점에서 seconds 길이 구간을 하나씩 뽑는다."""
    rnd = random.Random(f"{seed}:{video_id}")
    lo, hi = lines[0][0] + SKIP_HEAD, lines[-1][0] - SKIP_TAIL
    span = (hi - lo) / n
    out = []
    for k in range(n):
        a, b = lo + k * span, lo + (k + 1) * span
        last = max(a, b - seconds)                       # 구간이 등분 밖으로 넘치지 않게
        cands = [i for i, l in enumerate(lines) if a <= l[0] <= last]
        if not cands:
            continue
        i = rnd.choice(cands)
        part = [l for l in lines[i:] if l[0] < lines[i][0] + seconds]
        if len(part) >= 5:
            out.append((i, part))
    return out


def prepare(caps_dir, out_dir):
    seed = os.environ.get("EXP_SEED") or "20261209"
    n = int(os.environ.get("EXP_PASSAGES") or 4)
    seconds = int(float(os.environ.get("EXP_MINUTES") or 4) * 60)
    mt.CLAUDE_MODEL = SEGMENT_MODEL
    videos, passages = [], []
    for name in sorted(os.listdir(caps_dir)):
        vid = name[:-5]
        if not name.endswith(".json") or not mt.VID.match(vid):
            continue
        caps = json.load(open(os.path.join(caps_dir, name), encoding="utf-8"))
        src = caps.get("source", {})
        if not str(src.get("language", "")).startswith("en"):
            print(f"{vid}: 영어 자막이 아니라서 뺍니다 ({src.get('languageName')})")
            continue
        lines = mt.to_lines(caps["snippets"])
        if not lines or lines[-1][0] - lines[0][0] < SKIP_HEAD + SKIP_TAIL + n * seconds:
            print(f"{vid}: 너무 짧아서 뺍니다")
            continue
        meta = mt.video_meta(vid)
        before = dict(mt.usage_total)
        speakers, topics = mt.claude_segment(meta, lines)
        tin = mt.usage_total["input_tokens"] - before["input_tokens"]
        tout = mt.usage_total["output_tokens"] - before["output_tokens"]
        print(f"{vid}: {meta['title']} / 자막 {len(lines)}줄, 화자 {len(speakers)}명, 주제 {len(topics)}개")
        videos.append({"id": vid, "title": meta["title"], "channel": meta["channel"], "source": src,
                       "minutes": round((lines[-1][0] - lines[0][0]) / 60), "speakers": speakers,
                       "usage": {"input_tokens": tin, "output_tokens": tout,
                                 "usd": round(cost(SEGMENT_MODEL, tin, tout), 4)}})
        for k, (i, part) in enumerate(pick_passages(vid, lines, n, seconds, seed)):
            topic = [t for t in topics if t["start"] <= part[0][0]][-1]["title"]
            passages.append({"pid": f"{vid}.{k + 1}", "video": vid, "start": part[0][0], "end": part[-1][0],
                             "topic": topic, "words": sum(len(l[1].split()) for l in part),
                             "context": lines[max(0, i - 4):i], "lines": part})
    if not passages:
        raise SystemExit("뽑을 구간이 없습니다 (쓸 수 있는 영어 자막이 없음).")
    os.makedirs(out_dir, exist_ok=True)
    data = {"seed": seed, "passagesPerVideo": n, "passageSeconds": seconds, "segmentModel": SEGMENT_MODEL,
            "videos": videos, "passages": passages}
    with open(os.path.join(out_dir, "passages.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    usd = sum(v["usage"]["usd"] for v in videos)
    print(f"영상 {len(videos)}개에서 구간 {len(passages)}개 "
          f"({sum(p['words'] for p in passages):,}단어). 화자·주제 정하기에 약 ${usd:.2f}")


# ---------- 실행: 조건 하나로 모든 구간 옮기기 ----------

def run(prep_dir, name, out_path):
    m = CONDITION.match(name)
    if not m:
        raise SystemExit(f"조건 이름이 틀렸습니다: {name}")
    model, effort, prompt = MODELS[m.group(1)], m.group(2), "old" if m.group(3) else "new"
    data = json.load(open(os.path.join(prep_dir, "passages.json"), encoding="utf-8"))
    videos = {v["id"]: v for v in data["videos"]}

    mt.CLAUDE_MODEL, mt.TRANSLATE_EFFORT = model, effort
    assert mt.TRANSLATE_SYSTEM.count(OLD_SPEAKER_RULE) == 1, "번역 지시문의 화자 규칙이 바뀌었습니다"
    if prompt == "new":
        mt.TRANSLATE_SYSTEM = mt.TRANSLATE_SYSTEM.replace(OLD_SPEAKER_RULE, NEW_SPEAKER_RULE)
    ask = mt.ask
    mt.ask = lambda system, user, schema, eff, max_tokens: ask(system, user, schema, eff, MAX_TOKENS)

    local = threading.local()

    def hook(msg):
        u = local.usage
        u["calls"] += 1
        u["input_tokens"] += msg.usage.input_tokens
        u["output_tokens"] += msg.usage.output_tokens
        if any(getattr(e, "type", "") == "fallback_message" for e in (getattr(msg.usage, "iterations", None) or [])):
            u["fallback"] = msg.model          # 거절 뒤 다른 모델이 대신 옮긴 구간 (조건이 섞였으니 따로 본다)
    mt.usage_hook = hook

    def one(p):
        local.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}
        v = videos[p["video"]]
        t0 = time.time()
        res = {"pid": p["pid"]}
        try:
            res["paragraphs"] = mt.render_part({"title": v["title"], "channel": v["channel"]}, v["speakers"],
                                               p["topic"], [tuple(l) for l in p["context"]],
                                               [tuple(l) for l in p["lines"]])
        except Exception as e:                     # 구간 하나가 실패해도 나머지는 남긴다
            res["error"] = f"{type(e).__name__}: {e}"
        u = local.usage
        u["usd"] = round(cost(model, u["input_tokens"], u["output_tokens"]), 5)
        res["usage"], res["seconds"] = u, round(time.time() - t0, 1)
        return res

    print(f"{name}: {model}, effort {effort}, 지시문 {prompt}, 구간 {len(data['passages'])}개")
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(one, data["passages"]))
    for r in results:
        print(f"  {r['pid']}: {r.get('error') or str(len(r['paragraphs'])) + '문단'}, "
              f"출력 {r['usage']['output_tokens']:,}토큰, ${r['usage']['usd']:.4f}, {r['seconds']}초")
    total = {k: sum(r["usage"][k] for r in results) for k in ("calls", "input_tokens", "output_tokens")}
    total["usd"] = round(cost(model, total["input_tokens"], total["output_tokens"]), 4)
    total["seconds"] = round(sum(r["seconds"] for r in results), 1)
    out = {"condition": name, "model": model, "effort": effort, "prompt": prompt, "usage": total,
           "errors": sum(1 for r in results if "error" in r), "results": results}
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"완료: 입력 {total['input_tokens']:,} / 출력 {total['output_tokens']:,} 토큰(생각 포함), "
          f"약 ${total['usd']:.3f}, 실패 {out['errors']}개")
    if out["errors"] == len(results):
        raise SystemExit("모든 구간이 실패했습니다.")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "prepare":
        prepare(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 5 and sys.argv[1] == "run":
        run(sys.argv[2], sys.argv[3], sys.argv[4])
    else:
        raise SystemExit(__doc__)
