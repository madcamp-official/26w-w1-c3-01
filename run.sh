#!/usr/bin/env bash
# 캠프 문서 생성기 실행. 설정은 CAMPDOCS_* 환경변수나 data/config.json 으로 바꾼다.
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ] || [ ! -x .tools/srt/node_modules/.bin/srt ]; then
  echo "먼저 ./setup.sh 를 실행해 주세요."; exit 1
fi
exec .venv/bin/python -m campdocs "$@"
