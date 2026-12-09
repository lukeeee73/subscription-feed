"""저장함(saved.json)의 영상 정보를 채워 index.html을 만든다 (GitHub Pages가 그대로 보여 준다).

사용: python3 build_feed.py
- 저장함: saved.json (피드 페이지에서 URL을 붙여 넣어 저장한 영상). 발행일·설명은 여기서 채워
  feed.json의 saved에 넣는다. saved.json 자체는 브라우저만 고친다 (봇이 고치면 충돌 난다).
- 읽을 글: reading.json (주소만) + articles/ID.json (글 가져오기 워크플로가 남긴 제목·상태). 본문은 위키에만 있다.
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
AID = re.compile(r"^[a-f0-9]{12}$")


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
                    "why": it.get("why") or ""})
    return out


def reading_list():
    """reading.json(내가 고른 글 주소) + articles/ID.json(가져온 결과) → 화면에 쓸 목록. 인터넷에는 묻지 않는다."""
    try:
        items = json.load(open(os.path.join(ROOT, "reading.json"), encoding="utf-8")).get("items", [])
    except Exception:
        return []
    out = []
    for it in items:
        aid = it.get("id", "")
        if not AID.match(aid):
            continue
        try:
            st = json.load(open(os.path.join(ROOT, "articles", aid + ".json"), encoding="utf-8"))
        except Exception:
            st = {}
        url = it.get("url") or ""
        if not url and not st:      # 주소 없이 붙여 넣은 글은 저장이 끝나 상태가 있을 때만
            continue
        host = urllib.parse.urlsplit(url).netloc.removeprefix("www.")
        out.append({"id": aid, "url": url,
                    "title": st.get("title") or it.get("title") or "",
                    "site": st.get("site") or host,
                    "byline": st.get("byline") or "",
                    "published": st.get("published") or "",
                    "addedAt": it.get("addedAt") or "",
                    "status": st.get("status") or "pending",
                    "fetchedAt": st.get("fetchedAt") or "",
                    "method": st.get("method") or "",
                    "chars": st.get("chars"),
                    "raw": st.get("raw") or "",
                    "ko": bool(st.get("ko")),
                    "koTitle": st.get("koTitle") or "",
                    "message": st.get("message") or ""})
    return out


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
            "reading": reading_list(),
            "transcripts": ids_in("transcripts"), "notes": ids_in("notes")}
    with open(os.path.join(ROOT, "feed.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    html = open(os.path.join(ROOT, "template.html"), encoding="utf-8").read()
    assert "__FEED_DATA__" in html
    with open(os.path.join(ROOT, "index.html"), "w", encoding="utf-8") as f:
        f.write(html.replace("__FEED_DATA__", blob))
    print(f"완료: 저장함 {len(saved)}개, 글 {len(data['reading'])}편 → index.html")


if __name__ == "__main__":
    main()
