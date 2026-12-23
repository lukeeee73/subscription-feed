// node --test writing.test.js
const test = require("node:test");
const assert = require("node:assert/strict");
const { makeWriting, saveWriting } = require("./writing.js");

const input = { book:true, title:'테스트 "책" / 1', author:"A", published:"2020-03-01",
  location:"3장, 45쪽", quote:"첫 줄\n## 내 생각\n둘째 줄", thought:"", origin:"secondary" };
const today = "2026-12-23";

test("발행일, 위치, 인용과 생각 분리", async () => {
  const entry = await makeWriting(input, today);
  const [raw, source, note] = entry.files;
  assert.ok(raw.content.endsWith(input.quote));
  assert.match(source.content, /origin: secondary/);
  assert.match(note.path, /^notes\/2020-03-01-.*-note.md$/);
  assert.ok(note.content.includes("3장, 45쪽\n\n> 첫 줄\n> ## 내 생각\n> 둘째 줄"));
  assert.match(note.content, /\n## 내 생각\s*$/);
  const next = await makeWriting({ ...input, thought:"생각 1\n생각 2" }, today);
  assert.notEqual(next.base, entry.base);
  assert.equal(next.files[0].content, raw.content);
  assert.ok(next.files[2].content.endsWith("## 내 생각\n\n생각 1\n생각 2\n"));
});

test("내 글에는 책 정보가 섞이지 않는다", async () => {
  const entry = await makeWriting({ ...input, book:false, thought:"내 글" }, today);
  assert.ok(entry.base.startsWith(today));
  assert.equal(entry.files[0].content, "내 글");
  assert.match(entry.files[2].content, /## 사실\s+## 내 생각\n\n내 글/);
  await assert.rejects(makeWriting({ ...input, book:false }, today));
  await assert.rejects(makeWriting({ ...input, location:" " }, today));
});

test("동시 변경 시 최신 목록에서 재시도하고 같은 기록은 재전송하지 않는다", async () => {
  const entry = await makeWriting(input, today);
  let version = 0, pending;
  const data = new Map([["raw.sha256", ""]]);
  async function api(path, method, body) {
    if (!path) return { default_branch:"main" };
    if (path === "/git/ref/heads/main") return { object:{ sha:"head" + version } };
    if (path === "/git/trees/head" + version + "?recursive=1")
      return { sha:"tree" + version, tree:Array.from(data.keys(), path => ({ path, sha:path })) };
    if (path === "/git/blobs/raw.sha256") return { content:Buffer.from(data.get("raw.sha256")).toString("base64") };
    if (path === "/git/trees") {
      assert.equal(body.base_tree, "tree" + version);
      pending = body.tree;
      return { sha:"new" };
    }
    if (path === "/git/commits") return { sha:"commit" };
    assert.equal(path, "/git/refs/heads/main");
    assert.equal(body.force, false);
    if (!version++) {
      data.set("raw.sha256", "other  다른글.txt\n");
      throw Object.assign(new Error(), { status:409 });
    }
    for (const file of pending) data.set(file.path, file.content);
  }
  assert.equal(await saveWriting(entry, api), true);
  assert.equal(data.get("raw.sha256"), "other  다른글.txt\n" + entry.checksum + "  " + entry.rawName + "\n");
  assert.equal(await saveWriting(entry, api), false);
  assert.equal(version, 2);
  data.delete(entry.files[1].path);
  await assert.rejects(saveWriting(entry, api), /겹칩니다/);
  await assert.rejects(saveWriting(await makeWriting({ ...input, thought:"[[없는 문서]]" }, today), api), /연결할/);
});
