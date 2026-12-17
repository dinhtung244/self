# Vocab Studio — MVP v0.1

Web desktop học từ vựng Anh–Việt: ảnh vở → AI trích xuất → duyệt → lưu bộ từ → flashcard/quiz. Code độc lập; không fork/copy các repo GPL/AGPL đã tham khảo.

## A. Chạy thử trên Mac (dùng OpenRouter cho AI)

Yêu cầu: Python 3.11+ và Node.js 20.9+ (khuyến nghị 22), npm, Internet để cài dependencies. Không cần Docker, Supabase hay VPS để thử local.

```bash
cd vocab-learning
cp backend/.env.example backend/.env
# Mở backend/.env, điền OPENROUTER_API_KEY=... (OpenRouter)
./start-local.sh
```

Nếu quyền thực thi bị mất khi giải nén, chạy `bash start-local.sh`. Mở http://localhost:43127. Swagger: http://localhost:43128/docs. Ctrl+C để dừng. Script không ghi đè .env đã có. Nếu không có key, vẫn dùng được CRUD, flashcard và quiz với từ nhập tay. Local demo không có đăng nhập và chỉ nên bind loopback (không public ra Internet).

Tạo key tại https://openrouter.ai/settings/keys. Mặc định `AI_PROVIDER=openrouter`, model `OPENROUTER_MODEL=google/gemini-3.8-flash`; có thể đổi sang model hỗ trợ ảnh và structured output. OpenRouter cần credit/quota phù hợp. Muốn dùng Google trực tiếp: đặt `AI_PROVIDER=gemini`, `GEMINI_API_KEY` và `GEMINI_MODEL`. Key chỉ đặt ở backend, không đưa vào frontend hoặc Git. Dữ liệu ảnh được gửi cho AI provider, nên loại bỏ thông tin cá nhân không cần thiết.

### Chạy thủ công (2 terminal)

Terminal 1:
```bash
cd backend
cp -n .env.example .env
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 43128 --reload
```
Terminal 2:
```bash
cd frontend
cp -n .env.example .env.local
npm install
npm run dev -- --hostname 127.0.0.1
```

Tạo dữ liệu test nhanh khi backend đang chạy (terminal khác):
```bash
cd backend
.venv/bin/python seed_demo.py
```
Tải lại trang để thấy bộ Demo. Script seed chỉ dùng local, mỗi lần chạy tạo một bộ mới.

## B. Deploy cloud không VPS (Vercel + Supabase)

Đây là hướng dẫn cấu hình, chưa thực hiện deployment thật. Free tier có giới hạn và có thể thay đổi. Không dùng DEMO_MODE=true trên production.

### 1. Supabase
- Tạo project tại https://supabase.com/dashboard. Lấy Project URL, publishable key, secret key (hoặc legacy anon/service_role tương ứng).
- Authentication → Users → tạo tài khoản email/password cho người dùng, xác nhận email theo cấu hình. Tắt public signup nếu không cần.
- Storage → tạo private bucket tên `vocabulary-images`. Không cần policy cho browser vì chỉ backend truy cập. Không bật public bucket.
- Connect → Transaction pooler: copy connection string, thay mật khẩu thật đã URL-encode nếu có ký tự đặc biệt, thêm `?sslmode=require` (hoặc `&sslmode=require` nếu đã có query). Backend dùng psycopg, NullPool và disable prepared statements.
- Khởi tạo database một lần bằng session pooler (khuyến nghị cho DDL) trên máy local. Dùng URL riêng cho lệnh sau, không commit nó:
```bash
cd backend
source .venv/bin/activate
DEMO_MODE=false DATABASE_URL='postgresql://...session-pooler.../postgres?sslmode=require' python -m app.init_db
```
  Bảng nằm trong schema `vocab_app`, không thêm schema này vào Exposed Schemas của Supabase Data API. Script chỉ khởi tạo schema/bảng mới, **không phải migration engine**; thay đổi schema sau này cần Alembic/migration có kiểm soát. Backend production không tự create tables.

### 2. GitHub
Tạo repo cá nhân, push thư mục này (không push `.env`, `.env.local`, SQLite hoặc local_uploads). Không cần fork repo khác.

### 3. Vercel backend project
- Import GitHub repo, Root Directory = `backend`, Framework Preset = FastAPI, entrypoint `app/main.py`.
- Environment Variables (Production):
```
DEMO_MODE=false
APP_ENV=production
DATABASE_URL=postgresql://...transaction-pooler.../postgres?sslmode=require
SUPABASE_URL=https://<ref>.supabase.co
SUPABASE_PUBLISHABLE_KEY=<publishable or anon key>
SUPABASE_SECRET_KEY=<secret or service_role key>
SUPABASE_BUCKET=vocabulary-images
AI_PROVIDER=openrouter
OPENROUTER_API_KEY=<your key>
OPENROUTER_MODEL=google/gemini-3.8-flash
FRONTEND_ORIGINS=https://<frontend>.vercel.app,https://vocab.example.com
```
- Đặt function max duration 120s hoặc cao hơn nếu plan hỗ trợ. Deploy; test `https://<backend>.vercel.app/health` (demo phải false). Health là liveness check, không kiểm tra DB. Test DB thật qua đăng nhập frontend và tạo bộ từ. Swagger ở `/docs`.

### 4. Vercel frontend project
Import cùng repo lần nữa. Root Directory = `frontend`, Framework = Next.js. Environment Variables:
```
NEXT_PUBLIC_DEMO_MODE=false
NEXT_PUBLIC_API_URL=https://<backend>.vercel.app
NEXT_PUBLIC_SUPABASE_URL=https://<ref>.supabase.co
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=<publishable or anon key>
```
Không dùng secret/service_role key ở frontend. Sau khi deploy, cập nhật `FRONTEND_ORIGINS` backend bằng URL frontend chính xác và redeploy. Vercel tự build khi push main. Preview cần CORS/env riêng; không tự mở wildcard.

### 5. Domain mượn
Vercel frontend project → Settings → Domains → add subdomain `vocab.example.com`. Nhờ chủ domain thêm CNAME theo giá trị Vercel cung cấp; HTTPS được cấp khi xác minh. Thêm URL mới vào `FRONTEND_ORIGINS`. Không cần domain riêng cho API. Supabase Auth Site URL nên đặt bằng URL frontend production.

## C. Chức năng
- Tạo/sửa/xóa bộ từ; thêm nhiều dòng, sửa/xóa từ; bỏ qua trùng chính xác theo từ/loại từ/nghĩa chuẩn hóa.
- Tự tra IPA còn thiếu sau khi đọc ảnh bằng Free Dictionary API (không dùng LLM); giữ IPA có trên ảnh, cho chọn cách đọc trong bản nháp. Không tìm thấy hoặc dịch vụ lỗi thì để trống và vẫn cho lưu. Nguồn: https://dictionaryapi.dev/ và Wiktionary (CC BY-SA); không cần API key, chỉ gửi từ tiếng Anh để tra.
- Import nhiều ảnh lần lượt; nén ảnh, private storage, AI extraction JSON; retry và duyệt trước khi lưu. Từ/ nghĩa bắt buộc khi xác nhận, không tự bổ sung nếu AI thiếu.
- Flashcard hai chiều, lật thẻ, keyboard, shuffle, lưu tiến độ theo hướng, ôn lại từ chưa thuộc.
- Quiz: trắc nghiệm 2 chiều, viết từ, đúng/sai, matching, cloze (chỉ khi có câu ví dụ chứa đúng từ). Chọn dạng/số câu, chấm backend, history, làm lại câu sai. Đáp án được giữ trong snapshot server. Nếu không đủ câu hợp lệ thì sinh ít hơn và UI thông báo; không dùng AI để sinh/chấm quiz.
- Auth cloud: mỗi tài khoản sở hữu bộ từ riêng. Không có sharing trong bản này.

## D. Kiểm thử
```bash
cd backend
source .venv/bin/activate
pip install pytest
python -m pytest -q
```
Kiểm thử SQLite với FastAPI TestClient; AI import có kiểm thử mock cho Gemini/OpenRouter. Đã kiểm tra Next.js build và Supabase PostgreSQL CRUD; chưa kiểm tra Supabase Auth/Storage hoặc browser E2E. Xem `docs/implementation.md` để biết giới hạn và checklist production.

## E. Cấu trúc
```
backend/app/db.py          models, session, bootstrap
backend/app/security.py    Supabase auth / local demo
backend/app/schemas.py     Pydantic input contracts
backend/app/extraction.py  image, storage, OpenRouter / Gemini REST
backend/app/learning.py    generator / evaluator
backend/app/main.py        FastAPI routes
backend/app/mcp_poc.py     image queue and draft endpoints for the optional MCP POC
backend/tests/             backend tests
frontend/app/              Next.js UI (JSX + CSS)
docs/implementation.md     phạm vi và checklist
```

### Ví dụ (tùy chọn)

Hiện `AUTO_DICTIONARY_EXAMPLES=false`: chỉ giữ ví dụ có trên ảnh hoặc do người dùng nhập, không gọi AI chọn ví dụ. Màn hình duyệt không hiện ô đáp án thay thế; ví dụ trống nằm trong mục “Thêm ví dụ”. Dữ liệu ví dụ/đáp án cũ vẫn được giữ. Phần tự tra bên dưới là tính năng thử nghiệm chỉ hoạt động khi cấu hình `AUTO_DICTIONARY_EXAMPLES=true`.

Loại từ viết tắt được chuẩn hóa (n/v/a/adj/adv). Khi bật tự bổ sung ví dụ, IPA và ví dụ dùng chung một lần tra Free Dictionary API cho mỗi từ trong ảnh. Với loại từ rõ ràng, một nghĩa có ví dụ được lấy trực tiếp; nhiều nghĩa mới gọi OpenRouter chọn mã nghĩa theo nghĩa tiếng Việt. Backend chỉ lấy câu nguyên bản từ từ điển. Nghĩa thiếu ví dụ vẫn được tính khi phân biệt nghĩa; không tìm được hoặc dịch vụ lỗi thì để trống. Giao diện hiện chỉ cho sửa hoặc bỏ câu ví dụ; không có dropdown chọn nghĩa.

Ví dụ được lưu kèm nguồn và cách chọn; khi sửa từ/nghĩa/loại từ/câu ví dụ, nguồn không còn khớp sẽ được bỏ. Với database đã có trên cloud, chạy migration cộng thêm cột nullable trước khi chạy backend mới (nạp DATABASE_URL bằng cấu hình riêng, không commit credentials):

```bash
cd backend
# Với môi trường production/session pooler đã được cấu hình:
.venv/bin/python -m app.migrate_examples
```

Local demo tự thêm cột khi khởi động, không thay đổi các từ đã lưu. Gợi ý chỉ áp dụng cho ảnh trích mới; ảnh cũ không tự được xử lý lại.

### Nhập ảnh và xem kết quả từng phần

Frontend dùng `POST /api/v1/sets/{id}/extractions/stream` (NDJSON): nhận nhóm 10 từ hoàn chỉnh từ stream OpenRouter, hiện ngay rồi cập nhật IPA/ví dụ phía sau. Có thể sửa/xóa trong lúc chờ; kết quả về sau không ghi đè trường đã sửa hoặc làm xuất hiện lại dòng đã xóa. Chỉ lưu sau khi ảnh đã xong hoặc có trạng thái partial khi đọc bị ngắt. Kết quả nhận được được lưu vào draft để mở lại. Endpoint JSON cũ vẫn hoạt động; Gemini trực tiếp chưa trả từ trước khi đọc xong.

Dictionary API được cache theo từ (tối đa 1.024 mục), không cache lỗi dịch vụ. Nếu không có IPA, app tra đúng mục từ CMU qua eng-to-ipa (giọng Mỹ; không sinh phiên âm cho từ lạ/cụm). Nguồn được ghi ở bản nháp. Thiếu loại từ chỉ tự bổ sung khi API có đúng một loại từ. Không có ví dụ đúng nghĩa thì vẫn để trống.

### Remote MCP: thử nghiệm xử lý ảnh trong ChatGPT

POC tùy chọn: upload ảnh trên website → yêu cầu ChatGPT lấy ảnh qua MCP → ChatGPT lưu bản nháp về website → người dùng duyệt và xác nhận. Luồng MCP không gọi OpenRouter, Gemini hoặc API tra từ điển. Website chưa thể tự khởi chạy lượt AI trong ChatGPT bằng MCP.

MCP mặc định tắt. Muốn bật cần cấu hình OAuth client riêng trên Supabase và env server trên cả hai project Vercel; không push `.env` local. Chỉ tài khoản chủ và client đã cấu hình được phép đọc ảnh trong hàng chờ MCP và ghi draft. Chưa xác minh xử lý ảnh thực tế trong ChatGPT Plus.

Xem [hướng dẫn cấu hình và kiểm thử MCP](docs/mcp-image-poc.txt). File [hook mẫu](docs/mcp-token-hook.example.sql) chỉ để cấu hình thủ công; ứng dụng không tự chạy SQL này.

Kiểm tra frontend và transport MCP:

```bash
cd frontend
npm ci
npm test
npm run build
# Sau khi deploy và bật MCP, kiểm tra metadata và OAuth challenge công khai:
npm run check:mcp
```
