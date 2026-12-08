"""읽고 싶은 인터넷 글의 본문을 가져와 위키(luke-brain, 비공개)의 raw/web/에 원본으로 넣는다.

사용:
  python3 fetch_article.py --missing          # reading.json에서 아직 안 가져온 글 전부
  python3 fetch_article.py --id ID [--url U]  # 한 편 다시 가져오기 (실패했거나 더 나은 판을 원할 때)
  python3 fetch_article.py --test URL         # 저장하지 않고 어느 방법으로 가져와지는지만 본다

환경 변수:
  BRAIN_DIR       luke-brain을 받아 둔 폴더. 있으면 raw/web/에 원본을 넣고 커밋·push 한다.

한 방법이 막히면 다음 방법으로 넘어간다. 본문이 충분히 길게 나오면 거기서 멈춘다.
  1 direct      그 주소를 브라우저처럼 직접 요청 (PDF면 글자를 뽑는다)
  2 alt         같은 글의 다른 주소 (arXiv HTML판, old.reddit 등)
  3 browser     헤드리스 Chromium으로 열어 스크립트가 그린 화면에서 뽑기
  4 jina        r.jina.ai 읽기 서비스
  5 wayback     인터넷 아카이브(web.archive.org)의 저장본
  6 archive.ph  archive.today의 저장본
AI(Gemini 등)에게 본문을 옮기게 하는 방법은 쓰지 않는다: 저작권 때문에 전문을 거절하고, 옮겨도 원문이라고 믿을 수 없다.
모두 막히면 상태 파일에 시도한 기록을 남긴다. 그때는 읽기 화면의 "브라우저로 담기"나 "붙여 넣기"로 넣는다.

공개 저장소(subscription-feed)에는 제목·사이트·상태만 articles/ID.json으로 남고, 본문은 위키에만 들어간다.
"""
import argparse
import datetime as dt
import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
STATUS_DIR = os.path.join(ROOT, "articles")
AID = re.compile(r"^[a-f0-9]{12}$")
GOOD = 1500        # 이만큼 나오면 더 찾지 않는다 (글자 수)
ENOUGH = 400       # 끝까지 찾아도 이보다 짧으면 실패로 본다
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/pdf;q=0.9,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    "Accept-Encoding": "gzip",
    "Upgrade-Insecure-Requests": "1",
}
# 막혔다는 뜻의 문구: 이런 말만 나오면 본문이 아니다
WALL = re.compile(r"(subscribe to (continue|read)|to continue reading|already a subscriber|sign in to (read|continue)|"
                  r"verify you are (a )?human|enable javascript|checking your browser|access denied|"
                  r"구독(하고|하시면|자 전용)|로그인(이 필요|하고 계속|후 이용))", re.I)


def now_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def kst_date(iso):
    try:
        d = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if d.tzinfo is None:
            return d.date().isoformat()
        return (d + dt.timedelta(hours=9)).date().isoformat()
    except Exception:
        m = re.match(r"\d{4}-\d{2}-\d{2}", str(iso or ""))
        return m.group(0) if m else ""


# ---------- 내려받기 ----------

def http_get(url, headers=None, timeout=40):
    """(본문 바이트, 최종 주소, content-type). 실패하면 예외."""
    h = dict(HEADERS)
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(25 * 1024 * 1024)
        if r.headers.get("Content-Encoding", "").lower() == "gzip":
            data = gzip.decompress(data)
        return data, r.geturl(), (r.headers.get("Content-Type") or "").lower()


def decode(data, ctype):
    m = re.search(r"charset=([\w-]+)", ctype)
    for enc in ([m.group(1)] if m else []) + ["utf-8", "cp949", "latin-1"]:
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", "replace")


# ---------- 본문 뽑기 ----------

def extract_html(html, url):
    """HTML → (마크다운 본문, 메타). trafilatura가 광고·메뉴·댓글을 걷어 낸다."""
    import trafilatura
    md = trafilatura.extract(html, url=url, output_format="markdown", include_links=True, include_images=True,
                             include_tables=True, include_comments=False, favor_recall=True, with_metadata=False) or ""
    meta = {}
    try:
        m = trafilatura.extract_metadata(html, default_url=url)
        if m:
            meta = {"title": m.title or "", "byline": m.author or "", "site": m.sitename or m.hostname or "",
                    "published": m.date or "", "lang": getattr(m, "language", "") or ""}
    except Exception:
        pass
    return tidy(md), meta


def extract_pdf(data):
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(data))
    pages = [(p.extract_text() or "").strip() for p in r.pages]
    text = "\n\n".join(f"<!-- p.{i + 1} -->\n\n" + re.sub(r"(?<![.!?:。])\n(?=\S)", " ", t) for i, t in enumerate(pages) if t)
    info = r.metadata or {}
    return tidy(text), {"title": str(info.get("/Title") or ""), "byline": str(info.get("/Author") or "")}


def tidy(md):
    md = (md or "").replace("\r\n", "\n")
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip()


def body_chars(md):
    """링크 주소·이미지·마크다운 기호를 뺀 실제 글자 수."""
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", md or "")
    t = re.sub(r"\]\([^)]*\)", "]", t)
    t = re.sub(r"[#>*_`\[\]|-]", "", t)
    return len(re.sub(r"\s+", "", t))


def walled(md):
    """짧은데 '구독하세요·사람인지 확인' 같은 말이 있으면 본문이 아니라 벽이다."""
    return body_chars(md) < 2500 and bool(WALL.search(md or ""))


# ---------- 방법들 ----------

def m_direct(url):
    data, final, ctype = http_get(url)
    if "pdf" in ctype or data[:5] == b"%PDF-":
        md, meta = extract_pdf(data)
        meta["kind"] = "pdf"
    else:
        md, meta = extract_html(decode(data, ctype), final)
    meta["finalUrl"] = final
    return md, meta


def alt_urls(url):
    """같은 글을 더 잘 주는 다른 주소들."""
    u = urllib.parse.urlsplit(url)
    host = u.netloc.lower().removeprefix("www.")
    out = []
    m = re.match(r"/(abs|pdf)/([\w.\-/]+?)(v\d+)?(\.pdf)?$", u.path)
    if host == "arxiv.org" and m:
        out.append(f"https://arxiv.org/html/{m.group(2)}{m.group(3) or ''}")
        out.append(f"https://arxiv.org/pdf/{m.group(2)}{m.group(3) or ''}")
    if host in ("reddit.com", "new.reddit.com"):
        out.append(urllib.parse.urlunsplit(("https", "old.reddit.com", u.path, u.query, "")))
    if host == "medium.com" or host.endswith(".medium.com"):
        out.append("https://scribe.rip" + u.path)
    return out


def m_alt(url):
    last = None
    for a in alt_urls(url):
        try:
            md, meta = m_direct(a)
            if body_chars(md) >= ENOUGH and not walled(md):
                meta["via"] = a
                return md, meta
        except Exception as e:
            last = e
    raise RuntimeError(str(last) if last else "다른 주소 없음")


_pw = {"ready": False, "broken": ""}


def _launch(p):
    """GitHub 러너에 깔린 Chrome을 먼저 쓴다(내려받기 없음). 없으면 Playwright의 Chromium을 한 번 받는다."""
    args = ["--disable-blink-features=AutomationControlled"]
    try:
        return p.chromium.launch(channel="chrome", args=args)
    except Exception:
        subprocess.run([sys.executable, "-m", "playwright", "install", "--with-deps", "chromium"], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return p.chromium.launch(args=args)


def m_browser(url):
    """스크립트로 그리는 페이지: 헤드리스 브라우저로 열고, 끝까지 내려 lazy 이미지·글을 불러온 뒤 뽑는다."""
    if _pw["broken"]:
        raise RuntimeError(_pw["broken"])
    try:
        if not _pw["ready"]:
            try:
                import playwright  # noqa: F401
            except ImportError:
                subprocess.run([sys.executable, "-m", "pip", "install", "-q", "playwright"], check=True)
            _pw["ready"] = True
        from playwright.sync_api import sync_playwright
    except Exception as e:
        _pw["broken"] = "브라우저 준비 실패: " + str(e)[:100]
        raise RuntimeError(_pw["broken"])
    with sync_playwright() as p:
        try:
            b = _launch(p)
        except Exception as e:
            _pw["broken"] = "브라우저 준비 실패: " + str(e)[:100]
            raise RuntimeError(_pw["broken"])
        ctx = b.new_context(user_agent=UA, locale="ko-KR", viewport={"width": 1280, "height": 900})
        page = ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        for _ in range(12):
            page.mouse.wheel(0, 2500)
            page.wait_for_timeout(400)
        html, final = page.content(), page.url
        b.close()
    md, meta = extract_html(html, final)
    meta["finalUrl"] = final
    return md, meta


def m_jina(url):
    data, _, _ = http_get("https://r.jina.ai/" + url, headers={"Accept": "text/plain", "X-Return-Format": "markdown",
                                                              "X-With-Images-Summary": "false"}, timeout=90)
    text = data.decode("utf-8", "replace")
    meta = {}
    m = re.search(r"^Title:\s*(.+)$", text, re.M)
    if m:
        meta["title"] = m.group(1).strip()
    m = re.search(r"^Published Time:\s*(.+)$", text, re.M)
    if m:
        meta["published"] = m.group(1).strip()
    if "Markdown Content:" in text:
        text = text.split("Markdown Content:", 1)[1]
    if re.search(r"^Warning: Target URL returned error (4|5)\d\d", data.decode("utf-8", "replace"), re.M) and body_chars(text) < GOOD:
        raise RuntimeError("원 사이트가 오류를 돌려줌")
    return tidy(text), meta


def m_wayback(url):
    q = "https://archive.org/wayback/available?url=" + urllib.parse.quote(url, safe="")
    j = json.loads(http_get(q, timeout=40)[0])
    snap = (j.get("archived_snapshots") or {}).get("closest") or {}
    if not snap.get("available"):
        raise RuntimeError("저장본 없음")
    # id_ 를 붙이면 아카이브의 머리말 없이 원래 HTML을 준다
    raw = re.sub(r"/web/(\d+)/", r"/web/\1id_/", snap["url"], count=1)
    data, _, ctype = http_get(raw, timeout=60)
    md, meta = extract_html(decode(data, ctype), url)
    meta["via"] = snap["url"]
    return md, meta


def m_archive_today(url):
    data, final, ctype = http_get("https://archive.ph/newest/" + url, timeout=60)
    if "archive.ph" not in final and "archive.today" not in final and "archive.is" not in final:
        raise RuntimeError("저장본 없음")
    md, meta = extract_html(decode(data, ctype), url)
    meta["via"] = final
    return md, meta



METHODS = [("direct", m_direct), ("alt", m_alt), ("browser", m_browser), ("jina", m_jina),
           ("wayback", m_wayback), ("archive.ph", m_archive_today)]


def fetch(url, log=print):
    """방법을 차례로 시도해 가장 좋은 결과를 돌려준다: (본문, 메타, 방법, 시도 기록). 실패면 본문이 None."""
    tried, best = [], None
    for name, fn in METHODS:
        if name == "alt" and not alt_urls(url):
            continue
        t0 = time.time()
        try:
            md, meta = fn(url)
            n, wall = body_chars(md), walled(md)
            note = "막힘 문구" if wall else ""
            tried.append({"method": name, "chars": n, "ok": n >= ENOUGH and not wall, "note": note,
                          "sec": round(time.time() - t0, 1)})
            log(f"    {name}: {n}자{' (막힘)' if wall else ''}")
            score = 0 if wall else n
            if not best or score > best[0]:
                best = (score, md, meta, name)
            if n >= GOOD and not wall:
                break
        except Exception as e:
            msg = re.sub(r"\s+", " ", str(e))[:160]
            tried.append({"method": name, "ok": False, "note": msg, "sec": round(time.time() - t0, 1)})
            log(f"    {name}: 실패 ({msg})")
    if best and best[0] >= ENOUGH:
        return best[1], best[2], best[3], tried
    return None, (best[2] if best else {}), None, tried


# ---------- 원본 문서 ----------

def slug(s, n=50):
    s = re.sub(r"[^a-z0-9가-힣]+", "-", (s or "").lower()).strip("-")
    return s[:n].rstrip("-")


def raw_markdown(item, md, meta, method, fetched):
    title = meta.get("title") or item.get("title") or item["url"]
    labels = {"direct": "원 사이트에서 직접", "alt": "같은 글의 다른 주소", "browser": "헤드리스 브라우저로 열어서",
              "jina": "r.jina.ai 읽기 서비스", "wayback": "인터넷 아카이브 저장본", "archive.ph": "archive.today 저장본"}
    L = ["# " + title, "", "- 원문: " + item["url"]]
    if meta.get("via"):
        L.append("- 가져온 곳: " + meta["via"])
    if meta.get("site"):
        L.append("- 사이트: " + meta["site"])
    if meta.get("byline"):
        L.append("- 글쓴이: " + meta["byline"])
    # 본문 첫 줄이 같은 제목이면 한 번만 쓴다
    md = re.sub(r"^#\s+" + re.escape(title.strip()) + r"\s*\n", "", md.strip())
    L += ["- 발행: " + (kst_date(meta.get("published")) or "모름"),
          "- 가져온 날: " + kst_date(fetched),
          "- 가져온 방법: " + labels.get(method, method), "", "---", "", md.strip(), ""]
    return "\n".join(L)


def brain_put(brain, item, text, meta):
    """raw/web/날짜-제목.md 로 넣고 raw.sha256에 지문을 더한다. 원본은 고치지 않으므로 이름이 겹치면 -2, -3…"""
    date = kst_date(meta.get("published")) or kst_date(now_iso())
    host = urllib.parse.urlsplit(item["url"]).netloc.removeprefix("www.")
    base = f"{date}-{slug(meta.get('title') or item.get('title') or '') or slug(host)}"
    os.makedirs(os.path.join(brain, "raw", "web"), exist_ok=True)
    name, k = f"web/{base}.md", 2
    while os.path.exists(os.path.join(brain, "raw", name)):
        name, k = f"web/{base}-{k}.md", k + 1
    data = text.encode("utf-8")
    with open(os.path.join(brain, "raw", name), "wb") as f:
        f.write(data)
    man = os.path.join(brain, "raw.sha256")
    lines = [x for x in (open(man, encoding="utf-8").read().splitlines() if os.path.exists(man) else []) if x.strip()]
    lines.append(f"{hashlib.sha256(data).hexdigest()}  {name}")
    with open(man, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return "raw/" + name


def brain_push(brain, message):
    def git(*a):
        return subprocess.run(["git", "-C", brain, *a], capture_output=True, text=True)
    git("add", "raw", "raw.sha256")
    if git("diff", "--cached", "--quiet").returncode == 0:
        return True
    git("-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "commit", "-m", message)
    for i in range(5):
        if git("pull", "--rebase", "origin", "HEAD").returncode == 0 and git("push", "origin", "HEAD").returncode == 0:
            return True
        time.sleep(5 * (i + 1))
    return False


# ---------- 상태 파일 (공개) ----------

def status_path(aid):
    return os.path.join(STATUS_DIR, aid + ".json")


def write_status(st):
    os.makedirs(STATUS_DIR, exist_ok=True)
    with open(status_path(st["id"]), "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
        f.write("\n")


def reading_items():
    try:
        return json.load(open(os.path.join(ROOT, "reading.json"), encoding="utf-8")).get("items", [])
    except Exception:
        return []


def run(items, brain):
    done = []   # (상태, 위키에 넣었나)
    for it in items:
        print(f"  {it['id']} {it['url']}")
        md, meta, method, tried = fetch(it["url"])
        fetched = now_iso()
        host = urllib.parse.urlsplit(it["url"]).netloc.removeprefix("www.")
        st = {"id": it["id"], "url": it["url"], "title": meta.get("title") or it.get("title") or "",
              "site": meta.get("site") or host, "byline": meta.get("byline") or "",
              "published": meta.get("published") or "", "fetchedAt": fetched, "tried": tried}
        if md is None:
            st.update(status="failed", message="모든 방법이 막혔습니다. 읽기 화면에서 '브라우저로 담기'나 '붙여 넣기'로 넣어 주세요.")
            print("    → 실패")
        elif not brain:
            st.update(status="failed", method=method, chars=body_chars(md),
                      message="본문은 가져왔지만 위키에 넣을 BRAIN_TOKEN 비밀값이 없습니다 (README의 '글 가져오기' 설정).")
            print(f"    → {method}로 가져왔지만 위키 연결이 없어 저장하지 못함")
        else:
            raw = brain_put(brain, it, raw_markdown(it, md, meta, method, fetched), meta)
            st.update(status="ok", method=method, chars=body_chars(md), raw=raw)
            if meta.get("via"):
                st["via"] = meta["via"]
            print(f"    → {method}, {st['chars']}자, {raw}")
        done.append(st)
    if brain and any(s["status"] == "ok" for s in done):
        titles = ", ".join((s["title"] or s["id"])[:40] for s in done if s["status"] == "ok")
        if not brain_push(brain, "web: " + titles):
            for s in done:
                if s["status"] == "ok":
                    s.update(status="failed", message="위키에 올리지 못했습니다 (push 실패). 다시 가져오기를 눌러 주세요.")
                    s.pop("raw", None)
    for s in done:
        write_status(s)
    return done


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--missing", action="store_true")
    ap.add_argument("--id")
    ap.add_argument("--url")
    ap.add_argument("--test")
    a = ap.parse_args()
    if a.test:
        md, meta, method, tried = fetch(a.test)
        print(json.dumps({"method": method, "meta": meta, "tried": tried}, ensure_ascii=False, indent=1))
        print((md or "")[:3000])
        return
    brain = os.environ.get("BRAIN_DIR") or ""
    if brain and not os.path.isdir(os.path.join(brain, ".git")):
        brain = ""
    items = reading_items()
    if a.id:
        if not AID.match(a.id):
            sys.exit("ID 형식이 아닙니다")
        it = next((x for x in items if x.get("id") == a.id), None) or ({"id": a.id, "url": a.url} if a.url else None)
        if not it:
            sys.exit("reading.json에 없는 글입니다")
        targets = [it]
    else:
        targets = [x for x in items if AID.match(x.get("id", "")) and x.get("url") and not os.path.exists(status_path(x["id"]))]
    if not targets:
        print("가져올 글이 없습니다")
        return
    print(f"{len(targets)}편 가져오기" + ("" if brain else " (위키 연결 없음: 본문은 저장하지 못함)"))
    run(targets, brain)


if __name__ == "__main__":
    main()
