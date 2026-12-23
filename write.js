(() => {
  const el = id => document.getElementById(id);
  const auth = window.FeedAuth;
  const repo = "lukeeee73/luke-brain";
  const status = el("status"), result = el("result"), body = el("body");
  const small = matchMedia("(max-width:1079px)");
  let busy = false, dirty = false, previous = "", selection = null;
  const notes = [];

  function panel(open) {
    el("side").classList.toggle("open", open);
    el("toggle").setAttribute("aria-expanded", String(open));
    el("toggle").textContent = open ? "닫기" : "책 정보 · 생각";
  }
  el("toggle").onclick = () => panel(!el("side").classList.contains("open"));
  function hint() {
    el("hint").textContent = el("title").value.trim()
      ? "본문은 책에서 옮긴 문장으로, 메모는 내 생각으로 저장합니다."
      : "책 이름을 비워 두면 본문을 내 글로 저장합니다.";
  }
  function changed() {
    dirty = true;
    result.hidden = true;
    status.textContent = "";
    hint();
  }
  document.querySelector(".layout").addEventListener("input", changed);
  window.onbeforeunload = event => {
    if (dirty) { event.preventDefault(); event.returnValue = ""; }
  };

  function resize() {
    body.style.height = "auto";
    body.style.height = body.scrollHeight + "px";
  }
  function paint() {
    const layer = el("highlights");
    layer.replaceChildren();
    let cursor = 0;
    for (const n of notes.sort((a,b) => a.start - b.start)) {
      n.link.textContent = n.start === n.end ? "연결이 끊긴 생각 · 문장을 선택해 다시 연결" : body.value.slice(n.start,n.end);
      if (n.start === n.end) continue;
      const mark = document.createElement("mark");
      mark.textContent = n.link.textContent;
      layer.append(body.value.slice(cursor,n.start),mark);
      cursor = n.end;
    }
    layer.append(body.value.slice(cursor));
  }
  function selected() {
    const start = body.selectionStart, end = body.selectionEnd;
    selection = body.value.slice(start,end).trim() ? {start,end} : null;
    el("annotate").hidden = !selection || busy;
  }
  for (const event of ["select","selectionchange","keyup","pointerup","focus"])
    body.addEventListener(event,selected);
  document.addEventListener("selectionchange", () => {
    if (document.activeElement === body) selected();
  });
  body.onblur = event => { el("annotate").hidden = event.relatedTarget !== el("annotate"); };
  el("annotate").onblur = () => { el("annotate").hidden = true; };
  el("annotate").onmousedown = event => event.preventDefault();
  body.oninput = () => {
    for (const note of notes) moveAnchor(note,previous,body.value);
    previous = body.value;
    paint();
    resize();
    selected();
  };
  window.addEventListener("resize",resize);
  document.fonts?.ready.then(resize);

  function addNote() {
    if (!selection || busy) return;
    const {start,end} = selection;
    el("annotate").hidden = true;
    panel(true);
    const overlap = notes.find(n => n.start < n.end && start < n.end && end > n.start);
    if (overlap) return overlap.input.focus();
    const detached = notes.find(n => n.start === n.end);
    if (detached && detached.input.value.trim() && !confirm("연결이 끊긴 생각을 이 문장에 다시 연결할까요?")) return;
    if (detached) {
      Object.assign(detached,{start,end});
      paint();
      changed();
      return detached.input.focus();
    }
    const box = document.createElement("div");
    box.className = "linked";
    const link = document.createElement("button"), input = document.createElement("textarea");
    const remove = document.createElement("button");
    input.setAttribute("aria-label","선택한 문장에 대한 생각");
    input.placeholder = "이 문장에 대한 생각";
    const note = {start,end,link,input};
    notes.push(note);
    link.onclick = () => {
      panel(false);
      body.focus();
      body.setSelectionRange(note.start,note.end);
    };
    remove.textContent = "생각 지우기";
    remove.onclick = () => {
      if (input.value && !confirm("이 생각을 지울까요?")) return;
      notes.splice(notes.indexOf(note),1);
      box.remove();
      paint();
      changed();
    };
    box.append(link,input,remove);
    el("notes").append(box);
    paint();
    input.focus();
  }
  el("annotate").onclick = addNote;
  body.onkeydown = event => {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter" && selection) {
      event.preventDefault();
      addNote();
    }
  };
  async function request(path, method = "GET", body) {
    const token = auth.token();
    if (!token) throw new Error("인증이 만료됐습니다. 다시 인증해 주세요.");
    const response = await fetch("https://api.github.com/repos/" + repo + path, {
      method, cache:"no-store", headers:{ Authorization:"Bearer " + token, "Content-Type":"application/json" },
      body:JSON.stringify(body)
    });
    if (!response.ok) {
      const message = [401,403,404].includes(response.status)
        ? "luke-brain의 Contents 읽기·쓰기 권한과 토큰을 확인해 주세요."
        : "저장하지 못했습니다. 다시 시도해 주세요.";
      throw Object.assign(new Error(message + " (" + response.status + ")"), { status:response.status });
    }
    return response.json();
  }

  async function send() {
    if (busy) return;
    panel(true);
    if (!body.value.trim()) {
      status.textContent = "본문에 글을 써 주세요.";
      body.focus();
      return;
    }
    if (!auth.token()) {
      status.textContent = "인증한 뒤 다시 보내 주세요.";
      return auth.openDialog();
    }
    const controls = document.querySelectorAll("#panel input,#panel textarea,#panel button,#panel select,#body,#mobileSend");
    busy = true;
    controls.forEach(c => c.disabled = true);
    el("annotate").hidden = result.hidden = true;
    status.textContent = "위키에 저장하는 중…";
    try {
      const today = new Date(Date.now() + 9 * 3600000).toISOString().slice(0,10);
      const entry = await pageWriting({
        body:body.value, title:el("title").value, author:el("author").value,
        location:el("location").value, thought:el("thought").value,
        published:el("published").value, origin:el("origin").value,
        notes:notes.map(n => ({start:n.start,end:n.end,text:n.input.value}))
      },today);
      const saved = await saveWriting(entry,request);
      status.textContent = saved ? "저장했습니다. 수정 후 다시 보내면 새 기록으로 남습니다." : "이미 저장한 기록입니다.";
      result.href = "https://github.com/" + repo + "/blob/HEAD/notes/" + encodeURIComponent(entry.base) + "-note.md";
      result.hidden = dirty = false;
    } catch (error) {
      status.textContent = error.message + " 입력한 글은 이 화면에 남아 있습니다.";
    } finally {
      busy = false;
      controls.forEach(c => c.disabled = false);
      if (small.matches) status.scrollIntoView({block:"center"});
    }
  }
  el("send").onclick = el("mobileSend").onclick = send;
  el("new").onclick = () => {
    if (dirty && !confirm("저장하지 않은 글을 지우고 새로 쓸까요?")) return;
    for (const field of document.querySelectorAll(".layout input,.layout textarea")) field.value = "";
    el("origin").selectedIndex = 0;
    notes.length = 0;
    previous = status.textContent = "";
    dirty = false;
    result.hidden = true;
    el("notes").replaceChildren();
    panel(false);
    paint();
    resize();
    hint();
    body.focus();
  };
  auth.init({ chip:el("chip"), deferLogin:true, onChange(why) {
    if (why === "lock" || why === "autolock") {
      dirty = false;
      location.reload();
    }
  }, canLock:() => !dirty || confirm("잠그면 작성 중인 글이 사라집니다. 잠글까요?") });
  hint();
  resize();
})();
