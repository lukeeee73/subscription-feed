(() => {
  const el = id => document.getElementById(id);
  const auth = window.FeedAuth;
  const repo = "lukeeee73/luke-brain";
  const status = el("status"), result = el("result"), body = el("body");
  const small = matchMedia("(max-width:1079px)");
  let busy = false, dirty = false, previous = "", selection = null;
  const notes = [];

  const platform = el("platform"), url = el("url"), photos = [];
  const isSocial = () => Boolean(platform.value);
  const filePicker = el("files"), feedback = el("feedback");
  function sourceMode() {
    const social = isSocial();
    el("bookInfo").hidden = el("location").hidden = social;
    el("postInfo").hidden = !social;
    el("detailsLabel").textContent = social ? "게시일 · 출처" : "쪽수 · 발행일 · 출처";
    el("dateLabel").textContent = social ? "게시일" : "발행일";
    body.placeholder = social ? platform.selectedOptions[0].text + " 글을 붙여넣으세요. 사진도 붙여넣을 수 있어요." : "여기에 바로 쓰세요.";
    el("toggle").textContent = el("side").classList.contains("open") ? "닫기" : "출처 · 생각";
    hint();
  }
  platform.onchange = () => {
    sourceMode();
    if (isSocial() && !small.matches) panel(true);
    changed();
  };
  url.oninput = () => {
    const link = socialLink(url.value);
    if (link) {
      platform.value = link.platform;
      sourceMode();
    }
    el("handle").placeholder = link?.author || "작성자 또는 @계정";
  };
  let loading = false;
  const queue = [];
  const limit = 25 * 1024 * 1024;
  function renderPhotos() {
    const gallery = el("gallery");
    gallery.replaceChildren();
    photos.forEach((photo,i) => {
      const item = document.createElement("div");
      const img = document.createElement("img");
      img.src = photo.preview;
      img.alt = "첨부 사진 " + (i+1);
      const remove = document.createElement("button");
      remove.textContent = "사진 " + (i+1) + " 삭제";
      remove.onclick = () => {
        if (busy || loading) return;
        URL.revokeObjectURL(photo.preview);
        photos.splice(i,1);
        renderPhotos();
        changed();
        feedback.textContent = "";
      };
      item.append(img,remove);
      gallery.append(item);
    });
    el("add").textContent = "＋ 사진" + (photos.length ? " " + photos.length : "");
  }
  async function attach(files, warning = "") {
    if (busy) return;
    queue.push({files,warning});
    if (loading) return;
    loading = true;
    feedback.textContent = "사진 확인 중…";
    const messages = new Set();
    try {
      while (queue.length) {
        const batch = queue.shift();
        if (batch.warning) messages.add(batch.warning);
        for (const file of batch.files) {
          if (photos.reduce((size,p) => size + p.bytes.length,0) + file.size > limit) {
            messages.add("사진은 합계 25MB까지 추가할 수 있어요.");
            continue;
          }
          let preview;
          try {
            const photo = await picture(file);
            if (photos.some(p => p.checksum === photo.checksum)) {
              messages.add("이미 추가한 사진은 한 번만 넣었어요.");
              continue;
            }
            preview = URL.createObjectURL(file);
            const img = new Image();
            img.src = preview;
            await img.decode();
            photos.push({...photo,preview});
            changed();
          } catch (e) {
            if (preview) URL.revokeObjectURL(preview);
            messages.add("읽을 수 없는 사진입니다. PNG, JPG, GIF, WebP로 추가해 주세요.");
          }
        }
      }
    } finally {
      loading = false;
      renderPhotos();
      feedback.textContent = [...messages].join(" ");
    }
  }
  el("add").onclick = () => { if (!busy && !loading) filePicker.click(); };
  filePicker.onchange = () => {
    const files = Array.from(filePicker.files);
    filePicker.value = "";
    attach(files);
  };
  body.ondragover = e => { if (e.dataTransfer.types.includes("Files")) e.preventDefault(); };
  body.ondrop = e => {
    if (!e.dataTransfer.files.length) return;
    e.preventDefault();
    attach([...e.dataTransfer.files]);
  };
  document.addEventListener("paste", e => {
    if (busy || e.defaultPrevented || !e.target.closest?.(".layout") || !e.clipboardData) return;
    const clip = e.clipboardData;
    const files = Array.from(clip.files);
    const inBody = e.target === body;
    let text = clip.getData("text/plain");
    let warning = "";
    // template의 내용은 페이지에 넣지 않는다. 외부 이미지 URL을 호출하지 않는다.
    const html = inBody && clip.getData("text/html");
    if (html) {
      const template = document.createElement("template");
      template.innerHTML = html;
      const fragment = template.content;
      if (!text) {
        fragment.querySelectorAll("script,style").forEach(n => n.remove());
        fragment.querySelectorAll("br,p,div,li").forEach(n => n.after("\n"));
        text = fragment.textContent.trim();
      }
      for (const img of fragment.querySelectorAll("img")) {
        const src = img.getAttribute("src") || "";
        const data = src.match(/^data:(image\/(?:png|jpeg|gif|webp));base64,(.+)$/is);
        if (!data || data[2].length > limit * 1.4) {
          warning = "빠진 사진이 있다면 캡처를 붙여넣거나 ＋ 사진으로 추가하세요.";
          continue;
        }
        try {
          files.push(new Blob([Uint8Array.from(atob(data[2]),c => c.charCodeAt(0))],{type:data[1].toLowerCase()}));
        } catch { warning = "사진을 다시 붙여넣어 주세요."; }
      }
    }
    if (inBody) {
      const link = socialLink(text);
      if (link && !url.value && (isSocial() || (!body.value.trim() && !el("title").value)) && !/\s/.test(text.trim())) {
        url.value = link.url;
        url.oninput();
        changed();
        if (!small.matches) panel(true);
        text = "";
        e.preventDefault();
      }
      if (warning) feedback.textContent = warning;
      if (files.length || (text && !clip.getData("text/plain"))) {
        e.preventDefault();
        if (text) {
          body.setRangeText(text,body.selectionStart,body.selectionEnd,"end");
          body.dispatchEvent(new Event("input",{bubbles:true}));
        }
      }
    } else if (!text && files.length) e.preventDefault();
    if (!files.length) return;
    attach(files,warning);
  });

  function panel(open) {
    el("side").classList.toggle("open", open);
    el("toggle").setAttribute("aria-expanded", String(open));
    el("toggle").textContent = open ? "닫기" : "출처 · 생각";
  }
  el("toggle").onclick = () => panel(!el("side").classList.contains("open"));
  function hint() {
    el("hint").textContent = isSocial() ? "게시물과 사진은 사실에, 직접 쓴 메모는 내 생각에 저장합니다." : el("title").value.trim()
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
    if (loading) { status.textContent = "사진 확인이 끝나면 다시 보내 주세요."; return; }
    if (!body.value.trim() && !(isSocial() && photos.length)) {
      status.textContent = "본문에 글을 써 주세요.";
      body.focus();
      return;
    }
    if (!auth.token()) {
      status.textContent = "인증한 뒤 다시 보내 주세요.";
      return auth.openDialog();
    }
    const controls = document.querySelectorAll("#panel input,#panel textarea,#panel button,#panel select,#body,#mobileSend,#add,#platform,#gallery button");
    busy = true;
    controls.forEach(c => c.disabled = true);
    el("annotate").hidden = result.hidden = true;
    status.textContent = "위키에 저장하는 중…";
    try {
      const today = new Date(Date.now() + 9 * 3600000).toISOString().slice(0,10);
      const entry = await pageWriting({
        body:body.value, title:isSocial() ? "" : el("title").value,
        author:el(isSocial() ? "handle" : "author").value,
        platform:platform.value, url:url.value, photos,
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
    if (loading || busy) return;
    if (dirty && !confirm("저장하지 않은 글을 지우고 새로 쓸까요?")) return;
    for (const field of document.querySelectorAll(".layout input,.layout textarea")) field.value = "";
    el("origin").selectedIndex = 0;
    platform.value = "";
    url.oninput();
    sourceMode();
    photos.forEach(p => URL.revokeObjectURL(p.preview));
    photos.length = 0;
    renderPhotos();
    feedback.textContent = "";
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
