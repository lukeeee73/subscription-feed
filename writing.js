// 직접 쓰기에서 입력한 한 건이 원본 하나다. 책 전체를 보관한 것으로 표시하지 않는다.
async function digest(text) {
  const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(bytes), b => b.toString(16).padStart(2, "0")).join("");
}

// 편집 전후 공통 부분을 제외하고 변경된 구간만큼 연결 위치를 이동한다.
function moveAnchor(note, before, after) {
  let left = 0, right = before.length, end = after.length;
  while (left < right && left < end && before[left] === after[left]) left++;
  while (right > left && end > left && before[right-1] === after[end-1]) { right--; end--; }
  if (note.start === note.end || note.end <= left) return;
  if (note.start >= right) {
    note.start += end - right;
    note.end += end - right;
  } else if (left <= note.start && right >= note.end && (left < note.start || right > note.end)) {
    note.start = note.end = left;
  } else {
    note.start = Math.min(note.start,left);
    note.end = Math.max(end,note.end + end - right);
  }
}

async function pageWriting({body,title,author,location,published,origin,thought,notes}, today) {
  if (!body.trim()) throw new Error("본문에 글을 써 주세요.");
  const book = Boolean(title.trim());
  if (!book && (author.trim() || location.trim() || published || origin === "secondary"))
    throw new Error("책 정보를 함께 보내려면 책 이름을 적어 주세요.");
  const comments = notes.filter(n => n.text.trim()).map((n,i) => {
    const selected = body.slice(n.start,n.end);
    if (!selected.trim()) throw new Error("연결이 끊긴 생각이 있어요. 문장을 다시 선택해 연결하거나 메모를 지워 주세요.");
    const line = body.slice(0,n.start).split("\n").length;
    return "### 문장 " + (i+1) + " · 본문 " + line + "행\n\n" +
      (book ? "" : selected.split("\n").map(line => "> " + line).join("\n") + "\n\n") + n.text;
  });
  return makeWriting({
    book, title:book ? title : Array.from(body.trim().split("\n")[0]).slice(0,50).join(""),
    author, published, origin, location:location.trim() || "직접 옮긴 발췌문 원본 6행부터",
    quote:body, thought:[...(book ? [] : [body]),thought,...comments].filter(s => s.trim()).join("\n\n"),
    comments:notes.filter(n => n.text.trim()), original:body
  },today);
}

async function makeWriting({ book, title, author, published, origin, location, quote, thought, comments = [], original }, today) {
  title = title.trim();
  if (!title || (book ? !location.trim() || !quote.trim() : !thought.trim()))
    throw new Error("빈칸을 채워 주세요. 공백만 있는 글은 보낼 수 없습니다.");
  if (!book) {
    author = "Luke";
    published = location = quote = "";
    origin = "primary";
  }
  if (published && (!/^\d{4}-\d\d-\d\d$/.test(published) || published > today))
    throw new Error("발행일을 확인해 주세요.");
  if (!thought.trim()) thought = "";
  const date = published || today;
  const kind = book ? "book" : "writing";
  const id = await digest(JSON.stringify([kind, title, author, published, origin, location, quote, thought, ...comments, ...(!book && original && original !== thought ? [original] : [])]));
  const slug = Array.from(title.normalize("NFC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-"))
    .slice(0, 36).join("").replace(/^-|-$/g, "") || kind;
  const base = date + "-" + slug + "-" + id.slice(0, 16);
  const rawName = kind + "/" + base + ".txt";
  const raw = book ? [title, author, published, location, "", quote].join("\n") : (original ?? thought);
  const source = [
    "---", "title: " + JSON.stringify(title), "kind: " + kind, "author: " + JSON.stringify(author),
    'url: ""', "published: " + JSON.stringify(published), "collected: " + today, "origin: " + origin,
    "raw: raw/" + rawName, "tags: []", "---", "", "# " + title, "",
    book ? "직접 옮긴 발췌문 · " + location : "Luke가 직접 작성한 글", "",
    "- 원본: [보기](../raw/" + rawName + ")", "- 분석 노트: [[" + base + "-note]]", ""
  ].join("\n");
  const excerpts = comments.map((n,i) =>
    "### 문장 " + (i+1) + " · 본문 " + quote.slice(0,n.start).split("\n").length + "행\n\n" +
    quote.slice(n.start,n.end).split("\n").map(line => "> " + line).join("\n"));
  const facts = book ? [location,quote.split("\n").map(line => "> " + line).join("\n"),...excerpts].join("\n\n") : "";
  // 본문에 입력한 2단계 제목이 노트의 구역을 나누지 않게 한다.
  const note = [
    "---", 'source: "[[' + base + ']]"', "date: " + date, "written: " + today,
    'expires: ""', 'intake: ""', "about: []", "---", "", "# " + title, "",
    "## 사실", "", facts, "", "## 내 생각", "", thought.replace(/^## /gm, "### "), ""
  ].join("\n");
  return {
    base, rawName, checksum: await digest(raw),
    files: [
      { path: "raw/" + rawName, content: raw },
      { path: "sources/" + base + ".md", content: source },
      { path: "notes/" + base + "-note.md", content: note }
    ]
  };
}

async function saveWriting(entry, request) {
  const { default_branch } = await request("");
  const ref = "/heads/" + default_branch.split("/").map(encodeURIComponent).join("/");
  const { files, rawName, checksum, base } = entry;
  for (let attempt = 0; attempt < 3; attempt++) {
    const head = (await request("/git/ref" + ref)).object.sha;
    const snapshot = await request("/git/trees/" + head + "?recursive=1");
    if (snapshot.truncated) throw new Error("저장소의 파일 목록을 모두 확인할 수 없습니다.");
    const paths = new Map(snapshot.tree.map(item => [item.path, item.sha]));
    const stems = new Set();
    for (const path of paths.keys()) {
      if (/^(notes|sources|judgments|wiki)\/.*\.md$/.test(path))
        stems.add(path.split("/").pop().slice(0, -3));
    }
    if (!paths.has("raw.sha256")) throw new Error("원본 목록을 찾지 못했습니다.");
    const blob = await request("/git/blobs/" + paths.get("raw.sha256"));
    const manifest = new TextDecoder("utf-8", { fatal:true }).decode(Uint8Array.from(atob(blob.content), c => c.charCodeAt(0)));
    const line = checksum + "  " + rawName;
    if (files.every(f => paths.has(f.path)) && manifest.split("\n").includes(line)) return false;
    if (files.some(f => paths.has(f.path)) || manifest.includes(rawName) || stems.has(base) || stems.has(base + "-note"))
      throw new Error("기존 기록과 이름이 겹칩니다. 제목을 바꿔 주세요.");
    stems.add(base);
    stems.add(base + "-note");
    for (const file of files.slice(1)) {
      for (const match of file.content.matchAll(/\[\[([^\]|#]*)(?:[#|][^\]]*)?\]\]/g)) {
        const target = match[1].trim().split("/").pop();
        if (target && !stems.has(target)) throw new Error("연결할 문서를 찾지 못했습니다. " + match[0]);
      }
    }
    const content = manifest + (manifest && !manifest.endsWith("\n") ? "\n" : "") + line + "\n";
    const tree = await request("/git/trees", "POST", {
      base_tree: snapshot.sha,
      tree: [...files, { path:"raw.sha256", content }].map(f => ({ ...f, type:"blob", mode:"100644" }))
    });
    const commit = await request("/git/commits", "POST", {
      message:"직접 작성 · " + base, parents:[head], tree:tree.sha
    });
    try {
      await request("/git/refs" + ref, "PATCH", { sha:commit.sha, force:false });
      return true;
    } catch (error) {
      if (![409, 422].includes(error.status)) throw error;
    }
  }
  throw new Error("다른 변경과 겹쳤습니다. 잠시 후 다시 보내 주세요.");
}

if (typeof module !== "undefined") module.exports = { makeWriting, saveWriting, moveAnchor, pageWriting };
