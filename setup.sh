#!/usr/bin/env bash
# 캠프 문서 생성기 설치 스크립트 (root 불필요). 여러 번 실행해도 안전하다.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"
TOOLS="$ROOT/.tools"
mkdir -p "$TOOLS"

NODE_VERSION=22.24.0
SRT_VERSION=0.0.84
RAILPACK_VERSION=0.46.2
PLAYWRIGHT_VERSION=1.57.0
IMAGEIO_FFMPEG_VERSION=0.6.0   # static ffmpeg binary (no root) for frames of uploaded screen recordings

need() { command -v "$1" >/dev/null 2>&1 || { echo "필요한 프로그램이 없습니다: $1 ($2)"; MISSING=1; }; }
MISSING=0
need python3 "apt install python3 python3-venv"
need git "apt install git"
need bwrap "운영자가 한 번: sudo apt install bubblewrap"
need socat "운영자가 한 번: sudo apt install socat"
need rg "운영자가 한 번: sudo apt install ripgrep"
need curl "apt install curl"
[ "$MISSING" = 0 ] || exit 1
if ! bwrap --ro-bind / / --unshare-all true 2>/dev/null; then
  echo "bubblewrap이 user namespace를 만들 수 없습니다. 운영자가 user namespace를 허용해야 합니다."
  echo "  (예: sudo sysctl -w kernel.unprivileged_userns_clone=1 또는 kernel.apparmor_restrict_unprivileged_userns=0)"
  exit 1
fi

# 1) Node.js (srt 실행용, 격리 안 Node 프로젝트 기본 런타임)
if [ ! -x "$TOOLS/node/bin/node" ]; then
  echo "Node.js $NODE_VERSION 내려받는 중..."
  curl -fsSL "https://nodejs.org/dist/v$NODE_VERSION/node-v$NODE_VERSION-linux-x64.tar.xz" -o "$TOOLS/node.tar.xz"
  rm -rf "$TOOLS/node" && mkdir -p "$TOOLS/node"
  tar -xJf "$TOOLS/node.tar.xz" -C "$TOOLS/node" --strip-components=1
  rm -f "$TOOLS/node.tar.xz"
fi
export PATH="$TOOLS/node/bin:$PATH"

# 2) Anthropic Sandbox Runtime (버전 고정)
if [ ! -x "$TOOLS/srt/node_modules/.bin/srt" ] || ! grep -q "\"version\": \"$SRT_VERSION\"" "$TOOLS/srt/node_modules/@anthropic-ai/sandbox-runtime/package.json" 2>/dev/null; then
  echo "sandbox-runtime $SRT_VERSION 설치 중..."
  mkdir -p "$TOOLS/srt"
  (cd "$TOOLS/srt" && [ -f package.json ] || echo '{"name":"campdocs-srt","private":true}' > package.json)
  (cd "$TOOLS/srt" && npm install --no-fund --no-audit --save-exact "@anthropic-ai/sandbox-runtime@$SRT_VERSION")
fi

# 3) Railpack (판별 기능만 사용)
if [ ! -x "$TOOLS/railpack/railpack" ] || ! "$TOOLS/railpack/railpack" --version 2>/dev/null | grep -q "$RAILPACK_VERSION"; then
  echo "Railpack $RAILPACK_VERSION 내려받는 중..."
  mkdir -p "$TOOLS/railpack"
  curl -fsSL "https://github.com/railwayapp/railpack/releases/download/v$RAILPACK_VERSION/railpack-v$RAILPACK_VERSION-x86_64-unknown-linux-musl.tar.gz" -o "$TOOLS/railpack.tgz"
  tar -xzf "$TOOLS/railpack.tgz" -C "$TOOLS/railpack"
  rm -f "$TOOLS/railpack.tgz"
fi

# 4) Python 가상환경 + Playwright(Chromium)
if [ ! -x "$ROOT/.venv/bin/python" ]; then
  python3 -m venv "$ROOT/.venv"
fi
"$ROOT/.venv/bin/pip" install -q "playwright==$PLAYWRIGHT_VERSION" "imageio-ffmpeg==$IMAGEIO_FFMPEG_VERSION"
if ! "$ROOT/.venv/bin/python" - <<'EOF' 2>/dev/null
import os
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    raise SystemExit(0 if os.path.exists(p.chromium.executable_path) else 1)
EOF
then
  "$ROOT/.venv/bin/python" -m playwright install chromium || {
    echo "Chromium 설치 실패. 시스템 라이브러리가 없다면 운영자가 한 번: sudo $ROOT/.venv/bin/python -m playwright install-deps chromium"; exit 1; }
fi

# 5) 한글 글꼴 (PDF용, OFL)
if [ ! -s "$TOOLS/fonts/NotoSansKR.ttf" ]; then
  mkdir -p "$TOOLS/fonts"
  curl -fsSL "https://github.com/google/fonts/raw/main/ofl/notosanskr/NotoSansKR%5Bwght%5D.ttf" -o "$TOOLS/fonts/NotoSansKR.ttf" \
    || echo "글꼴을 받지 못했습니다. 시스템 한글 글꼴을 사용합니다."
  curl -fsSL "https://github.com/google/fonts/raw/main/ofl/notosanskr/OFL.txt" -o "$TOOLS/fonts/OFL.txt" || true
fi

echo
echo "설치 완료. 실행: CAMPDOCS_ACCESS_CODE=원하는코드 ./run.sh"
