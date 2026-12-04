"""구독 채널 RSS를 받아 쇼츠를 걸러낸 뒤 index.html을 만든다 (GitHub Pages가 그대로 보여 준다).

사용: python3 build_feed.py
- 채널 목록: channels.json (id가 없으면 handle로 채널 페이지에서 찾아본다)
- 롱폼: playlist_id=UULF<채널ID 뒷부분> 피드 (쇼츠·라이브 제외 업로드 목록, 비공식 규칙)
- 쇼츠 수: 전체 업로드 피드에는 있지만, 롱폼 피드가 덮는 기간 안에서 빠진 영상 수
- 저장함: saved.json (피드 페이지에서 URL을 붙여 넣어 저장한 영상). 발행일·설명은 여기서 채워
  feed.json의 saved에 넣는다. saved.json 자체는 브라우저만 고친다 (봇이 고치면 충돌 난다).
- feed.json도 같이 쓴다 (영상 상세 페이지 watch.html과 make_transcript.py가 읽는다)
"""
import datetime
import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.abspath(__file__))
NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
      "media": "http://search.yahoo.com/mrss/"}
VID = re.compile(r"^[A-Za-z0-9_-]{11}$")
CID = re.compile(r"^UC[A-Za-z0-9_-]{22}$")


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


def resolve_id(handle):
    html = fetch(f"https://www.youtube.com/{handle}").decode("utf-8", "replace")
    m = re.search(r'"externalId":"(UC[A-Za-z0-9_-]{22})"', html)
    if not m:
        raise SystemExit(f"{handle}의 채널 ID를 찾지 못했습니다. channels.json에 id를 직접 넣어 주세요.")
    return m.group(1)


def entries(xml_bytes):
    root = ET.fromstring(xml_bytes)
    out = []
    for e in root.findall("a:entry", NS):
        vid = e.find("yt:videoId", NS).text
        if not VID.match(vid or ""):
            continue
        g = e.find("media:group", NS)
        desc = (g.find("media:description", NS).text or "") if g is not None else ""
        stats = g.find("media:community/media:statistics", NS) if g is not None else None
        out.append({
            "id": vid,
            "title": e.find("a:title", NS).text or "",
            "published": e.find("a:published", NS).text,
            "desc": desc.strip()[:700],
            "views": int(stats.get("views")) if stats is not None and stats.get("views") else None,
        })
    return out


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


def main():
    channels_cfg = json.load(open(os.path.join(ROOT, "channels.json"), encoding="utf-8"))
    videos, channels = [], []
    for i, c in enumerate(channels_cfg):
        cid = c.get("id") or resolve_id(c["handle"])
        if not CID.match(cid):
            raise SystemExit(f"잘못된 채널 ID: {cid}")
        key = f"c{i}"
        longform = entries(fetch(f"https://www.youtube.com/feeds/videos.xml?playlist_id=UULF{cid[2:]}"))
        everything = entries(fetch(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"))
        long_ids = {v["id"] for v in longform}
        oldest_long = min((v["published"] for v in longform), default="")
        skipped = [v for v in everything if v["id"] not in long_ids and v["published"] >= oldest_long]
        channels.append({"key": key, "name": c.get("name") or c.get("handle") or cid,
                         "handle": c.get("handle", ""), "recentUploads": len(everything),
                         "shortsSkipped": len(skipped)})
        videos += [{**v, "ch": key} for v in longform]
        print(f"{c.get('name')}: 롱폼 {len(longform)}개, 최근 업로드 {len(everything)}개 중 쇼츠 {len(skipped)}개 제외")
    videos.sort(key=lambda v: v["published"], reverse=True)
    def ids_in(folder):
        d = os.path.join(ROOT, folder)
        return sorted(f[:-5] for f in os.listdir(d) if f.endswith(".json")) if os.path.isdir(d) else []
    try:
        previous = json.load(open(os.path.join(ROOT, "feed.json"), encoding="utf-8")).get("saved", [])
    except Exception:
        previous = []
    saved = saved_videos(previous)
    data = {"builtAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "channels": channels, "videos": videos, "saved": saved,
            "transcripts": ids_in("transcripts"), "notes": ids_in("notes")}
    with open(os.path.join(ROOT, "feed.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    html = open(os.path.join(ROOT, "template.html"), encoding="utf-8").read()
    assert "__FEED_DATA__" in html
    with open(os.path.join(ROOT, "index.html"), "w", encoding="utf-8") as f:
        f.write(html.replace("__FEED_DATA__", blob))
    print(f"완료: 채널 영상 {len(videos)}개, 저장함 {len(saved)}개 → index.html")


if __name__ == "__main__":
    main()
