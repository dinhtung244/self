# VN Village Mapping Crawler — PoC

Thu thập văn bản công khai về sắp xếp thôn/xóm/ấp/bản/buôn/khóm/khu phố/tổ dân phố năm 2026. Tìm nguồn theo tỉnh trước, sau đó theo xã. Lưu bản gốc, nguồn và ứng viên mapping để kiểm chứng. **Không phải dataset hoàn chỉnh, không tự động xác nhận địa chỉ giao hàng.**

## 1. Cài đặt (macOS / Linux, Python 3.11+)

```bash
cd vn-village-crawler
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Sửa `.env` (không commit file này). Không cần API key cho seed, collect, parse, ingest, export. `discover` cần Brave Search API key; `extract` cần OpenAI API key và model hỗ trợ Structured Outputs (mặc định `gpt-4.1-mini`, có thể thay). ChatGPT Plus không bao gồm API billing. Các lượt tìm kiếm và gọi LLM có thể tính phí; mỗi lệnh có `--limit` để kiểm soát.

## 2. Chạy thử không cần API key

```bash
python -m crawler seed --province 'Gia Lai'
python -m crawler collect --province 'Gia Lai' --limit 5
python -m crawler parse --province 'Gia Lai'
python -m crawler export
python -m crawler status
```

Thay `Gia Lai` bằng `Quảng Ngãi`, `Ninh Bình`, `Thanh Hóa`, `Hà Tĩnh`, `Đồng Nai`. Các seed là đường dẫn đã tìm được khi nghiên cứu, không phải cam kết còn truy cập được. Gia Lai là bảng HTML; Quảng Ngãi là PDF phụ lục; Ninh Bình có cả đề án xã và danh mục thôn mới. Đọc `work/exports/documents.csv` và `work/text/*.json` để kiểm tra trước khi gọi model.

Mặc định mỗi lần chỉ tải tối đa 50 URL, đi theo file đính kèm tối đa 1 cấp (25 link/trang), cách nhau ít nhất 1.5 giây mỗi host, tôn trọng robots.txt. Không vượt CAPTCHA, paywall hoặc xác thực. HTTP 403/429, robots không đọc được và file không hỗ trợ được báo lỗi. Có thể thử lại với `collect --retry` khi được phép. Nếu có tài liệu công khai bạn tải thủ công hợp lệ:

```bash
python -m crawler ingest --province 'Ninh Bình' --ward 'Xã Xuân Trường' \
  --url 'https://s3-cdn.ninhbinh.gov.vn/nbportalcdn/tenant-xuantruong1/ttr-to-chuc-sap-xep-lai-thon-1781682321-469903.pdf' \
  --file ~/Downloads/ten-file.pdf --kind proposal
python -m crawler parse --province 'Ninh Bình'
```

Thay đường dẫn file bằng file thực tế. Không dùng lệnh này để né hạn chế truy cập. Nếu PDF scan không có text và bạn cần OCR:

```bash
brew install tesseract tesseract-lang
export TESSDATA_PREFIX="$(brew --prefix)/share/tessdata"
python -m crawler parse --province 'Ninh Bình' --ocr
```

Kiểm tra `tesseract --list-langs` có `vie` và `eng`. OCR PyMuPDF phụ thuộc bản cài đặt Tesseract; nếu lỗi, kiểm tra log và tessdata. Bảng scan vẫn cần review, OCR không đảm bảo giữ bố cục.

## 3. Trích xuất mapping với LLM

```bash
python -m crawler extract --province 'Gia Lai' --limit 5
python -m crawler export
```

`--limit` giới hạn số chunk gọi model, không phải số tài liệu hay token. Chạy lại để xử lý phần tiếp theo; chunk đã thành công được bỏ qua, lỗi chỉ chạy lại với `--retry`. `--model` cho phép đổi model. Các tài liệu loại `current_catalog` không được trích thành mapping. LLM nhận văn bản nguồn công khai; không đưa tài liệu có thông tin cá nhân hoặc hồ sơ khách hàng vào công cụ. Nếu dùng một endpoint tương thích OpenAI khác, cần hỗ trợ JSON schema strict và tự kiểm tra chính sách dữ liệu.

Schema chứa `old_village`, `new_village`, `ward`, `old_ward`, `relation`, `scope_detail`, `document_status`, số hiệu, ngày hiệu lực, evidence. Mỗi quan hệ là một bản ghi; một thôn chia thành nhiều thôn sẽ có nhiều bản ghi. Bằng chứng phải tồn tại trong đoạn tài liệu, chứa cả hai tên. Đây chỉ là kiểm tra cú pháp và sự hiện diện, không chứng minh diễn giải đúng. Tất cả ứng viên chưa được duyệt có `needs_review`, hoặc `rejected` nếu không qua kiểm tra; **không có bản ghi tự động approved**.

## 4. Tìm nguồn mới cho toàn quốc

### Tải danh mục xã/phường tham chiếu

```bash
python -m crawler catalog
```

Tải `xa.csv` của Địa Chỉ Việt (diachiviet.com), CC BY 4.0, https://github.com/HuyChuong/vietnam-administrative-units (nguồn: https://diachiviet.com/du-lieu-mo/). Tệp nguồn lưu `work/catalog_source.csv`; lưu snapshot riêng để tái lập. Mặc định lấy nhánh main; có thể dùng `--url` với URL commit đã pin hoặc `--file /path/xa.csv`. Cần đối chiếu dữ liệu và phiên bản hành chính với nguồn chính thức. Catalog có mã xã 5 ký tự, tỉnh và tên xã. Có thể dùng CSV riêng với header `ward_code,province,ward`. Ví dụ sẵn trong `config/wards_example.csv`.

### Tìm tài liệu tỉnh

```bash
python -m crawler discover --level province --province 'Ninh Bình' --limit 3
python -m crawler collect --province 'Ninh Bình' --limit 20
python -m crawler parse --province 'Ninh Bình'
python -m crawler extract --province 'Ninh Bình' --limit 10
python -m crawler export
```

Bỏ `--province` để duyệt 34 tỉnh, thành trong danh sách cấu hình (tên không kèm loại tỉnh/thành để giảm lỗi khi thay đổi phân loại). `discover --level province --limit 102` tạo tối đa 3 truy vấn/tỉnh chưa cache, bao gồm phương án, phụ lục và danh sách tổ bảo vệ an ninh. Search API chỉ là bước phát hiện URL, snippet không được sử dụng làm bằng chứng. Chỉ tải host HTTPS `*.gov.vn` và `*.thuvienphapluat.vn`; không crawl toàn bộ Internet. Cần kiểm tra điều khoản sử dụng từng nguồn và quyền tái sử dụng; không phát hành lại toàn văn bên thứ ba nếu không có quyền.

### Tìm nghị quyết cấp xã

```bash
python -m crawler discover --level ward --province 'Ninh Bình' --ward 'Xuân Trường' --limit 3
python -m crawler collect --province 'Ninh Bình' --limit 10
python -m crawler parse --province 'Ninh Bình'
python -m crawler extract --province 'Ninh Bình' --limit 10
python -m crawler export
```

Bỏ `--ward` để quét toàn bộ xã của tỉnh trong catalog. Bỏ cả `--province` để quét cả nước theo từng batch (giữ `--limit` nhỏ trước khi đo chi phí). `--unmatched-only` có thể bỏ qua các xã có baseline đầy đủ và đủ ứng viên final_resolution theo tên; đây là **heuristic chưa xác minh**, nên không dùng để thay thế kiểm tra chính thức. Chạy pipeline tuần tự, không chạy nhiều process cùng workdir. Crawler hiện chưa có adapter Playwright hoặc adapter từng CMS; URL tài liệu không được search index và trang JS-heavy sẽ cần thêm adapter/nguồn seed.

## 5. Baseline VuiZ (tùy chọn)

VuiZ API docs: https://diachi.vuiz.net/api/docs. Endpoint `/api/villages?ward_code=` là danh mục theo cơ cấu xã năm 2025; **không coi là danh mục mới 2026** và độ phủ toàn quốc chưa kiểm chứng. Mặc định chỉ truy vấn 1 xã/lệnh. API docs yêu cầu liên hệ quản trị viên cho xử lý hàng loạt; xin phép và cấu hình key/header theo hướng dẫn họ cung cấp trước khi dùng `--allow-bulk`.

```bash
python -m crawler baseline --wards config/wards_example.csv --limit 1
python -m crawler export --wards config/wards_example.csv
```

Khi đã có quyền và catalog đầy đủ: `python -m crawler baseline --province 'Ninh Bình' --limit 10 --allow-bulk`. Không đoán mã thôn của VuiZ là mã chính thức. Chương trình dừng batch nếu gặp 401/403/429.

## 6. Output

| File | Công dụng |
|---|---|
| `work/state.sqlite3` | Queue tài liệu, search cache, extraction state, baseline |
| `work/raw/` | File nguyên gốc, tên theo SHA-256 |
| `work/text/` | Nội dung từng trang/sheet và cảnh báo OCR |
| `work/exports/documents.csv` | Registry URL, trạng thái tải/parse, lỗi, hash, nguồn cha |
| `work/exports/mapping_candidates.csv` | Ứng viên mapping (UTF-8 BOM, mở được Excel) |
| `work/exports/mapping_candidates.jsonl` | Dữ liệu nguyên dạng cho ETL |
| `work/exports/coverage.csv` | Mức phủ *theo tên ứng viên*, không phải độ chính xác đã kiểm chứng |
| `work/exports/extraction_log.csv` | Trạng thái từng chunk |

Mỗi lệnh sử dụng cùng thư mục `work` để resume. `python -m crawler --work work_gialai status` là cách tạo vùng dữ liệu riêng (đặt `--work` trước subcommand). Nếu muốn thử lại toàn bộ với logic mới, dùng workdir mới để giữ nguyên provenance.

### Quy tắc kiểm chứng trước khi dùng production

- Danh mục thôn mới cần trích riêng và đối chiếu với nghị quyết cuối cùng; phiên bản này chỉ lưu tài liệu `current_catalog`, chưa có parser riêng cho danh mục đó.
- Duyệt evidence theo trang/file gốc, xác minh số hiệu, ngày hiệu lực và phạm vi. Tên mới trùng tên cũ không chứng minh địa giới không đổi.
- Nếu có nhiều ứng viên hoặc phạm vi `partial/remainder/unknown`, cần chi tiết địa chỉ hoặc tọa độ. Không tự chọn một đích. Xã trùng tên hoặc thôn trùng tên cần định danh bằng mã chính thức, địa bàn cũ và nguồn; chỉ số coverage hiện tại dựa theo tên có thể đếm thiếu hoặc gộp nhầm.
- Dữ liệu 2025 → 2026 không đồng nghĩa với mapping đầy đủ từ trước 01/07/2025. Khi cần lịch sử xa hơn, nối với bảng xã cũ–mới và phân giải các thôn trùng/địa bàn bị chia tách.
- Phương án dự kiến không phải nghị quyết chính thức. Chưa có cơ chế duyệt và phát hành dataset production; review thủ công rồi xây bảng đã xác minh độc lập.

## 7. Test

```bash
python -m pytest -q
```

Test dùng fixture giả lập HTTP/LLM và tài liệu nhỏ tự tạo, kiểm tra tải, link đính kèm, parser HTML/PDF/DOCX/XLSX, cache, evidence, quan hệ một-nhiều, mã có số 0 và export. Không yêu cầu Internet/key. Đã chạy thành công tại môi trường tạo project; tải web live, API search/LLM/VuiZ live và OCR tiếng Việt chưa kiểm thử end-to-end do môi trường không kết nối Internet/không có credential. Đây là bản PoC, cần benchmark và mở rộng adapter trước khi vận hành quy mô quốc gia.
