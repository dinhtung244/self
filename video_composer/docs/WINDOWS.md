# Chạy Video Composer trên Windows

**Giao diện:** cài bằng `setup.cmd` hoặc `setup.cmd tts`, rồi chạy `run.cmd` không
kèm tham số để mở http://127.0.0.1:8765. Import MP4, sắp xếp ↑/↓, cấu hình âm
thanh/chữ và bấm Render. Thời lượng clip và mốc trên video được tính tự động.
Xem trước và tải MP4 ngay trên trang; giữ cửa sổ terminal mở khi sử dụng.
Các lệnh có `--mode` bên dưới là cách chạy CLI nếu cần.

## Cài một lần

Cần Windows 10/11 x64, [uv](https://docs.astral.sh/uv/getting-started/installation/)
và [FFmpeg có libass/NVENC](https://www.gyan.dev/ffmpeg/builds/).
Giải nén FFmpeg vào thư mục riêng, thêm `bin` vào PATH. Hoặc đặt trong PowerShell:

```powershell
$env:FFMPEG = "C:\Tools\ffmpeg\bin\ffmpeg.exe"
$env:FFPROBE = "C:\Tools\ffmpeg\bin\ffprobe.exe"
```

Giải nén bộ tool, mở PowerShell tại thư mục có `setup.cmd`:

```powershell
# Chỉ cần ghép video/giữ tiếng Flow/chỉ nhạc:
.\setup.cmd
# Có tạo giọng Việt và phụ đề theo câu:
.\setup.cmd tts
# Có cả Whisper khi cần nhận dạng lời nói:
.\setup.cmd all
```

Setup chọn Python 3.13 và dependency theo uv.lock. Bản tts/all tải model một lần;
những lần render sau dùng local offline. Setup không cài FFmpeg hoặc driver NVIDIA.
Không cần CUDA Toolkit để encode NVENC; VieNeu mặc định chạy CPU ONNX.

## Ba lệnh sử dụng

Đặt clip vào `sample`, tên theo thứ tự `scene1.mp4`, `scene2.mp4`…
Chấp nhận 1–50 clip; số trong tên được sắp xếp tự nhiên, scene2 trước scene10.

```powershell
.\run.cmd --mode original --output outputs\original.mp4
.\run.cmd --mode tts --script-file script.txt --product "Tên sản phẩm" --output outputs\tts.mp4
.\run.cmd --mode music --music "C:\Media\nhac.mp3" --output outputs\music.mp4
```

`script.txt` là kịch bản UTF-8 do bạn cung cấp. `--music` cần file nhạc có sẵn.
Có thể thêm nhạc vào chế độ original/tts. Thêm `--cta "Nội dung CTA"`,
`--voice "Hải Đăng"`, `--transition none` hoặc `--overwrite` nếu cần.
Xem toàn bộ tùy chọn: `.\run.cmd --help`.

Nếu dùng thư mục clip khác, thêm `--clips-dir "D:\Video\clips"`.
Dùng đường dẫn có dấu/khoảng trắng trong dấu ngoặc kép.

## Sửa JSON chi tiết

Mỗi lần compose lưu một file `outputs/TEN_VIDEO-xxxx.job.json`. Console in đường
 dẫn cụ thể. Sửa clip sourceIn/sourceOut, âm lượng, product, CTA, transition hoặc
subtitle trong JSON rồi chạy:

```powershell
.\.venv\Scripts\python.exe -m video_composer render "outputs\TEN_JOB.job.json" --overwrite
```

Đường dẫn trong JSON tính từ thư mục chứa JSON. Không sửa MP4 nguồn. File đích cũ
chỉ được thay sau khi file mới xuất và decode kiểm tra thành công.

Ba chế độ `audio.mode`: original / tts / music. Original mặc định giữ audio, cân
bằng loudness từng clip; có thể đặt keepAudio=false cho từng cảnh hoặc tắt
`audio.normalizeOriginal` để giữ dynamics. Tts/music không giữ audio nguồn.

## Phụ đề không cần Whisper

`subtitles.mode="tts"` dùng câu trong script và thời lượng PCM thực của từng câu
VieNeu sinh ra; không suy timestamp từ độ dài chữ, không chạy Whisper. SDK VieNeu
3.8.7 không có timestamp từng từ, nên đây là cue theo câu, không phải karaoke.
Vẫn nghe lại cách phát âm tên sản phẩm và số tiền trước khi đăng.

Với WAV và timestamp TTS có sẵn, thay các phần sau trong JSON đầy đủ:

```json
{
  "audio": {"mode": "tts"},
  "voiceover": {"file": "voice.wav", "start": 0.5},
  "subtitles": {"mode": "tts", "path": "voice-timing.json"}
}
```

Timestamp JSON tính từ đầu voice.wav, không phải từ đầu timeline; Composer cộng
voiceover.start một lần. Cũng nhận file SRT. JSON timing có dạng:

```json
{"version":1,"cues":[{"start":0.1,"end":1.7,"text":"Xem thông tin sản phẩm."}]}
```

Cue phải có thứ tự, không chồng và nằm trong WAV. File srt thường có thể dùng
`subtitles.mode="srt"`, timestamp tính trực tiếp trên video cuối. Nếu cần ASR,
dùng `mode="auto"`, source="narration" hoặc "original" và model local Whisper.

## Lỗi thường gặp

- Không thấy FFmpeg/libass: kiểm tra PATH hoặc FFMPEG/FFPROBE; chạy
  `.\.venv\Scripts\python.exe -m video_composer doctor`.
- Không thấy model TTS: chạy `setup.cmd tts` từ thư mục tool; đừng xóa `.cache`.
- Lời đọc dài hơn footage: rút script hoặc thêm clip; không tự cắt lời đọc.
- Output tồn tại: dùng tên khác hoặc thêm `--overwrite`.
- Font khác giữa máy: dùng `--font-file` và đúng `--font-family`, font hỗ trợ tiếng Việt.
- NVENC không khả dụng: auto fallback libx264 CPU; đọc encoder thực dùng trong report.

Output mặc định 1080×1920, 30 FPS, H.264/AAC. Video ngắn đi đúng phần overlap
chuyển cảnh; report kiểm tra số frame và duration audio/video. Chỉ cần xem/nghe
kết quả trước khi đăng, không cần chạy benchmark để sử dụng tool.

Bản ZIP là source toolkit, không phải EXE độc lập. Cài đặt Windows/NVENC cần kiểm
tra trên máy Windows thực; lần phát triển này chạy trên macOS.
Giấy phép các thành phần: [LICENSES.md](LICENSES.md).
