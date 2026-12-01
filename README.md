# 심리상담센터 안녕 홈페이지 (v4)

## 파일 구성

- `index.html`: 홈페이지 전체 (홈, 글 목록, 글 상세 화면이 한 파일에 있음)
- `assets/profile.png`: 프로필 일러스트
- `posts/posts.json`: 글 목록 (제목, 날짜, 상태, 요약)
- `posts/*.md`: 글 본문 (Markdown)
- `.nojekyll`: GitHub Pages가 파일을 그대로 올리도록 하는 설정 파일

## 화면 주소

- 홈: `/`
- 심리상담 글 목록: `/#counseling`
- 수퍼비전 글 목록: `/#supervision`
- 글 상세: `/#post-글아이디` (예: `/#post-supervision-individual`)

## 새 글 올리는 방법

1. `posts/` 폴더에 본문 파일을 만듭니다. 예: `posts/supervision-2027-spring.md`
2. `posts/posts.json` 의 `posts` 목록에 아래 형식으로 한 항목을 추가합니다.

```json
{
  "id": "supervision-2027-spring",
  "category": "supervision",
  "title": "2027년 상반기 수퍼비전 모집 안내",
  "date": "2027-01-05",
  "status": "open",
  "summary": "목록에 보일 한두 줄 요약",
  "file": "posts/supervision-2027-spring.md",
  "apply": true,
  "applyUrl": "",
  "example": false
}
```

| 항목 | 값 |
| --- | --- |
| id | 영문 소문자, 숫자, 하이픈만 사용. 주소에 쓰임 |
| category | `counseling` (심리상담) 또는 `supervision` (수퍼비전) |
| date | `YYYY-MM-DD`. 최신 날짜가 목록 위에 표시됨 |
| status | `open` 모집중, `always` 상시 신청, `closed` 마감, 빈 값이면 표시 없음 |
| apply | `true` 이면 오른쪽 박스 제목이 "신청 및 문의" |
| applyUrl | 신청서 링크(https로 시작)가 있으면 "신청서 작성하기" 버튼 표시 |
| example | `true` 이면 "예시 글" 표시. 실제 글은 `false` |

## 남은 할 일

- 현재 글 목록은 비어 있음 (예시 글은 배포에서 제외). 실제 안내 글을 위 방법으로 추가
- 심리상담센터 안녕 대표 시작 시기, 수퍼바이저 취득 시기 입력

## 배포 메모 (아직 진행하지 않음)

- 대상 저장소: `hellomkjo.github.io` (현재 al-folio Jekyll 테마 사이트)
- 배포 전 기존 사이트를 별도 브랜치로 백업
- 저장소 루트를 이 폴더의 파일로 교체
- Settings > Pages 에서 배포 소스 브랜치 확인
- 커스텀 도메인: Settings > Pages > Custom domain 입력, 도메인 업체 DNS에 GitHub Pages 안내 레코드 등록, Enforce HTTPS 체크
