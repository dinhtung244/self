"""Create 3 mode JSONs for the supplied Flow clips; optionally derive a stress set.

No synthetic footage is substituted for originals. Derived copies are labeled.
"""

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from video_composer.render_backend import binary
from video_composer.upstream import atomic_json

SCRIPT = "\n".join([
    "Khám phá từng góc nhìn của chai nước hoa Bleu de Chanel.",
    "Từ thiết kế chai đến những khung hình gợi cảm giác tươi mát.",
    "Một điểm nhấn cho phong cách của bạn.",
    "Xem thông tin sản phẩm và ưu đãi tại liên kết bên dưới."])


def generate(input_dir, output_dir, stress=False):
    sources = sorted(input_dir.glob("*.mp4"))
    if not 4 <= len(sources) <= 6:
        raise ValueError("Supply 4–6 original MP4s named in storyboard order (e.g. scene1..scene4)")
    output_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg = binary("ffmpeg")
    def relative(path):
        return os.path.relpath(path.resolve(), output_dir.resolve()).replace(os.sep, "/")
    def ff(args):
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args], check=True)
    music = output_dir / "demo-music.wav"
    if not music.exists():
        ff(["-f", "lavfi", "-i", "aevalsrc=0.10*sin(2*PI*220*t)+0.04*sin(2*PI*330*t):s=48000:d=8",
            "-ac", "2", str(music)])
    manifest = {"originals": [str(p.resolve()) for p in sources], "derived": [],
                "note": "User-supplied Flow sources; no asserted 8-second duration. Derived files are stress variants, not independent Flow generations."}
    base = {"version": 1, "output": "unused.mp4", "script": SCRIPT,
            "settings": {"width": 1080, "height": 1920, "fps": 30, "encoder": "auto", "threads": 4},
            "clips": [{"path": relative(p)} for p in sources],
            "font": {"family": "Arial"}, "product": {"text": "BLEU DE CHANEL", "start": 0, "end": 5, "fontSize": 60},
            "cta": {"text": "XEM THÔNG TIN Ở LIÊN KẾT BÊN DƯỚI", "fontSize": 54, "color": "#FFE066"},
            "music": {"path": relative(music), "volume": .10, "duck": True},
            "voiceover": {"enabled": False}, "subtitles": {"mode": "none"}}
    def save_modes(base, prefix):
        for mode in ("original", "tts", "music"):
            c = deepcopy(base)
            c["audio"] = {"mode": mode, "normalizeOriginal": True, "targetLufs": -16}
            c["voiceover"] = {"enabled": mode == "tts", "voice": "Hải Đăng", "precision": "fp32"}
            c["subtitles"] = {"mode": "tts" if mode == "tts" else "none", "fontSize": 52}
            c["output"] = relative(ROOT / "outputs" / f"{prefix}-{mode}.mp4")
            atomic_json(output_dir / f"{prefix}-{mode}.json", c)
    for clip in base["clips"][:-1]:
        clip["transition"] = {"type": "fade", "duration": .3}
    save_modes(base, "flow")
    # Optional Whisper A/B on exactly the same TTS script, not required for mode=tts.
    asr = json.loads((output_dir / "flow-tts.json").read_text(encoding="utf-8"))
    asr["output"] = relative(ROOT / "outputs/flow-tts-whisper.mp4")
    asr["subtitles"] = {"mode": "auto", "source": "narration", "language": "vi",
                         "model": relative(ROOT / "models/whisper-small")}
    atomic_json(output_dir / "flow-tts-whisper.json", asr)
    if stress:
        folder = output_dir / "stress media tiếng Việt"
        folder.mkdir(exist_ok=True)
        recipes = [(0, "hevc-2997.mp4", ["-vf", "scale=540:960,fps=30000/1001", "-af", "volume=0.1", "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error:pools=2:frame-threads=1", "-tag:v", "hvc1", "-c:a", "aac"]),
                   (1, "mpeg4-60.mp4", ["-vf", "scale=360:640,fps=60", "-af", "volume=2", "-c:v", "mpeg4", "-q:v", "3", "-c:a", "aac"]),
                   (2, "h264-25-silent.mp4", ["-vf", "scale=432:768,fps=25", "-an", "-c:v", "libx264", "-preset", "ultrafast"]),
                   (3, "h264-vfr-quiet.mp4", ["-vf", "select=not(mod(n\\,3))+not(mod(n\\,7))", "-fps_mode", "vfr", "-af", "volume=0.03", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac"])]
        derived = []
        for index, name, options in recipes:
            target = folder / name
            ff(["-i", str(sources[index].resolve()), *options, str(target)])
            derived.append(target)
            manifest["derived"].append({"path": str(target.resolve()), "from": str(sources[index].resolve()), "ffmpeg_options": options})
        varied = deepcopy(base)
        varied["clips"] = [{"path": relative(p)} for p in [sources[0], *derived, sources[3]]]
        for i, clip in enumerate(varied["clips"][:-1]):
            clip["transition"] = {"type": ["none", "fade", "wipeleft", "slideright", "fade"][i],
                                   "duration": [0, .3, .4, .2, .3][i]}
        save_modes(varied, "stress6")
    atomic_json(output_dir / "dataset.json", manifest)
    (output_dir / "script.txt").write_text(SCRIPT + "\n", encoding="utf-8")
    print(f"Prepared configs and dataset provenance: {output_dir.resolve()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", type=Path, default=ROOT / "sample")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "configs/flow")
    parser.add_argument("--stress", action="store_true")
    args = parser.parse_args()
    generate(args.input_dir, args.output_dir, args.stress)
