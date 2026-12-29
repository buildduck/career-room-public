#!/bin/sh
cd "$(dirname "$0")" || exit 1
if ! command -v python3 >/dev/null 2>&1; then
  echo 'Python 3.11 이상 설치가 필요합니다: https://www.python.org/downloads/'
  exit 1
fi
printf '\n나의 취업비서: http://127.0.0.1:8765\n종료: Ctrl+C\n\n'
python3 server.py
