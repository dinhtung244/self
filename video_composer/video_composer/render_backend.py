"""FFmpeg is the only renderer. Process lifecycle adapted from MPT video_project.py.

Copyright (c) 2024 Harry; MIT, see third_party/MoneyPrinterTurbo.LICENSE.
"""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

from .upstream import atomic_json


class MediaError(RuntimeError):
    pass


def binary(name):
    configured = os.environ.get(name.upper())
    if configured:
        return configured
    # Homebrew's minimal ffmpeg omits libass; the full formula is keg-only.
    full = Path(f"/opt/homebrew/opt/ffmpeg-full/bin/{name}")
    return str(full) if full.is_file() else (shutil.which(name) or name)


class FFmpegBackend:
    def __init__(self, settings, work: Path, report: dict, log: Path):
        self.settings, self.work, self.report, self.log = settings, work, report, log
        self.ffmpeg, self.ffprobe = binary("ffmpeg"), binary("ffprobe")
        self.encoder = "libx264"
        self.command_count = 0

    def event(self, event):
        with self.log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")

    @contextmanager
    def stage(self, name):
        sampler = None
        if self.settings.get("measureResources"):
            from .metrics import ResourceSampler
            sampler = ResourceSampler(self.settings.get("gpuIndex", 0))
        started = time.perf_counter()
        self.current_stage = name
        self.event({"event": "start", "stage": name})
        print(f"→ {name}", flush=True)
        record = {"stage": name, "status": "ok"}
        try:
            yield
        except BaseException as exc:
            record.update(status="error", error=str(exc) or type(exc).__name__)
            raise
        finally:
            record["seconds"] = round(time.perf_counter() - started, 3)
            if sampler:
                record["resources"] = sampler.finish()
            self.report["stages"].append(record)
            self.event({"event": "end", **record})
            print(f"  {record['status']} {record['seconds']:.3f}s", flush=True)

    def run(self, arguments, timeout=None):
        # Inherited local-only protocol policy: media may not fetch remote URLs.
        secured = []
        for argument in arguments:
            if argument == "-i":
                secured += ["-protocol_whitelist", "file,pipe"]
            secured.append(str(argument))
        self.command_count += 1
        error_file = self.work / f"command-{self.command_count:03d}.log"
        self.event({"event": "command", "args": secured, "stderr": str(error_file)})
        try:
            with error_file.open("wb") as errors:
                process = subprocess.Popen(secured, cwd=self.work, stdout=subprocess.PIPE,
                                           stderr=errors, text=True, encoding="utf-8", errors="replace")
                try:
                    stdout, _ = process.communicate(timeout=timeout or self.settings["timeout"])
                except subprocess.TimeoutExpired as exc:
                    raise MediaError(f"Command exceeded deadline; see {error_file}") from exc
                finally:
                    if process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                if process.returncode:
                    tail = error_file.read_text(errors="replace")[-5000:]
                    raise MediaError(f"Media command failed ({process.returncode}):\n{tail}")
                return stdout
        except FileNotFoundError as exc:
            raise MediaError(f"Executable not found: {arguments[0]}. Install FFmpeg with libass.") from exc

    def base(self):
        return [self.ffmpeg, "-hide_banner", "-loglevel", "warning", "-nostdin", "-y",
                "-threads", str(self.settings["threads"]), "-filter_threads", "1",
                "-filter_complex_threads", "1"]

    def probe(self, path):
        return json.loads(self.run([self.ffprobe, "-v", "error", "-show_streams", "-show_format",
                                    "-of", "json", "-i", str(path)], timeout=30))

    def choose_encoder(self, need_ass):
        self.report["ffmpeg"] = self.run([self.ffmpeg, "-version"], timeout=15)
        self.report["ffmpeg_license"] = self.run([self.ffmpeg, "-L"], timeout=15)
        filters = self.run([self.ffmpeg, "-hide_banner", "-filters"], timeout=15)
        if need_ass and not any(" ass " in line for line in filters.splitlines()):
            raise MediaError("FFmpeg lacks the ass/libass filter. Install ffmpeg-full (macOS) or a full GPL build.")
        requested = self.settings["encoder"]
        self.report["encoder_requested"] = requested
        if requested != "libx264":
            encoders = self.run([self.ffmpeg, "-hide_banner", "-encoders"], timeout=15)
            if "h264_nvenc" in encoders:
                try:
                    self.run(self.base() + ["-f", "lavfi", "-i", "color=s=128x128:r=30:d=0.1",
                                             "-frames:v", "2", "-c:v", "h264_nvenc", "-f", "null", "-"], timeout=30)
                    self.encoder = "h264_nvenc"
                except MediaError:
                    self.warn("NVENC is listed but the hardware/driver smoke test failed; using libx264")
            else:
                self.warn("NVENC unavailable in this FFmpeg build; using libx264")
        self.report["encoder"] = self.encoder
        if self.settings.get("requireEncoder") and requested == "h264_nvenc" and self.encoder != requested:
            raise MediaError("Strict NVENC run unavailable: hardware/driver/build smoke test did not pass; no CPU substitution")

    def warn(self, message):
        self.report["warnings"].append(message)
        self.event({"event": "warning", "message": message})
        print(f"  ! {message}", flush=True)

    def encode(self, args, output):
        """MPT video.py's whitelist + actual runtime fallback, without MoviePy."""
        def invoke(codec):
            started = time.perf_counter()
            options = (["-preset", "p4", "-rc", "vbr", "-cq", str(self.settings["crf"]), "-b:v", "0"]
                       if codec == "h264_nvenc" else ["-preset", "veryfast", "-crf", str(self.settings["crf"])])
            self.run(self.base() + args + ["-c:v", codec, *options, "-threads", str(self.settings["threads"]),
                     "-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709",
                     "-colorspace", "bt709", "-color_range", "tv", "-c:a", "aac", "-b:a", "192k",
                     "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(output)])
            self.report.setdefault("encode_calls", []).append({"stage": getattr(self, "current_stage", "unknown"),
                "encoder": codec, "seconds": round(time.perf_counter() - started, 3), "output": Path(output).name})

        try:
            invoke(self.encoder)
        except MediaError:
            if self.encoder != "h264_nvenc" or self.settings.get("requireEncoder"):
                raise
            invoke("libx264")  # Only disable NVENC after the CPU retry succeeds.
            self.encoder = self.report["encoder"] = "libx264"
            self.warn("NVENC failed during render; stage retried successfully with libx264")


def write_report(path, report):
    atomic_json(path, report)
