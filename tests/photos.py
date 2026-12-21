"""Browser regression test. All network calls and GitHub writes are mocked."""
import base64
import hashlib
import json
from pathlib import Path
import shutil
from urllib.parse import unquote, urlsplit

from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[1]
aid = "art-ac92bb3d5c"
article = json.loads((root / f"articles/{aid}.json").read_text())
photos = [p for t in article["topics"] for p in t["paragraphs"] if p.get("kind") == "img"]
files = [{"name": hashlib.sha256(p["src"].encode()).hexdigest() + ".webp"} for p in photos]
writes = {".github/feed-event.json": "{}"}
dispatches = []
errors = []


def serve(route):
    req = route.request
    u = urlsplit(req.url)
    path = unquote(u.path)
    if u.hostname == "reader.test":
        if path == "/auth.js":
            return route.fulfill(body='window.FeedAuth={token:()=>"fake",init(){},verify:()=>({ok:true})}', content_type="text/javascript")
        if path.startswith("/notes/"):
            return route.fulfill(status=404)
        if (root / path[1:]).is_file():
            return route.fulfill(path=root / path[1:])
    if u.hostname != "api.github.com":
        return route.fulfill(status=404)
    if path.endswith("/dispatches"):
        dispatches.append(req.post_data_json["inputs"])
        return route.fulfill(status=204)
    if path.endswith("/runs"):
        return route.fulfill(json={"workflow_runs": [{"status": "completed", "conclusion": "success",
                              "display_title": f"글 사진 {aid} " + dispatches[-1]["request"]}]})
    if "/contents/raw/assets/" in path:
        return route.fulfill(json=files) if dispatches else route.fulfill(status=404)
    if "/contents/" in path:
        key = path.split("/contents/")[1]
        if key == f"articles/{aid}.json":
            return route.fulfill(json=article)
        if req.method == "PUT":
            writes[key] = base64.b64decode(req.post_data_json["content"]).decode()
            return route.fulfill(json={"content": {"sha": "saved"}})
        if key not in writes:
            return route.fulfill(status=404)
        return route.fulfill(json={"sha": "saved", "content": base64.b64encode(writes[key].encode()).decode()})
    if path.endswith("/git/trees"):
        for f in req.post_data_json["tree"]:
            writes[f["path"]] = f["content"]
    route.fulfill(json={"default_branch": "main", "object": {"sha": "head"}, "tree": {"sha": "tree"}, "sha": "a" * 40})


with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.route("**/*", serve)
    page.set_default_timeout(12000)
    page.goto("https://reader.test/watch.html?a=" + aid)
    page.click("#photo-1 .write")
    page.fill("#photo-1 + .memo textarea", "첫 번째 그래프")
    page.click("#photo-1 [aria-pressed]")
    page.click("#photo-2 [aria-pressed]")
    page.click("#linkbar .go")
    page.fill(".memo.link textarea", "두 그래프 비교")
    page.click("#photo-3 .write")
    page.fill("#photo-3 + .memo textarea", "제외한 설명")
    page.check("#photo-3 + .memo .skip input")
    # Mix an existing photo with a new highlight next to a different photo.
    page.click("#photo-2 [aria-pressed]")
    page.evaluate("""() => {
      const text = document.querySelector('#photo-5').previousElementSibling.querySelector('.s');
      text.scrollIntoView({block:'center'});
      const range = document.createRange();
      range.selectNodeContents(text);
      getSelection().removeAllRanges();
      getSelection().addRange(range);
    }""")
    page.click("#selmenu .c-y")
    page.click("#linkbar .go")
    page.locator(".memo.link textarea").last.fill("문장 연결")
    page.click("#wiki")
    page.wait_for_selector("#status.ok:has-text('보냈습니다')")
    saved = json.loads(writes[f"notes/{aid}.json"])
    assert json.loads(writes[".github/feed-event.json"]) == {"version": 1, "kind": "feed", "commit": "a" * 40}
    assert "a" * 40 not in writes[f"notes/{aid}.json"]
    note = writes[saved["wikiDoc"]["path"]]
    raw = next(v for k, v in writes.items() if k.startswith("raw/articles/"))
    assert raw.count("../assets/") == len(photos) == 7
    assert all(f["name"] in raw for f in files)
    assert "첫 번째 그래프" in note and "두 그래프 비교" in note
    assert "문장 연결" in note and "#sentence-" in note and files[4]["name"] in note
    assert "제외한 설명" not in note and files[2]["name"] not in note
    assert f"../raw/assets/{aid}/" in note and "#photo-2" in note
    page.set_viewport_size({"width": 390, "height": 844})
    page.reload()
    page.wait_for_selector(".memo.link")
    assert page.input_value("#photo-1 + .memo textarea") == "첫 번째 그래프"
    page.click("#photo-4 [aria-pressed]")
    page.locator("#linkbar").get_by_text("취소", exact=True).click()
    assert not page.locator(".fig.pick").count()
    page.click("#notes-open")
    page.click("#wiki")
    page.wait_for_selector("#status.ok:has-text('보냈습니다')")
    assert len(dispatches) == 1 and not errors, errors
    old_raw = raw
    last = files.pop()
    page.once("dialog", lambda dialog: dialog.accept())
    page.click("#wiki")
    page.wait_for_selector("#status.dirty:has-text('링크 1개')")
    assert any("원본 링크" in v for k, v in writes.items() if k.startswith("raw/articles/"))
    files.append(last)
    page.click("#wiki")
    page.wait_for_selector("#status.ok:has-text('보냈습니다')")
    source = next(v for k, v in writes.items() if k.startswith("sources/"))
    assert writes[source.split("raw: ")[1].splitlines()[0]] == old_raw
    assert not errors, errors
    print("PASS: inline photo notes, links, skip, seven embeds, mobile reload, reuse")
    browser.close()
