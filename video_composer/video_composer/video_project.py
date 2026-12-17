"""Minimal local orchestration, not a project database or a distributed worker.

Uses MPT-extracted atomic JSON, file hashing, process and locking utilities.
"""

from datetime import datetime, timezone
from importlib.metadata import version, PackageNotFoundError
import os
from pathlib import Path
import platform
import shutil
import tempfile
import time

from . import __version__, audio, subtitle, video, voice
from .config import load
from .render_backend import FFmpegBackend, MediaError, write_report
from .upstream import digest, output_lock


def inspect(config, backend):
    total = video.plan(config, backend)
    for name, path in [("music", config.get("music", {}).get("path")),
                       ("voiceover", config["voiceover"].get("file"))]:
        if path and not video.has_audio(backend.probe(path)):
            raise ValueError(f"{name} file has no audio stream")
    if config["subtitles"]["mode"] == "auto" and not (Path(config["subtitles"]["model"]) / "model.bin").is_file():
        raise ValueError(f"Whisper model missing: {config['subtitles']['model']}. Run the models command first.")
    # Validate overlay/subtitle timing before spending time encoding clips.
    imported = subtitle.read_srt(Path(config["subtitles"]["path"])) if config["subtitles"]["mode"] == "srt" else []
    if config["subtitles"]["mode"] == "tts" and config["subtitles"].get("path"):
        subtitle.read_tts_timing(Path(config["subtitles"]["path"]))
    subtitle.write_ass(backend.work / "preflight.ass", config, imported, total)
    return total


def render(config_path: Path, *, keep_work=False, overwrite=False):
    started = time.perf_counter()
    config = load(config_path)
    output = Path(config["output"])
    output.parent.mkdir(parents=True, exist_ok=True)
    report_path = output.with_suffix(".report.json")
    log = output.with_suffix(".log.jsonl")
    with output_lock(output.with_suffix(".lock")):
        if output.exists() and not overwrite:
            raise ValueError(f"Output exists: {output}. Use --overwrite to replace it after a successful render.")
        work = Path(tempfile.mkdtemp(prefix=f".{output.stem}-", dir=output.parent)).resolve()
        report = {"version": __version__, "status": "running", "started_at": datetime.now(timezone.utc).isoformat(),
                  "host": {"system": platform.system(), "machine": platform.machine(), "python": platform.python_version()},
                  "config": str(config_path.resolve()), "config_sha256": digest(config_path),
                  "output": str(output), "work_dir": str(work), "warnings": [], "stages": []}
        log.write_text("", encoding="utf-8")
        backend = FFmpegBackend(config["settings"], work, report, log)
        report["python_dependencies"] = {}
        for package in ("vieneu", "faster-whisper", "av", "ctranslate2", "onnxruntime", "sea-g2p"):
            try:
                report["python_dependencies"][package] = version(package)
            except PackageNotFoundError:
                pass
        try:
            with backend.stage("preflight"):
                need_ass = bool(config["overlays"]) or config["subtitles"]["mode"] != "none"
                backend.choose_encoder(need_ass)
                total = inspect(config, backend)
                report["planned_duration_seconds"] = total
                report["planned_frames"] = round(total * config["settings"]["fps"])
                report["audio"] = config["audio"]
                report["clips"] = [{"path": c["path"], "sourceIn": c["sourceIn"],
                                     "duration": c["duration"], "keepAudio": c["keepAudio"],
                                     "transition": c["transition"], "startFrame": c["startFrame"],
                                     "endFrame": c["endFrame"], "source": c["sourceInfo"]} for c in config["clips"]]
            # No automatic network access during render. Provision models once with `models`.
            os.environ["HF_HUB_OFFLINE"] = "1"
            os.environ["TRANSFORMERS_OFFLINE"] = "1"
            with backend.stage("voiceover"):
                narration = voice.prepare(config, total, backend)
            paths = []
            for i, clip in enumerate(config["clips"]):
                with backend.stage(f"normalize_clip_{i + 1:02d}"):
                    paths.append(video.normalize(clip, i, config["settings"], backend))
            with backend.stage("assemble"):
                assembly = video.assemble(paths, config["clips"], total, backend)
            cues = []
            with backend.stage("subtitles"):
                sub = config["subtitles"]
                if sub["mode"] == "srt":
                    cues = subtitle.read_srt(Path(sub["path"]))
                elif sub["mode"] == "tts":
                    cues = subtitle.read_tts_timing(work / "tts-timing.srt")
                    for cue in cues:
                        cue.start += config["voiceover"]["start"]
                        cue.end += config["voiceover"]["start"]
                elif sub["mode"] == "auto":
                    source = narration if sub["source"] == "narration" else assembly
                    cues = subtitle.transcribe(source, sub, config["script"])
                    if sub["source"] == "narration":
                        for cue in cues:
                            cue.start += config["voiceover"]["start"]
                            cue.end += config["voiceover"]["start"]
                    # Word alignment can extend a few ms past the final frame.
                    cues = [subtitle.Cue(c.start, min(c.end, total), c.text) for c in cues if c.start < total]
                    if not cues:
                        backend.warn("ASR returned no speech; video contains no generated subtitle cues")
                if sub["mode"] != "none":
                    subtitle.write_srt(work / "subtitles.srt", cues)
                subtitle.write_ass(work / "overlays.ass", config, cues, total)
                report["subtitle_cues"] = len(cues)
                report["whisper_used"] = sub["mode"] == "auto"
                report["subtitle_timing"] = ("provided_tts_timestamps" if sub.get("path") else "tts_sentence_boundaries") if sub["mode"] == "tts" else sub["mode"]
            with backend.stage("audio_mix"):
                mixed = audio.mix(assembly, narration, config, total, backend)
            with backend.stage("export"):
                args = ["-i", str(assembly), "-i", str(mixed), "-map", "0:v:0", "-map", "1:a:0",
                        "-t", str(total), "-frames:v", str(report["planned_frames"])]
                # Concat demuxing AAC/MP4 can offset the first video PTS by an AAC
                # priming packet. Re-zero video, enforce CFR, cover one rounded
                # final frame, then trim to the integer plan before encoding.
                fps = config["settings"]["fps"]
                filters = ["setpts=PTS-STARTPTS", f"fps={fps}:start_time=0",
                           f"tpad=stop_mode=clone:stop_duration={1 / fps:.9f}",
                           f"trim=end_frame={report['planned_frames']}"]
                filters += video.look_filters(config["settings"])
                if need_ass:
                    font_filter = ""
                    if config["font"].get("file"):
                        fonts = work / "fonts"
                        fonts.mkdir()
                        source_font = Path(config["font"]["file"])
                        shutil.copyfile(source_font, fonts / ("custom" + source_font.suffix))
                        font_filter = ":fontsdir=fonts"
                    filters.append("ass=filename=overlays.ass" + font_filter)
                for kind, duration in [("in", config["settings"].get("fadeIn", 0)), ("out", config["settings"].get("fadeOut", 0))]:
                    if duration:
                        duration = min(duration, total / 2)
                        start = 0 if kind == "in" else total - duration
                        filters.append(f"fade=t={kind}:st={start:.9f}:d={duration:.9f}")
                args += ["-vf", ",".join(filters)]
                candidate = work / "final.mp4"
                backend.encode(args, candidate)
            with backend.stage("verify"):
                info = backend.probe(candidate)
                stream = next(s for s in info["streams"] if s["codec_type"] == "video")
                actual = video.duration(info)
                fps = config["settings"]["fps"]
                if abs(actual - total) > max(.1, 2 / fps):
                    raise MediaError(f"Output duration mismatch: expected {total}, got {actual}")
                if (stream["width"], stream["height"], stream["codec_name"], stream["pix_fmt"]) != (
                        config["settings"]["width"], config["settings"]["height"], "h264", "yuv420p"):
                    raise MediaError("Output resolution/codec/pixel format verification failed")
                if stream["avg_frame_rate"] != f"{fps}/1" or not video.has_audio(info):
                    raise MediaError("Output FPS/audio verification failed")
                frames = int(stream.get("nb_frames", report["planned_frames"]))
                audio_stream = next(s for s in info["streams"] if s["codec_type"] == "audio")
                av_delta = abs(float(stream.get("duration", actual)) - float(audio_stream.get("duration", actual)))
                if frames != report["planned_frames"] or av_delta > max(.05, 1 / fps):
                    raise MediaError(f"Output frame count or audio/video duration mismatch: {frames} frames, delta={av_delta:.6f}s")
                # Decode the entire file, catching truncated/corrupted MP4 before publication.
                backend.run(backend.base() + ["-v", "error", "-xerror", "-i", str(candidate), "-f", "null", "-"])
                report["media"] = {"duration_seconds": actual, "width": stream["width"], "height": stream["height"],
                                   "fps": stream["avg_frame_rate"], "bytes": candidate.stat().st_size,
                                   "sha256": digest(candidate), "frames": frames, "av_duration_delta_seconds": av_delta}
            os.replace(candidate, output)  # Same filesystem; existing output survives failed renders.
            if config["subtitles"]["mode"] != "none":
                os.replace(work / "subtitles.srt", output.with_suffix(".srt"))
            else:
                output.with_suffix(".srt").unlink(missing_ok=True)
            if need_ass:
                shutil.copyfile(work / "overlays.ass", output.with_suffix(".ass"))
            else:
                output.with_suffix(".ass").unlink(missing_ok=True)
            report["status"] = "complete"
        except BaseException as exc:
            report.update(status="failed", error=str(exc) or type(exc).__name__)
            raise
        finally:
            report["total_seconds"] = round(time.perf_counter() - started, 3)
            if report.get("planned_duration_seconds"):
                report["realtime_factor"] = round(report["total_seconds"] / report["planned_duration_seconds"], 3)
            report["work_retained"] = keep_work or report["status"] != "complete"
            write_report(report_path, report)
            if not report["work_retained"]:
                shutil.rmtree(work)
        print(f"✓ {output}\n  Report: {report_path}", flush=True)
        return report
