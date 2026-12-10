// 단어장: 대본·글에서 고른 모르는 단어와 표현을 한곳(vocab.json)에 모은다.
// 대본(watch.html)에서 저장하고, 단어장(vocab.html)에서 본다. 둘 다 이 파일을 쓴다.
//
// 저장은 누르는 즉시 이 브라우저에 먼저 하고, 잠깐 뒤 저장소의 vocab.json에 올린다(주인 토큰이 있을 때).
// 여러 기기에서 고쳐도 항목 id마다 마지막으로 고친 쪽(updatedAt)이 이긴다. 지운 항목은 del 표시로 남겨 다른 기기에 전한다.
// 항목: { id, text, key, sentence, meaning, known, src: { kind: "video"|"article", id, title, t, si }, createdAt, updatedAt, del }
(function () {
  const OWNER = "lukeeee73", REPO = "subscription-feed", API = "https://api.github.com", PATH = "vocab.json";
  const LKEY = "feed.vocab", PKEY = "feed.vocab.pending";

  const ls = {
    get(k, d) { try { const v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} }
  };
  // 같은 단어인지 볼 때 쓰는 열쇠: 소문자, 앞뒤 문장부호와 겹친 빈칸을 뺀다. 굽은 따옴표는 곧은 것으로.
  const keyOf = s => String(s || "").toLowerCase().replace(/[‘’]/g, "'").replace(/\s+/g, " ")
    .replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, "").trim();
  const now = () => new Date().toISOString();
  const newId = () => "w" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);

  let all = ls.get(LKEY, []);
  if (!Array.isArray(all)) all = [];
  let sha = null, timer = null, busy = null, token = "";
  const subs = [];
  const emit = (state, msg) => subs.forEach(f => { try { f(state, msg); } catch (e) {} });

  function merge(a, b) {
    const m = new Map();
    [...a, ...b].forEach(x => { if (!x || !x.id) return; const o = m.get(x.id); if (!o || (x.updatedAt || "") > (o.updatedAt || "")) m.set(x.id, x); });
    return [...m.values()].sort((x, y) => (x.createdAt || "").localeCompare(y.createdAt || ""));
  }
  function keep() { ls.set(LKEY, all); }

  async function gh(path, opts) {
    opts = opts || {};
    const headers = Object.assign({ Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28" }, opts.headers || {});
    if (token) headers.Authorization = "Bearer " + token;
    const r = await fetch(API + path, Object.assign({}, opts, { headers, cache: "no-store" }));
    if (!r.ok && !(opts.okStatus || []).includes(r.status)) {
      let msg = ""; try { msg = (await r.json()).message || ""; } catch (e) {}
      const err = new Error(r.status + " " + msg); err.status = r.status; throw err;
    }
    return r;
  }
  const b64encode = s => { const b = new TextEncoder().encode(s); let out = ""; for (let i = 0; i < b.length; i += 0x8000) out += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000)); return btoa(out); };
  const b64decode = s => new TextDecoder().decode(Uint8Array.from(atob(s.replace(/\n/g, "")), c => c.charCodeAt(0)));

  // 저장소의 vocab.json 읽기. 주인은 API로(바로 반영), 보는 사람은 페이지 파일로(몇 분 늦을 수 있음)
  async function readRemote() {
    if (token) {
      const r = await gh("/repos/" + OWNER + "/" + REPO + "/contents/" + PATH, { okStatus: [404] });
      if (r.status === 404) { sha = null; return []; }
      const j = await r.json(); sha = j.sha;
      try { const d = JSON.parse(b64decode(j.content || "")); return Array.isArray(d.items) ? d.items : []; } catch (e) { return []; }
    }
    try { const r = await fetch(PATH + "?t=" + Date.now(), { cache: "no-cache" }); if (!r.ok) return []; const d = await r.json(); return Array.isArray(d.items) ? d.items : []; }
    catch (e) { return []; }
  }

  async function push() {
    if (!token) return;
    emit("saving");
    for (let tries = 0; tries < 3; tries++) {
      try {
        all = merge(await readRemote(), all); keep();
        const text = JSON.stringify({ updatedAt: now(), items: all }, null, 1) + "\n";
        const body = { message: "단어장 갱신", content: b64encode(text) };
        if (sha) body.sha = sha;
        const r = await gh("/repos/" + OWNER + "/" + REPO + "/contents/" + PATH, { method: "PUT", body: JSON.stringify(body) });
        sha = (await r.json()).content.sha;
        ls.set(PKEY, false);
        emit("saved");
        return;
      } catch (e) {
        if (e.status === 409 || e.status === 422) continue;   // 다른 기기가 먼저 올렸다: 다시 읽어 합친다
        emit("error", e.message);
        return;
      }
    }
    emit("error", "다른 기기와 겹쳐 올리지 못했습니다");
  }
  function schedule() {
    ls.set(PKEY, true);
    clearTimeout(timer);
    timer = setTimeout(() => { busy = (busy || Promise.resolve()).then(push, push); }, 800);
  }
  function change(x, patch) { Object.assign(x, patch, { updatedAt: now() }); keep(); emit("local"); schedule(); return x; }

  const Vocab = {
    keyOf,
    // 지금 보이는 항목 (지운 것 빼고), 최신이 앞
    items() { return all.filter(x => !x.del).slice().reverse(); },
    find(text) { const k = keyOf(text); return k ? all.find(x => !x.del && x.key === k) || null : null; },
    add(text, sentence, src) {
      const t = String(text || "").replace(/\s+/g, " ").trim().replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}']+$/gu, "");
      if (!t) return null;
      const had = Vocab.find(t);
      if (had) return had;
      const x = { id: newId(), text: t, key: keyOf(t), sentence: sentence || "", meaning: "", known: false, src: src || {}, createdAt: now(), updatedAt: now() };
      all.push(x); keep(); emit("local"); schedule();
      return x;
    },
    update(id, patch) { const x = all.find(y => y.id === id); return x ? change(x, patch) : null; },
    remove(id) { const x = all.find(y => y.id === id); if (x) change(x, { del: true }); },
    // 토큰을 정하고 저장소와 맞춘다. 올리지 못한 변경이 있으면 같이 올린다
    async sync(tok) {
      token = tok || "";
      try { all = merge(await readRemote(), all); keep(); emit("local"); } catch (e) { emit("error", e.message); return; }
      if (token && ls.get(PKEY, false)) schedule();
    },
    onChange(f) { subs.push(f); }
  };
  window.Vocab = Vocab;
})();
