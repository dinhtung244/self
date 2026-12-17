# MoneyPrinterTurbo source provenance

Upstream: https://github.com/harry0703/MoneyPrinterTurbo

Snapshot: `eebdcbc7eaa3fe9b9a1c6df1d2f7cc9a3a381375`.
Copyright (c) 2024 Harry. MIT license retained verbatim in
[MoneyPrinterTurbo.LICENSE](MoneyPrinterTurbo.LICENSE).

| Upstream module | Local use | Changes / intentionally omitted |
|---|---|---|
| `app/services/video_project.py` | `upstream.py`: streaming SHA256, atomic JSON, OS-owned lock; `render_backend.py`: local-only input protocol and child-process cleanup; `video.py`: cover/scale/crop/setsar/FPS scene normalization | Removed revision database, stage fingerprint/cache, provider settings. Added trim, source audio, graph transitions and JSON CLI. Lock fails fast; output publication is same-filesystem replace after decode validation. |
| `app/services/video.py` | `render_backend.py`: allowlisted encoder selection, NVENC discovery and CPU retry after hardware failure; `video.py`: BT.709 conversion/tagging approach | Reimplemented subprocess encoding without MoviePy, NumPy frame compositing or global app config. Added actual NVENC smoke encode before job. |
| `app/services/subtitle.py` | `subtitle.py`: lazy faster-whisper model, VAD, word timestamps, fallback when a segment has no words, punctuation-delimited grouping | Removed app/config/loguru imports. Added max caption length/time, explicit vi, local-files-only, SRT/ASS output; no fuzzy correction that could substitute incorrect words. |
| `app/services/voice.py` | `voice.py`: PCM-first preparation and volume/FFmpeg processing approach | No upstream cloud TTS provider code copied. New adapter calls local VieNeu v3 ONNX; deliberately excludes Edge/Azure/OpenAI/provider dependencies. |
| `app/services/render_backend.py` | Single `FFmpegBackend` boundary used by orchestration | Upstream interface imports MoviePy types and targets combine/generate; not vendored. No backend registry or second renderer. |

Only the small reusable pieces and relevant media processing paths are adapted.
This project does not claim to vendor or run the five upstream modules unchanged.
No upstream music/fonts/model files are copied. Demo footage/audio is generated
by `scripts/make_demo.py` using FFmpeg test sources.
