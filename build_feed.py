"""저장함(saved.json)의 영상 정보를 채워 index.html을 만든다 (GitHub Pages가 그대로 보여 준다).

사용: python3 build_feed.py
- 저장함: saved.json (피드 페이지에서 URL을 붙여 넣어 저장한 영상과 글). 영상의 발행일·설명은 여기서 채우고,
  글({kind: "article", id: "art-…", url})의 제목·사이트·날짜는 articles/ID.json(fetch_article.py가 만든 본문)에서 읽어
  feed.json의 saved에 넣는다. 대본·글 파일에 붙은 카테고리·핵심 주제(classify.py)도 함께 넣는다. saved.json 자체는 브라우저만 고친다 (봇이 고치면 충돌 난다).
- 위키로 보낸 노트(notes/ID.json의 wikiDoc)는 보낸 시각과 그 뒤에 고쳤는지를 wiki에 넣는다 (저장함 줄에 표시)
- feed.json도 같이 쓴다 (영상 상세 페이지 watch.html과 make_transcript.py가 읽는다)
"""
import datetime
import json
import os
import re
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
VID = re.compile(r"^[A-Za-z0-9_-]{11}$")
AID = re.compile(r"^art-[a-z0-9]{6,24}$")


def fetch(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))


def video_page_meta(vid):
    """저장한 영상 하나의 발행일·설명·조회수를 유튜브 영상 페이지에서 읽는다. 막히면 빈 값."""
    out = {}
    try:
        html = fetch(f"https://www.youtube.com/watch?v={vid}&hl=en", tries=2).decode("utf-8", "replace")
        m = re.search(r'"publishDate":"([^"]+)"', html) or re.search(r'itemprop="datePublished" content="([^"]+)"', html)
        if m:
            out["published"] = m.group(1)
        m = re.search(r'"shortDescription":("(?:[^"\\]|\\.)*")', html)
        if m:
            out["desc"] = json.loads(m.group(1)).strip()[:700]
        m = re.search(r'"viewCount":"(\d+)"', html)
        if m:
            out["views"] = int(m.group(1))
        m = re.search(r'"ownerChannelName":("(?:[^"\\]|\\.)*")', html)
        if m:
            out["channel"] = json.loads(m.group(1))
    except Exception as e:
        print(f"  {vid}: 영상 페이지를 못 읽었습니다 ({e})")
    if not out.get("channel") or not out.get("title"):
        try:
            url = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(f"https://www.youtube.com/watch?v={vid}")
            o = json.loads(fetch(url, tries=2))
            out["title"] = o.get("title", "")
            out["channel"] = out.get("channel") or o.get("author_name", "")
        except Exception:
            pass
    return out


def transcript_published(vid):
    try:
        return json.load(open(os.path.join(ROOT, "transcripts", vid + ".json"), encoding="utf-8")).get("published") or ""
    except Exception:
        return ""


def labels(folder, item_id):
    """대본·글 파일에 classify.py가 붙여 둔 카테고리와 핵심 주제. 없으면 빈 값 (저장함에서 '분류 전'으로 보인다)."""
    try:
        d = json.load(open(os.path.join(ROOT, folder, item_id + ".json"), encoding="utf-8"))
    except Exception:
        return {"category": "", "keyTopics": []}
    return {"category": d.get("category") or "", "keyTopics": d.get("keyTopics") or []}


def saved_videos(previous):
    """saved.json(내가 고른 영상) + 예전에 채워 둔 정보(previous) → 화면에 쓸 목록. 새 영상만 유튜브에 묻는다."""
    path = os.path.join(ROOT, "saved.json")
    if not os.path.exists(path):
        return []
    items = json.load(open(path, encoding="utf-8")).get("items", [])
    cache = {v["id"]: v for v in previous}
    out = []
    for it in items:
        vid = it.get("id", "")
        if it.get("kind") == "article" and AID.match(vid):
            out.append(saved_article(it))
            continue
        if not VID.match(vid):
            continue
        meta = cache.get(vid)
        if not meta or not meta.get("published"):
            meta = {**(meta or {}), **video_page_meta(vid)}
            # 유튜브가 GitHub 서버에 발행일을 안 주면, 대본을 만들 때 받아 둔 발행일을 쓴다
            if not meta.get("published"):
                meta["published"] = transcript_published(vid)
            print(f"  저장함 {vid}: 발행일 {meta.get('published') or '모름'}")
        out.append({"id": vid,
                    "title": it.get("title") or meta.get("title") or "",
                    "channel": it.get("channel") or meta.get("channel") or "",
                    "published": meta.get("published") or "",
                    "desc": meta.get("desc") or "",
                    "views": meta.get("views"),
                    "addedAt": it.get("addedAt") or "",
                    "why": it.get("why") or "",
                    **labels("transcripts", vid)})
    return out


def wiki_state():
    """notes/ID.json에 적힌 위키 전송 기록 → {ID: {sentAt, path, edited}}. 위키로 보낸 적 없는 노트는 빠진다.
    edited: 보낸 뒤에 노트를 다시 저장했는지 (보낼 때 같이 저장되는 몇 초는 빼고 본다)."""
    out = {}
    d = os.path.join(ROOT, "notes")
    if not os.path.isdir(d):
        return out
    def ts(iso):
        try:
            return datetime.datetime.fromisoformat((iso or "").replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    for f in sorted(os.listdir(d)):
        if not f.endswith(".json"):
            continue
        try:
            n = json.load(open(os.path.join(d, f), encoding="utf-8"))
        except Exception:
            continue
        w = n.get("wikiDoc") or {}
        if not w.get("sentAt"):
            continue
        sent, upd = ts(w["sentAt"]), ts(n.get("updatedAt"))
        out[f[:-5]] = {"sentAt": w["sentAt"], "path": w.get("path") or "",
                       "edited": bool(sent and upd and upd - sent > 10)}
    return out


def saved_article(it):
    """글 하나: 본문을 이미 가져왔으면 거기서 제목·사이트·날짜를, 아니면 저장할 때 적힌 것을 쓴다."""
    a = {}
    try:
        a = json.load(open(os.path.join(ROOT, "articles", it["id"] + ".json"), encoding="utf-8"))
    except Exception:
        pass
    url = it.get("url") or a.get("url") or ""
    host = urllib.parse.urlsplit(url).netloc.replace("www.", "")
    return {"id": it["id"], "kind": "article", "url": url,
            "title": a.get("title") or it.get("title") or url,
            "channel": a.get("site") or it.get("site") or host,
            "author": a.get("author") or "",
            "published": a.get("published") or "",
            "desc": a.get("excerpt") or "",
            "views": None,
            "addedAt": it.get("addedAt") or "",
            "why": it.get("why") or "",
            **labels("articles", it["id"])}


def main():
    def ids_in(folder):
        d = os.path.join(ROOT, folder)
        return sorted(f[:-5] for f in os.listdir(d) if f.endswith(".json")) if os.path.isdir(d) else []
    try:
        previous = json.load(open(os.path.join(ROOT, "feed.json"), encoding="utf-8")).get("saved", [])
    except Exception:
        previous = []
    saved = saved_videos(previous)
    data = {"builtAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "saved": saved,
            "transcripts": ids_in("transcripts"), "articles": ids_in("articles"), "notes": ids_in("notes"),
            "wiki": wiki_state()}
    with open(os.path.join(ROOT, "feed.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    html = open(os.path.join(ROOT, "template.html"), encoding="utf-8").read()
    assert "__FEED_DATA__" in html
    with open(os.path.join(ROOT, "index.html"), "w", encoding="utf-8") as f:
        f.write(html.replace("__FEED_DATA__", blob))
    print(f"완료: 저장함 {len(saved)}개 → index.html")


if __name__ == "__main__":
    main()
