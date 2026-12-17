# Mapping thôn cũ sang mới

Pipeline Python chạy từ hai danh mục Excel và các văn bản công khai do danh mục dẫn tới. Không dùng Search API hay LLM API trả phí. Kết quả có bằng chứng được lưu riêng với kết quả đủ điều kiện dùng tự động; **không xem toàn bộ mapping.csv là dữ liệu đã xác minh**.

## Dữ liệu thực tế

- `data/DonViHanhChinh2025.xlsx`: 37 sheet, 3.321 tiêu đề xã, 88.649 dòng thôn cũ.
- `data/DonViHanhChinh2026.xlsx`: 35 sheet, 3.321 tiêu đề xã, 48.030 dòng thôn mới.
- Đã đọc toàn bộ các sheet, kể cả `00` và các sheet phụ. Sheet phụ được giữ trong `raw_rows`, không cộng lặp vào danh mục thôn.
- Các mã hành chính giữ độ dài 2/5 chữ số. Unicode NFC, khoảng trắng và biến thể chính tả Hoà/Hòa được chuẩn hóa; không bỏ dấu tiếng Việt.
- `../xa-cu-moi.csv` là danh mục đối chiếu mã xã có sẵn trong dự án. Chỉ sửa mã làm việc khi tỉnh + tên xã có đúng một mã tham chiếu; giữ giá trị gốc, vị trí ô và hash tham chiếu. Lần chạy ban đầu sửa 189 tiêu đề mã sai/trùng. File Excel gốc giữ nguyên.
- Tên giống nhau trong cùng xã không đủ để xác định nguồn gốc. Trùng mã xã chưa giải quyết được sẽ chặn trích xuất cho mã đó.

## Cài và chạy

Python 3.11+; từ thư mục này:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pipeline import
.venv/bin/python -m pipeline seed --file config/additional_sources.csv
.venv/bin/python -m pipeline run --province 37 --poc --ocr
.venv/bin/python -m pipeline run --province 37 --ocr
.venv/bin/python -m pipeline run --ocr
.venv/bin/python -m pipeline export
.venv/bin/python -m pytest -q
.venv/bin/python scripts/validate_run.py --xlsx
```

Lần thực thi trong workspace này dùng interpreter đã cài sẵn `../vn-village-crawler/.venv/bin/python`. Không cần API key. `--province 37` lọc Ninh Bình; `--ward 14089` có thể lặp; `--poc` chọn Xuân Trường, Đồng Thái, Nghĩa Sơn, Giao Ninh.

Các bước có thể chạy riêng:

```sh
.venv/bin/python -m pipeline collect --workers 12
.venv/bin/python -m pipeline parse --ocr
.venv/bin/python -m pipeline extract
.venv/bin/python -m pipeline export
.venv/bin/python -m pipeline status
```

`collect` mặc định xử lý toàn bộ hàng đợi; `--limit N` dùng khi kiểm tra một batch. `--retry` thử lại lỗi tải/HTTP/robots; không tự vượt đăng nhập, CAPTCHA hoặc giới hạn truy cập. Tổng thời gian một lượt tải tối đa 180 giây. Sau một lần thu thập riêng, có thể chạy `scripts/process_queue.py` đồng thời để đọc tài liệu từng checkpoint rồi xuất báo cáo khi hết hàng đợi. Không chạy hai collector cùng một work directory.

Với HTML rất ít nội dung, `.venv/bin/python -m pipeline browser` thử Chrome headless bằng hồ sơ tạm, không đăng nhập. Cần Chrome đã cài; Playwright được khai báo trong requirements. Bộ đọc giữ robots và giới hạn tốc độ, không xử lý CAPTCHA. DOM được lưu riêng và gắn `rendered_html` vào văn bản trích xuất; trạng thái, hash và vị trí DOM nằm trong `documents.csv`. Sau bước browser, chạy lại collect/parse/extract/export để lấy phụ lục mới phát hiện.

Riêng CMS Huế, `.venv/bin/python -m pipeline cms` đọc endpoint lấy bài viết được JavaScript của chính trang khai báo. Đây là POST truy vấn nội dung công khai, không đăng nhập; lưu payload, response, hash và `cms_article` để truy vết. Bộ đọc chờ crawl-delay trước từng truy vấn và lấy tối đa 24 tệp/ảnh trong bài. Chạy collect/parse/extract/export tiếp để xử lý nguồn mới. Lần chạy này đã thử cả browser và CMS; browser có thể quá hạn do website yêu cầu chờ 20 giây cho mỗi request.

`--work PATH` đặt trước tên command để dùng SQLite/cache khác. Import phát hiện file đầu vào đổi hash sẽ dừng và yêu cầu work directory mới, tránh ghi đè nguồn gốc. Không xóa `work/` nếu cần resume.

## OCR tiếng Việt

PDF có lớp chữ được đọc trực tiếp; bảng có đường kẻ được xử lý bằng pdfplumber. DOCX dùng python-docx, XLSX dùng openpyxl, XLS cũ dùng xlrd, HTML dùng BeautifulSoup và hỗ trợ rowspan/colspan. Trên macOS, DOC cũ được textutil chuyển sang HTML trong thư mục tạm để đọc bảng; file DOC gốc vẫn được giữ. Trên hệ điều hành khác, các DOC chưa có converter được ghi lỗi riêng.

Với scan, ưu tiên Tesseract có dữ liệu `vie+eng`; trên macOS có thể dùng Apple Vision miễn phí, chạy hoàn toàn cục bộ:

```sh
swiftc -module-cache-path /private/tmp/vnm-swift-cache scripts/ocr.swift -o work/vision-ocr
.venv/bin/python -m pipeline parse --ocr
```

Vision chọn ngôn ngữ `vi-*` thực sự có trong máy (máy này trả về `vi-VT`). Nếu sandbox chặn tài nguyên đồ họa cần chạy lệnh OCR trong terminal được cấp quyền. OCR lỗi được lưu cảnh báo và có thể thử lại. Chữ OCR và tọa độ từng dòng được giữ trong JSON; mapping có dùng OCR luôn cần duyệt trực quan. Bảng scan có đường kẻ được phục hồi bằng đường biên raster và OCR boxes; chỉ mở rộng ô gộp khi hình học đường biên cho phép, không tự điền ô trống. Cache OCR cũ được nâng cấp layout mà không chạy OCR lại. JPG/PNG được dẫn trực tiếp cũng có thể đọc bằng OCR.

## Báo cáo XLSX

`scripts/build_report.mjs` tạo workbook bằng `@oai/artifact-tool`, có các tab Tổng hợp, Theo tỉnh, Theo xã, Tài liệu, Lỗi dữ liệu, PoC. Công thức độ phủ được tính trong workbook; liên kết nguồn là hyperlink thật. Preview từng tab nằm trong `work/previews/`.

Trong Codex, runtime Node và module đã được nối tại `scripts/node_modules`. Ngoài môi trường này, cần cung cấp runtime `@oai/artifact-tool` tương ứng để dựng lại workbook; có thể đặt `NODE_BINARY` tới Node muốn dùng. CSV/JSONL vẫn chạy bằng Python. Lệnh export báo lỗi rõ khi thiếu runtime báo cáo; `.venv/bin/python -m pipeline export --no-xlsx` chỉ xuất dữ liệu.

## Cách đọc output

- `mapping.csv`, `mapping.jsonl`: mỗi cặp nguồn–đích kèm nguyên văn bằng chứng, trang/bảng/dòng, URL, số văn bản, hiệu lực, hash, ID dòng Excel và phương pháp trích xuất. Cùng cặp có thể có nhiều nguồn, để giữ provenance.
- `coverage.csv`: đủ 3.321 xã; `old_with_evidence` đếm thôn có quan hệ kể cả phương án, `old_verified_ready` đếm thôn có ít nhất một quan hệ chính thức đạt tiêu chí, `old_without_mapping` đếm thôn chưa có quan hệ có bằng chứng.
- `documents.csv`: mọi URL đã xếp hàng, trạng thái tải/đọc, mã HTTP, lỗi, hash, đường dẫn và các xã gắn với nguồn.
- `unresolved.csv`: cả thôn chưa tìm thấy quan hệ và quan hệ có bằng chứng nhưng còn cần duyệt pháp lý/phạm vi/ngày hiệu lực, dự thảo, chia tách hoặc trùng tên.
- `report.xlsx`: tổng hợp tỉnh/xã và PoC. `summary.json` chứa số thực tế của lần chạy và kiểm tra hash hai file gốc.
- Bổ sung `province_summary.csv`, `old_villages.csv`, `new_villages.csv`, `input_issues.csv`, `source_urls.csv` để kiểm toán và xử lý tiếp.

`verification_status`:

| Giá trị | Ý nghĩa |
|---|---|
| `verified_official_document` | Nghị quyết/quyết định chính thức từ cổng nhà nước hoặc tệp đính kèm được cổng nhà nước dẫn tới, có số văn bản, ngày hiệu lực, phạm vi rõ; chưa phát hiện trùng tên hay xung đột. |
| `evidence_matched_requires_review` | Cặp khớp hai danh mục và có câu/bảng nguồn, nhưng còn thiếu điều kiện pháp lý hoặc cần xem lại OCR, tên trùng, phạm vi. |
| `proposal_evidence_only` | Nguồn là đề án, phương án, tờ trình hoặc dự thảo; chưa đủ thay nghị quyết cuối cùng. |
| `rejected_validation` | Không qua kiểm tra danh mục, phạm vi, hash hoặc bằng chứng; không tính vào độ phủ. |

Để dùng tự động, lọc đồng thời `verification_status == 'verified_official_document'` và `requires_review == false`. CSV ghi boolean dạng `True/False`; JSONL ghi boolean chuẩn. Quan hệ nhiều đích và chuyển một phần địa bàn vẫn cần thông tin địa chỉ chi tiết hơn để chọn nhánh; không chọn tùy ý. Nguồn có hiệu lực trước chu kỳ 2026 hoặc còn trong tương lai không được tự xác minh cho chuyển đổi hiện tại.

## Quy tắc và giới hạn

- Bảng trước–sau, câu sáp nhập/đổi tên/chia tách, câu “thành lập … trên cơ sở …” và câu giữ nguyên rõ ràng được hỗ trợ. Không tự nối theo tên giống nhau. Bảng không nêu toàn bộ/một phần địa bàn mang phạm vi `unknown` và cần duyệt.
- Không tạo tích Descartes khi cả hai phía có nhiều thôn. Mã xã hoặc tên thôn trùng phải được phân biệt bằng nguồn gốc trước khi dùng tự động.
- Trích xuất theo phạm vi xã; phụ lục chung cấp tỉnh dùng tiêu đề xã và dòng tiêu đề trong bảng, các phần chưa đủ rõ được bỏ lại.
- Metadata phân biệt dự thảo với văn bản chính thức; bài công bố không tự thay nghị quyết. Một phương án được thông qua bằng nghị quyết vẫn cần đọc nghị quyết chính thức.
- Để tự xác minh, phần tiêu đề trước căn cứ pháp lý phải xác lập nội dung sắp xếp/đổi tên/thành lập thôn hoặc tổ dân phố, tránh lấy nhầm quyết định về nhân sự hay tổ công tác có cùng tên số.
- Website chặn robots, trả 401/403/429, mạng xã hội cần đăng nhập hoặc tài liệu thiếu được ghi lại và chuyển sang xã khác. Robots trả 4xx được xử lý theo RFC 9309 §2.3.1.3; điều đó không cho phép vượt 403 của tài liệu thực.
- Tải tối đa 40 MB/tệp, giới hạn bung ZIP 300 MB, tối đa hai cấp đính kèm và 12 liên kết/trang, chờ ít nhất 1,5 giây/host, tôn trọng crawl-delay và Retry-After. Những giới hạn này có thể để lại phụ lục chưa thu được; cần xem `documents.csv` và coverage thay vì suy ra đã đủ toàn quốc.
- Đã có bước trình duyệt bổ sung; trang JavaScript vẫn có thể thiếu nội dung hoặc quá hạn do giới hạn tài nguyên/truy cập. Bảng scan phức tạp hoặc nội dung ngoài các cấu trúc đã hỗ trợ được giữ nguồn để rà soát, không đoán quan hệ.
- `input_issues.csv` là nhật ký phát hiện, gồm cả lỗi mã gốc đã được sửa trong danh mục làm việc; không phải mọi dòng đều là lỗi đang còn hoạt động.

## Cấu trúc và checkpoint

`pipeline/inputs.py` → nhập/kiểm mã; `download.py` → HTTP/robots/attachment; `parse.py` → văn bản/bảng/OCR; `extract.py` → quan hệ có bằng chứng; `export.py` → kiểm chứng/độ phủ/báo cáo; `core.py` → Pydantic/SQLite/chuẩn hóa.

SQLite WAL lưu từng bước trong `work/state.sqlite3`. File gốc deduplicate theo SHA-256 tại `work/raw/`; `work/by_province/<tỉnh>/<xã>/<document_id>.json` trỏ tới bản gốc, giữ URL riêng dù nội dung giống nhau. `work/text/<sha>.json` lưu văn bản theo trang, bảng và OCR boxes. Không tải lại URL thành công, không đọc lại cache cùng phiên bản parser; phiên bản trích xuất riêng cho phép sửa logic rồi chạy lại trên cache. Log đầy đủ trong `work/logs/`.

Các test kiểm tra nhập mọi sheet và ba kiểu URL, giữ nguyên hash, resume, Unicode/mã, tên số 1/10/11, trùng tên, bảng nối trang, đảo thứ tự câu pháp lý, chia/nhập một phần, bỏ quan hệ nhiều–nhiều không rõ, và robots/URL an toàn.
