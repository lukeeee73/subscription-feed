// Playwright와 Chromium이 있는 곳에서 node --test tests/note-links.cjs
// 네트워크 요청은 전부 가로챈다. 로그인을 비롯해 읽기·저장 모두 이 테스트의 자료만 쓴다.
const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const { join } = require("node:path");
const { existsSync } = require("node:fs");
const { chromium } = require("playwright");

let browser;
before(async () => {
  const executablePath = process.env.CHROMIUM_PATH || [chromium.executablePath(), "/usr/bin/chromium"].find(existsSync);
  browser = await chromium.launch({ executablePath });
});
after(async () => { await browser?.close(); });

async function reader(t, { article = false, owner = true } = {}) {
  const id = article ? "art-sample1" : "samplevideo";
  const page = await browser.newPage({
    viewport: article ? { width: 375, height: 812 } : { width: 1280, height: 800 },
    hasTouch: article, isMobile: article, colorScheme: article ? "dark" : "light", reducedMotion: "reduce"
  });
  const errors = [];
  page.on("pageerror", e => errors.push(e));
  t.after(async () => { await page.close(); assert.deepEqual(errors, []); });
  page.setDefaultTimeout(5000);
  const paragraphs = Array.from({ length: 48 }, (_, i) => ({
    speaker: "A", start: i, text: i === 3 ? "망원경을 통해 본 별빛입니다." : "문장 " + i + "입니다."
  }));
  const doc = { title: "별자리", source: {}, speakers: [], topics: [{ id: "sky", title: "밤하늘", start: 0, paragraphs }] };
  const mark = (i, text = "") => ({
    id: "m" + i, text, c: "y", anchor: { ia: i, ib: i, tv: "", start: i, end: i + 1, topic: "밤하늘" }
  });
  const file = { notes: [
    mark(1), mark(3), mark(5), mark(8, "개인 메모"), mark(19), mark(21),
    { kind: "link", id: "a", refs: ["m1", "m3"], text: "나의 관찰 기록", skip: true },
    { kind: "link", id: "b", refs: ["m1", "m5"], text: "별의 거리" }
  ] };
  await page.addInitScript(owner => {
    if (location.host !== "localhost") return;
    if (owner) localStorage.setItem("feed.ghToken", JSON.stringify("mock"));
    else sessionStorage.setItem("feed.viewer", "1");
  }, owner);
  await page.route("**/*", route => {
    const req = route.request(), path = new URL(req.url()).pathname;
    const json = json => route.fulfill({ json });
    if (/^\/(watch.html|theme.js|focus.js|vocab.js|auth.js)$/.test(path))
      return route.fulfill({ path: join(__dirname, "..", path) });
    if (path === "/feed.json") return json({ saved: [{ id }] });
    if (path.endsWith("/subscription-feed")) return json({ permissions: { push: true } });
    if (path.endsWith("/notes/" + id + ".json")) {
      if (req.method() === "PUT") {
        file.notes = JSON.parse(Buffer.from(req.postDataJSON().content, "base64")).notes;
        return json({ content: { sha: "next" } });
      }
      return json(owner ? { sha: "base", content: Buffer.from(JSON.stringify(file)).toString("base64") } : file);
    }
    if (path.endsWith("/" + id + ".json")) return json(doc);
    if (path.endsWith("/vocab.json")) return json({ content: "" });
    return route.abort();
  });
  await page.goto("http://localhost/watch.html?" + (article ? "a=" : "v=") + id);
  const sentence = i => page.locator('.s[data-i="' + i + '"]');
  const draft = () => page.evaluate(id => JSON.parse(localStorage.getItem("feed.draft." + id))?.notes ?? null, id);
  const choose = text => page.locator("#pick-results button:visible").filter({ hasText: text });
  const click = text => page.getByText(text, { exact: true }).and(page.locator("button:visible")).click();
  const select = async i => {
    await sentence(i).evaluate(el => {
      el.scrollIntoView({ block: "center" });
      getSelection().selectAllChildren(el);
    });
    await page.locator("#selmenu").waitFor();
  };
  await sentence(1).waitFor();
  return { page, sentence, select, click, choose, file, draft };
}

for (const article of [false, true]) {
  test((article ? "모바일 글" : "영상 대본") + "에서 검색, 취소, 추가, 되돌리기, 저장과 복원", async t => {
    const { page, sentence, select, click, choose, draft, file } = await reader(t, { article });
    await select(25);
    await click("기존 노트에 추가");
    await page.locator("#pick-query").fill("망원경");
    assert.equal(await choose("나의 관찰").count(), 1);
    assert.equal(await choose("별의 거리").count(), 0);
    await page.locator("#pick-close").click();
    assert.equal(await draft(), null);
    await select(25);
    const y = async () => (await sentence(25).boundingBox()).y;
    const before = await y();
    await click("기존 노트에 추가");
    await choose("나의 관찰").click();
    const notes = await draft(), link = notes.find(n => n.id === "a");
    assert.equal(notes.length, file.notes.length + 1);
    assert.equal(link.text, "나의 관찰 기록");
    assert.equal(link.skip, true);
    assert.deepEqual(link.refs, ["m1", "m3", notes.find(n => n.anchor?.ia === 25).id]);
    assert.ok(Math.abs(await y() - before) <= 1);
    await click("되돌리기");
    assert.equal((await draft()).length, file.notes.length);
    assert.deepEqual((await draft()).find(n => n.id === "a").refs, ["m1", "m3"]);
    await select(19);
    await click("기존 노트에 추가");
    await choose("별의 거리").click();
    await page.keyboard.press("Control+s");
    await page.waitForFunction(() => document.querySelector("#status").textContent.startsWith("저장됨"));
    assert.equal(await draft(), null);
    assert.equal(file.notes.length, 8);
    assert.equal(file.notes.find(n => n.id === "m19").c, "y");
    await page.reload();
    await sentence(19).click();
    await click("기존 노트에 추가");
    assert.ok(await choose("별의 거리").isDisabled());
    assert.deepEqual(file.notes.find(n => n.id === "b").refs, ["m1", "m5", "m19"]);
  });
}

test("여러 노트 중 고르기, 이미 이은 대목을 포함한 일괄 추가와 단일 메모 연결", async t => {
  const { page, sentence, click, choose, draft } = await reader(t);
  await sentence(1).click();
  await click("연결 노트 2");
  await choose("별의 거리").click();
  assert.equal(await page.locator("#memo-b textarea:focus").count(), 1);
  await sentence(5).click();
  await click("연결");
  await sentence(19).click();
  await sentence(21).click();
  await page.locator("#linkbar").getByText("기존 노트에 추가").click();
  await page.keyboard.press("Escape");
  assert.equal(await page.locator(".s.pick").count(), 3);
  await page.locator("#linkbar").getByText("기존 노트에 추가").click();
  await choose("별의 거리").click();
  assert.deepEqual((await draft()).find(n => n.id === "b").refs, ["m1", "m5", "m19", "m21"]);
  await sentence(21).click();
  await click("기존 노트에 추가");
  await choose("개인 메모").click();
  const notes = await draft();
  assert.equal(notes.find(n => n.id === "m8").text, "개인 메모");
  assert.deepEqual(notes.find(n => n.kind === "link" && !n.text).refs, ["m8", "m21"]);
});

test("보기만 할 때는 연결을 바꿀 수 없다", async t => {
  const { page, sentence, draft } = await reader(t, { owner: false });
  await sentence(1).click();
  assert.ok(await page.locator("#selmenu").isHidden());
  assert.ok(await page.locator("#find-notes").isHidden());
  assert.equal(await draft(), null);
});

test("저장 요청 도중에 추가한 대목은 임시 보관본에 남는다", async t => {
  const { page, sentence, click, choose, draft } = await reader(t);
  let release;
  const paused = new Promise(resolve => { release = resolve; });
  await page.route("**/contents/notes/*.json", async route => {
    if (route.request().method() === "PUT") await paused;
    await route.fallback();
  });
  await click("저장");
  try {
    await sentence(19).click();
    await click("기존 노트에 추가");
    await choose("별의 거리").click();
  } finally { release(); }
  await page.waitForFunction(() => !document.querySelector("#save").disabled);
  assert.deepEqual((await draft()).find(n => n.id === "b").refs, ["m1", "m5", "m19"]);
  await page.reload();
  await page.locator("#memo-b").getByText("이은 대목 3개").waitFor();
});

test("읽은 곳부터 이어 읽고, 연결 노트에서 원문을 본 뒤 돌아온다", async t => {
  const { page, select, click, choose, sentence } = await reader(t, { article: true });
  await select(24);
  await page.getByRole("menuitem", { name: "여기까지 읽음" }).click();
  await page.evaluate(() => scrollTo(0, 0));
  await page.locator("#notes-open").click();
  await page.locator("#readinfo").getByText("이어서 읽기").click();
  const next = await sentence(25).boundingBox();
  assert.ok(next.y > 0 && next.y < page.viewportSize().height);
  await page.locator("#notes-open").click();
  await click("노트 찾기");
  await choose("별의 거리").click();
  await page.locator("#memo-b").getByText("이은 대목 2개").click();
  await choose("문장 1입니다").click();
  await click("노트로 돌아가기");
  assert.equal(await page.locator("#memo-b textarea:focus").count(), 1);
});
