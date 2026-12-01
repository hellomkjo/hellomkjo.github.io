# tools/ 사용법 (개발 C)

이 폴더는 `_config.yml` 의 exclude 대상이라 사이트에 올라가지 않는다. 명령은 저장소 폴더(이 `tools/` 의 부모)에서 실행하는 것을 기준으로 적었다. 다른 위치에서 실행해도 기본 경로는 스크립트 위치로 정해지므로 똑같이 동작한다.

필요한 파이썬 패키지 (한 번만):

```
pip install --break-system-packages python-liquid markdown-it-py mdit-py-plugins pyyaml
```

확인한 버전: python-liquid 3.0.0, markdown-it-py 4.2.0, mdit-py-plugins 0.7.0, PyYAML 6, Python 3.13. `build.py` 는 python-liquid 내부 함수(`liquid._strftime`)를 쓰므로 python-liquid 를 크게 올리면 다시 확인할 것.

## 0. 기본 경로와 환경 변수 (라운드 2 변경)

도구 안에 작업 환경의 절대 경로를 적지 않는다. 기본값은 모두 **저장소와 같은 위치(저장소의 부모 폴더)** 를 기준으로 정하고, 환경 변수로 바꿀 수 있다. 저장소가 `<작업폴더>/site` 이면 아래와 같다.

| 무엇 | 기본값 | 바꾸는 환경 변수 | 쓰는 도구 |
| --- | --- | --- | --- |
| 사이트 소스 | 저장소 (`tools/` 의 부모) | `SITE_SRC` | build.py, check_posts.py |
| 공개용 빌드 출력 | `<작업폴더>/build/_site` | `SITE_BUILD_DIR` | build.py, serve.sh, package_preview.py |
| 미리보기용 빌드 출력 | `<작업폴더>/build/_site-preview` | `SITE_PREVIEW_BUILD_DIR` | package_preview.py --build |
| 미리보기 묶음 | `<작업폴더>/preview` | `SITE_PREVIEW_DIR` | package_preview.py |
| 서버가 제공할 폴더 | 공개용 빌드 출력 | `SITE_DIR` (가장 우선) | serve.sh |
| CDN 라이브러리 로컬 사본 | `<작업폴더>/libs`. 없으면 위 폴더로 올라가며 처음 만나는 `libs` (git archive 로 다른 곳에 푼 사본에서 실행해도 찾게) | `SITE_LIBS_DIR` (`:` 로 여러 개) | pw_helpers.py |
| Chrome 실행 파일 | `/usr/bin/google-chrome` | `CHROME_PATH` | pw_helpers.py |

라운드 1 과 비교: 빌드 출력, 미리보기 묶음, 미리보기용 빌드 위치는 이 작업 환경에서 **그대로**다 (저장소 옆 `build/_site`, `preview`). **바뀐 것은 라이브러리 사본 위치 하나**: 라운드 1 은 BRIEF 6절의 scratchpad `libs/node_modules` 를 코드에 직접 적었고, 라운드 2 부터는 `<작업폴더>/libs/<이름>-<버전>/` 을 찾는다. 예전 위치를 쓰려면 `SITE_LIBS_DIR=<그 libs 폴더>` (node_modules 구조도 읽음).

## 한눈에

| 하고 싶은 일 | 명령 |
| --- | --- |
| 실제 사이트와 같은 조건으로 빌드 | `python3 tools/build.py` |
| 예시 글(published: false)도 보이게 빌드 | `python3 tools/build.py --unpublished` |
| 글 파일 검사 | `python3 tools/check_posts.py` |
| 빌드 결과를 브라우저로 보기 | `bash tools/serve.sh` 후 `http://127.0.0.1:8800/` |
| Artifact 미리보기 묶음 만들기 | `python3 tools/package_preview.py --build` |
| 스크린샷 한 장 | `python3 tools/pw_helpers.py http://127.0.0.1:8800/ shot.png --width mobile` |

## 1. build.py (GitHub Pages 재현 빌드)

GitHub Pages 기본 빌드(Jekyll 3.10.0, Liquid 4.0.4, kramdown 2.4 GFM)에서 이 사이트에 필요한 부분만 파이썬으로 흉내 낸다.

```
python3 tools/build.py [--src DIR] [--dest DIR] [--unpublished] [--time 시각] [--no-auto-title] [--keep-on-fatal] [--report-json 파일] [--quiet]
```

| 옵션 | 뜻 |
| --- | --- |
| `--src` | 사이트 소스. 기본은 저장소 (0절) |
| `--dest` | 출력 폴더. 기본 `<작업폴더>/build/_site`. 매번 지우고 새로 만든다 (소스와 같거나 소스를 품은 경로는 거부) |
| `--unpublished` | `published: false` 글도 포함 (미리보기용) |
| `--time` | `site.time` 고정. 예 `2026-12-01T09:00:00+09:00`. 같은 입력이면 같은 출력이 나오게 할 때 |
| `--no-auto-title` | title 이 없는 글의 제목을 비워 둠 (실제 Jekyll 과 다름, 비교 실험용) |
| `--keep-on-fatal` | 실제 GitHub 빌드가 실패할 오류가 있어도 결과를 남김 (원인 조사용) |
| `--report-json` | 오류, 경고, 요약을 JSON 으로도 저장 (자동 테스트용, `fatal_on_github` 포함) |
| `--quiet` | 참고 메시지 숨김 |

- 종료 코드: 오류가 하나라도 있으면 1, 아니면 0. 경고는 출력만.
- **실제 GitHub 빌드가 실패할 오류**(date 해석 불가, Liquid 구문 오류, Liquid 실행 오류, `_config.yml` 오류)가 있으면 "실제 GitHub 빌드라면 실패했을 오류" 를 알리고, 출력 폴더를 비운 뒤 `BUILD-FAILED.txt`(원인 목록)만 남긴다. 실제 GitHub Pages 는 직전 배포를 계속 보여 주므로, 성공한 것처럼 보이는 결과를 남기지 않기 위해서다 (라운드 2 변경). `serve.sh` 는 이 경우 원인을 보여 주고 끝난다.
- 그 밖의 오류(예: 글 하나의 YAML 오류)는 실제 GitHub 도 빌드를 계속하므로 결과를 만든다. 다만 종료 코드는 1.
- 출력 끝에서 `.json` 페이지(posts.json)가 올바른 JSON 인지 자동으로 검사한다.
- 제목 없는 글, YAML 오류 글, 자동 제목과 같은 제목의 글은 실제로 만들어진 posts.json 을 보고 "posts.json 에 들어가 사이트에 나옵니다" 또는 "posts.json 에서 빠져 사이트에 나오지 않습니다" 로 알린다 (템플릿이 바뀌어도 맞게).
- 화면 출력에서는 글에 든 가운데점과 긴 줄표를 `<U+00B7>`, `<U+2014>` 로 바꿔 보여 준다 (JSON 보고서와 빌드 결과물은 원래 글자 그대로).

처리하는 것

- `_config.yml`: collections, exclude, include, timezone, future, kramdown 일부(auto_ids, hard_wrap, smart_quotes, typographic_symbols), theme(안내만)
- 파일 거르기: 이름이 `.` `_` `#` `~` 로 시작하거나 `~` 로 끝나는 것, exclude 대상(앞부분 일치 포함). `_data/` 는 site.data 로 읽음
- 첫 줄이 `---` 인 파일은 Liquid 로 처리해 출력(md 이면 .html 로 변환), 나머지는 그대로 복사
- 컬렉션 글(`_counseling/`, `_supervision/`): 아래 "Jekyll 동작" 대로 읽어 `site.counseling`, `site.supervision` 으로 제공
- Liquid: Liquid 4.0.4 기본 필터 + Jekyll 3.10 필터(jsonify, markdownify, where, where_exp, sort, group_by, date_to_xmlschema, slugify, xml_escape 등). Liquid 4 에 없는 태그(render, echo, liquid, include 등)는 오류, 없는 필터는 경고(실제 GitHub 에서는 아무 일도 안 하고 값이 그대로 나옴)

Jekyll 3.10 소스에서 확인해 따른 동작

| 상황 | 동작 |
| --- | --- |
| 글 본문 (`doc.content`) | 페이지보다 먼저 렌더링되어 posts.json 에서 읽을 때는 이미 HTML. `markdownify` 를 한 번 더 걸어도 결과는 같게 처리 |
| date 없음 (파일 이름에도 날짜 없음) | `doc.date` 는 비어 있음(null). 빌드 시각이 아님 |
| 파일 이름이 `YYYY-MM-DD-이름.md` | front matter 에 date 가 없을 때만 파일 이름 날짜를 씀 |
| date 를 날짜로 해석 못 함 (`2027년 1월 5일`, `2027-13-45`, 빈 `date:`) | 실제 GitHub 빌드 전체 실패. 재현 빌드는 오류와 치명 표시, `BUILD-FAILED.txt` 만 남김 |
| 달력에 없는 날짜 (`2027-02-30`) | Ruby 처럼 다음 달로 넘겨 2027-03-02 로 씀. 경고 |
| title 없음 | Jekyll 이 파일 이름으로 영문 제목을 만든다 (`no-title.md` -> "No Title"). 현재 템플릿(SV1-01)은 이런 글을 posts.json 에서 빼므로 **사이트에 나오지 않는다**. 경고 |
| 제목이 자동 제목과 같음 (`notice.md` + `title: "Notice"`) | 템플릿이 자동 제목 글로 보고 뺀다. 경고 |
| `title: ""` | 빈 제목 그대로 (템플릿이 뺌) |
| front matter YAML 오류 | 오류. 실제 Jekyll 처럼 그 글은 빈 데이터(제목, 날짜 없음)로 컬렉션에 남음 (템플릿이 뺌). `published: false` 도 적용 안 됨 |
| 닫는 `---` 없음 | 오류. 파일 전체가 본문, 파일 이름 제목 (템플릿이 뺌) |
| `published: false` | 목록에서 빠짐 (`"false"` 처럼 따옴표가 있으면 공개) |
| `future` | output: false 컬렉션 목록에는 영향 없음 |
| BOM 이 있는 파일, 첫 줄이 `---` 아닌 파일 (Gemini 코드 상자 줄 포함) | 글로 인식 안 됨. 경고 |
| UTF-8 아닌 파일 | 오류 |
| 본문의 닫히지 않은 `{{`, `{%` (코드 블록 안 포함, `{% raw %}` 안 제외) | Liquid 4 구문 오류라 실제 GitHub 빌드 전체 실패. 오류와 치명 표시 |
| 본문의 `{{ }}`, `{% %}` | Liquid 로 처리. 엄격 해석이 실패하면 느슨한 해석으로 다시 시도(실제 Jekyll 의 warn 모드) |

kramdown 흉내 (markdown-it-py 기반)

- 제목에 GFM 식 id (`## 진행 방식` -> `id="진행-방식"`, 같은 제목 두 번째는 `-1`)
- 인라인 코드 `class="language-plaintext highlighter-rouge"`, 코드 블록은 rouge 식 div 로 감쌈 (색 입히기는 없음)
- `...` -> U+2026, 따옴표 -> 둥근 따옴표 (kramdown 기본). `--`, `---` 는 kramdown 기본으로는 U+2013, U+2014 이지만 이 사이트는 `_config.yml` 의 `kramdown.typographic_symbols` (SV1-06) 로 **글자 그대로** 둔다. 재현 빌드와 검사기 모두 이 설정을 읽는다
- 번호 목록은 항상 1부터 (`3. ` 으로 시작해도 1), `2027. ` 처럼 1 이 아닌 번호도 앞 문단을 끊고 목록 시작
- `1)` 형식은 목록이 아님, 표와 `***` 는 바로 앞 문단을 끊지 못함 (빈 줄 필요)
- 한 줄 바꿈은 같은 문단 (hard_wrap 꺼짐), 주소만 쓴 글자는 링크가 되지 않음
- `~~취소~~` -> `<del>`

## 2. check_posts.py (글 검사기)

```
python3 tools/check_posts.py [파일이나 폴더 ...] [--src DIR] [--strict] [--json] [--quiet]
```

- 인자가 없으면 `_counseling/`, `_supervision/` 전체. 파일 경로는 사이트 폴더 기준이나 절대 경로.
- 종료 코드: 오류가 있으면 1. `--strict` 면 경고도 1. `--json` 은 자동화용 출력.
- 메시지마다 줄 번호와 "고치는 방법" 을 붙인다. YAML 오류는 한국어 원인 설명과 고치는 방법을 먼저, 영어 원문은 괄호 안에.

| 수준 | 검사 |
| --- | --- |
| 오류 | 파일 이름 규칙(영문 소문자, 숫자, 하이픈, .md), 확장자(.md.txt 등), 아이디 중복(두 폴더 통틀어), BOM, UTF-8 아님, 첫 줄 `---` 아님(빈 줄, 공백, 긴 줄표로 바뀐 경우, **Gemini 코드 상자 백틱 줄**, `markdown` 같은 표시 글자를 구분), 닫는 `---` 없음, YAML 오류(따옴표 없는 콜론, **`[`, `{` 등 기호로 시작하는 값**, 탭, 닫히지 않은 따옴표, 따옴표 뒤 남은 글자), 전각 콜론, 콜론 뒤 공백 없음, **title 없음이나 빈 값 (posts.json 에서 빠져 사이트에 나오지 않음)**, title 이 `#` 으로 시작(빈 값), date 형식(YYYY-MM-DD), 달력에 없는 날짜(사이트에 어떤 날짜로 바뀌는지, 또는 빌드 실패), 빈 date, status 허용값(open, always, closed, 빈 값), apply 불리언, apply_url(https 또는 빈 값), published 불리언, **본문의 닫히지 않은 `{{` `{%` (코드 블록 안 포함)**, 본문의 `{%` |
| 경고 | **제목이 자동 제목과 같음**, **따옴표 없는 값의 `#` 뒤가 사라짐**, date 없음, summary 없음, 알 수 없는 항목(오타 추정), 같은 항목 두 번, apply_url 은 있는데 apply 가 true 아님, 본문 비었음, 본문의 `{{`, 문장 속 `--` `---` (`_config.yml` 이 이것을 다른 글자로 바꾸는 설정일 때만, 지금 사이트 설정에서는 글자 그대로라 경고 없음), 가운데점이나 긴 줄표, `##제목`(공백 없음), 표 위 빈 줄 없음, 윗줄이 제목이 되는 `---`, 없는 이미지 경로, script, iframe 태그 |
| 참고 | published: false(숨김), `1)` 형식, 숫자+점으로 시작하는 줄, 콜론으로 시작하는 줄, 주소만 쓴 링크, 빈 줄 없이 이어진 줄 수, 파일 이름 날짜 |

굵은 글씨는 라운드 2 에서 바뀌거나 더한 것.

## 3. serve.sh (로컬 서버)

```
bash tools/serve.sh [포트]                         # 기본 8800, 폴더는 0절의 공개용 빌드 출력
SITE_DIR=../build/_site-preview bash tools/serve.sh 8802
```

- 백그라운드 실행과 종료 방법은 스크립트 맨 위 주석에 있다. 빌드 폴더를 지우고 다시 만들어도 서버를 다시 띄울 필요 없다.
- 그 포트에서 다른 서버가 듣고 있으면 종료 코드 2. 방금 끈 서버의 TIME_WAIT 연결만 남은 포트는 다시 쓴다 (python http.server 와 같이 SO_REUSEADDR 로 확인, 라운드 2 수정).
- 마지막 빌드가 실패해 `BUILD-FAILED.txt` 만 있으면 그 내용을 보여 주고 종료 코드 1.

## 4. package_preview.py (Artifact 미리보기 묶음)

```
python3 tools/package_preview.py [--build] [--site DIR] [--out DIR] [--src DIR]
```

- `--build`: 먼저 `build.py --unpublished` 를 미리보기용 빌드 폴더(`<작업폴더>/build/_site-preview`)에 실행 (예시 글이 보이게, 공개용 `_site` 는 건드리지 않음). 빌드 오류면 묶지 않음. `--build` 없이 실행하면 `--site`(기본: 공개용 빌드 출력)를 그대로 묶는다.
- 결과 `<작업폴더>/preview/` (매번 새로 만듦)
  - `page.html`: `<title>`, `<meta name="claude:viewport-fit-sides" content="cover">`, meta description, preconnect, stylesheet 링크, 그 다음 body 내용. doctype, html, head, body 태그는 없음. 상대 경로 그대로.
  - `assets/...`, `posts.json`: 부속 파일 사본
  - `files.json`: 게시 경로 -> 절대 경로 (위 사본). Artifact publish 의 `files` 로 그대로 넘긴다. 표준 웹 미디어 타입이 아닌 파일은 빼고 경고.
- 검사: 허용되지 않은 외부 스크립트나 스타일시트(오류). 허용 CDN 은 `https://cdnjs.cloudflare.com/`, `https://cdn.jsdelivr.net/npm/`, `https://unpkg.com/`, `https://cdn.tailwindcss.com`, `https://code.jquery.com/` (jsDelivr 는 `/npm/` 경로만, `/gh/` 는 오류). 허용된 외부 스크립트는 참고로 목록을 보여 준다. 버전 없는 CDN 주소(`@3`, 버전 생략)는 경고, marked 잔존, 빌드 결과에 없는 파일, `#이름` 규칙(영문, 숫자, 하이픈), 글 아이디 규칙, app.js 의 alert, confirm, print 사용, 파일 크기와 개수 한도.
- 게시는 오케스트레이터만 한다: `file_path=<작업폴더>/preview/page.html`, `files=files.json 내용`.

## 5. pw_helpers.py (Playwright 도우미)

```python
import sys; sys.path.insert(0, "tools")                  # 저장소 폴더에서 실행할 때
from pw_helpers import browser_session, open_page, goto_hash, full_screenshot, LocalLibraryMissing

with browser_session() as browser:                       # Chrome --no-sandbox
    page, log = open_page(browser, "http://127.0.0.1:8800/", "mobile")   # 또는 (url, 390, 844)
    print(page.evaluate("DOMPurify.version"))            # 페이지가 부른 버전의 사본인지 확인
    goto_hash(page, "post-supervision-individual")
    full_screenshot(page, "shots/m-post.png")
    print(log.summary())
    assert not log.errors, log.errors                    # 콘솔 error, pageerror, 로컬 사본 없음
    page.context.close()
```

CDN 스크립트 대체 (라운드 2 변경)

- 페이지가 부른 주소에서 라이브러리 이름과 **버전**을 읽어 같은 버전의 로컬 사본으로 대체한다. 읽는 주소 형식:
  - cdnjs `https://cdnjs.cloudflare.com/ajax/libs/dompurify/3.4.18/purify.min.js`
  - jsDelivr `https://cdn.jsdelivr.net/npm/dompurify@3.4.18/dist/purify.min.js`
  - unpkg `https://unpkg.com/dompurify@3.4.18/dist/purify.min.js`
- 사본 위치: 라이브러리 폴더(0절) 안 `<이름>-<버전>/<파일 이름>` (예 `dompurify-3.4.18/purify.min.js`), `<이름>-<버전>/<주소의 경로>`, 또는 `node_modules/<이름>/` (package.json 버전이 같을 때만).
- **같은 버전 사본이 없으면 옛 버전으로 대신하지 않는다.** 요청을 막고 표준 오류로 알리며 `log.errors`, `log.missing_libs` 에 남기고, `open_page` 는 `LocalLibraryMissing` 예외를 낸다 (`fail_on_missing_lib=False` 면 예외 없이 기록만). 명령줄은 종료 코드 1. 버전이 `3` 처럼 정확하지 않은 주소도 같은 오류.
- 이 작업 환경에 둔 사본: `dompurify-3.4.18` (npm `dompurify@3.4.18` 의 `dist/purify.min.js`, sha384 가 index.html 의 SRI 값과 같음), `dompurify-3.0.6`, `marked-4.3.0`. 새 버전 받는 법: `npm pack dompurify@<버전>` 후 압축을 풀어 `package/dist/purify.min.js` 를 `<라이브러리 폴더>/dompurify-<버전>/` 에 둔다.
- SRI(`integrity`)가 있는 script 는 사본 내용이 그 해시와 같아야 브라우저가 실행한다. 다른 파일로 바꿔 넣으면 실행되지 않으므로 npm 공식 패키지에서 받은 파일을 그대로 둔다.

그 밖

- Google Fonts 요청은 중단, 그 밖의 외부 요청도 기본으로 중단(`block_external=False` 로 해제). 글꼴은 대체 글꼴로 보인다 (서체 판단은 이 점을 감안).
- `log`: `console`(전체), `errors`(콘솔 error, pageerror, 로컬 사본 없음. 일부러 막은 요청 때문인 콘솔 오류는 제외), `page_errors`, `failed_requests`(400 이상 응답 포함), `blocked`, `replaced`(주소, 사본 경로), `missing_libs`.
- 뷰포트 이름: desktop 1280x800, laptop 1024x768, tablet 768x1024, mobile 390x844, small 320x640. 기본으로 밝은 테마, 움직임 줄이기, ko-KR.
- 명령줄: `python3 tools/pw_helpers.py URL 출력.png [--width mobile] [--height 844] [--allow-external]` (오류가 있으면 종료 코드 1)

## 6. 실험용 오류 글

저장소 밖 `<작업폴더>/tmp-fixtures/` 에 둔다 (이 작업 환경 전용, 저장소에는 넣지 않음). 그 폴더의 `make_fixtures.sh` 를 실행하면 흔한 실수를 담은 시험용 사이트 사본을 다시 만든다.

```
bash ../tmp-fixtures/make_fixtures.sh
python3 tools/check_posts.py --src ../tmp-fixtures/site-bad
python3 tools/build.py --src ../tmp-fixtures/site-bad --dest ../tmp-fixtures/out-bad --keep-on-fatal
```
