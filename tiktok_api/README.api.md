# Chạy POC Product Discovery & Filtering

Nguồn: SandBase Search → SearchAPI Detail. Key đặt trong `.env`:

```dotenv
SANDBASE_API_KEY=...
SEARCHAPI_API_KEY=...
```

Không chia sẻ `.env`. CLI SandBase chính thức cần Node.js; flow tự gọi `npx @sandbaseai/cli` để kiểm tra quota và chạy Search khi thiếu cache. Không cần cấu hình MCP.

```sh
.venv/bin/python api_flow.py config.api.json --output output/demo
.venv/bin/python api_flow.py config.api.strict.json --offline --output output/demo-strict
```

Chỉnh file JSON:

- `search_keywords`: danh sách keyword bất kỳ, ví dụ `dầu gội thảo dược`.
- `include_keywords`: các cụm bắt buộc có trong dữ liệu sản phẩm.
- `exclude_keywords`: từ khóa/thành phần cần loại, ví dụ `SLS`, `triclosan`, `paraben`.
- `exclude_brands`: thương hiệu cần loại; không dùng tên shop làm brand.
- `filter_mode`: `keyword_screening` hoặc `strict_ingredient`.
- `max_pages_per_keyword`: 1–3 trang; giữ keyword/region và dùng offset/token API trả về.
- `max_detail_requests`: 0–15 Detail mới mỗi lượt. Các keyword được xét xen kẽ để chia đều cơ hội gọi Detail; Detail đã cache không tiêu giới hạn.
- `max_search_requests`: tùy chọn giới hạn Search mới cả lượt. Config demo mới giới hạn 2 Search và 5 Detail.

`--offline` chỉ đọc cache. Cache raw API ở `output/api-cache/`; flow cũng tái sử dụng response kiểm thử hợp lệ đã lưu. Cache Search mới dùng hash của keyword và số trang; không lấy keyword cũ thay keyword mới. Kiểm tra quota miễn phí trước và sau lượt mạng; không chạy V3 hoặc tiêu bonus.

Mỗi thư mục output có 4 JSON danh sách (discovered/matched/rejected/unknown), diagnostics và `matched_products.csv` UTF-8. JSON giữ nguồn bằng chứng, dòng nguyên văn có nhãn brand/thành phần, `ingredient_scope`, conflicts và listing trùng nguyên văn mô tả (`same_description_listing_ids`, chỉ đánh dấu, không loại).

UNKNOWN có `reason_code`: `PENDING_DETAIL`, `MISSING_DESCRIPTION`, `INSUFFICIENT_INGREDIENT_DATA`, `DATA_CONFLICT`. `Thành phần chính` là thông tin một phần; `Thành phần đầy đủ` chỉ là tuyên bố đầy đủ của nguồn, chưa tự chứng minh đạt toàn bộ tiêu chí. Screening MATCH chỉ là ứng viên vượt sàng lọc, không phải bảo đảm không chứa chất cấm.

Parser nhận heading thành phần có/không dấu hai chấm, đánh số, viết hoa và nội dung nhiều dòng; dừng tại heading mục khác. `ingredient_scope`: `complete_claim` (người bán công bố đầy đủ), `partial` (thành phần chính), `mentioned` (đề cập rời rạc), `unspecified` (nhãn không nói đầy đủ), `missing` (không có dữ liệu). Evidence giữ nguyên văn, dòng nguồn và `independently_verified=false`. Alias SLS = Sodium Lauryl Sulfate, SLES = Sodium Laureth Sulfate; hai chất được lọc riêng theo config.

Kết quả chốt sau sửa parser/thương hiệu: `validation/api-demo/parser-fix/screening/` và `strict/`, so sánh `before-after.json`. Tất cả được tính từ cache, không gọi API.

Kết quả đã lưu: `validation/api-demo/review-19/` và `validation/api-demo/fresh-keyword/`. Kiểm thử: `.venv/bin/python -m unittest discover -s tests -q`.
