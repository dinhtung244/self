# Product Research · `/research`

Tra cứu dataset offline: ngành hàng → listing TikTok → cluster → quảng cáo Facebook ứng viên. Trang không gọi SandBase, SearchAPI, AI hoặc crawler. Không tải media về server.

Trang `/` và flow sàng lọc hiện tại giữ nguyên; chỉ thêm link sang Research. Tất cả route Research, assets và API dùng chung `DEMO_USERNAME` / `DEMO_PASSWORD` qua middleware hiện có.

## 1. Chuẩn bị Neon

1. Mở [Neon Console](https://console.neon.tech/), tạo/chọn PostgreSQL project trên gói được phép sử dụng. Không cần mua gói cho bước cấu hình này; kiểm tra giới hạn của tài khoản trước khi import.
2. Trong **Connect**, chọn database và role, bật **Connection pooling** và sao chép PostgreSQL connection string. Giữ `sslmode=require` và các tùy chọn bảo mật do Neon cung cấp. Xem [hướng dẫn kết nối chính thức](https://neon.com/docs/connect/connect-from-any-app).
3. Thêm `DATABASE_URL` vào `.env` hoặc `.env.demo` bằng editor. Không gửi connection string trong chat, không đưa vào frontend hoặc commit. Environment thực tế được ưu tiên hơn file local.

```dotenv
DATABASE_URL=postgresql://USER:PASSWORD@HOST-pooler.REGION.neon.tech/DB?sslmode=require
```

Ví dụ trên chỉ là placeholder, không phải thông tin đăng nhập. `.env.example` cũng chỉ chứa placeholder. Không chép đè `.env` đang có key bằng file mẫu.

`DATABASE_URL` không bắt buộc cho trang sàng lọc cũ. Khi thiếu database, `/research` vẫn mở được và báo lỗi cấu hình rõ ràng; API trả 503. Không tự tạo database/auto-import trong Vercel Function.

## 2. Cài đặt và import local

Python 3.12, dùng virtualenv hiện có:

```sh
uv pip install --python .venv-web/bin/python -r requirements.txt
# Hoặc: .venv-web/bin/python -m pip install -r requirements.txt

# Bước này chỉ đọc local, không cần DATABASE_URL:
.venv-web/bin/python import_research.py --validate-only

# Sau khi đặt DATABASE_URL: tạo schema research và import trong một transaction.
.venv-web/bin/python import_research.py

.venv-web/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8765 --no-access-log
```

Mở `http://127.0.0.1:8765/research`, đăng nhập bằng tài khoản demo hiện có. Cần chỉ định thư mục khác thì dùng `--dataset /absolute/path/to/scan_tiktok`.

Importer đọc:

- `tiktok_products/all_products.json`.
- `research_prepared/product_clusters.jsonl`, `ads.jsonl`, `pages.jsonl`, `media_assets.jsonl`.
- `semantic_results/semantic_matches.jsonl`.
- `research_prepared/shopee_links.jsonl` nếu có, chỉ giữ landing link đã thu thập, không tìm kiếm Shopee.

Script không sửa file nguồn. Giữ các ID dạng text, kiểm tra foreign key và index thẻ creative trước khi ghi; upsert không sinh trùng khi chạy lại. Membership và bằng chứng matching của cluster được import sẽ được thay bằng dữ liệu nguồn hiện tại. Lỗi giữa chừng rollback toàn transaction. Không xóa các sản phẩm/cluster cũ không nằm trong lần import mới: đây là import cập nhật, không phải thao tác reset database.

Schema: `sql/research.sql`, gồm 7 bảng trong namespace `research`. PostgreSQL lưu URL và JSON bằng chứng, không lưu binary. Tên fanpage và media được ghép từ file nguồn khi import. Local dataset không nằm trong Git hoặc deployment; source và script Python vẫn được giữ.

## 3. Hành vi giao diện và API

- Danh sách luôn bao gồm listing chưa có cluster/ứng viên. Mặc định lượt bán giảm dần.
- Tìm tên có dấu hoặc không dấu, lọc giá, sắp xếp giá; phân trang 20 listing/trang, server tối đa 50.
- Quảng cáo phân trang 10/trang, server tối đa 20; loại trùng Ad ID, semantic score giảm dần, rồi fuzzy score, rồi Ad ID để thứ tự ổn định. Score thiếu xếp cuối.
- Thẻ `creative:N` dùng làm bằng chứng matching được giữ nguyên cùng nội dung, ảnh, link và index. Khi có thẻ matching, preview dùng đúng thẻ; không thay bằng một sản phẩm khác trong carousel.
- Điểm tương đồng không phải xác suất cùng sản phẩm. `matching_verified=false`: kết quả chỉ ở cấp loại sản phẩm, chưa xác minh cùng thương hiệu/model/SKU.
- Ngày và trạng thái hoạt động là dữ liệu tại lần thu thập, không xác nhận trạng thái hiện tại. Dataset không có timestamp thu thập đáng tin cậy thì không tự tạo timestamp đó; `imported_at` chỉ là thời gian nhập DB.
- Media CDN có thể hết hạn hoặc bị chặn. Browser chỉ tải preview từ CDN cho phép, video `preload=none`; lỗi có thông báo và link quảng cáo gốc. Backend không proxy hoặc kiểm tra từng URL bằng request mới.

API chỉ đọc, dùng chung Basic Auth:

```text
GET /api/research/categories
GET /api/research/products?category=nha_bep&q=binh&sort=sold_desc&page=1&page_size=20
GET /api/research/products/{product_id}/ads?page=1&page_size=10
```

`category`: `nha_bep`, `tui`, `nha_cua`. `sort`: `sold_desc`, `price_asc`, `price_desc`. Lọc giá: `min_price`, `max_price`. SQL dùng tham số, sort whitelist, transaction chỉ đọc và statement timeout. Không có endpoint import hoặc trả DSN/database diagnostics.

## 4. Kiểm thử

```sh
.venv-web/bin/python -m unittest discover -s tests -q
```

Tests tích hợp dataset thật chỉ chạy khi có `scan_tiktok` và `RESEARCH_TEST_DATABASE_URL` trỏ tới **database thử nghiệm riêng** có quyền tạo schema. Test sẽ import/upsert dataset vào database đó hai lần; không dùng database production. Không ghi URL vào lệnh shell/history; đặt bằng editor trong environment kiểm thử. Nếu chưa có cấu hình, 7 tests PostgreSQL sẽ skip; các test auth/validation và flow cũ vẫn chạy.

Có thể chạy toàn bộ suite bằng PostgreSQL tạm trên local, không cần Neon (dependency chỉ để kiểm thử, không deploy):

```sh
uv pip install --python .venv-web/bin/python embedded-postgres==18.6.3
.venv-web/bin/python tests/run_research_postgres.py
```

Runner tạo database tạm, import dataset thật, chạy suite rồi dừng/xóa database. Không gọi provider, không tiêu quota.

## 5. Deploy Vercel

1. Import dataset từ local vào Neon trước; không tải `scan_tiktok` lên Vercel.
2. Vercel Project → Settings → Environment Variables: thêm `DATABASE_URL` cho environment cần dùng (Preview/Production). Giữ các biến auth hiện tại. Research không cần key provider hoặc Redis, nhưng flow sàng lọc cũ vẫn cần các biến đó.
3. Deploy/redeploy với runtime Python 3.12 và `requirements.txt` đã cập nhật. Schema/script Python và assets Research phải có trong bundle; chỉ loại dataset/cache/generated files.
4. Kiểm tra chưa đăng nhập thì `/research` và các `/api/research/*` trả 401. Sau đăng nhập chọn lần lượt ba ngành hàng, xem phân trang, chọn listing có/không có quảng cáo. Không tiêu quota provider để kiểm thử Research.
5. Xác nhận trang `/` vẫn mở, kiểm tra regression local trước khi dùng lượt Search/Detail thật. Chỉ deploy lên gói hosting phù hợp mục đích sử dụng, không tự mua/nâng gói.

Chưa có `DATABASE_URL` của Neon thì chỉ xác nhận được PostgreSQL local; không coi đó là đã import hoặc kiểm thử deployment thực tế.

## Checkpoint V11 (17/12/2026)

`import_v11.py` đọc ZIP `scan_tiktok/research_final_v11.zip` và raw/checkpoint đã lưu bên cạnh; không chạy các script/README bên trong archive. V11 không chứa raw: cần `tiktok_products/all_products.json`, `facebook_checkpoint_v7.zip` và `matching_v8_results/results/candidate_matches.jsonl`.

```sh
# Chỉ đọc nguồn và checkpoint DB, xuất validation/research/v11-dry-run.json:
.venv-web/bin/python import_v11.py
# Sau khi đối chiếu dry-run, import transaction:
.venv-web/bin/python import_v11.py --apply
# Kiểm tra toàn bộ dataset trên PostgreSQL tạm, gồm import hai lần/giữ nhãn verified:
.venv-web/bin/python tests/check_v11_local.py
```

DB POC trước import có 1.706 listing, 16.386 ads, 341 cluster và 24.307 liên kết legacy; chưa có checkpoint phân loại V6/V9/V10. Vì vậy dùng full V11, không chồng các file delta.

Nguồn V11 có 93.539 listing, 41.364 ads, 690 cluster hoạt động + 55 cluster lịch sử `tui`; 67.235 nhãn chi tiết ứng viên, 9.542 chỉ category, 15.582 unknown và 1.180 nghi ngoài phạm vi. Các nhãn đều chưa duyệt độc lập. `research.classifications.verified=true` bảo vệ nhãn khi import lại. Raw, nhãn gốc và bằng chứng được giữ; không xóa membership/link legacy. View `effective_members` chọn phân loại hiện hành để link cũ không làm sai cụm hiển thị.

125.635 cặp V8 và 887 cặp phrase/context V11 được lưu ở `versioned_matches` theo khóa cluster/ad/method, cùng toàn bộ bằng chứng và page ID. Fanpage liên quan có thể suy ra từ ad/page trong từng cặp; không tạo dịch vụ hoặc matching mới. `effective_matches` giữ score/method tách biệt; không xếp các phương pháp theo một thang điểm chung và không coi score là xác suất trùng SKU. Liên kết legacy vẫn lưu ở bảng cũ; với cluster được V11 bao phủ, UI dùng bộ matching V11/V8 bàn giao thay cho kết quả POC.

Trang Research có bộ lọc tên, keyword cụm, category, shop, khoảng giá/lượt bán, trạng thái nhãn và có/chưa có ads ứng viên. `tui` chỉ là mục lịch sử. Không tự chạy crawler hay API provider khi import hoặc tra cứu. Legacy importer bị chặn trên DB đã có checkpoint versioned để tránh ghi đè view V11.

Thay đổi local cần được deploy cùng source/schema mới để giao diện public có các bộ lọc mới. Không dùng `RESEARCH_TEST_DATABASE_URL` trỏ vào DB thật; tests legacy phụ thuộc snapshot cũ có thể skip khi bộ dữ liệu local đã được thay bằng checkpoint mới.

## Sửa phạm vi hiển thị ngành hàng

Danh sách và số đếm mặc định dùng `effective_classifications.category_id` (classified_group), chỉ nhận `candidate_assigned`/`category_only_candidate`. `tui` không nằm trong selector mặc định. Unknown và outside-scope vẫn giữ nguyên trong DB, nhưng không xuất hiện trong danh sách ngành. Không dùng bảng membership nguồn để suy ra ngành phân loại.

`source_groups` lưu riêng các nhóm trong `sources` của raw crawler; bảng membership cũ có cả nguồn và nhãn bổ sung nên không được coi là nguồn crawler thuần. API trả `source_groups`, `classified_group` và nhãn/reason review riêng.

`fix_research_scope.py` chạy dry-run mặc định, `--apply` bổ sung provenance và review có bằng chứng từ `config.research-reviews.json`. Bảng review lưu nguyên nhãn V11 ban đầu; không sửa raw hoặc bảng nhãn gốc. Nhãn verified luôn ưu tiên, review không tự thành xác minh độc lập. `import_v11.py` tái sử dụng view này khi import lại.

Regression chỉ đọc: `.venv-web/bin/python tests/check_scope_readonly.py`. Đã rà soát top 30 mỗi ngành: có listing đa công dụng (ví dụ găng tay thực phẩm/spa) vẫn giữ nhãn ứng viên khi có công dụng phù hợp; không khẳng định đã xác minh toàn bộ taxonomy.
