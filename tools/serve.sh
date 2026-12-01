#!/usr/bin/env bash
# 재현 빌드 결과를 로컬 웹 서버로 제공한다 (개발 C).
#
# 제공 폴더 (앞에 있는 것이 우선)
#   1) 환경 변수 SITE_DIR
#   2) 환경 변수 SITE_BUILD_DIR (build.py 출력 위치와 같은 변수)
#   3) 저장소(이 파일이 있는 tools 의 부모)와 같은 위치의 build/_site  (build.py 기본 출력)
#
# 사용법
#   bash tools/serve.sh            # 기본 포트 8800, 앞에서 실행 (Ctrl+C 로 종료)
#   bash tools/serve.sh 8801       # 다른 포트
#   SITE_DIR=../build/_site-preview bash tools/serve.sh 8802
#
# 백그라운드 실행 (작업 도구나 자동 테스트에서)
#   nohup bash tools/serve.sh 8800 > serve-8800.log 2>&1 &
#   echo $! > serve-8800.pid
#   접속 확인: curl -sI http://127.0.0.1:8800/posts.json
#   종료: kill "$(cat serve-8800.pid)"
#   (그 포트에서 이미 서버가 듣고 있으면 이 스크립트는 종료 코드 2 로 바로 끝난다.
#    방금 끈 서버의 TIME_WAIT 연결이 남은 포트는 다시 쓸 수 있다. 다시 빌드해도 서버를 다시 띄울 필요는 없다.)
#
# 빌드부터 다시 하려면: python3 tools/build.py --unpublished && bash tools/serve.sh
set -euo pipefail
PORT="${1:-8800}"
TOOLS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(dirname "$TOOLS_DIR")"
WORK_DIR="$(dirname "$REPO_DIR")"
DIR="${SITE_DIR:-${SITE_BUILD_DIR:-$WORK_DIR/build/_site}}"
if [ ! -f "$DIR/index.html" ]; then
  if [ -f "$DIR/BUILD-FAILED.txt" ]; then
    echo "마지막 재현 빌드가 실패해 제공할 결과가 없습니다: $DIR/BUILD-FAILED.txt" >&2
    sed -n '1,12p' "$DIR/BUILD-FAILED.txt" >&2
  else
    echo "빌드 결과가 없습니다: $DIR/index.html" >&2
    echo "먼저 실행: python3 $TOOLS_DIR/build.py" >&2
  fi
  exit 1
fi
# python http.server 와 같게 SO_REUSEADDR 를 켜고 bind 해 본다.
# (켜지 않으면 직전 서버의 TIME_WAIT 연결 때문에 비어 있는 포트를 사용 중으로 잘못 판단함)
if ! python3 - "$PORT" <<'PY'
import socket, sys
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    s.bind(("127.0.0.1", int(sys.argv[1])))
except OSError:
    sys.exit(1)
finally:
    s.close()
sys.exit(0)
PY
then
  echo "포트 $PORT 는 이미 다른 서버가 쓰고 있습니다. 그 서버를 쓰거나 다른 포트를 주세요." >&2
  exit 2
fi
echo "제공 중: http://127.0.0.1:$PORT/  (폴더: $DIR)"
# 빌드 폴더를 지우고 다시 만들어도 계속 동작하도록 --directory 로 경로를 넘긴다.
exec python3 -m http.server "$PORT" --bind 127.0.0.1 --directory "$DIR"
