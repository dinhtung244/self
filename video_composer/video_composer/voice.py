"""Local-only VieNeu v3 adapter. No provider SDKs from upstream voice.py.

The normalization/gain step follows MoneyPrinterTurbo voice.apply_audio_volume
and its PCM-first audio concatenation approach; see third_party provenance.
"""

from pathlib import Path
import re
import textwrap

from .video import duration, has_audio
from .subtitle import Cue, read_tts_timing, write_srt


def sentence_chunks(script, width=80):
    """Explicit sentence/line synthesis, never pretend to have word alignment."""
    return [chunk for sentence in re.split(r"(?<=[.!?…])\s+|\n+", script.strip())
            for chunk in textwrap.wrap(sentence.strip(), width=width, break_long_words=False, break_on_hyphens=False)]


def synthesize_segments(engine, script, voice=None):
    import numpy as np

    waves, cues, cursor = [], [], 0
    rate = engine.sample_rate
    gap = np.zeros(round(.15 * rate), dtype=np.float32)
    for i, chunk in enumerate(sentence_chunks(script)):
        if i:
            waves.append(gap)
            cursor += len(gap)
        wave = engine.infer(chunk, **({"voice": voice} if voice else {}))
        if len(wave) == 0:
            raise ValueError("VieNeu produced empty audio for a subtitle sentence")
        cues.append(Cue(cursor / rate, (cursor + len(wave)) / rate, chunk))
        waves.append(wave)
        cursor += len(wave)
    return np.concatenate(waves), cues


def prepare(config, total, backend):
    v = config["voiceover"]
    if not v["enabled"]:
        return None
    source = v.get("file")
    if not source:
        try:
            import onnxruntime
            from vieneu import Vieneu
        except ImportError as exc:
            raise ValueError('Install the optional TTS dependency: pip install ".[tts]"') from exc
        onnxruntime.disable_telemetry_events()
        # Explicit ONNX backend avoids automatic GPU allocation on the 4 GB T1200.
        engine = Vieneu(mode="v3turbo", backend="onnx", device="cpu", precision=v["precision"],
                        threads=config["settings"]["threads"])
        voice = v.get("voice")
        if voice:
            available = engine.list_preset_voices()
            # Resolve the label to its canonical preset ID. Older SDKs accept IDs.
            names = {label: identifier for label, identifier in available}
            if voice not in names and voice not in names.values():
                raise ValueError(f"Unknown VieNeu voice {voice!r}. Available: {available}")
            voice = names.get(voice, voice)
        if config["subtitles"]["mode"] == "tts" and not config["subtitles"].get("path"):
            audio, cues = synthesize_segments(engine, config["script"], voice)
            write_srt(backend.work / "tts-timing.srt", cues)
        else:
            audio = engine.infer(config["script"], **({"voice": voice} if voice else {}))
        source = backend.work / "tts.wav"
        engine.save(audio, str(source))
        del engine
    info = backend.probe(source)
    if not has_audio(info):
        raise ValueError("Voiceover file has no audio stream")
    seconds = duration(info)
    if config["subtitles"]["mode"] == "tts":
        timing = config["subtitles"].get("path") or backend.work / "tts-timing.srt"
        cues = read_tts_timing(Path(timing))
        if any(c.end > seconds + .025 for c in cues):
            raise ValueError("TTS timestamps exceed narration duration (timestamps must be relative to narration)")
        write_srt(backend.work / "tts-timing.srt", cues)
    if seconds + v["start"] > total + .025:
        raise ValueError(f"Voiceover ends at {seconds + v['start']:.2f}s, but video is {total:.2f}s. "
                         "Use more footage, shorten script, or change source trims; narration is never silently cut.")
    output = backend.work / "narration.wav"
    backend.run(backend.base() + ["-i", str(source), "-vn", "-af", "loudnorm=I=-16:TP=-2:LRA=11",
                "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(output)])
    backend.report["voiceover"] = {"source": "file" if v.get("file") else "vieneu-v3turbo-onnx",
                                    "duration_seconds": round(seconds, 3)}
    return output
