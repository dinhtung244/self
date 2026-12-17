"""Convenience entry point: ordered local clips → saved JSON job → existing renderer."""

import os
from pathlib import Path
import re
import tempfile

from .config import load
from .upstream import atomic_json
from .video_project import render


def storyboard_paths(folder):
    if not folder.is_dir():
        raise ValueError(f"Clip folder not found: {folder}")
    def order(path):
        return tuple((0, int(part)) if part.isdigit() else (1, part.lower())
                     for part in re.split(r"(\d+)", path.name))
    clips = sorted((p.resolve() for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".mp4"), key=order)
    if not 1 <= len(clips) <= 50:
        raise ValueError("Clip folder must contain 1–50 MP4 files named in storyboard order")
    return clips


def compose(args):
    clips = storyboard_paths(args.clips_dir)
    output = args.output.resolve()
    if output.exists() and not args.overwrite:
        raise ValueError(f"Output exists: {output}. Use --overwrite or choose another --output.")
    script = args.script_file.read_text(encoding="utf-8-sig") if args.script_file else ""
    if args.mode == "tts" and not script.strip():
        raise ValueError("TTS mode requires --script-file with your Vietnamese script")
    if args.mode == "music" and not args.music:
        raise ValueError("Music-only mode requires --music pointing to your local music file")
    output.parent.mkdir(parents=True, exist_ok=True)
    def relative(path):
        try:
            return os.path.relpath(path.resolve(), output.parent).replace(os.sep, "/")
        except ValueError:  # Different Windows drives cannot have a relative path.
            return str(path.resolve())
    job = {"version": 1, "output": output.name, "script": script,
           "audio": {"mode": args.mode, "normalizeOriginal": True},
           "settings": {"encoder": args.encoder, "width": 1080, "height": 1920, "fps": 30, "threads": 4},
           "clips": [{"path": relative(p)} for p in clips],
           "voiceover": {"enabled": args.mode == "tts", "voice": args.voice},
           "subtitles": {"mode": "tts" if args.mode == "tts" else "none"},
           "font": {"family": args.font_family},
           "cta": {"text": args.cta, "fontSize": 54, "color": "#FFE066"}}
    if args.font_file:
        job["font"]["file"] = relative(args.font_file)
    if args.product:
        job["product"] = {"text": args.product, "fontSize": 60}
    if args.music:
        job["music"] = {"path": relative(args.music), "volume": args.music_volume, "duck": True}
    if args.transition != "none":
        for clip in job["clips"][:-1]:
            clip["transition"] = {"type": args.transition, "duration": args.transition_duration}
    # Keep the actual editable JSON, without overwriting an existing user config.
    fd, filename = tempfile.mkstemp(prefix=output.stem + "-", suffix=".job.json", dir=output.parent)
    os.close(fd)
    path = Path(filename)
    try:
        atomic_json(path, job)
        load(path)  # Validate all file paths and options before running FFmpeg.
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    print("Storyboard order:", flush=True)
    for i, clip in enumerate(clips, 1):
        print(f"  {i}. {clip.name}", flush=True)
    print(f"Saved JSON: {path}", flush=True)
    return render(path, overwrite=args.overwrite, keep_work=args.keep_work)
