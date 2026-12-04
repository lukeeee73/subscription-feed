# 롱폼 구독 피드

구독 채널의 새 **롱폼 영상만** 올라온 순서대로 모아 보는 개인 피드입니다. 쇼츠와 추천 알고리즘이 없습니다.

**페이지:** https://lukeeee73.github.io/subscription-feed/

## 작동 방식

```mermaid
flowchart TB
  A["1 GitHub Actions<br/>매일 06:17 · 18:17 KST"] --> B["2 채널별 RSS 2종 받기<br/>전체 업로드 + 롱폼 전용 UULF"]
  B -->|"롱폼만 남기고<br/>쇼츠 수 계산"| C["3 build_feed.py<br/>template.html에 데이터 삽입"]
  C -->|"index.html 커밋"| D["4 GitHub Pages가 index.html 공개"]
  D -->|"브라우저에서 열기"| E["5 페이지 안 유튜브 임베드 재생<br/>봤음 표시는 브라우저에만 저장"]
```

## 처음 설정

레포 Settings → Pages → Source: **Deploy from a branch**, Branch: **main / (root)**. 봇이 `index.html`을 커밋할 때마다 Pages가 자동으로 다시 공개합니다. 이미 저장된 설정과 같으면 Save 버튼은 회색으로 보입니다.

## 한국어 대본과 메모

자막은 **누른 영상만** 만듭니다. 피드에서 내용이 궁금한 영상(팟캐스트 등)에 **자막 생성**을 누르면 만들어지고, 끝나면 **대본·메모 보기**로 `watch.html?v=영상ID`가 열립니다. 화면이 중요한 영상은 그냥 재생하면 됩니다. 주제별 한국어 전문(재생 중인 문장은 굵게), 오른쪽의 접을 수 있는 노트 패널, 집중 타이머가 있습니다.

```mermaid
sequenceDiagram
  autonumber
  actor L as 나 (브라우저)
  participant P as watch.html
  participant A as GitHub Actions<br/>transcript.yml
  participant Y as 유튜브 자막
  participant C as Claude API
  participant W as luke-brain
  L->>P: 자막 생성 클릭 (피드 또는 상세 페이지)
  P->>A: workflow_dispatch (video_id)
  A->>Y: 3-A 유튜브 자막 받기 시도
  Note over A,Y: 유튜브가 GitHub 서버를 막으면<br/>3-B Gemini가 영상 URL을 직접 읽고 20분씩 받아쓰기
  A->>C: 전체 자막 → 화자와 주제 경계
  A->>C: 주제별 한국어 전문 (군말만 제거, 요약 없음)
  A->>P: transcripts/ID.json 커밋
  L->>P: 대본 문장을 드래그 → "이 대목으로 새 노트" (여러 장 가능)
  L->>P: 노트마다 제목·내 생각 작성 → 저장
  P->>P: notes/ID.json 커밋 (공개)
  L->>W: 위키로 → 커밋 하나: raw/youtube 전문 + sources 원문 카드 + notes 인사이트 노트
```

- 읽는 순서: 1번에서 시작해 위에서 아래로.
- 대본(`transcripts/`)과 메모(`notes/`)는 이 공개 레포에 저장되어 누구나 볼 수 있습니다. 토큰이 없는 방문자에게는 메모가 읽기 전용으로 보입니다.
- 한 영상에서 인사이트마다 노트를 따로 만듭니다. 노트는 대본의 한 대목(문장 범위)에 걸려 있고, 그 대목은 대본에서 노랗게 표시됩니다. 대목을 클릭하면 노트가, 노트의 인용을 클릭하면 영상 그 시점이 열립니다. **대목 바꾸기**로 다른 문장을 다시 지정할 수 있습니다.
- **위키로**는 [luke-brain](https://github.com/lukeeee73/luke-brain)의 규칙대로 파일을 커밋 하나로 올립니다. 날짜는 영상 발행일(한국 시간)입니다.

  | 파일 | 내용 | 다시 보낼 때 |
  |---|---|---|
  | `raw/youtube/날짜-영상.md` + `raw.sha256` | 한국어 전문 (원본) | 처음 한 번만. 원본은 고치지 않음 |
  | `sources/날짜-영상.md` | 원문 카드, 이 영상의 노트 목록 | 노트 목록만 갱신 |
  | `notes/날짜-영상-인사이트-note.md` | `## 사실`: 고른 대목 원문과 시점 / `## 내 생각`: 내가 쓴 것 | 마커 안쪽만 갱신 |

  `<!-- YT_NOTE_START -->`~`<!-- YT_NOTE_END -->` 바깥(frontmatter의 `about`, 덧붙인 링크 등)에 Obsidian에서 쓴 내용은 남습니다. **바뀐 노트 모두 위키로**는 위키와 내용이 달라진 노트만 보냅니다.
- 예전 형식의 메모(전체 메모·주제별 메모)는 열 때 노트로 바뀝니다.
- 넓은 화면(1280px 이상)에서는 영상 · 대본 · 노트가 대략 5 : 5 : 3 비율로 화면 가운데에 나란히 놓입니다. 그보다 좁으면 노트는 오른쪽 아래 **✎ 노트** 탭으로 엽니다. 토큰이 없거나 확인이 안 되면 노트 패널에 그 이유와 주인 설정 바로가기가 나옵니다.
- **⏱ 집중** 버튼: 15·25·50분 또는 직접 입력. 끝나면 소리와 함께 영상을 멈추고(끌 수 있음) 5분 휴식이나 한 번 더를 고릅니다. 타이머는 이 브라우저에 저장되어 다른 영상 페이지나 탭으로 옮겨도 이어집니다.

### 필요한 비밀값 3개

| 무엇 | 어디에 | 이름 | 권한 |
|---|---|---|---|
| Claude API 키 | 이 레포 Settings → Secrets and variables → Actions → New repository secret | `CLAUDE_API_KEY` | — |
| Gemini API 키 ([Google AI Studio](https://aistudio.google.com/apikey)) | 위와 같은 곳 | `GEMINI_API_KEY` | — |
| GitHub fine-grained 토큰 | watch.html 맨 아래 "주인 설정" (이 브라우저에만 저장) | — | 저장소: `subscription-feed`, `luke-brain` / Contents: 읽기·쓰기 / Actions: 읽기·쓰기 |

### 토큰 두는 법과 암호 잠금

- **이 기기에 기억**: 내 폰·노트북. 브라우저 저장소(localStorage)에 남아 재부팅해도 그대로입니다.
- **이 탭에서만**: 공용 PC. 탭을 닫거나 정한 시간(30분·1시간·3시간) 동안 안 쓰면 사라집니다. 위쪽 **🔒 잠그기**로 바로 지울 수도 있습니다.
- **암호로 잠가 두기**: 주인 설정에서 지금 토큰을 내가 정한 암호로 잠가 `vault.json`에 올립니다. 공용 PC에서는 노트 패널이나 주인 설정에 암호만 치면 "이 탭에서만"으로 열립니다. 암호화는 브라우저 안에서만 합니다(PBKDF2-SHA256 60만 번 → AES-256-GCM). 저장소에는 암호문만 올라가므로 암호는 12자 이상, 무작위로 정하세요(**무작위 암호 만들기**). 토큰을 새로 받으면 다시 잠그면 됩니다.

```mermaid
flowchart LR
  H["1. 집: 토큰 넣기 → 암호로 잠가 저장"] --> V[("vault.json<br/>암호문만 공개")]
  V --> S["2. 공용 PC: 암호 입력"]
  S --> T["3. 이 탭에서만 토큰 사용"]
  T -->|"탭 닫기 · 자동 잠금 · 🔒 잠그기"| X["4. 토큰 사라짐"]
```

유튜브는 GitHub 서버(클라우드 IP)의 자막 요청을 대부분 막습니다. 그래서 받아쓰기는 사실상 Gemini가 합니다. 구글이 영상을 직접 읽기 때문에 막히지 않고, 화자 구분도 해 줍니다.

선택: 유튜브 자막을 직접 받고 싶으면 `YT_PROXY_URL` 시크릿(`http://user:pass@host:port`)에 프록시를 넣으면 그 경로로 받습니다.

### 모델과 비용

- `claude-opus-5-5`, 주제 나누기 effort `high`, 번역 effort `medium`. 바꾸려면 워크플로 환경 변수 `TRANSCRIPT_MODEL`, `SEGMENT_EFFORT`, `TRANSLATE_EFFORT`.
- 받아쓰기: `gemini-flash-latest`(`GEMINI_MODEL`로 변경), 저해상도·20초에 한 장면만 보고 소리 위주로 읽음. 1시간에 약 10만 토큰.
- 2시간 인터뷰 기준 입력 약 5만 토큰, 출력 약 10만 토큰 안팎 → 대략 $2~4. 실제 사용량은 Actions 로그 마지막 줄과 `transcripts/ID.json`의 `usage`에 남습니다.
- 모델이 거절하면 서버 쪽 대체 모델로 다시 시도합니다 (`fallbacks: "default"`).

## 채널 추가

`channels.json`에 한 줄을 추가하면 다음 갱신 때 반영됩니다. 바로 반영하려면 Actions 탭에서 "피드 갱신"을 수동 실행하세요.

```json
{"name": "채널 이름", "handle": "@채널핸들", "id": "UC로 시작하는 채널 ID"}
```

`id`를 비워 두면 `handle`로 채널 페이지에서 찾아봅니다. 찾지 못하면 채널 페이지 소스에서 `"externalId":"UC..."` 값을 넣어 주세요.

## 참고

- 롱폼 전용 RSS(`playlist_id=UULF...`)는 유튜브가 공식 문서로 밝힌 규칙이 아닙니다. 바뀌면 쇼츠 거르는 방법을 바꿔야 합니다.
- 한국어 전문은 영상의 번역 전문입니다. 공개 레포에 두면 원 채널의 저작권과 충돌할 수 있으니, 문제가 되면 해당 `transcripts/ID.json`을 지우세요.
- 갱신할 때마다 봇이 `index.html`을 커밋합니다. 공개 레포는 60일 동안 활동이 없으면 예약 실행이 멈추는데, 이 커밋 덕분에 계속 돌아갑니다.
