// 주인 토큰 관리 (피드 index.html과 상세 watch.html이 같이 쓴다)
//
// 토큰을 두는 곳은 두 가지다.
//   1. 이 기기에 기억: localStorage "feed.ghToken". 내 폰·노트북용. 지우기 전까지 남는다.
//   2. 이 탭에서만: sessionStorage "feed.ghToken.s". 사지방 같은 공용 PC용. 탭을 닫거나
//      정한 시간 동안 아무것도 안 하면 사라진다.
//
// 잠긴 토큰(vault.json): 토큰을 내가 정한 암호로 암호화해 저장소에 올려 둔다.
// 공용 PC에서는 긴 토큰 대신 암호만 치면 브라우저 안에서 풀려서 "이 탭에서만"으로 들어간다.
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
      if (where === "session") { ss.set(SES, { t: tok, last: Date.now() }); }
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
      addEventListener("storage", e => { if (e.key === DEV && !e.newValue && Auth.mode() === "") onLock(); });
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
  window.FeedAuth = Auth;
})();
