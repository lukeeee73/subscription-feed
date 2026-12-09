// 화면 밝기: 자동(기기 설정을 따름) · 어둡게 · 밝게. 고른 값은 이 기기에 남는다 (localStorage "screen.theme").
// <head>에서 바로 읽어 <html data-theme>를 정한다: 흰 화면이 한 번 번쩍였다가 어두워지지 않게.
// 왜 '자동'이 기본인가: 눈이 피로한 큰 원인은 화면과 주변의 밝기 차이다. 밤에 어두운 방에서 흰 화면은 눈부시고,
// 낮의 밝은 곳에서는 검은 글씨에 흰 바탕이 더 또렷이 읽힌다. 기기는 해가 지면 어두운 모드로 바꿔 주므로 그것을 따른다.
(function () {
  const KEY = "screen.theme", MODES = ["auto", "dark", "light"];
  const LABEL = { auto: "자동 (기기 설정을 따름)", dark: "어둡게", light: "밝게" };
  const BAR = { dark: "#0d0d0d", light: "#0a0a0a" }; // 폰 위쪽 상태 막대 색: 레일 색과 같게
  const mq = window.matchMedia ? matchMedia("(prefers-color-scheme: dark)") : null;
  const root = document.documentElement;
  let mode = "auto";
  try { const v = JSON.parse(localStorage.getItem(KEY) || '"auto"'); if (MODES.includes(v)) mode = v; } catch (e) {}

  const resolved = () => mode === "auto" ? (mq && mq.matches ? "dark" : "light") : mode;
  function meta(name, content) {
    let m = document.querySelector('meta[name="' + name + '"]');
    if (!m) { m = document.createElement("meta"); m.name = name; document.head.append(m); }
    m.content = content;
  }
  // 아이콘: 자동은 반쯤 찬 원, 어둡게는 달, 밝게는 해
  const ICON = {
    auto: '<circle cx="12" cy="12" r="8"/><path d="M12 4a8 8 0 0 1 0 16z" fill="currentColor" stroke="none"/>',
    dark: '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>',
    light: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2.5M12 19.5V22M2 12h2.5M19.5 12H22M4.9 4.9l1.8 1.8M17.3 17.3l1.8 1.8M4.9 19.1l1.8-1.8M17.3 6.7l1.8-1.8"/>'
  };
  function drawButtons() {
    document.querySelectorAll("[data-theme-btn]").forEach(b => {
      const next = MODES[(MODES.indexOf(mode) + 1) % MODES.length];
      b.innerHTML = '<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="square">' + ICON[mode] + "</svg>";
      b.title = "화면: " + LABEL[mode] + " — 누르면 " + LABEL[next].split(" ")[0];
      b.setAttribute("aria-label", "화면 밝기 " + LABEL[mode] + ", 누르면 " + LABEL[next].split(" ")[0]);
    });
  }
  function apply() {
    const t = resolved();
    root.dataset.theme = t;
    meta("color-scheme", t);
    meta("theme-color", BAR[t]);
    drawButtons();
  }
  function set(m) {
    if (!MODES.includes(m)) return;
    mode = m;
    try { localStorage.setItem(KEY, JSON.stringify(m)); } catch (e) {}
    apply();
  }
  apply();
  if (mq) (mq.addEventListener ? mq.addEventListener("change", () => mode === "auto" && apply()) : mq.addListener(() => mode === "auto" && apply()));
  // 다른 탭(피드 ↔ 영상 화면)에서 바꾸면 여기도 따라 바꾼다
  addEventListener("storage", e => { if (e.key === KEY) { try { const v = JSON.parse(e.newValue || '"auto"'); if (MODES.includes(v)) { mode = v; apply(); } } catch (x) {} } });
  document.addEventListener("click", e => {
    const b = e.target.closest && e.target.closest("[data-theme-btn]");
    if (b) set(MODES[(MODES.indexOf(mode) + 1) % MODES.length]);
  });
  document.addEventListener("DOMContentLoaded", drawButtons);
  window.FeedTheme = { get: () => mode, resolved, set };
})();
