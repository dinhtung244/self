# TikTok category scan V4

Input thực tế được truyền bằng `--keywords-file`: `scan_tiktok/category_keywords_generated.json`.
`tiktok_products/category_keywords.json` là snapshot đầu ra cũ, không phải file cần sửa cho lượt scan mới.

Config có 21 category ID và đúng 24 keyword. Giữ 20 giá trị string cũ; riêng `851848` chứa 4 record `{keyword, group}`: keyword cũ vẫn thuộc `nha_cua`, 3 keyword mới thuộc `tui_treo`. Parser vẫn đọc được định dạng 21 string trước đây. `source_category_id` lấy từ category gốc, không lấy từ nhóm nghiệp vụ.

Từ thư mục gốc dự án, chạy vét cạn với cache hiện có:

```sh
uv run --no-project --env-file .env --python .venv-web/bin/python \
  scan_tiktok/scan_tiktok_categories_v4.py \
  --categories-file scan_tiktok/category_discovery/categories.json \
  --keywords-file scan_tiktok/category_keywords_generated.json \
  --output scan_tiktok/tiktok_products \
  --resume --exhaust \
  --max-requests 1000 --budget-usd 1 --request-cost-usd 0.001 --yes
```

`SANDBASE_API_KEY` lấy từ `.env`, không đưa key vào command. Lệnh trên **có gọi Search API**; bước sửa và kiểm thử chỉ chạy offline, chưa thực thi lệnh này.

`0.001` là `pricing.base_price` trong metadata local `validation/api-providers/sandbase/inspect-search.json`, **chưa xác minh giá live**. Trước khi chạy thật, đối chiếu giá Search hiện hành trong SandBase Console; nếu giá cao hơn thì thay `--request-cost-usd` bằng mức giá hiện hành/giới hạn trên đã xác minh. Crawler không tự xác minh giá hay balance, không nạp tiền hoặc mua gói. Trần USD là ngân sách danh nghĩa theo đơn giá khai báo, không phải spending cap phía nhà cung cấp.

Với đơn giá khai báo $0.001, $1 cho phép tối đa 1.000 attempt cộng dồn trong thư mục output. Khi chuyển từ cache cũ, 63 attempt trước được tính bảo thủ là $0.063; còn tối đa 937 attempt mới. Tính cả request miễn phí, request lỗi và timeout như request có phí. `request_budget.json` được ghi trước mỗi request; resume không đặt lại ngân sách. Không xóa ledger hoặc đổi output nếu muốn tiếp tục dùng cùng trần $1, và không chạy song song hai tiến trình cùng output.

`--exhaust` bỏ giới hạn `--pages`, lần theo cursor cho đến khi hết kết quả, gặp lỗi hoặc hết ngân sách. Không đảm bảo vét hết 24 keyword trong $1. Chạy lại nguyên lệnh để resume: cache thành công không bị gọi lại, sản phẩm đã lưu không bị mất, Product ID và nguồn trùng được loại trùng. Cache cũ theo `group/index/page` được chuyển sang cache theo nội dung request với seed plan gốc. API trả 401/402/403/429 thì dừng lượt, không tự retry trong lượt đó.

Để kiểm tra kế hoạch mà không gọi API, dùng output mới và thêm `--plan-only` (không cần `--resume`). Phải giữ `--categories-file` và `--keywords-file` như trên để không gọi Category API hoặc LLM.

```sh
.venv-web/bin/python -m unittest discover -s tests -p test_category_scan.py -v
```

Tests chỉ replay JSON đã lưu và giả lập lỗi/cờ kết thúc để kiểm tra điều khiển luồng; không phải kết quả crawl mới. Không thay đổi `product_keywords.json` hoặc `facebook_search_plan.json`.
