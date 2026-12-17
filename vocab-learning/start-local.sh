#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
command -v python3 >/dev/null || { echo 'Cần Python 3.11+.'; exit 1; }
command -v npm >/dev/null || { echo 'Cần Node.js 20.9+ (khuyến nghị Node 22).'; exit 1; }
[ -f backend/.env ] || cp backend/.env.example backend/.env
[ -f frontend/.env.local ] || cp frontend/.env.example frontend/.env.local
if ! grep -q '^DEMO_MODE=true' backend/.env; then echo 'start-local.sh dành riêng cho local demo. Xem README để chạy cloud config.'; exit 1; fi
if ! grep -q '^NEXT_PUBLIC_DEMO_MODE=true' frontend/.env.local; then echo 'Bật NEXT_PUBLIC_DEMO_MODE=true để chạy local demo.'; exit 1; fi
if ! grep -Eq '^(OPENROUTER_API_KEY|GEMINI_API_KEY)=.+' backend/.env; then echo 'Chưa có AI key: nhập từ thủ công và học vẫn chạy; AI import chưa chạy.'; fi
(cd backend; [ -d .venv ] || python3 -m venv .venv; .venv/bin/python -m pip install -r requirements.txt)
(cd frontend; npm install)
(cd backend; exec .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 43128) &
BE=$!
(cd frontend; exec npm run dev -- --hostname 127.0.0.1) &
FE=$!
trap 'kill "$BE" "$FE" 2>/dev/null || true' EXIT
trap 'exit 130' INT TERM
echo 'Web: http://localhost:43127 | Swagger: http://localhost:43128/docs'
wait "$FE"
