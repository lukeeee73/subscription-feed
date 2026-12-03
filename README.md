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

## 채널 추가

`channels.json`에 한 줄을 추가하면 다음 갱신 때 반영됩니다. 바로 반영하려면 Actions 탭에서 "피드 갱신"을 수동 실행하세요.

```json
{"name": "채널 이름", "handle": "@채널핸들", "id": "UC로 시작하는 채널 ID"}
```

`id`를 비워 두면 `handle`로 채널 페이지에서 찾아봅니다. 찾지 못하면 채널 페이지 소스에서 `"externalId":"UC..."` 값을 넣어 주세요.

## 참고

- 롱폼 전용 RSS(`playlist_id=UULF...`)는 유튜브가 공식 문서로 밝힌 규칙이 아닙니다. 바뀌면 쇼츠 거르는 방법을 바꿔야 합니다.
- 갱신할 때마다 봇이 `index.html`을 커밋합니다. 공개 레포는 60일 동안 활동이 없으면 예약 실행이 멈추는데, 이 커밋 덕분에 계속 돌아갑니다.
