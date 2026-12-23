// 주인 토큰 관리 (피드 index.html과 상세 watch.html이 같이 쓴다)
//
// 토큰을 두는 곳은 두 가지다.
//   1. 이 기기에 기억: localStorage "feed.ghToken". 내 폰·노트북용. 지우기 전까지 남는다.
//   2. 이 탭에서만: sessionStorage "feed.ghToken.s". 사지방 같은 공용 PC용. 탭을 닫거나
//      정한 시간 동안 아무것도 안 하면 사라진다.
//
// 잠긴 토큰(vault.json): 토큰을 내가 정한 암호로 암호화해 저장소에 올려 둔다.
// 공용 PC에서는 긴 토큰 대신 암호만 치면 브라우저 안에서 풀려서 "이 탭에서만"으로 들어간다.
// 인증은 페이지를 처음 열 때 뜨는 창에서 한다(아래 "인증 창"). 닫으면 보는 사람으로 쓴다.
// 암호화는 브라우저 WebCrypto로만 한다: PBKDF2-SHA256(60만 번)으로 키를 만들고 AES-GCM으로 잠근다.
// 토큰 원본과 암호는 어디에도 보내지 않는다. 저장소에 올라가는 건 암호문(공개)뿐이다.
(function () {
  const OWNER = "lukeeee73", REPO = "subscription-feed", API = "https://api.github.com";
  const DEV = "feed.ghToken", SES = "feed.ghToken.s", LOCK = "feed.lockMin";
  const ITER = 600000;

  const ls = {
    get(k, d) { try { const v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} },
    del(k) { try { localStorage.removeItem(k); } catch (e) {} }
  };
  const ss = {
    get(k) { try { const v = sessionStorage.getItem(k); return v == null ? null : JSON.parse(v); } catch (e) { return null; } },
    set(k, v) { try { sessionStorage.setItem(k, JSON.stringify(v)); } catch (e) {} },
    del(k) { try { sessionStorage.removeItem(k); } catch (e) {} }
  };

  const lockMin = () => { const m = ls.get(LOCK, 60); return typeof m === "number" && m >= 0 ? m : 60; };
  function session() {
    const s = ss.get(SES);
    if (!s || !s.t) return null;
    const m = lockMin();
    if (m > 0 && Date.now() - (s.last || 0) > m * 60000) { ss.del(SES); return null; }
    return s;
  }

  const b64 = buf => { let s = ""; const b = new Uint8Array(buf); for (let i = 0; i < b.length; i++) s += String.fromCharCode(b[i]); return btoa(s); };
  const unb64 = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
  async function keyFrom(pass, salt, iter) {
    const base = await crypto.subtle.importKey("raw", new TextEncoder().encode(pass.normalize("NFC")), "PBKDF2", false, ["deriveKey"]);
    return crypto.subtle.deriveKey({ name: "PBKDF2", hash: "SHA-256", salt, iterations: iter }, base, { name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
  }

  const Auth = {
    // 지금 쓸 토큰. 이 탭에서 연 것이 있으면 그것을, 없으면 이 기기에 기억된 것을 쓴다.
    token() { const s = session(); return s ? s.t : (ls.get(DEV, "") || ""); },
    mode() { return session() ? "session" : (ls.get(DEV, "") ? "device" : ""); },
    remember(tok, where) {
      if (where === "session") { ss.set(SES, { t: tok, last: Date.now() }); ls.del(DEV); }
      else { ls.set(DEV, tok); ss.del(SES); }
    },
    forget() { ls.del(DEV); ss.del(SES); },
    // 사용자가 무언가 할 때마다 부른다: "이 탭에서만" 토큰의 잠금 시계를 다시 맞춘다
    touch() { const s = session(); if (s && Date.now() - (s.last || 0) > 15000) { s.last = Date.now(); ss.set(SES, s); } },
    lockMinutes(m) { if (m != null) ls.set(LOCK, m); return lockMin(); },
    // 이 탭 토큰이 시간이 지나 잠기면 onLock을 부른다 (페이지는 보통 새로고침한다)
    watch(onLock) {
      ["pointerdown", "keydown", "scroll"].forEach(t => addEventListener(t, () => Auth.touch(), { passive: true, capture: true }));
      let had = Auth.mode() === "session";
      setInterval(() => { const now = Auth.mode() === "session"; if (had && !now) onLock(); had = now; }, 20000);
      // 다른 탭에서 이 기기 토큰을 지우거나 넣으면 이 탭도 따라간다
      addEventListener("storage", e => { if (e.key === DEV && !session()) onLock(e.newValue ? "unlock" : "lock"); });
    },
    // 토큰이 이 저장소에 쓸 수 있는지 GitHub에 물어본다. { ok, msg }
    async verify(tok) {
      let res;
      try {
        const r = await fetch(API + "/repos/" + OWNER + "/" + REPO, { headers: { Accept: "application/vnd.github+json", Authorization: "Bearer " + tok, "X-GitHub-Api-Version": "2022-11-28" }, cache: "no-store" });
        if (r.status === 401) res = { ok: false, msg: "토큰이 만료됐거나 지워졌습니다. 새로 발급해 넣고, 암호로도 다시 잠가 주세요." };
        else if (!r.ok) res = { ok: false, msg: "토큰 확인 실패 (" + r.status + "). 저장소 접근 권한을 확인하세요." };
        else {
          // 세분화 토큰은 permissions를 안 줄 때가 있다. 그때는 읽기가 됐으면 주인으로 보고, 쓰기 실패는 저장할 때 알린다.
          const p = (await r.json()).permissions;
          res = !p || p.push || p.maintain || p.admin ? { ok: true, msg: "" }
            : { ok: false, msg: "이 토큰으로는 " + REPO + "에 쓸 수 없습니다. Contents 읽기·쓰기 권한을 확인하세요." };
        }
      } catch (e) { return { ok: false, msg: "GitHub에 연결하지 못했습니다. 네트워크를 확인하고 다시 해 주세요.", offline: true }; }
      checked = { tok, ok: res.ok, msg: res.msg };
      drawChips();
      return res;
    },

    async seal(tok, pass) {
      const salt = crypto.getRandomValues(new Uint8Array(16)), iv = crypto.getRandomValues(new Uint8Array(12));
      const ct = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await keyFrom(pass, salt, ITER), new TextEncoder().encode(tok));
      return { v: 1, kdf: "PBKDF2-SHA256", iter: ITER, cipher: "AES-256-GCM", salt: b64(salt), iv: b64(iv), ct: b64(ct), created: new Date().toISOString() };
    },
    // 암호가 틀리면 AES-GCM 검증이 실패해 null을 돌려준다
    async open(vault, pass) {
      try {
        const key = await keyFrom(pass, unb64(vault.salt), vault.iter || ITER);
        const pt = await crypto.subtle.decrypt({ name: "AES-GCM", iv: unb64(vault.iv) }, key, unb64(vault.ct));
        return new TextDecoder().decode(pt);
      } catch (e) { return null; }
    },
    // 잠긴 토큰 읽기. 있는지 보는 용도는 Pages 사본(호출 제한 없음), 풀 때는 저장소 API의 최신본(fresh)을 쓴다.
    async vault(fresh) {
      const viaApi = async () => {
        const r = await fetch(API + "/repos/" + OWNER + "/" + REPO + "/contents/vault.json", { headers: { Accept: "application/vnd.github.raw+json" }, cache: "no-store" });
        if (r.status === 404) return null;
        if (!r.ok) throw new Error(r.status);
        return await r.json();
      };
      const viaPages = async () => { const r = await fetch("vault.json?t=" + Date.now(), { cache: "no-store" }); return r.ok ? await r.json() : null; };
      try { const v = fresh ? await viaApi() : await viaPages(); if (v || fresh) return v; } catch (e) {}
      try { return fresh ? await viaPages() : await viaApi(); } catch (e) { return null; }
    },
    async saveVault(vault, tok) {
      const h = { Accept: "application/vnd.github+json", Authorization: "Bearer " + tok, "X-GitHub-Api-Version": "2022-11-28" };
      const url = API + "/repos/" + OWNER + "/" + REPO + "/contents/vault.json";
      let sha;
      const cur = await fetch(url, { headers: h, cache: "no-store" });
      if (cur.ok) sha = (await cur.json()).sha;
      const body = { message: vault ? "vault: 잠긴 토큰 갱신" : "vault: 잠긴 토큰 지움", sha };
      let r;
      if (vault) {
        body.content = btoa(JSON.stringify(vault, null, 2) + "\n");
        r = await fetch(url, { method: "PUT", headers: h, body: JSON.stringify(body) });
      } else {
        if (!sha) return;
        r = await fetch(url, { method: "DELETE", headers: h, body: JSON.stringify(body) });
      }
      if (!r.ok) { let m = ""; try { m = (await r.json()).message || ""; } catch (e) {} throw new Error(r.status + " " + m); }
    },
    // 외우기 쉬운 무작위 암호: 헷갈리는 글자(0 o 1 l i)를 뺀 31자 중 16자, 4자씩 묶음 (약 79비트)
    randomPass() {
      const A = "abcdefghjkmnpqrstuvwxyz23456789", out = [];
      const r = crypto.getRandomValues(new Uint32Array(16));
      for (let i = 0; i < 16; i++) out.push(A[r[i] % A.length]);
      return [0, 4, 8, 12].map(i => out.slice(i, i + 4).join("")).join("-");
    },
    // 너무 약한 암호를 막는다. 공개된 암호문을 오프라인으로 맞혀 보는 공격을 버티려면 길어야 한다.
    weak(pass) {
      const p = (pass || "").trim();
      if (p.length < 12) return "12자 이상으로 정해 주세요.";
      if (/^\d+$/.test(p)) return "숫자만으로는 약합니다. 글자를 섞어 주세요.";
      if (new Set(p).size < 6) return "같은 글자가 너무 많이 반복됩니다.";
      return "";
    }
  };

  // ---------- 인증 창 ----------
  // 처음 들어오면(이 탭에 토큰이 없으면) 창을 한 번 띄운다. 암호나 토큰이 확인되면 주인으로, 닫으면 보는 사람으로 쓴다.
  // 주인 설정(잠그기·자동 잠금·암호로 잠가 두기·토큰 바꾸기)도 같은 창에서 한다. 페이지를 옮기거나 스크롤하지 않는다.
  const VIEWER = "feed.viewer";   // 이 탭에서 "보기만 하기"를 골랐다는 표시
  let dlg = null, cfg = {}, vault, checked = null;
  const chips = [];
  function h(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) { if (v === false || v == null) continue; e.setAttribute(k, v === true ? "" : v); }
    e.append(...kids.filter(k => k != null));
    return e;
  }
  const changed = why => { drawChips(); try { if (cfg.onChange) cfg.onChange(why); } catch (e) {} };
  const lockText = () => { const m = lockMin(); return !m ? "탭을 닫으면" : "탭을 닫거나 " + (m % 60 ? m + "분" : m / 60 + "시간") + " 동안 안 쓰면"; };
  const CSS = `
/* 창 색: 흰 바탕 검은 글자. 어두운 화면(<html data-theme="dark">, theme.js)에서는 거의 검정 바탕에 회백색 글자 */
:root { --fa-k: #0a0a0a; --fa-w: #ffffff; --fa-g: #5c5c5c; --fa-hov: #3a3a3a; --fa-ring: #7d7d7d; }
:root[data-theme="dark"] { --fa-k: #e3e3e3; --fa-w: #171717; --fa-g: #9d9d9d; --fa-hov: #bdbdbd; --fa-ring: #808080; }
.fa-dlg { position: fixed; inset: 0; margin: auto; width: min(400px, calc(100vw - 24px)); max-height: calc(100vh - 24px); max-height: calc(100dvh - 24px); overflow: auto;
  overscroll-behavior: contain; padding: 28px; border: 2px solid var(--fa-k); border-radius: 0; background: var(--fa-w); color: var(--fa-k);
  font-family: inherit; font-size: 15px; line-height: 1.6; }
.fa-dlg:not([open]) { display: none; }
.fa-dlg::backdrop { background: rgba(10,10,10,.7); }
.fa-dlg h2, .fa-title { display: block; font-size: 22px; font-weight: 900; line-height: 1.3; margin: 0; }
.fa-dlg p { margin: 0; }
.fa-dlg form, .fa-dlg .fa-body { display: grid; gap: 12px; margin-top: 14px; }
.fa-dlg > form:first-child { margin-top: 0; }
.fa-sub, .fa-note { color: var(--fa-g); font-size: 13px; }
.fa-label { font-size: 13px; font-weight: 700; margin-bottom: -6px; }
.fa-dlg input[type=password], .fa-dlg input[type=text], .fa-dlg select { font: inherit; font-size: 16px; width: 100%; min-width: 0; height: 48px; padding: 0 12px;
  border: 2px solid var(--fa-k); border-radius: 0; background: var(--fa-w); color: var(--fa-k); }
.fa-check { display: flex; gap: 8px; align-items: center; font-size: 14px; cursor: pointer; min-height: 32px; }
.fa-check input { width: 16px; height: 16px; flex: none; margin: 0; accent-color: var(--fa-k); }
.fa-msg { font-size: 13px; color: var(--fa-g); overflow-wrap: anywhere; }
.fa-msg:empty { display: none; }
.fa-msg.err { color: var(--fa-k); font-weight: 700; }
.fa-msg.ok { color: var(--fa-k); }
.fa-row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.fa-btn { font: inherit; font-size: 14px; font-weight: 700; min-height: 44px; border: 2px solid var(--fa-k); border-radius: 0; background: var(--fa-k); color: var(--fa-w); padding: 0 18px; cursor: pointer; transition: background-color .2s, color .2s; }
.fa-btn:hover { background: var(--fa-hov); border-color: var(--fa-hov); }
.fa-btn.fa-ghost { background: transparent; color: var(--fa-k); }
.fa-btn.fa-ghost:hover { background: var(--fa-k); border-color: var(--fa-k); color: var(--fa-w); }
.fa-btn:disabled { opacity: .5; cursor: default; }
.fa-link { font: inherit; font-size: 13px; color: var(--fa-g); background: none; border: 0; padding: 0; min-height: 32px; text-decoration: underline; text-underline-offset: 3px; cursor: pointer; width: fit-content; }
.fa-link:hover { color: var(--fa-k); }
.fa-dlg details { border-top: 2px solid var(--fa-k); padding-top: 10px; }
.fa-dlg summary { cursor: pointer; font-size: 14px; font-weight: 700; }
.fa-dlg details > div { display: grid; gap: 10px; padding-top: 10px; }
.fa-dlg :focus-visible { outline: 3px solid var(--fa-ring); outline-offset: 2px; }
.fa-chip { display: inline-flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.fa-ic { width: 44px; height: 44px; flex: none; display: inline-grid; place-items: center; padding: 0; border: 2px solid var(--chip-fg, #0a0a0a); border-radius: 0; background: transparent;
  color: var(--chip-fg, #0a0a0a); cursor: pointer; transition: background-color .2s, color .2s; }
.fa-ic:hover, .fa-ic[aria-expanded="true"] { background: var(--chip-fg, #0a0a0a); color: var(--chip-bg, #ffffff); }
.fa-chip.warn .fa-ic:first-child { border-style: dashed; }
.fa-state { font-size: 12px; font-weight: 700; color: var(--chip-fg, #0a0a0a); }
`;
  function ensure() {
    if (dlg) return dlg;
    dlg = h("dialog", { class: "fa-dlg", "aria-labelledby": "fa-title" });
    dlg.addEventListener("close", () => { if (!Auth.token()) ss.set(VIEWER, 1); dlg.replaceChildren(); });
    // 창 바깥(어두운 곳)을 누르면 닫는다
    dlg.addEventListener("pointerdown", e => {
      if (e.target !== dlg) return;
      const r = dlg.getBoundingClientRect();
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) close();
    });
    document.body.append(dlg);
    return dlg;
  }
  function close() { if (!dlg) return; if (dlg.close) dlg.close(); else { dlg.removeAttribute("open"); dlg.dispatchEvent(new Event("close")); } }
  function draw(mode) {
    dlg.replaceChildren(...(Auth.token() ? ownerView() : gateView(mode)));
    const f = dlg.querySelector("[autofocus]"); if (f && dlg.open) f.focus({ preventScroll: true });
  }

  // 아직 주인이 아닐 때: 암호(잠긴 토큰이 있으면) 또는 토큰으로 인증, 아니면 보기만
  function gateView(mode) {
    mode = mode || (vault ? "pass" : "token");
    const isPass = mode === "pass";
    const input = h("input", { type: "password", id: "fa-secret", class: isPass ? null : "fa-mono", autocomplete: isPass ? "current-password" : "off",
      spellcheck: "false", autocapitalize: "off", placeholder: isPass ? "암호" : "github_pat_…", autofocus: true });
    const keep = h("input", { type: "checkbox" });
    const msg = h("p", { class: "fa-msg", role: "status" });
    const go = h("button", { class: "fa-btn", type: "submit" }, "열기");
    const skip = h("button", { class: "fa-btn fa-ghost", type: "button" }, "보기만");
    skip.addEventListener("click", close);
    const form = h("form", {},
      h("label", { class: "fa-title", id: "fa-title", for: "fa-secret" }, isPass ? "암호" : "GitHub 토큰"), input,
      h("label", { class: "fa-check", title: "내 폰·노트북일 때만. 체크하지 않으면 이 탭에서만 열리고 " + lockText() + " 잠깁니다." }, keep, "이 기기에 기억"),
      msg, h("div", { class: "fa-row" }, go, skip));
    if (vault) {
      const sw = h("button", { class: "fa-link", type: "button" }, isPass ? "토큰으로" : "암호로");
      sw.addEventListener("click", () => draw(isPass ? "token" : "pass"));
      form.append(sw);
    }
    form.addEventListener("submit", async e => {
      e.preventDefault();
      if (!input.value.trim()) return input.focus();
      const fail = text => { go.disabled = false; msg.className = "fa-msg err"; msg.textContent = text; input.select(); };
      go.disabled = true; msg.className = "fa-msg"; msg.textContent = "확인하는 중…";
      let tok = input.value.trim();
      if (isPass) {
        const v = await Auth.vault(true) || vault;
        tok = v && await Auth.open(v, input.value);
        if (!tok) return fail("암호가 맞지 않습니다.");
        vault = v;
      }
      const res = await Auth.verify(tok);
      if (!res.ok) return fail(res.msg);
      Auth.remember(tok, keep.checked ? "device" : "session");
      ss.del(VIEWER);
      close(); changed("unlock");
    });
    return [form];
  }

  // 주인일 때: 상태, 잠그기, 자동 잠금, 암호로 잠가 두기, 토큰 바꾸기
  function ownerView() {
    const tok = Auth.token(), mode = Auth.mode();
    const check = h("p", { class: "fa-msg", role: "status" }, "확인 중…");
    const body = h("div", { class: "fa-body" });

    const lock = h("button", { class: "fa-btn", type: "button", autofocus: true }, mode === "session" ? "잠그기" : "이 기기에서 지우기");
    lock.addEventListener("click", () => { if (Auth.lock()) close(); });
    const swap = h("button", { class: "fa-btn fa-ghost", type: "button" }, mode === "session" ? "이 기기에 기억" : "이 탭에서만");
    swap.addEventListener("click", () => { Auth.remember(tok, mode === "session" ? "device" : "session"); draw(); changed("mode"); });
    const done = h("button", { class: "fa-btn fa-ghost", type: "button" }, "닫기");
    done.addEventListener("click", close);

    const sel = h("select", { id: "fa-lockmin" });
    [[30, "30분 안 쓰면"], [60, "1시간 안 쓰면"], [180, "3시간 안 쓰면"], [0, "탭을 닫을 때만"]].forEach(([v, t]) => sel.append(h("option", { value: v }, t)));
    sel.value = String(lockMin());
    sel.addEventListener("change", () => { Auth.lockMinutes(+sel.value); Auth.touch(); draw(); drawChips(); });

    // 암호로 잠가 두기
    const p1 = h("input", { type: "password", autocomplete: "new-password", spellcheck: "false", placeholder: "암호 (12자 이상)", "aria-label": "암호" });
    const p2 = h("input", { type: "password", autocomplete: "new-password", spellcheck: "false", placeholder: "암호 한 번 더", "aria-label": "암호 확인" });
    const sst = h("p", { class: "fa-msg", role: "status" });
    const say = (text, cls) => { sst.className = "fa-msg" + (cls ? " " + cls : ""); sst.textContent = text; };
    const rand = h("button", { class: "fa-btn fa-ghost", type: "button" }, "무작위 암호");
    rand.addEventListener("click", () => { const p = Auth.randomPass(); p1.type = p2.type = "text"; p1.value = p2.value = p; say("적어 두세요: " + p); });
    const seal = h("button", { class: "fa-btn", type: "button", disabled: true }, "잠가서 저장");
    seal.addEventListener("click", async () => {
      const weak = Auth.weak(p1.value);
      if (weak) return say(weak, "err");
      if (p1.value !== p2.value) return say("두 암호가 다릅니다.", "err");
      seal.disabled = true; say("잠그는 중…");
      try {
        const v = await Auth.seal(tok, p1.value);
        if (await Auth.open(v, p1.value) !== tok) throw new Error("검증 실패");
        await Auth.saveVault(v, tok);
        vault = v; draw();
        const st = dlg.querySelector("#fa-seal-msg"); if (st) { st.className = "fa-msg ok"; st.textContent = "잠가서 저장했습니다."; }
        dlg.querySelector("#fa-seal").open = true;
      } catch (e) { say("저장 실패: " + e.message, "err"); seal.disabled = false; }
    });
    sst.id = "fa-seal-msg";
    const del = h("button", { class: "fa-btn fa-ghost", type: "button" }, "잠긴 토큰 지우기");
    del.addEventListener("click", async () => {
      if (!confirm("잠긴 토큰을 지울까요? 공용 PC에서 암호로 열 수 없게 됩니다.")) return;
      try { await Auth.saveVault(null, tok); vault = null; draw(); dlg.querySelector("#fa-seal").open = true; }
      catch (e) { say("지우기 실패: " + e.message, "err"); }
    });
    const created = vault && vault.created ? new Date(new Date(vault.created).getTime() + 9 * 3600e3).toISOString().slice(0, 10) : "";
    const sealBox = h("details", { id: "fa-seal" }, h("summary", {}, "암호로 잠가 두기" + (vault ? " · " + created : "")), h("div", {},
      p1, p2, h("div", { class: "fa-row" }, rand, seal, vault ? del : null), sst));

    // 토큰 바꾸기
    const nt = h("input", { type: "password", class: "fa-mono", autocomplete: "off", spellcheck: "false", autocapitalize: "off", placeholder: "github_pat_…", "aria-label": "새 GitHub 토큰" });
    const nst = h("p", { class: "fa-msg", role: "status" });
    const nb = h("button", { class: "fa-btn", type: "submit" }, "바꾸기");
    const nf = h("form", {}, nt, h("div", { class: "fa-row" }, nb), nst);
    nf.style.marginTop = "0";
    nf.addEventListener("submit", async e => {
      e.preventDefault();
      const v = nt.value.trim(); if (!v) return nt.focus();
      nb.disabled = true; nst.className = "fa-msg"; nst.textContent = "확인하는 중…";
      const res = await Auth.verify(v);
      if (!res.ok) { nb.disabled = false; nst.className = "fa-msg err"; nst.textContent = res.msg; return; }
      Auth.remember(v, mode || "device");
      draw(); changed("unlock");
    });
    const tokBox = h("details", {}, h("summary", {}, "토큰 바꾸기"), h("div", {}, nf));

    const apply = res => {
      check.className = "fa-msg " + (res.ok ? "ok" : "err");
      check.textContent = res.ok ? "" : res.msg;
      seal.disabled = !res.ok;
      if (!res.ok && !res.offline) tokBox.open = true;
    };
    if (checked && checked.tok === tok) apply(checked); else Auth.verify(tok).then(res => { if (check.isConnected) apply(res); });

    body.append(check, h("div", { class: "fa-row" }, lock, swap),
      h("label", { class: "fa-label", for: "fa-lockmin" }, "자동 잠금"), sel, sealBox, tokBox, h("div", { class: "fa-row" }, done));
    return [
      h("h2", { id: "fa-title" }, "주인"),
      h("p", { class: "fa-sub" }, mode === "session" ? "이 탭에서만 · " + lockText() + " 잠김" : "이 기기에 기억됨"),
      body
    ];
  }

  // 머리말에 두는 한 줄: 지금 상태 + 인증/설정 버튼 (+ 이 탭에서만일 때 잠그기)
  const ICON = {
    key: '<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="square"><circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M16 7l3 3"/></svg>',
    gear: '<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="square"><path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/></svg>',
    lock: '<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="square"><rect x="5" y="11" width="14" height="9"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>'
  };
  function drawChips() {
    for (const box of chips) {
      const mode = Auth.mode(), bad = mode && checked && checked.tok === Auth.token() && !checked.ok;
      box.className = "fa-chip" + (bad ? " warn" : "");
      const label = !mode ? "주인 인증" : bad ? "주인 설정 (토큰 확인 안 됨 · 읽기 전용)" : "주인 설정";
      const open = h("button", { class: "fa-ic", type: "button", "aria-label": label, title: label });
      open.innerHTML = mode ? ICON.gear : ICON.key;
      open.addEventListener("click", () => Auth.openDialog());
      const kids = [open];
      if (mode === "session") {
        const l = h("button", { class: "fa-ic", type: "button", "aria-label": "잠그기", title: "잠그기" });
        l.innerHTML = ICON.lock;
        l.addEventListener("click", () => Auth.lock());
        kids.push(l);
      }
      if (bad) kids.push(h("span", { class: "fa-state" }, "읽기 전용"));
      box.replaceChildren(...kids);
    }
  }

  Object.assign(Auth, {
    // 페이지가 시작할 때 한 번 부른다. onChange(why): 인증·잠금으로 토큰 상태가 바뀔 때 (why: unlock, lock, autolock, mode)
    // canLock(): 잠그기 전에 물어볼 것이 있으면 false를 돌려 막는다. chip: 상태 한 줄을 그릴 요소.
    init(c) {
      cfg = c || {};
      document.head.append(h("style", {}, CSS));
      if (cfg.chip) { chips.push(cfg.chip); drawChips(); }
      Auth.watch(why => changed(why || "autolock"));
      if (!cfg.deferLogin && !Auth.token() && !ss.get(VIEWER)) Auth.openDialog();
    },
    async openDialog() {
      ensure();
      if (vault === undefined) vault = await Auth.vault(false);
      if (dlg.open) return;
      draw();
      if (dlg.showModal) dlg.showModal(); else dlg.setAttribute("open", "");
    },
    // 토큰을 이 브라우저에서 지운다. 이 탭에서는 다시 묻지 않는다(머리말의 "주인 인증"으로 다시 연다).
    lock() {
      if (cfg.canLock && !cfg.canLock()) return false;
      Auth.forget(); ss.set(VIEWER, 1); changed("lock");
      return true;
    },
    hasVault() { return !!vault; }
  });
  window.FeedAuth = Auth;
})();
