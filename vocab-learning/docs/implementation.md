# Implementation notes — v0.1

## Quyết định khác baseline
- Giữ Next.js/FastAPI/SQLAlchemy/Supabase/OpenRouter, nhưng dùng JSX + CSS thường, React state và fetch để giảm dependency. Chưa tích hợp TypeScript, shadcn/ui, Tailwind, Zustand, TanStack Query. Luồng học dùng một trang chính; MCP có route HTTP và trang OAuth consent riêng.
- Local SQLite single-user demo, khởi tạo tự động. Production PostgreSQL private schema. Dùng ID chuỗi UUID và SQLAlchemy JSON portable thay cho UUID/JSONB PostgreSQL-specific. user_id xác thực qua Supabase Auth nhưng chưa tạo cross-schema FK auth.users.
- Thay Alembic bằng bootstrap script cho phiên bản đầu; cần migration thật trước khi nâng cấp schema. Đã có npm lockfile để giữ phiên bản frontend đã cài và kiểm tra build.
- OpenRouter/Gemini REST API + Pydantic thay SDK để giảm dependency; model chỉnh được qua env.
- Bảy bảng nghiệp vụ (thêm import_usage để giới hạn AI 20 lần/tài khoản trong 24 giờ). Không cần worker/Celery/Redis. Production dùng advisory lock cho quota; SQLite demo không thiết kế cho concurrent users.
- Flashcard lưu batch khi hoàn thành, chưa lưu khi đóng tab giữa chừng. Quiz chỉ lưu đáp án khi submit; mở lại quiz đang làm sẽ bắt đầu với đáp án trống. Dữ liệu bộ từ, kết quả đã nộp được lưu.
- Matching dùng dropdown, không kéo thả. Điểm từng cặp; câu hoàn toàn đúng tính 1 vào correct_count. Cloze chỉ hỗ trợ exact surface form (không tự chia từ). Lọc distractor dựa trên dữ liệu nghĩa/đáp án đã biết, chưa bảo đảm loại hết đồng nghĩa. Luồng import provider tự bổ sung IPA còn thiếu bằng Free Dictionary API, giữ nguồn/các cách đọc trong draft JSON; chưa có TTS. Tra theo nhóm tối đa 4 request đồng thời, deadline 24 giây và cache có giới hạn; timeout/không có IPA không làm hỏng import. Nguồn IPA lưu theo draft; xóa ảnh nguồn sẽ xóa metadata nguồn tương ứng. Luồng MCP không gọi tra từ điển.
- CRUD set và từ, import drafts, retry, flashcard progress, quiz snapshot, submit idempotent, retry sai, history. Chưa hỗ trợ sharing, FSRS, search nâng cao, AI tutor. Một số trường metadata/constraints đã đơn giản hóa so với thiết kế ban đầu.
- Storage/DB không có distributed transaction; lỗi giữa hai bên có thể để ảnh mồ côi hoặc metadata ảnh không còn file. Cần cleanup/reconciliation trước khi mở rộng. Không có backup tự động trong code. Backend error format dùng FastAPI detail, chưa custom toàn bộ error codes.

## Checklist trước khi gửi link cho người dùng
1. `npm install && npm run build` frontend; thử đăng nhập, tạo bộ từ và tất cả loại quiz trên browser.
2. Khởi tạo DB Supabase; xác minh schema không exposed, private bucket, CORS. Thử hai tài khoản kiểm tra cách ly dữ liệu.
3. Kiểm tra model/quota OpenRouter; dùng ảnh vở thật, đánh giá từng cặp từ–nghĩa, ảnh mờ và retry. Không mặc định AI đọc đúng 100%.
4. Deploy hai project Vercel; kiểm tra log, function timeout, payload và database pooler. Thử upload, retry, xóa ảnh nguồn và nộp quiz trên cloud.
5. Tắt public signup, bảo vệ key, chỉ dùng account của mình. Đăng nhập và học trên máy khác để kiểm tra persistence.
6. Sau npm install tạo lockfile, pin dependencies theo version đã test. Trước schema change cần thêm Alembic migration, sao lưu DB và kiểm thử rollback.

## Reference repositories (ideas only)
- https://github.com/quenti-io/quenti — study set, term/progress separation
- https://github.com/hwgilbert16/scholarsome — simple data modeling
- https://github.com/zyronon/TypeWords — quiz distractors, keyboard learning UX

## Documentation
- https://vercel.com/docs/frameworks/backend/fastapi
- https://supabase.com/docs/guides/database/connecting-to-postgres
- https://supabase.com/docs/guides/storage/serving/downloads
- https://ai.google.dev/gemini-api/docs/structured-output

## Ví dụ từ từ điển
- Giữ nguyên câu trên ảnh. Chuẩn hóa loại từ; không đoán khi thiếu hoặc nhập nhiều loại từ.
- Một nghĩa sau khi lọc loại từ: lấy nguyên ví dụ nếu có. Nhiều nghĩa: OpenRouter chỉ chọn ID, cho phép không chọn. Không lấy câu do model tạo.
- Khi bật bổ sung ví dụ: dùng chung lần tra với IPA, tối đa 4 request song song/24 giây cho mỗi nhóm từ điển và dùng cache có giới hạn; chọn nghĩa gọi một batch OpenRouter, timeout 30 giây.
- Lưu `example_source` JSON nullable độc lập với ảnh nguồn. Migration `python -m app.migrate_examples` có thể chạy lại; demo tự áp dụng khi startup. Production phải chạy migration trước khi dùng backend mới.
- Chưa có bảo đảm khớp nghĩa 100%; gợi ý luôn có định nghĩa/nguồn để duyệt. Chỉ áp dụng cho ảnh trích mới.

## Đọc ảnh từng phần
- OpenRouter streaming JSON, chỉ phát object từ vựng hoàn chỉnh theo nhóm 10; không chia một kết quả hoàn tất để giả lập streaming. Giảm reasoning effort xuống low cho luồng đọc ảnh.
- Request streaming giữ kết nối mở; producer đọc ảnh và một worker tra bổ sung, iterator duy nhất ghi DB. Không dùng worker nền rời request/serverless. Stream ngắt giữ bản nháp partial và thông báo đọc chưa hết; không đánh dấu thành công giả.
- Request không có khả năng resume chính xác vị trí đọc; partial có thể lưu các mục đã nhận hoặc dùng Retry. Không có hạ tầng job queue/durable worker.
- Tra từ điển theo nhóm: 4 request song song, deadline 24 giây mỗi nhóm; kết quả thành công cache 24 giờ, không có mục cache 5 phút, lỗi không cache. CMU là fallback IPA giọng Mỹ, dựa trên mục từ cố định, không LLM.
- UI merge theo ID hàng, giữ dirty fields/tombstones khi enrichment về sau. Lưu metadata nguồn ví dụ chỉ khi nội dung vẫn khớp.

## Thu gọn màn hình nhập
- Tắt mặc định tự bổ sung ví dụ từ từ điển (`AUTO_DICTIONARY_EXAMPLES=false`); không gọi OpenRouter chọn nghĩa khi nhập. Giữ xử lý IPA, chuẩn hóa loại từ và đọc ảnh theo nhóm.
- Giữ ví dụ có trên ảnh hoặc đã lưu, không xóa dữ liệu cũ. Ví dụ trống là mục thu gọn tùy chọn; bỏ các khối gợi ý/lỗi ví dụ trên mỗi từ.
- Bỏ ô nhập đáp án thay thế khỏi giao diện, giữ dữ liệu `accepted_answers` khi sửa/lưu để không mất đáp án cũ. Bảng từ chỉ hiện cột ví dụ khi bộ có ví dụ.

## Remote MCP POC
- Giữ MCP adapter ở Next.js; thao tác storage/database và kiểm tra ownership ở FastAPI. Ba tools: liệt kê ảnh chờ, trả nội dung ảnh, ghi draft; không expose xóa, commit hoặc sửa tiến độ.
- Tắt mặc định; cần OAuth token đúng audience/client/chủ tài khoản và secret server-to-server. OAuth client không được dùng các endpoint CRUD thông thường.
- Dùng lại `source_documents`, trạng thái `mcp_pending`; không cần bảng mới. Chưa kiểm chứng host ChatGPT Plus thực sự đưa ảnh tool result vào model. Chi tiết cấu hình và acceptance test: `docs/mcp-image-poc.txt`.
