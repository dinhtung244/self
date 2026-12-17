"""Generate three 8-second MP4 fixtures and royalty-free synthetic music.

No downloads or stock assets. These are test patterns, not Google Flow footage.
Run from the repository root: python scripts/make_demo.py
"""

from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from video_composer.render_backend import binary


def main():
    output = Path(__file__).resolve().parents[1] / "examples" / "media"
    output.mkdir(parents=True, exist_ok=True)
    ffmpeg = binary("ffmpeg")
    names = ["01-hook", "02-detail", "03-cta"]
    # Landscape / portrait / square, one silent source, differing source FPS.
    for i, (name, size, fps) in enumerate(zip(names, ["960x540", "540x960", "640x640"], [24, 30, 25])):
        args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                f"testsrc2=size={size}:rate={fps}:duration=8"]
        if i != 1:
            args += ["-f", "lavfi", "-i", f"sine=frequency={330 + i * 220}:sample_rate=48000:duration=8",
                     "-c:a", "aac"]
        args += ["-vf", f"hue=h={i * 100}", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24",
                 "-pix_fmt", "yuv420p", "-t", "8", str(output / f"{name}.mp4")]
        subprocess.run(args, check=True)
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "aevalsrc=0.12*sin(2*PI*220*t)+0.06*sin(2*PI*330*t)+0.04*sin(2*PI*440*t):s=48000:d=4",
                    "-ac", "2", str(output / "music.wav")], check=True)
    print(f"Created synthetic test media: {output}")


if __name__ == "__main__":
    main()
