// 집중 타이머의 상태와 기록 (영상·글 화면 watch.html, 피드 index.html, 집중 기록 focus.html이 같이 쓴다)
//
// 타이머는 0에서 시작해 목표 시간을 향해 늘어난다. 목표에 닿아도 멈추지 않고 계속 센다(넘긴 시간도 집중 기록이 된다).
// 다른 탭·앱으로 나가 있던 시간은 집중 시간에서 빼고, 나간 시점(시작 후 몇 분)과 머문 시간을 남긴다.
// 끝내면 세션 하나가 이 브라우저의 기록(localStorage "focus.sessions")에 쌓이고, focus.html이 그것으로 패턴을 그린다.
//
// 타이머 상태(localStorage "focus.timer"):
//   { v: 2, mode: "focus" | "break", startedAt: 시작 시각(ms), runFrom: 마지막으로 다시 시작한 시각(ms) | null(멈춤),
//     acc: runFrom 전까지 쌓인 집중 ms, goalMs: 목표 ms(0이면 목표 없이 재기만), goal: 이번에 얻고 싶은 것,
//     leaves: [{ at: 나간 때의 집중 ms, away: 나가 있던 ms, t: 나간 시각 }], pauses: 멈춘 횟수, reached: 목표에 닿았는지,
//     page: { kind: "video" | "article", id, title, href } }
// 세션(focus.sessions의 항목):
//   { start, end: ISO 시각, focusMs, goalMs, reached, leaves: [{ at, away }], pauses, goal, page, endedBy: "stop" | "goal" }
(function () {
  const KEY = "focus.timer", SKEY = "focus.sessions", MAX = 1000;
  const ls = {
    get(k, d) { try { const v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} },
    del(k) { try { localStorage.removeItem(k); } catch (e) {} }
  };
  const mmss = ms => { const t = Math.max(0, Math.floor(ms / 1000)), h = t / 3600 | 0, m = (t % 3600) / 60 | 0, s = t % 60;
    return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s).padStart(2, "0"); };
  const kstDay = ms => new Date(ms + 9 * 3600e3).toISOString().slice(0, 10);
  const kstHour = ms => new Date(ms + 9 * 3600e3).getUTCHours();

  // 예전 형식(남은 시간을 줄여 가던 타이머: end · left · total)도 읽는다
  function migrate(t) {
    if (!t || t.v === 2) return t;
    if (!t.total) return null;
    const left = t.end ? Math.max(0, t.end - Date.now()) : (t.left || 0), done = Math.max(0, t.total - left);
    return { v: 2, mode: t.mode === "break" ? "break" : "focus", startedAt: Date.now() - done, runFrom: t.end ? Date.now() : null, acc: done,
             goalMs: t.total, goal: t.goal || "", leaves: [], pauses: 0, reached: false, page: null };
  }
  // 바꾼 것은 한 번 저장해 둔다 (읽을 때마다 다시 바꾸면 시계가 멈춘다)
  const get = () => { const raw = ls.get(KEY, null), t = migrate(raw); if (t && raw && raw.v !== 2) ls.set(KEY, t); else if (!t && raw) ls.del(KEY); return t; };
  const save = t => { if (t) ls.set(KEY, t); };
  const clear = () => ls.del(KEY);
  const elapsed = t => !t ? 0 : Math.max(0, (t.acc || 0) + (t.runFrom ? Date.now() - t.runFrom : 0));

  function start(mode, minutes, goal, page) {
    const now = Date.now();
    const t = { v: 2, mode: mode === "break" ? "break" : "focus", startedAt: now, runFrom: now, acc: 0,
                goalMs: Math.max(0, Math.round((minutes || 0) * 60000)), goal: (goal || "").trim(),
                leaves: [], pauses: 0, reached: false, page: page || null };
    save(t);
    return t;
  }
  function togglePause(t) {
    if (!t) return t;
    if (t.runFrom) { t.acc = elapsed(t); t.runFrom = null; t.pauses = (t.pauses || 0) + 1; }
    else t.runFrom = Date.now();
    save(t);
    return t;
  }
  // 다른 탭·앱에 away ms 있다가 돌아왔다: 그 시간은 집중에서 빼고 나간 시점을 남긴다
  function addLeave(t, away) {
    const now = elapsed(t), at = Math.max(0, now - away);
    t.leaves = (t.leaves || []).concat([{ at, away, t: Date.now() - away }]);
    t.acc = (t.acc || 0) - Math.min(away, now);
    save(t);
    return t;
  }

  // ---- 기록 ----
  const sessions = () => { const s = ls.get(SKEY, []); return Array.isArray(s) ? s : []; };
  // 1분이 안 되는 집중은 남기지 않는다 (잘못 누른 것)
  function record(t, endedBy) {
    if (!t || t.mode !== "focus") return null;
    const focusMs = elapsed(t);
    if (focusMs < 60000) return null;
    const s = { start: new Date(t.startedAt).toISOString(), end: new Date().toISOString(), focusMs, goalMs: t.goalMs || 0,
                reached: !!(t.goalMs && focusMs >= t.goalMs), leaves: (t.leaves || []).filter(x => x.at <= focusMs).map(x => ({ at: x.at, away: x.away })),
                pauses: t.pauses || 0, goal: t.goal || "", page: t.page || null, endedBy: endedBy || "stop" };
    const all = sessions(); all.push(s);
    ls.set(SKEY, all.slice(-MAX));
    // 예전 피드가 읽던 하루 합계(focus.days)도 같이 맞춰 둔다
    const d = ls.get("focus.days", {}), k = kstDay(t.startedAt), x = d[k] || { min: 0, n: 0 };
    x.min += Math.round(focusMs / 60000); x.n += 1; d[k] = x;
    Object.keys(d).sort().slice(0, -400).forEach(k => delete d[k]);
    ls.set("focus.days", d);
    return s;
  }
  function removeSession(start) { ls.set(SKEY, sessions().filter(s => s.start !== start)); }

  // 세션 하나를 '끊기지 않고 이어 간 구간'들로 나눈다: 시작 → 첫 이탈 → 다음 이탈 → … → 끝
  function stretches(s) {
    const out = []; let prev = 0;
    (s.leaves || []).slice().sort((a, b) => a.at - b.at).forEach(x => { if (x.at > prev) out.push(x.at - prev); prev = Math.max(prev, x.at); });
    if (s.focusMs > prev) out.push(s.focusMs - prev);
    return out;
  }
  const mean = a => a.length ? a.reduce((x, y) => x + y, 0) / a.length : 0;
  const median = a => { if (!a.length) return 0; const b = a.slice().sort((x, y) => x - y), m = b.length >> 1; return b.length % 2 ? b[m] : (b[m - 1] + b[m]) / 2; };

  // 기간 안 세션들의 숫자와 패턴
  function stats(list) {
    const focus = list.map(s => s.focusMs), allStretch = list.flatMap(stretches);
    const leaves = list.flatMap(s => (s.leaves || []).map(x => ({ ...x, startMs: Date.parse(s.start) })));
    const firsts = list.filter(s => (s.leaves || []).length).map(s => Math.min(...s.leaves.map(x => x.at)));
    const totalMs = focus.reduce((a, b) => a + b, 0);
    const withGoal = list.filter(s => s.goalMs);
    // 언제 처음 흔들리나: 시작 후 몇 분에 나갔는지 (모든 이탈)
    const MIN_BUCKETS = [[0, 5], [5, 10], [10, 15], [15, 20], [20, 30], [30, 45], [45, Infinity]];
    // 그때까지 버틴 세션 수로 나눠 '그 구간에 있던 세션 중 몇 %가 나갔나'도 본다 (긴 세션만 뒤 구간에 닿으므로)
    const byMinute = MIN_BUCKETS.map(([a, b]) => {
      const hit = leaves.filter(x => x.at >= a * 60000 && x.at < b * 60000).length;
      const reach = list.filter(s => s.focusMs > a * 60000).length;
      return { label: b === Infinity ? a + "분~" : a + "–" + b + "분", n: hit, reach };
    });
    // 시간대: 그 시간대에 한 집중 분과, 집중 30분마다 몇 번 나갔나
    const BLOCKS = [["새벽", 0, 6], ["오전", 6, 12], ["오후", 12, 18], ["저녁", 18, 24]];
    const byBlock = BLOCKS.map(([label, a, b]) => {
      const ss = list.filter(s => { const h = kstHour(Date.parse(s.start)); return h >= a && h < b; });
      const ms = ss.reduce((x, s) => x + s.focusMs, 0), n = ss.reduce((x, s) => x + (s.leaves || []).length, 0);
      return { label, range: a + "–" + b + "시", ms, n, sessions: ss.length, per30: ms ? n / (ms / 1800000) : 0, stretch: mean(ss.flatMap(stretches)) };
    });
    const AWAY = [["30초 안", 0, 30e3], ["30초–2분", 30e3, 120e3], ["2–10분", 120e3, 600e3], ["10분 넘게", 600e3, Infinity]];
    const byAway = AWAY.map(([label, a, b]) => ({ label, n: leaves.filter(x => x.away >= a && x.away < b).length }));
    return {
      n: list.length, totalMs, avgMs: mean(focus), medianMs: median(focus), longestMs: focus.length ? Math.max(...focus) : 0,
      stretchAvg: mean(allStretch), stretchMedian: median(allStretch), stretchLongest: allStretch.length ? Math.max(...allStretch) : 0,
      firstLeaveMedian: median(firsts), clean: list.filter(s => !(s.leaves || []).length).length,
      leaves: leaves.length, awayAvg: mean(leaves.map(x => x.away)), awayTotal: leaves.reduce((a, x) => a + x.away, 0),
      per30: totalMs ? leaves.length / (totalMs / 1800000) : 0,
      goalSet: withGoal.length, goalHit: withGoal.filter(s => s.reached).length,
      byMinute, byBlock, byAway
    };
  }
  // 하루 합계: 세션 기록이 있으면 그것을, 그 전 날짜는 예전 하루 합계(focus.days)를 쓴다
  function daily() {
    const out = {};
    Object.entries(ls.get("focus.days", {})).forEach(([k, x]) => { out[k] = { ms: (x.min || 0) * 60000, n: x.n || 0, legacy: true }; });
    const seen = new Set();
    sessions().forEach(s => {
      const k = kstDay(Date.parse(s.start));
      if (!seen.has(k)) { seen.add(k); out[k] = { ms: 0, n: 0, leaves: 0 }; }
      out[k].ms += s.focusMs; out[k].n += 1; out[k].leaves = (out[k].leaves || 0) + (s.leaves || []).length;
    });
    return out;
  }
  // 오늘 집중한 시간과 며칠 연속인지
  function today() {
    const d = daily(), day = i => kstDay(Date.now() - i * 864e5);
    let i = d[day(0)] ? 0 : 1, streak = 0;
    while (d[day(i)] && d[day(i)].ms > 0) { streak++; i++; }
    const x = d[day(0)] || { ms: 0, n: 0 };
    return { ms: x.ms, n: x.n, streak };
  }

  // 타이머가 도는 동안, 이 사이트의 어느 페이지(피드·집중 기록·영상·글)든 화면에 보이면 '여기 있음'을 남긴다.
  // 영상 화면은 숨겨졌다 돌아올 때 이것을 보고, 그사이 우리 다른 페이지에 있었으면 '딴 데'로 세지 않는다.
  setInterval(() => { if (!document.hidden && ls.get(KEY, null)) ls.set("focus.alive", Date.now()); }, 1000);

  window.Focus = { KEY, SKEY, get, save, clear, elapsed, start, togglePause, addLeave, record, removeSession, sessions, stats, stretches, daily, today, mmss, kstDay, kstHour, mean, median };
})();
