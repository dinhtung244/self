# Lightning · Product Discovery & Filtering Demo

Trang mới **[Product Research](/research)** tra cứu listing TikTok → quảng cáo Facebook từ dataset offline bằng PostgreSQL. Không gọi API provider cho trang này. Xem [hướng dẫn cấu hình Neon, import, chạy local và deploy](README.research.md).

Web một trang tiếng Việt + FastAPI, dùng engine `api_flow.py`: SandBase Search → loại trùng/pre-filter → SearchAPI Detail → merge/evidence → lọc → JSON/CSV. Bộ lọc dùng chung ở `product_filter.py`; không gọi sitemap/crawler PDP, không tải media.

## Chạy local

Yêu cầu Python **3.12** (đúng runtime deploy):

```sh
python3.12 -m venv .venv-web
.venv-web/bin/python -m pip install -r requirements.txt
cp .env.example .env
# Điền key và DEMO_USERNAME / DEMO_PASSWORD bằng editor, không commit.
.venv-web/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8765 --no-access-log
```

Mở http://127.0.0.1:8765. Tất cả trang, assets và endpoint yêu cầu HTTP Basic Auth. Mật khẩu tối thiểu 12 ký tự; thiếu cấu hình thì app từ chối phục vụ. Với workspace hiện tại, key vẫn ở `.env`; tài khoản demo đã sinh ngẫu nhiên nằm trong **`.env.demo`** (local tự đọc file này, không deploy/commit). Không ghi đè file key đang có khi làm theo ví dụ trên.

Input hỗ trợ các từ khóa (mỗi dòng một mục), cụm bắt buộc, chất/từ khóa và brand cần loại; 2 chế độ lọc. Server giới hạn tối đa **2 trang Search tổng cộng** và **5 Detail mới mỗi lượt**: 1 keyword × 2 trang hoặc 2 keyword × 1 trang. Có thể giảm ngân sách ở form nhưng không tăng quá trần server. Không có endpoint gọi tự do provider, V3 hay nạp tiền.

`keyword_screening`: MATCH chỉ là ứng viên vượt sàng lọc theo nội dung hiện có. `strict_ingredient`: thiếu bằng chứng cần thiết thì UNKNOWN. Thành phần đầy đủ do người bán công bố không phải kết quả kiểm nghiệm độc lập. UI giữ từng nguyên nhân UNKNOWN và bằng chứng nguyên văn.

## Environment phía server

| Biến | Mục đích |
|---|---|
| `SANDBASE_API_KEY` | Key Search, bắt buộc |
| `SEARCHAPI_API_KEY` | Key Detail, bắt buộc |
| `DEMO_USERNAME`, `DEMO_PASSWORD` | Đăng nhập giao diện và toàn bộ backend |
| `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN` | Khóa dùng chung và sổ ngân sách trên Vercel; dùng tài khoản đã có/được phép, không tự mua |
| `DEMO_MAX_SEARCH_REQUESTS` | Giới hạn đặt trước Search/ngày, mặc định 10 |
| `DEMO_MAX_DETAIL_REQUESTS` | Giới hạn đặt trước Detail/ngày, mặc định 20 |
| `DEMO_MAX_TOTAL_DETAIL_REQUESTS` | Trần Detail tổng cho demo, mặc định 20; không tự cấp lại |

Production chỉ đọc API key từ environment, không đọc `.env`. Không đưa giá trị bí mật vào frontend. Basic Auth chỉ dùng qua HTTPS khi chia sẻ ngoài máy.

Local một máy dùng khóa file và ledger `.demo-state/`; không chạy nhiều Uvicorn worker trên các máy khác nhau với chế độ này. Vercel **bắt buộc Redis dùng chung** vì có nhiều instance. Nếu thiếu/mất Redis hoặc mất lock, backend dừng trước call dữ liệu mới; không fallback khóa in-memory. Redis Lua giữ lock một lượt/nhóm provider keys, đặt trước ngân sách nguyên tử và chỉ owner được xóa khóa. Không dùng Redis để lưu tài khoản hoặc dữ liệu sản phẩm.

Ngân sách được đặt trước theo giới hạn lượt, **không hoàn lại phần chưa dùng** (bao gồm cache hit) để tránh vượt ngân sách khi timeout/crash. Lượt dừng bất thường có thể giữ khóa tối đa 15 phút. Khi hết trần tổng, người quản lý phải kiểm tra quota/provider usage trước khi điều chỉnh. Không tự động gọi lại các request dữ liệu bị timeout. Để tránh các ứng dụng khác cùng tiêu quota, nên dùng provider workspace/key dành riêng demo; khóa ứng dụng không khóa được các công cụ khác ngoài demo.

SandBase quota/eligibility được đọc qua đúng hai **công cụ kiểm tra không tính phí** của interface HTTP chính thức (`sandbase_account`, `sandbase_inspect` ở `/v1/mcp`), giống CLI trước đây. Dữ liệu Search vẫn gọi REST `/v1/api/tiktok/shop-web/search-products-list`; Detail gọi SearchAPI REST. Đây chỉ là client kiểm tra quota, không dựng MCP server/Agent và không cần Node/npx trên runtime Python. Không chạy `sandbase_run` hoặc endpoint trả phí V3 từ web. SearchAPI được kiểm tra credit trước từng Detail, chỉ chấp nhận tài khoản trial (`monthly_allowance=0`). Nếu không xác minh quota miễn phí thì dừng.

## Cache và filesystem

Vercel dùng filesystem chỉ đọc, `/tmp` là scratch, **không lưu bền vững**. Kết quả mỗi lượt nằm trong thư mục tạm và bị xóa sau khi trả response; JSON/CSV hiển thị/tải ngay trong browser. Cache `/tmp/tiktok-web-cache/<account-hash>/` chỉ giúp instance còn ấm, không được dùng làm ledger hoặc bảo đảm không crawl lại sau cold start. Thiếu cache luôn phải kiểm tra quota/lock như lượt mới. Không deploy cache local, raw response kiểm thử, media, `.env` hoặc script nghiên cứu. Nếu cần lưu kết quả, tải CSV trước khi đóng tab.

## Deploy Vercel

1. Dùng workspace có quyền deploy và gói phù hợp mục đích sử dụng. [Hobby chỉ cho mục đích cá nhân, phi thương mại](https://vercel.com/docs/limits/fair-use-guidelines); demo công việc cho Lightning cần gói phù hợp, không tự nâng cấp/mua gói.
2. Đăng nhập: `npx vercel login`; tạo/link project qua `npx vercel link`. Không chạy trên workspace/gói chưa xác nhận phù hợp.
3. Cấu hình các biến trên trong Vercel Project → Settings → Environment Variables. Đặt cả khóa dùng chung; không paste key vào chat hoặc commit.
4. Preview: `npx vercel deploy`. Chỉ publish production sau khi preview đã được kiểm tra và budget được duyệt: `npx vercel --prod`.
5. Kiểm tra cả GET `/` và POST `/api/run` đều 401 khi chưa đăng nhập. Sau đăng nhập chạy 1 keyword mới, **1 trang / 1–2 Detail**, xem quota trước/sau, tab và CSV. Không lặp lại request đã có kết quả chỉ để kiểm thử.

Entrypoint `app.py`, `.python-version=3.12`, dependencies tối thiểu được pin. `vercel.json` đặt thời gian Function 300 giây; provider adapter dùng deadline khoảng 220 giây, timeout hữu hạn và không retry dữ liệu. [FastAPI/Vercel](https://vercel.com/docs/frameworks/backend/fastapi), [Python runtime](https://vercel.com/docs/functions/runtimes/python), [duration](https://vercel.com/docs/functions/configuring-functions/duration). Các URL/cấu hình đã kiểm tra ngày 14/12/2026; kiểm tra lại giới hạn của workspace khi deploy. Do streaming, trạng thái lỗi có thể nằm trong event `type=error` dù HTTP ban đầu là 200; UI xử lý event này.

**Trạng thái hiện tại:** web local chạy thật thành công. Token Vercel lưu trên máy bị API trả `403 invalidToken`; chưa có Redis REST credentials và chưa xác nhận plan. **Chưa có deployment URL; chưa kiểm thử cloud**. Không thay kết quả local thành tuyên bố deploy thành công.

## Kiểm thử và dữ liệu thực tế

```sh
.venv-web/bin/python -m pip install -r requirements-dev.txt
.venv-web/bin/python -m unittest discover -s tests -q
```

44 tests PASS trên Python 3.12: bộ lọc/fixtures thực tế, auth toàn bộ routes, CSRF origin, trần input/server, fail closed trên Vercel, lock/ledger local, thực thi Lua Redis bằng giả lập để kiểm tra nguyên tử/ngân sách/owner, CSV injection, lỗi không lộ key. Redis ngoài mạng/Vercel chưa kiểm thử vì chưa có cấu hình.

[Kiểm thử HTTP local thật](validation/web-demo/local-result.json): keyword **dầu gội bồ kết**, **1 Search + 2 Detail mới**, 30 ID → **2 MATCH screening / 0 REJECTED / 28 UNKNOWN chưa lấy Detail**; Search quota **89 → 88**, Detail **69 → 67**. Đây là dữ liệu từ provider thật qua app có đăng nhập. Kiểm tra UI dùng phát lại chính response này để không tiêu thêm quota; xác nhận desktop/mobile, lọc nhóm và tải CSV, không coi phát lại UI là request provider mới. [Ảnh giao diện](validation/web-demo/desktop-result.png).

## Dọn mã

`product_filter.py` giữ nguyên các quy tắc đã kiểm thử và được cả web/CLI dùng chung. Tách credential helper ra `provider_support.py` để runtime không import thư mục nghiên cứu hoặc scraper. Đã bỏ các script probe/retry API tạm và cache Python dư; `scraper.py`, legacy CLI, fixtures và raw evidence cần cho regression được giữ local, loại khỏi bundle Vercel. CLI API trước đây: [README.api.md](README.api.md). Browser fallback cũ chỉ cần khi chủ động dùng `requirements-legacy.txt`; không cài trong web/runtime deploy.

## GitHub và dữ liệu không commit

Repository chỉ chứa mã nguồn, config mẫu và fixtures parser tối thiểu. `.env`, `.env.demo`, cache/media, raw API response và các báo cáo sinh trong `validation/` không được đưa lên GitHub. Một số link bằng chứng ở trên chỉ có trong workspace kiểm thử gốc. Khi clone mới, những regression test cần bộ dữ liệu local này sẽ báo **skipped**; xem `tests/README.md`. Các kiểm tra không phụ thuộc raw response vẫn chạy bình thường. Không coi test bị skip là một lần kiểm thử API thật.
