"""Run with python tests/reading.py and Playwright + Chromium. No live requests."""
import json
import shutil
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
video = "1NHPDzpfR6Y"
url = "https://reader.test/watch.html?v=" + video
# Keep the fake server across reloads. Expose sentence selection without mouse coordinates.
hooks = """
  Object.assign(window, {
    textRange, mark: (i, text) => { addItem(makeAnchor(i, i), text, false); },
    stopAt: i => setRead(sentEnd(i)),
    nextLit: i => sents[i].el.classList.contains("vflash"),
    sendWiki, saveNotes
  });
  getFile = async (repo, path) => JSON.parse(sessionStorage.getItem(path));
  putFile = async (repo, path, text, msg, sha) => {
    if (window.delay) await new Promise(resolve => window.finish = resolve);
    const old = await getFile(repo, path);
    if (window.fail || (old && sha !== old.sha)) throw Object.assign(Error("conflict"), {status:409});
    const key = crypto.randomUUID();
    sessionStorage.setItem(path, JSON.stringify({text, sha:key}));
    return key;
  };
  wikiBranch = "main";
  if (!sessionStorage[".github/feed-event.json"])
    sessionStorage[".github/feed-event.json"] = JSON.stringify({sha:"base", text:"{}"});
  commitFiles = async (repo, branch, build) => {
    for (const f of await build("head")) sessionStorage.setItem(f.path, JSON.stringify({text:f.content}));
    if (window.failAfterWiki) window.fail = true;
    return crypto.randomUUID().replaceAll("-", "") + "12345678";
  };
  loadTranscript = async () => loadJSON(DOC_DIR + id + ".json");
  player = () => {};
  Vocab.sync = () => {};
"""


def serve(route):
    parsed = urlparse(route.request.url)
    path = parsed.path.lstrip("/")
    if parsed.hostname != "reader.test" or path.startswith("notes/"):
        return route.fulfill(status=404)
    if path == "watch.html":
        html = (ROOT / path).read_text().replace("  inTurn(async function init()", hooks + "  inTurn(async function init()")
        return route.fulfill(body=html, content_type="text/html")
    if path == "auth.js":
        return route.fulfill(body='window.FeedAuth={token:()=>"test",init(){},verify:()=>({ok:true})}', content_type="application/javascript")
    if (ROOT / path).is_file():
        return route.fulfill(path=ROOT / path)
    route.fulfill(status=404)


with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.route("**/*", serve)
    page.set_default_timeout(8000)
    js = page.evaluate

    def read(path):
        return js("p => JSON.parse(sessionStorage.getItem(p)).text", path)

    def feed():
        return json.loads(read("notes/" + video + ".json"))

    page.goto(url)
    page.wait_for_selector("#autosave")
    js("mark(3, 'first note'); stopAt(7)")
    assert not js("document.querySelector('#autosave').checked")
    page.reload()
    page.wait_for_selector("#continue")
    js("sendWiki()")
    assert json.loads(read(".github/feed-event.json"))["kind"] == "feed"
    path = feed()["wikiDoc"]["path"]
    assert "first note" in read(path)
    js("p => sessionStorage.setItem(p, JSON.stringify({text:JSON.parse(sessionStorage[p]).text+'outside'}))", path)
    page.reload()
    page.click("#continue")
    assert js("nextLit(8)")
    js("mark(13, 'second note')")
    page.check("#autosave")
    page.wait_for_function("document.querySelector('#status').textContent.startsWith('저장됨')")
    assert len(feed()["notes"]) == 2
    js("sendWiki()")
    assert feed()["wikiDoc"]["path"] == path
    doc = read(path)
    assert doc.count("first note") == doc.count("second note") == 1 and doc.endswith("outside")
    js("window.delay=true; mark(18,'third'); void saveNotes()")
    js("mark(19,'fourth'); window.delay=false; finish()")
    page.wait_for_function("document.querySelector('#status').textContent.includes('추가한')")
    assert len(feed()["notes"]) == 3
    js("window.failAfterWiki=true; sendWiki()")
    assert "피드에 저장되지" in page.inner_text("#status")
    assert "fourth" in read(path)
    js("window.fail=false; saveNotes()")
    page.click("#wiki-retry")
    page.wait_for_selector("#wiki-event:has-text('정리 요청 전송됨')")
    js("p => sessionStorage[p]=sessionStorage[p].replace('first note','external')", path)
    js("sendWiki()")
    assert "전송을 멈췄" in page.inner_text("#status") and "external" in read(path)
    js("""() => {
      const key = 'notes/1NHPDzpfR6Y.json';
      const file = JSON.parse(sessionStorage[key]);
      file.sha = 'other-tab';
      sessionStorage[key] = JSON.stringify(file);
      mark(22, 'unsaved local');
    }""")
    assert not js("saveNotes()")
    assert "다른 저장본" in page.inner_text("#status")
    page.set_viewport_size({"width": 390, "height": 844})
    page.reload()
    page.wait_for_selector("#continue")
    with page.expect_download() as download:
        page.get_by_text("초안 내려받기").click()
    assert "unsaved local" in download.value.path().read_text()
    assert len(feed()["notes"]) == 4
    assert not errors, errors
    print("PASS: draft, resume, autosave, cumulative wiki, concurrent edits, failure and conflict")
    page.goto(url.replace(video, "ZEheHVY89Iw"))
    page.wait_for_selector(".g-term")
    assert page.locator(".g-term").count()==167
    word=page.locator(".g-en",has_text="epistemic")
    hint=page.locator(".g-ko[aria-label^=humility]")
    word.click()
    assert js("Vocab.find('epistemic').meaning")=="지식과 관련된"
    hint.click()
    assert not hint.is_visible()
    assert js("Vocab.find('humility').known")
    assert "epistemic humility" in js("Vocab.find('epistemic').sentence")
    assert js("Vocab.find('epistemic').sentence").isascii() or "지식" not in js("Vocab.find('epistemic').sentence")
    assert js("""()=>Array.from(document.querySelectorAll('.s')).every(s=>Array.from(s.textContent.matchAll(/[^ ]+/g)).every(m=>textRange(s,m.index,m.index+m[0].length).toString()===m[0]))""")
    page.reload()
    word.wait_for()
    assert not hint.is_visible()
    page.locator("#restore-gloss").select_option(label="humility")
    assert hint.is_visible()
    page.locator("#gloss-controls input").uncheck()
    assert not hint.is_visible()
    assert not errors,errors
    print("PASS: glosses, word offsets, feedback, reload and restore")
    # Exercise article feedback with the real saved article and an offline model response.
    article = "art-f8f3724658"
    doc = json.loads((ROOT / "articles" / (article + ".json")).read_text())
    first = doc["topics"][0]["paragraphs"][0]
    first["sentences"] = [{"text": first["text"], "glosses": [{"word": "paper trail", "ko": "문서 기록"}]}]
    doc.update(textLanguage="en", glossaryUsage={"usd": .091})
    page.route("**/articles/" + article + ".json", lambda r: r.fulfill(json=doc))
    page.goto("https://reader.test/watch.html?a=" + article)
    api = "https://api.github.com/repos/lukeeee73/subscription-feed"
    workflow = api + "/actions/workflows/glossary.yml"
    requests = []

    def dispatch(route):
        data = route.request.post_data_json
        assert data["ref"] == "main" and data["inputs"]["document_id"] == article
        requests.append(data["inputs"]["request_id"])
        route.fulfill(status=204, body="")

    def runs(route):
        route.fulfill(json={"workflow_runs": [{"display_title": "어휘 풀이 " + article + " · " + requests[-1],
                      "status": "completed", "conclusion": "success"}]})

    def fresh(route):
        doc["glossaryRequest"] = requests[-1]
        first["sentences"][0]["glosses"][0]["detail"] = "착공 전에 남는 각종 인허가 기록을 말합니다."
        route.fulfill(json=doc)

    page.route(workflow + "/dispatches", dispatch)
    page.route(workflow + "/runs?*", runs)
    page.route(api + "/contents/articles/" + article + ".json?ref=main", fresh)
    page.locator("#explain-words").click()
    page.get_by_text("착공 전에 남는", exact=False).first.wait_for()
    assert len(requests) == 1 and page.locator(".word-details").get_attribute("open") is not None
    assert page.locator("#gloss-controls input").is_checked()
    page.route(workflow + "/dispatches", lambda r: r.fulfill(status=403, json={"message":"denied"}))
    page.locator("#explain-words").click()
    page.get_by_text("요청 실패 · Actions", exact=False).wait_for()
    assert page.locator("#explain-words").is_enabled()
    assert not errors, errors
    print("PASS: dispatch, completion, inline explanations and failure")
    page.locator(".g-en").first.click()
    saved = js("Vocab.find('paper trail')")
    assert saved["src"]["kind"] == "article" and saved["src"]["id"] == article
    assert saved["meaning"] == "문서 기록" and saved["sentence"] == first["text"]
    assert "$0.0910" in page.locator("body").inner_text()
    page.goto("https://reader.test/vocab.html")
    page.get_by_role("button", name="빈칸 복습").click()
    assert not page.locator("#list").is_visible()
    page.get_by_label("빈칸 정답").fill("paper trail")
    page.get_by_text("채점", exact=True).click()
    assert "정답 · paper trail" in page.locator("#recall").inner_text()
    page.reload()
    assert "누적 정답 1/1" in page.locator("#recall").inner_text()
    assert not errors, errors
    print("PASS: article, source, price, recall and persistence")
    # Load real feedback only into the isolated browser. All writes stay offline.
    entries = json.loads((ROOT / "vocab.json").read_text())["items"]
    js("v => localStorage.setItem('feed.vocab', JSON.stringify(v))", entries)
    page.goto(url.replace(video, "ZEheHVY89Iw"))
    page.locator("#gloss-controls input").check()
    hidden = [x for x in entries if x.get("glossOnly") and not x.get("del")
              and x["src"]["id"] == "ZEheHVY89Iw"]
    assert page.locator(".g-known").count() == len(hidden)
    print("robotics hidden", len(hidden))
    page.goto("https://reader.test/vocab.html")
    learning = sum(not x.get("known") and not x.get("del") for x in entries)
    assert f"빈칸 복습 {learning}" in page.locator("#recall").inner_text()
    print(page.locator("#recall").inner_text())
    page.get_by_role("button", name="아는 표현 확인").click()
    page.get_by_label("빈칸 정답").fill("wrong answer")
    page.get_by_text("채점", exact=True).click()
    assert "10분" in page.locator("#recall").inner_text()
    page.get_by_text("외우는 중으로 옮기기").click()
    assert js("Vocab.items().filter(x=>!x.known).length") == sum(not x.get("known") and not x.get("del") for x in entries) + 1
    assert not errors, errors
    print("PASS: actual feedback and missed recall")
    browser.close()
