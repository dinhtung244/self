# Video Composer Local

Bộ tool hậu kỳ video affiliate bằng **FFmpeg + JSON**, chạy local. Xuất MP4 dọc
**1080×1920, 30 FPS**, có cắt ghép, chuyển cảnh, phụ đề tiếng Việt, chữ sản phẩm
và CTA. Có ba chế độ âm thanh, không cần editor hoặc dịch vụ render cloud.

## Mở giao diện local

Trên Windows, sau khi cài bằng `setup.cmd` (hoặc `setup.cmd tts` để có giọng đọc),
chạy **`run.cmd` không kèm tham số**. Trình duyệt mở tại
**http://127.0.0.1:8765**. Trên macOS/Linux:

```sh
.venv/bin/python -m video_composer ui
```

1. Import nhiều MP4 bằng nút Thêm clip hoặc kéo file vào trang.
2. Dùng nút ↑ / ↓ để sắp xếp storyboard. Tool lấy toàn bộ thời lượng từng clip,
   tự tính mốc bắt đầu/kết thúc và overlap chuyển cảnh; không phải nhập thời gian.
3. Chọn tiếng gốc, giọng đọc VieNeu hoặc chỉ nhạc; bật phụ đề nếu cần.
4. Chọn nhạc, chỉnh âm lượng, hạ nhạc khi có lời nói và fade vào/ra.
5. Chọn phong cách **Gọn & rõ / Thanh lịch / Chốt ưu đãi**. Mỗi phần sản phẩm,
   CTA, text bổ sung và phụ đề có cỡ/màu/font, căn chữ, vị trí, khoảng cách mép,
   nền/viền/bóng và hiệu ứng xuất hiện riêng. Chọn chữ xuất hiện đầu, cuối,
   suốt video hoặc một khoảng thời gian; thời gian clip vẫn được tính tự động.
6. Chọn **Xem bố cục** để kiểm tra một khung hình bằng FFmpeg trước khi render.
   Khung hình dùng cùng cách vẽ chữ với bản xuất; chuyển cảnh cần xem ở MP4.
   Phụ đề mẫu chỉ kiểm tra kiểu chữ, chưa tạo giọng hay nhận dạng lời nói.
7. Trong **Hình ảnh & chuyển cảnh**, chọn sắc độ gốc/rõ nét/ấm/điện ảnh,
   chuyển cảnh và fade đầu/cuối. Cấu hình đầu ra rồi bấm Render video;
   xem trạng thái, xem trước kết quả và tải MP4.

Giữ cửa sổ chạy tool mở trong khi dùng giao diện. Có thể hủy render trên trang.
Mỗi lần xử lý một video; không có queue hay dịch vụ cloud. Dữ liệu import và
video được lưu tại `outputs/local-ui/`. Giữ file đang dùng ở đó; có thể dọn thư
mục này thủ công sau khi tải kết quả và đóng tool. Bản nháp được giữ trong tab
trình duyệt khi tải lại trang. Server tự nhận lại các file import và kết quả đã
lưu khi khởi động lại; bản nháp còn trong tab sẽ dùng lại các file đó.

JSON schema và FFmpeg engine vẫn dùng chung với CLI bên dưới. File JSON của mỗi
bản render có thể tải ngay từ giao diện.

## Windows: cài một lần

1. Cài [uv](https://docs.astral.sh/uv/getting-started/installation/).
2. Cài [FFmpeg cho Windows](https://www.gyan.dev/ffmpeg/builds/) có libass, libx264
   và h264_nvenc; thêm thư mục chứa ffmpeg.exe/ffprobe.exe vào PATH.
3. Mở PowerShell trong thư mục bộ tool rồi chạy:

```powershell
.\setup.cmd
```

Cài thêm giọng Việt local và tải model một lần:

```powershell
.\setup.cmd tts
```

Nếu cần cả nhận dạng phụ đề bằng Whisper: `setup.cmd all`. Cài bản core không kéo
TTS/ASR. Chạy setup lần nữa sẽ đồng bộ đúng các extra được chọn.

## Chạy ngay

Đặt clip trong `sample/`, tên theo storyboard: `scene1.mp4`, `scene2.mp4`…
Tool sắp xếp theo số, nhận cả đuôi `.MP4`, không sửa file gốc.

**Giữ tiếng gốc Google Flow:**

```powershell
.\run.cmd --mode original --output outputs\original.mp4
```

**TTS tiếng Việt + phụ đề, không cần Whisper:** tạo file UTF-8 `script.txt` chứa
kịch bản của bạn, rồi chạy:

```powershell
.\run.cmd --mode tts --script-file script.txt --product "Tên sản phẩm" --output outputs\tts.mp4
```

**Chỉ nhạc nền:**

```powershell
.\run.cmd --mode music --music "C:\Media\nhac.mp3" --output outputs\music.mp4
```

Có thể thêm `--music` vào chế độ original hoặc tts; nhạc được hạ khi có tiếng chính.
Nhạc do bạn cung cấp, không dùng fixture sine làm nhạc sản xuất.

Các tùy chọn thường dùng:

| Tùy chọn | Công dụng |
|---|---|
| `--clips-dir "C:\Media\clips"` | Chọn thư mục clip khác |
| `--product "Tên sản phẩm"` | Chèn tên sản phẩm |
| `--cta "Xem ưu đãi ở liên kết bên dưới"` | Chữ CTA 3 giây cuối |
| `--voice "Hải Đăng"` | Chọn preset giọng Việt |
| `--music-volume 0.12` | Gain nhạc nền |
| `--transition fade` | none / fade / wipeleft / slideright |
| `--transition-duration 0.3` | Overlap chuyển cảnh, giây |
| `--font-file "C:\Fonts\font.ttf" --font-family "Tên Font"` | Dùng font riêng |
| `--encoder auto` | Ưu tiên NVENC, fallback CPU khi không khả dụng |
| `--overwrite` | Cho phép thay video đích sau khi render mới thành công |
| `--keep-work` | Giữ audio và clip trung gian để kiểm tra |

Kết quả trong `outputs/`: MP4, file JSON job có thể chỉnh/sử dụng lại, log và report;
chế độ có phụ đề còn xuất SRT/ASS. Muốn cắt từng clip bằng `sourceIn/sourceOut`, sửa
JSON job vừa tạo rồi render lại:

```powershell
.\.venv\Scripts\python.exe -m video_composer render "outputs\TEN_FILE.job.json" --overwrite
```

`compose` in tên JSON thực tế trên console. Tên job được tạo riêng mỗi lần để không
đè cấu hình cũ. Không có benchmark trong luồng chạy thông thường.

## macOS / Linux hoặc CLI trực tiếp

Cài Python 3.11–3.13 và FFmpeg có libass. macOS Homebrew dùng `ffmpeg-full`.

```sh
uv sync --locked --python 3.13 --extra tts
.venv/bin/python -m video_composer models --tts
.venv/bin/python -m video_composer compose --clips-dir sample --mode original --output outputs/original.mp4
.venv/bin/python -m video_composer compose --mode tts --script-file script.txt --output outputs/tts.mp4
```

Có thể đặt biến môi trường `FFMPEG` và `FFPROBE` nếu binary chưa nằm trong PATH.
TTS render offline sau khi tải model; chạy từ thư mục tool để dùng cùng cache.

## Phụ đề và âm thanh

- `original`: giữ audio Flow, cân bằng mức âm từng clip; có thể thêm BGM.
- `tts`: bỏ audio Flow, tạo VieNeu v3 Turbo local CPU/ONNX; có thể thêm BGM.
- `music`: bỏ tiếng Flow/voice-over, chỉ phát nhạc nền.
- `subtitles.mode=tts` sinh từng câu và lấy mốc sample của đoạn audio, bỏ qua Whisper.
  VieNeu không trả word timestamp: đây là timing theo câu, không phải karaoke.
- Với WAV và timestamp TTS có sẵn, đặt voiceover.file và subtitles.mode=tts,
  subtitles.path trỏ SRT/JSON; xem [hướng dẫn chi tiết](docs/WINDOWS.md).
- JSON vẫn hỗ trợ phụ đề `srt` và `auto` bằng faster-whisper khi cần.
- Thời lượng cuối trừ overlap chuyển cảnh; report kiểm tra đúng số frame và thời
  lượng audio/video. Không tự cắt lời đọc dài hơn footage: tool báo lỗi để chỉnh script.

Nghe và soát lại tên sản phẩm, số tiền, cách đọc TTS và CTA trước khi đăng.
HDR chưa được tone map; cần chuyển nguồn về SDR trước.

## Kiểm thử, giấy phép và đóng gói

```sh
python -m unittest discover -s tests -v
python scripts/package_tool.py
```

File `dist/video-composer-local.zip` là bộ source tool cho Windows/macOS/Linux,
không phải EXE độc lập. ZIP không chứa venv, model, video riêng hoặc cache; cài qua
setup.cmd trên Windows. Chưa kiểm thử thực thi Windows/NVENC trên máy macOS hiện tại.

Chi tiết giấy phép: [docs/LICENSES.md](docs/LICENSES.md). Phần mã MoneyPrinterTurbo
được trích/adapt giữ MIT notice tại [third_party](third_party/PROVENANCE.md).
FFmpeg/model/font/nhạc có giấy phép riêng. Không dùng API trả phí, Remotion,
renderer thứ hai, editor, queue hoặc Local Worker.
