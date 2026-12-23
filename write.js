(() => {
  const el = id => document.getElementById(id);
  const auth = window.FeedAuth;
  const repo = "lukeeee73/luke-brain";
  const status = el("status"), result = el("result"), thought = el("thought");
  let book = true, busy = false, dirty = false;
  const drafts = { book:"", own:"" };

  function switchMode(next) {
    if (book === next) return;
    drafts[book ? "book" : "own"] = thought.value;
    book = next;
    thought.value = drafts[book ? "book" : "own"];
    thought.required = !book;
    thought.placeholder = book ? "이 문장이 왜 마음에 남았나요?" : "남기고 싶은 글을 자유롭게 쓰세요.";
    el("source").disabled = el("source").hidden = !book;
    el("heading").disabled = el("subject").hidden = el("optional").hidden = book;
    el("label").textContent = book ? "내 생각" : "본문";
    el("hint").textContent = book ? "문장과 위치는 ‘사실’에, 직접 쓴 생각은 ‘내 생각’에 따로 저장합니다."
      : "본문은 ‘내 생각’에 저장하고 ‘사실’은 비워 둡니다.";
    el("book").setAttribute("aria-pressed", String(book));
    el("own").setAttribute("aria-pressed", String(!book));
  }
  el("book").onclick = () => switchMode(true);
  el("own").onclick = () => switchMode(false);
  el("editor").oninput = () => { dirty = true; status.textContent = ""; result.hidden = true; };
  window.onbeforeunload = event => {
    if (dirty) { event.preventDefault(); event.returnValue = ""; }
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

  el("editor").onsubmit = async event => {
    event.preventDefault();
    if (busy) return;
    if (!auth.token()) {
      status.textContent = "주인 인증 후 다시 보내 주세요.";
      return auth.openDialog();
    }
    busy = el("fields").disabled = true;
    result.hidden = true;
    status.textContent = "위키에 저장하는 중…";
    try {
      const today = new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10);
      const entry = await makeWriting({
        book, title:el(book ? "title" : "heading").value, author:el("author").value,
        location:el("location").value, quote:el("quote").value, thought:thought.value,
        published:el("published").value, origin:el("origin").value
      }, today);
      const saved = await saveWriting(entry, request);
      status.textContent = saved ? "위키에 저장했습니다." : "이미 저장한 기록입니다.";
      result.href = "https://github.com/" + repo + "/blob/HEAD/notes/" + encodeURIComponent(entry.base) + "-note.md";
      result.hidden = false;
      if (book) el("quote").value = el("location").value = "";
      else el("heading").value = "";
      thought.value = "";
      dirty = Boolean(drafts[book ? "own" : "book"] || el(book ? "heading" : "quote").value || el("location").value);
    } catch (error) {
      status.textContent = error.message + " 입력한 글은 이 화면에 남아 있습니다.";
    } finally {
      busy = el("fields").disabled = false;
    }
  };
  auth.init({ chip:el("chip"), onChange(why) {
    if (why === "lock" || why === "autolock") {
      dirty = false;
      location.reload();
    }
  }, canLock:() => !dirty || confirm("잠그면 작성 중인 글이 사라집니다. 잠글까요?") });
})();
