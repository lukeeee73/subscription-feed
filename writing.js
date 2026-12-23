// 직접 쓰기에서 입력한 한 건이 원본 하나다. 책 전체를 보관한 것으로 표시하지 않는다.
async function digest(text) {
  const bytes = await crypto.subtle.digest("SHA-256", typeof text === "string" ? new TextEncoder().encode(text) : text);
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

function socialLink(value) {
  if (!value.trim()) return null;
  let url;
  try { url = new URL(value.trim()); } catch { return null; }
  if (url.protocol !== "https:" || url.username || url.password || url.port) return null;
  const host = url.hostname.replace(/^(www|mobile|m)\./, "");
  const x = ["x.com","twitter.com"].includes(host);
  if (!x && !["threads.net","threads.com"].includes(host)) return null;
  const match = url.pathname.match(x
    ? /^\/(?:([a-z0-9_]+)|i\/web)\/status\/(\d+)(?:\/|$)/i
    : /^\/(?:@([a-z0-9_.]+)\/post|t)\/([a-z0-9_-]+)(?:\/|$)/i);
  if (!match) return null;
  return { platform:x ? "x" : "threads", url:url.origin + match[0].replace(/\/$/,""),
    author:match[1] && match[1] !== "i" ? "@" + match[1] : "" };
}

const platformNames = { x:"X", threads:"Threads" };
const imageTypes = { "image/png":"png", "image/jpeg":"jpg", "image/webp":"webp", "image/gif":"gif" };

async function picture(file) {
  const ext = imageTypes[file.type];
  if (!ext) throw new Error("PNG, JPG, WebP, GIF 사진을 선택해 주세요.");
  const bytes = new Uint8Array(await file.arrayBuffer());
  const header = String.fromCharCode(...bytes.subarray(0,12));
  const valid = { png:header.startsWith("\x89PNG\r\n\x1a\n"), jpg:header.startsWith("\xff\xd8\xff"),
    gif:/^GIF8[79]a/.test(header), webp:header.startsWith("RIFF") && header.slice(8) === "WEBP" };
  if (!valid[ext]) throw new Error("사진 형식을 확인해 주세요.");
  return { bytes, ext, checksum:await digest(bytes) };
}

function encodeImage(bytes) {
  let binary = "";
  for (let i = 0; i < bytes.length; i += 16384)
    binary += String.fromCharCode(...bytes.subarray(i,i+16384));
  return btoa(binary);
}

async function pageWriting({body,title,author,location,published,origin,thought,notes,
  platform = "", url = "", photos = []}, today) {
  const social = platform === "x" || platform === "threads";
  if (!body.trim() && !(social && photos.length)) throw new Error("본문에 글을 써 주세요.");
  const book = !social && Boolean(title.trim());
  const external = book || social;
  if (social) {
    const link = socialLink(url);
    if (url.trim() && link?.platform !== platform)
      throw new Error(platformNames[platform] + " 게시물 주소를 확인하거나 주소 칸을 비워 주세요.");
    url = link?.url || "";
    author = author.trim() || link?.author || "";
    title = title.trim() || [platformNames[platform], author, Array.from(body.trim().split("\n")[0]).slice(0,48).join("") || "사진"].filter(Boolean).join(" · ");
    location = url || (body.trim() ? "붙여넣은 게시물 원본 6행부터" : "첨부 사진");
  }
  if (!external && (author.trim() || location.trim() || published || origin === "secondary"))
    throw new Error("책 정보를 함께 보내려면 책 이름을 적어 주세요.");
  const comments = notes.filter(n => n.text.trim()).map((n,i) => {
    const selected = body.slice(n.start,n.end);
    if (!selected.trim()) throw new Error("연결이 끊긴 생각이 있어요. 문장을 다시 선택해 연결하거나 메모를 지워 주세요.");
    const line = body.slice(0,n.start).split("\n").length;
    return "### 문장 " + (i+1) + " · 본문 " + line + "행\n\n" +
      (external ? "" : selected.split("\n").map(line => "> " + line).join("\n") + "\n\n") + n.text;
  });
  return makeWriting({
    book, platform, url, photos, title:external ? title : Array.from(body.trim().split("\n")[0]).slice(0,50).join(""),
    author, published, origin, location:location.trim() || "직접 옮긴 발췌문 원본 6행부터",
    quote:body, thought:[...(external ? [] : [body]),thought,...comments].filter(s => s.trim()).join("\n\n"),
    comments:notes.filter(n => n.text.trim()), original:body
  },today);
}

async function makeWriting({ book, title, author, published, origin, location, quote, thought, comments = [], original,
  platform = "", url = "", photos = [] }, today) {
  const social = platform === "x" || platform === "threads";
  const external = book || social;
  title = title.trim();
  if (!title || (external ? !location.trim() || (!quote.trim() && !photos.length) : !thought.trim()))
    throw new Error("빈칸을 채워 주세요. 공백만 있는 글은 보낼 수 없습니다.");
  if (!external) {
    author = "Luke";
    published = location = quote = "";
    origin = "primary";
  }
  if (published && (!/^\d{4}-\d\d-\d\d$/.test(published) || published > today))
    throw new Error("발행일을 확인해 주세요.");
  if (!thought.trim()) thought = "";
  const date = published || today;
  const kind = social ? platform : book ? "book" : "writing";
  const id = await digest(JSON.stringify([kind, title, author, published, origin, location, quote, thought, ...comments, ...photos.map(p => p.checksum), ...(!external && original && original !== thought ? [original] : [])]));
  const slug = Array.from(title.normalize("NFC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-"))
    .slice(0, 36).join("").replace(/^-|-$/g, "") || kind;
  const base = date + "-" + slug + "-" + id.slice(0, 16);
  const rawName = kind + "/" + base + ".txt";
  const raw = external ? [title, author, published, location, "", quote].join("\n") : (original ?? thought);
  const images = photos.map((p,i) => ({ ...p, name:kind + "/" + base + "-" + (i+1) + "." + p.ext }));
  const links = images.map((p,i) => "![사진 " + (i+1) + "](../raw/" + p.name + ")");
  const source = [
    "---", "title: " + JSON.stringify(title), "kind: " + kind, "author: " + JSON.stringify(author),
    "url: " + JSON.stringify(social ? url : ""), "published: " + JSON.stringify(published), "collected: " + today, "origin: " + origin,
    "raw: raw/" + rawName, "tags: []", "---", "", "# " + title, "",
    social ? platformNames[platform] + " 게시물 · " + location : book ? "직접 옮긴 발췌문 · " + location : "Luke가 직접 작성한 글", "",
    ...links, "- 원본: [보기](../raw/" + rawName + ")", "- 분석 노트: [[" + base + "-note]]", ""
  ].join("\n");
  const excerpts = comments.map((n,i) =>
    "### 문장 " + (i+1) + " · 본문 " + quote.slice(0,n.start).split("\n").length + "행\n\n" +
    quote.slice(n.start,n.end).split("\n").map(line => "> " + line).join("\n"));
  const facts = external ? [location, quote && quote.split("\n").map(line => "> " + line).join("\n"), ...excerpts, ...links].filter(Boolean).join("\n\n") : links.join("\n\n");
  // 본문에 입력한 2단계 제목이 노트의 구역을 나누지 않게 한다.
  const note = [
    "---", 'source: "[[' + base + ']]"', "date: " + date, "written: " + today,
    'expires: ""', 'intake: ""', "about: []", "---", "", "# " + title, "",
    "## 사실", "", facts, "", "## 내 생각", "", thought.replace(/^## /gm, "### "), ""
  ].join("\n");
  return {
    base, rawName, images, checksum: await digest(raw),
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
  const images = entry.images || [];
  const binaries = [];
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
    const originals = [{name:rawName,checksum}, ...images];
    const lines = originals.map(p => p.checksum + "  " + p.name);
    const allPaths = [...files.map(f => f.path), ...images.map(p => "raw/" + p.name)];
    const checks = new Set(manifest.split("\n"));
    if (allPaths.every(path => paths.has(path)) && lines.every(line => checks.has(line))) return false;
    if (allPaths.some(path => paths.has(path)) || originals.some(p => manifest.includes(p.name)) || stems.has(base) || stems.has(base + "-note"))
      throw new Error("기존 기록과 이름이 겹칩니다. 제목을 바꿔 주세요.");
    stems.add(base);
    stems.add(base + "-note");
    for (const file of files.slice(1)) {
      for (const match of file.content.matchAll(/\[\[([^\]|#]*)(?:[#|][^\]]*)?\]\]/g)) {
        const target = match[1].trim().split("/").pop();
        if (target && !stems.has(target)) throw new Error("연결할 문서를 찾지 못했습니다. " + match[0]);
      }
    }
    // 사진은 별도 Git blob으로 올리고 원본과 노트를 한 번에 연결한다. 재시도 시 blob을 재사용한다.
    if (!binaries.length) {
      for (const image of images) {
        const blob = await request("/git/blobs", "POST", { encoding:"base64", content:encodeImage(image.bytes) });
        if (!blob.sha) throw new Error("사진을 저장하지 못했습니다.");
        binaries.push({ path:"raw/" + image.name, sha:blob.sha });
      }
    }
    const content = manifest + (manifest && !manifest.endsWith("\n") ? "\n" : "") + lines.join("\n") + "\n";
    const tree = await request("/git/trees", "POST", {
      base_tree: snapshot.sha,
      tree: [...files, ...binaries, { path:"raw.sha256", content }].map(f => ({ ...f, type:"blob", mode:"100644" }))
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

if (typeof module !== "undefined") module.exports = { makeWriting, saveWriting, moveAnchor, pageWriting, socialLink, picture };
