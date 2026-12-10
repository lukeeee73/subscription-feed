"""글 주소 하나 → 제목·글쓴이·날짜·본문을 articles/ID.json으로 (GitHub Actions의 article.yml이 부른다).

사용: python3 fetch_article.py <글 ID> <주소>          (주소의 HTML을 받아 본문만 골라낸다)
      python3 fetch_article.py <글 ID> <주소> page.html (받아 둔 HTML로 시험)

본문 고르기는 trafilatura가 한다: 메뉴·광고·댓글을 걷어 내고 소제목·문단·목록·인용·코드·그림만 남긴다.
결과는 대본(transcripts/ID.json)과 같은 모양이라 watch.html?a=ID가 하이라이트·메모를 그대로 쓴다:
  { articleId, url, finalUrl, title, site, author, published, createdAt, lang, source: { via: "web" },
    speakers: [], topics: [{ id, title(소제목, 첫 덩어리는 ""), start: 0, paragraphs: [{ kind, text } | { kind: "img", src, alt }] }] }
  kind: p(문단, 생략) · h3(작은 소제목) · li(목록) · quote(인용) · pre(코드)
글을 못 찾으면(막힘·로그인 글·글이 너무 짧음) 0이 아닌 값으로 끝난다 → 페이지는 '직접 붙여 넣기'를 권한다.
"""
import datetime
import json
import os
import re
import sys
import urllib.parse

import trafilatura
from lxml import etree

ROOT = os.path.dirname(os.path.abspath(__file__))
AID = re.compile(r"^art-[a-z0-9]{6,24}$")
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def normalize(url):
    """본문이 다른 곳에 있는 사이트는 본문이 있는 주소로 바꾼다."""
    u = urllib.parse.urlsplit(url)
    host = u.netloc.lower()
    # 네이버 블로그: PC 주소는 본문을 iframe에 담는다 → 모바일 주소에는 본문이 바로 있다
    m = re.match(r"^/([^/]+)/(\d+)", u.path)
    if host in ("blog.naver.com", "www.blog.naver.com") and m:
        return f"https://m.blog.naver.com/{m.group(1)}/{m.group(2)}"
    q = urllib.parse.parse_qs(u.query)
    if host in ("blog.naver.com", "www.blog.naver.com") and q.get("blogId") and q.get("logNo"):
        return f"https://m.blog.naver.com/{q['blogId'][0]}/{q['logNo'][0]}"
    return url


def download(url):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml",
                                               "Accept-Language": "ko,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=40) as r:
        raw = r.read()
        final = r.geturl()
        ctype = r.headers.get("Content-Type", "")
    if "html" not in ctype and not raw.lstrip()[:200].lower().startswith((b"<!doctype", b"<html")):
        raise SystemExit(f"HTML이 아닙니다 ({ctype or '형식 모름'}). PDF 같은 파일은 아직 못 읽습니다.")
    m = re.search(r"charset=([\w-]+)", ctype)
    enc = m.group(1) if m else None
    if not enc:
        m = re.search(rb'<meta[^>]+charset=["\']?([\w-]+)', raw[:4000], re.I)
        enc = m.group(1).decode() if m else "utf-8"
    try:
        return raw.decode(enc, "replace"), final
    except LookupError:
        return raw.decode("utf-8", "replace"), final


def clean(s):
    return re.sub(r"\s+", " ", s or "").strip()


def blocks(xml, base, title=""):
    """trafilatura XML(<main>) → 주제 목록. 글에서 가장 큰 소제목이 새 주제가 되고, 그보다 작은 소제목은 굵은 문단(h3)."""
    root = etree.fromstring(xml.encode("utf-8"))
    main = root.find("main")
    if main is None:
        main = root
    level = lambda h: int((h.get("rend") or "h2").lower().lstrip("h") or 2) if re.match(r"^h\d$", (h.get("rend") or "h2").lower()) else 2
    # 본문 첫머리에 글 제목이 소제목으로 한 번 더 나오는 사이트가 많다: 그것은 빼고 소제목 크기를 잰다
    is_title = lambda h: h.tag == "head" and title and clean("".join(h.itertext())) == title
    heads = [level(h) for h in main if h.tag == "head" and not is_title(h)]
    top = min(heads) if heads else 2
    topics = [{"id": "t1", "title": "", "start": 0, "paragraphs": []}]
    add = lambda p: topics[-1]["paragraphs"].append(p)
    text_of = lambda node: clean("".join(node.itertext()))

    def img(g):
        src = (g.get("src") or "").strip()
        if src:
            src = urllib.parse.urljoin(base, src)
            if src.startswith(("http://", "https://")):
                add({"kind": "img", "src": src, "alt": clean(g.get("alt") or g.get("title") or "")[:200]})

    for node in main:
        tag = node.tag
        if tag == "head":
            t = text_of(node)
            if not t or is_title(node):
                continue
            if level(node) == top:
                if not topics[-1]["paragraphs"] and not topics[-1]["title"]:
                    topics[-1]["title"] = t
                else:
                    topics.append({"id": f"t{len(topics) + 1}", "title": t, "start": 0, "paragraphs": []})
            else:
                add({"kind": "h3", "text": t})
        elif tag == "p":
            t = text_of(node)
            if t:
                add({"text": t})
            for g in node.iter("graphic"):
                img(g)
        elif tag == "list":
            for it in node.iter("item"):
                t = text_of(it)
                if t:
                    add({"kind": "li", "text": t})
        elif tag == "quote":
            t = text_of(node)
            if t:
                add({"kind": "quote", "text": t})
        elif tag == "code":
            t = "".join(node.itertext()).strip("\n")
            if t.strip():
                add({"kind": "pre", "text": t})
        elif tag == "graphic":
            img(node)
        elif tag == "table":
            for row in node.iter("row"):
                t = " | ".join(clean("".join(c.itertext())) for c in row.iter("cell"))
                if t.strip(" |"):
                    add({"text": t})
        else:
            t = text_of(node)
            if t:
                add({"text": t})
    return [t for t in topics if t["paragraphs"]]


def extract(html, url, final):
    meta = trafilatura.extract_metadata(html, default_url=final)
    xml = trafilatura.extract(html, url=final, output_format="xml", include_images=True, include_tables=True,
                              include_comments=False, include_formatting=False, include_links=False, favor_recall=True)
    if not xml:
        raise SystemExit("본문을 찾지 못했습니다 (로그인이 필요한 글이거나 자바스크립트로만 그리는 페이지일 수 있음).")
    title = clean(meta.title if meta else "") or clean(re.sub(r"<[^>]+>", "", (re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I) or [None, ""])[1]))
    topics = blocks(xml, final, title)
    chars = sum(len(p.get("text", "")) for t in topics for p in t["paragraphs"])
    if chars < 200:
        raise SystemExit(f"본문이 너무 짧습니다 ({chars}자). 막혔거나 글을 잘못 골랐을 수 있습니다.")
    site = clean(meta.sitename if meta else "") or urllib.parse.urlsplit(final).netloc.replace("www.", "")
    return {"title": title or final, "site": site, "author": clean(meta.author if meta else ""),
            "published": (meta.date if meta and meta.date else "") or "", "lang": (meta.language if meta and meta.language else "") or "",
            "excerpt": clean(meta.description if meta else "")[:400], "topics": topics}


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    aid, url = sys.argv[1], sys.argv[2].strip()
    if not AID.match(aid):
        raise SystemExit(f"글 ID 형식이 아닙니다: {aid}")
    if not re.match(r"^https?://", url):
        raise SystemExit(f"http(s) 주소가 아닙니다: {url}")
    if len(sys.argv) > 3:
        html, final = open(sys.argv[3], encoding="utf-8").read(), url
    else:
        html, final = download(normalize(url))
    art = extract(html, url, final)
    out = {"articleId": aid, "url": url, "finalUrl": final, **{k: art[k] for k in ("title", "site", "author", "published", "lang", "excerpt")},
           "createdAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "source": {"via": "web", "extractor": "trafilatura " + trafilatura.__version__},
           "speakers": [], "topics": art["topics"]}
    # 피드 저장함에서 묶어 보기 위한 핵심 주제·카테고리 (위키로는 보내지 않는다). 실패해도 본문은 저장한다
    from classify import label
    label(out)
    os.makedirs(os.path.join(ROOT, "articles"), exist_ok=True)
    with open(os.path.join(ROOT, "articles", aid + ".json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    n = sum(len(t["paragraphs"]) for t in out["topics"])
    print(f"완료: {out['title']} · {out['site']} · 주제 {len(out['topics'])}개 · 문단 {n}개 → articles/{aid}.json")


if __name__ == "__main__":
    main()
