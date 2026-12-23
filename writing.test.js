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

const { pageWriting, moveAnchor } = require("./writing.js");
const page = { title:"", author:"", location:"", published:"", origin:"primary",
  body:"첫 줄\n두 번째 문장", thought:"", notes:[] };

test("제목 없이 긴 글을 쓰고 별도로 메모를 남긴다", async () => {
  const body = page.body.repeat(1000);
  const result = await pageWriting({ ...page, body, thought:"메모" },today);
  assert.equal(result.files[0].content,body);
  assert.match(result.files[1].content,/title: "첫 줄"/);
  assert.ok(result.files[2].content.endsWith(body + "\n\n메모\n"));
  await assert.rejects(pageWriting({ ...page, body:"  " },today));
});

test("두 문장에 붙인 메모를 각각 해당 발췌문과 연결한다", async () => {
  const notes = [{start:0,end:3,text:"메모 A"},{start:4,end:11,text:"메모 B"}];
  const entry = await pageWriting({ ...page, title:"책", notes },today);
  const [facts,thought] = entry.files[2].content.split("## 내 생각");
  assert.match(facts,/문장 2 · 본문 2행\n\n> 두 번째 문장/);
  assert.doesNotMatch(facts,/메모/);
  assert.match(thought,/문장 1 · 본문 1행\n\n메모 A/);
  assert.match(thought,/문장 2 · 본문 2행\n\n메모 B/);
  assert.doesNotMatch(thought,/두 번째 문장/);
});

test("본문을 고치면 연결 위치를 이동하고 지운 문장의 생각을 보호한다", async () => {
  const n = {start:4,end:11,text:"메모"};
  const edited = "앞에 추가 " + page.body;
  moveAnchor(n,page.body,edited);
  assert.equal(edited.slice(n.start,n.end),"두 번째 문장");
  const next = edited.replace("두 번째","세 번째");
  moveAnchor(n,edited,next);
  assert.equal(next.slice(n.start,n.end),"세 번째 문장");
  moveAnchor(n,next,next.slice(0,n.start));
  await assert.rejects(pageWriting({ ...page, notes:[n] },today),/연결이 끊긴/);
});

const { socialLink, picture } = require("./writing.js");
const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=", "base64");
const sample = () => picture(new Blob([png],{type:"image/png"}));

test("출처 주소 검증과 작성자 추출", () => {
  assert.deepEqual(socialLink("https://x.com/test/status/123/photo/1?s=20"),
    {platform:"x",url:"https://x.com/test/status/123",author:"@test"});
  assert.equal(socialLink("https://twitter.com/i/web/status/123").author,"");
  for (const domain of ["www.threads.net","threads.com"])
    assert.equal(socialLink("https://" + domain + "/@sample.name/post/abc_1?x=2").author,"@sample.name");
  for (const invalid of ["https://x.com.example.com/a/status/1","https://x.com/user","javascript:alert(1)","https://user:pass@threads.net/t/a"])
    assert.equal(socialLink(invalid),null);
});

test("X 원문과 메모를 분리하고 주소가 없어도 Threads를 보관한다", async () => {
  const entry = await pageWriting({...page,platform:"x",url:"https://x.com/test/status/123?utm=x",
    notes:[{start:0,end:3,text:"테스트 메모"}]},today);
  const [raw,source,note] = entry.files;
  assert.match(raw.path,/^raw\/x\//);
  assert.ok(raw.content.endsWith(page.body));
  assert.match(source.content,/author: "@test"/);
  assert.match(source.content,/url: "https:\/\/x.com\/test\/status\/123"/);
  const [facts,mine] = note.content.split("## 내 생각");
  assert.match(facts,/> 첫 줄/);
  assert.doesNotMatch(facts,/테스트 메모/);
  assert.match(mine,/테스트 메모/);
  assert.doesNotMatch(mine,/첫 줄/);
  const thread = await pageWriting({...page,platform:"threads"},today);
  assert.match(thread.files[1].content,/kind: threads/);
  assert.match(thread.files[2].content,/## 내 생각\s*$/);
  await assert.rejects(pageWriting({...page,platform:"threads",url:"https://x.com/test/status/1"},today),/주소/);
});

test("사진만 있는 게시물과 파일 형식 검증", async () => {
  const photo = await sample();
  const entry = await pageWriting({...page,body:"",platform:"threads",photos:[photo]},today);
  assert.ok(entry.files[2].content.includes("../raw/" + entry.images[0].name));
  assert.match(entry.files[2].content,/## 내 생각\s*$/);
  await assert.rejects(picture(new Blob(["text"],{type:"image/png"})));
  await assert.rejects(picture(new Blob(["<svg/>"],{type:"image/svg+xml"})));
  assert.notEqual((await pageWriting({...page,platform:"x",photos:[photo]},today)).base,
    (await pageWriting({...page,platform:"x"},today)).base);
});

test("사진 재시도와 중복 방지, 원본과 사진 체크섬을 함께 기록", async () => {
  const photo = await sample();
  const entry = await pageWriting({...page,platform:"x",photos:[photo]},today);
  let uploads = 0, updates = 0, tree = [], manifest = "";
  async function api(path,method,body) {
    if (!path) return {default_branch:"main"};
    if (path.startsWith("/git/ref/")) return {object:{sha:"head"}};
    if (path.includes("?recursive")) return {sha:"base",tree:updates===2 ? tree : [{path:"raw.sha256",sha:"list"}]};
    if (path.startsWith("/git/blobs/")) return {content:Buffer.from(manifest).toString("base64")};
    if (path === "/git/blobs") {
      uploads++;
      assert.equal(body.encoding,"base64");
      assert.deepEqual(Buffer.from(body.content,"base64"),png);
      return {sha:"binary"};
    }
    if (path === "/git/trees") {
      tree = body.tree;
      assert.equal(tree.find(f=>f.path.endsWith(".png")).sha,"binary");
      assert.equal(tree.length,5);
      return {sha:"tree"};
    }
    if (path === "/git/commits") return {sha:"commit"};
    if (++updates === 1) throw Object.assign(new Error(),{status:409});
    manifest = tree.find(f=>f.path==="raw.sha256").content;
  }
  assert.equal(await saveWriting(entry,api),true);
  assert.equal(await saveWriting(entry,api),false);
  assert.equal(uploads,1);
  assert.equal(updates,2);
  assert.equal(manifest,entry.checksum+"  "+entry.rawName+"\n"+photo.checksum+"  "+entry.images[0].name+"\n");
});
