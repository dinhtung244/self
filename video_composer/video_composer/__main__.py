import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

from .config import load
from .render_backend import FFmpegBackend, MediaError
from .video_project import inspect, render


def main():
    # Powershell/redirected Windows output must not crash on Vietnamese or arrows.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Local affiliate video post-production (JSON → FFmpeg MP4)")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("render", "validate"):
        command = sub.add_parser(name)
        command.add_argument("config", type=Path)
        if name == "render":
            command.add_argument("--overwrite", action="store_true")
            command.add_argument("--keep-work", action="store_true")
    sub.add_parser("doctor", help="Check FFmpeg, libass and the actual NVENC encoder")
    ui = sub.add_parser("ui", help="Open the local Video Composer interface")
    ui.add_argument("--port", type=int, default=8765)
    ui.add_argument("--no-open", action="store_true")
    quick = sub.add_parser("compose", help="Create a video directly from an ordered MP4 folder")
    quick.add_argument("--clips-dir", type=Path, default=Path("sample"))
    quick.add_argument("--mode", choices=["original", "tts", "music"], default="original")
    quick.add_argument("--output", type=Path, default=Path("outputs/video.mp4"))
    quick.add_argument("--music", type=Path)
    quick.add_argument("--music-volume", type=float, default=.12)
    quick.add_argument("--script-file", type=Path)
    quick.add_argument("--voice", default="Hải Đăng")
    quick.add_argument("--product")
    quick.add_argument("--cta", default="Xem thông tin sản phẩm ở liên kết bên dưới")
    quick.add_argument("--font-family", default="Arial")
    quick.add_argument("--font-file", type=Path)
    quick.add_argument("--encoder", choices=["auto", "libx264", "h264_nvenc"], default="auto")
    quick.add_argument("--transition", choices=["none", "fade", "wipeleft", "slideright"], default="fade")
    quick.add_argument("--transition-duration", type=float, default=.3)
    quick.add_argument("--overwrite", action="store_true")
    quick.add_argument("--keep-work", action="store_true")
    models = sub.add_parser("models", help="Explicit one-time model provisioning; render itself is offline")
    models.add_argument("--whisper", choices=["tiny", "base", "small", "medium"])
    models.add_argument("--tts", action="store_true")
    models.add_argument("--precision", choices=["fp32", "int8"], default="fp32")
    models.add_argument("--model-dir", type=Path, default=Path("models"))
    args = parser.parse_args()
    # All Hugging Face / phonemizer caches stay in the project, not the user's home.
    os.environ.setdefault("HF_HOME", str(Path(".cache/huggingface").resolve()))
    os.environ.setdefault("XDG_CACHE_HOME", str(Path(".cache").resolve()))
    os.environ.setdefault("NUMBA_CACHE_DIR", str(Path(".cache/numba").resolve()))
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    try:
        if args.command == "render":
            render(args.config, keep_work=args.keep_work, overwrite=args.overwrite)
        elif args.command == "ui":
            from .local_ui import serve
            serve(port=args.port, open_browser=not args.no_open)
        elif args.command == "compose":
            from .compose import compose
            compose(args)
        elif args.command in ("doctor", "validate"):
            config = load(args.config) if args.command == "validate" else {"settings": {"encoder": "auto", "threads": 4, "timeout": 30}}
            with tempfile.TemporaryDirectory() as directory:
                work = Path(directory)
                report = {"warnings": [], "stages": []}
                backend = FFmpegBackend(config["settings"], work, report, work / "events.jsonl")
                backend.choose_encoder(args.command == "doctor" or bool(config["overlays"]) or config["subtitles"]["mode"] != "none")
                result = {"ffmpeg": backend.ffmpeg, "ffprobe": backend.ffprobe, "encoder": backend.encoder}
                if args.command == "validate":
                    result["duration_seconds"] = inspect(config, backend)
                print(json.dumps(result, indent=2, ensure_ascii=False))
        elif args.command == "models":
            if not args.whisper and not args.tts:
                parser.error("models requires --whisper NAME and/or --tts")
            os.environ.pop("HF_HUB_OFFLINE", None)
            os.environ.pop("TRANSFORMERS_OFFLINE", None)
            if args.whisper:
                from huggingface_hub import snapshot_download
                target = args.model_dir / f"whisper-{args.whisper}"
                snapshot_download(f"Systran/faster-whisper-{args.whisper}", local_dir=str(target),
                                  allow_patterns=["config.json", "model.bin", "tokenizer.json", "vocabulary.*", "README.md"])
                print(f"Whisper model: {target.resolve()}")
            if args.tts:
                from vieneu import Vieneu
                engine = Vieneu(mode="v3turbo", backend="onnx", device="cpu", precision=args.precision)
                print("VieNeu local model ready. Presets:")
                print(engine.list_preset_voices())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Cancelled. Existing output is preserved; see the render report.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
