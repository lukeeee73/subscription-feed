// node --test tests/wiki-event.cjs — 실제 페이지의 전송 함수를 GitHub 모의 서버와 함께 실행한다.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const html = require("node:fs").readFileSync(require("node:path").join(__dirname, "..", "watch.html"), "utf8");
const section = (start, end) => {
  const i = html.indexOf(start), j = html.indexOf(end, i);
  assert(i >= 0 && j > i, start);
  return html.slice(i, j);
};
const code = section("  async function gh(", "  // ---- 데이터") +
  section("  function busyButtons()", "  async function saveNotes()") +
  section("  async function commitFiles(", "  // ---- 주인 확인");
const sha = "b".repeat(40);
const branch = "wiki-feed-events";
const path = ".github/feed-event.json";

function setup(options = {}, cache = new Map()) {
  const calls = [], ui = {};
  const $ = id => ui[id] ||= {hidden:true, addEventListener: (_, fn) => ui[id].click = fn};
  let version = 0;
  async function fetch(url, opts) {
    const u = new URL(url);
    const body = JSON.parse(opts.body || "{}");
    calls.push({url, body});
    assert.equal(u.host, "api.github.com");
    assert(u.pathname.startsWith("/repos/user/luke-brain/"));
    const reply = (object, status = 200) => Response.json(object, {status});
    if (u.pathname.endsWith("/contents/" + path)) {
      if (opts.method !== "PUT") {
        assert.equal(u.searchParams.get("ref"), branch);
        if (options.missing) return reply({},404);
        return reply({sha:"blob" + version,content:btoa(options.current || "{}")});
      }
      assert.equal(body.branch, branch);
      assert.equal(body.sha, "blob" + version++);
      assert.deepEqual(JSON.parse(atob(body.content)), {version:1,kind:"feed",commit:sha});
      if (options.conflicts-- > 0) return reply({},409);
      return reply({content:{sha:"ok"}}, options.denied ? 403 : 200);
    }
    if (u.pathname.endsWith("/git/ref/heads/main")) return reply({object:{sha:"head"}});
    if (u.pathname.endsWith("/git/commits/head")) return reply({tree:{sha:"base"}});
    if (u.pathname.endsWith("/git/trees")) return reply({sha:"tree"});
    if (u.pathname.endsWith("/git/commits")) return reply({sha});
    if (u.pathname.endsWith("/git/refs/heads/main")) return reply({},options.failed ? 403 : 200);
    if (u.pathname.includes("/contents/")) return reply({},404);
    assert.fail("unexpected " + url);
  }
  const ctx = vm.createContext({
    fetch, atob, btoa, AbortController, setTimeout, clearTimeout, TextEncoder, TextDecoder, $,
    store: {get:k=>cache.get(k),set:(k,v)=>cache.set(k,v),del:k=>cache.delete(k)},
    owner:true, token:"mock", API:"https://api.github.com", OWNER:"user", WIKI_REPO:"luke-brain",
    ART:!!options.article, id:"mock", sending:false, saving:false, dirty:true, revision:0, T:{},
    autoTimer:null, hasWikiContent:()=>true, savedMeta:{}, wikiBaseName:()=>"sample",
    prepareImages:async()=>0, photos:[], docBlock:()=>"memo", hashStr:()=>"hash",
    sentDoc:()=>null, notes:[], rawMarkdown:()=>"raw", sha256hex:async()=>"digest",
    docMarkdown:()=>"memo",sourceMarkdown:()=>"card",V:()=>({title:"sample"}),countText:()=>"1",
    persistNotes:async()=>!options.publicFailed, keepDraft(){}, drawWikiState(){},scheduleSave(){},
    setStatus:msg=>{$("status").textContent=msg;}
  });
  vm.runInContext(code + '\nwikiBranch="main";',ctx);
  return {ctx, calls, cache, $, events:()=>calls.filter(x=>x.url.includes(path)), send:()=>ctx.sendWiki()};
}
for (const article of [true,false]) test(article?"article":"video",async()=>{
  const x=setup({article});
  await x.send();
  assert.match(x.$("wiki-event").textContent,/전송됨/);
  assert(x.calls.at(-3).url.endsWith("/git/refs/heads/main"));
  assert.equal(x.events().length,2);
  assert(!JSON.stringify(x.ctx.savedMeta).includes(sha));
  assert.equal(x.cache.size,0);
});
test("failed main update never sends a signal",async()=>{
  const x=setup({failed:true}); await x.send();
  assert.equal(x.events().length,0);
  assert.match(x.$("status").textContent,/실패/);
});
test("retry after reload only updates the private signal",async()=>{
  const x=setup({denied:true}); await x.send();
  assert.match(x.$("status").textContent,/보냈습니다/);
  assert.equal(x.$("wiki-retry").hidden,false);
  const y=setup({},x.cache);
  assert.equal(y.$("wiki-retry").hidden,false);
  await y.$("wiki-retry").click();
  assert.equal(y.calls.length,2); assert.equal(y.events().length,2);
  assert.equal(y.cache.size,0); assert.equal(y.$("wiki-retry").hidden,true);
});
test("read current SHA again after competing writes, with a hard limit",async()=>{
  for (const conflicts of [2,5]) {
    const x=setup({conflicts}); await x.send();
    assert.equal(x.events().length,6);
    assert.equal(x.$("wiki-retry").hidden,conflicts===2);
  }
});
test("a duplicate signal needs no write",async()=>{
  const current=JSON.stringify({version:1,kind:"feed",commit:sha})+"\n";
  const x=setup({current}); await x.send();
  assert.equal(x.events().length,1);
  assert.match(x.$("wiki-event").textContent,/전송됨/);
});
test("missing signal file never falls back to main",async()=>{
  const x=setup({missing:true}); await x.send();
  assert.equal(x.events().length,1); assert.equal(x.$("wiki-retry").hidden,false);
});
test("independent of public feed save after the wiki commit",async()=>{
  const x=setup(); let n=0;
  x.ctx.persistNotes=async()=>++n===1; await x.send();
  assert.match(x.$("status").textContent,/피드에 저장되지/);
  assert.match(x.$("wiki-event").textContent,/전송됨/);
});
