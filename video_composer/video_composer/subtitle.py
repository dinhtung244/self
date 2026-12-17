"""Whisper word timing adapted from MoneyPrinterTurbo subtitle.create (MIT).

Copyright (c) 2024 Harry. See third_party/MoneyPrinterTurbo.LICENSE.
New: bounded caption grouping, SRT import and libass overlay writer.
"""

from dataclasses import dataclass
from pathlib import Path
import json
import math
import re
import textwrap


@dataclass
class Cue:
    start: float
    end: float
    text: str


def transcribe(audio: Path, config, script=""):
    try:
        import onnxruntime
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise ValueError('Install the optional ASR dependency: pip install ".[asr]"') from exc
    onnxruntime.disable_telemetry_events()
    model_dir = Path(config["model"])
    if not (model_dir / "model.bin").is_file():
        raise ValueError(f"Local Whisper model missing: {model_dir}. Run the models command first.")
    model = WhisperModel(str(model_dir), device=config["device"], compute_type=config["computeType"],
                         cpu_threads=4, num_workers=1, local_files_only=True)
    segments, _ = model.transcribe(str(audio), language=config["language"], beam_size=5,
                                   word_timestamps=True, vad_filter=True,
                                   vad_parameters={"min_silence_duration_ms": 500},
                                   initial_prompt=script[:1000] or None)
    cues = []
    for segment in segments:
        if not segment.words:
            if segment.text.strip():
                cues.append(Cue(segment.start, segment.end, segment.text.strip()))
            continue
        group = []
        for word in segment.words:
            if not word.word.strip():
                continue
            if group and (len("".join(w.word for w in group) + word.word) > config["maxChars"]
                          or word.end - group[0].start > 2.5):
                cues.append(Cue(group[0].start, group[-1].end, "".join(w.word for w in group).strip()))
                group = []
            group.append(word)
            if config["wordLevel"] or word.word.rstrip().endswith((".", "!", "?", ";", "。", "！", "？")):
                cues.append(Cue(group[0].start, group[-1].end, "".join(w.word for w in group).strip()))
                group = []
        if group:
            cues.append(Cue(group[0].start, group[-1].end, "".join(w.word for w in group).strip()))
    del model
    return [c for c in cues if c.end > c.start]


def srt_timestamp(value):
    ms = round(value * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def write_srt(path: Path, cues):
    path.write_text("\n\n".join(f"{i}\n{srt_timestamp(c.start)} --> {srt_timestamp(c.end)}\n{c.text}"
                              for i, c in enumerate(cues, 1)) + "\n", encoding="utf-8")


def read_srt(path: Path):
    def seconds(value):
        h, m, s, ms = map(int, re.split(r"[:,.]", value))
        if m >= 60 or s >= 60:
            raise ValueError("Invalid SRT timestamp")
        return h * 3600 + m * 60 + s + ms / 1000

    result = []
    content = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n").strip()
    for block in re.split(r"\n\s*\n", content) if content else []:
        lines = block.splitlines()
        if lines and lines[0].strip().isdigit():
            lines = lines[1:]
        match = re.fullmatch(r"(\d+:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d+:\d{2}:\d{2}[,.]\d{3})", lines[0] if lines else "")
        if not match or len(lines) < 2:
            raise ValueError(f"Invalid SRT cue in {path}: {block[:100]}")
        start, end = (seconds(x) for x in match.groups())
        if end <= start:
            raise ValueError("SRT end must be after start")
        result.append(Cue(start, end, "\n".join(lines[1:])))
    return result


def read_tts_timing(path: Path):
    """Import real external TTS timings; times are relative to the narration WAV."""
    if path.suffix.lower() == ".srt":
        cues = read_srt(path)
    else:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or set(data) != {"version", "cues"} or data["version"] != 1 or not isinstance(data["cues"], list):
            raise ValueError('TTS timing JSON requires {"version":1,"cues":[{"start":0,"end":1,"text":"..."}]}')
        cues = []
        for item in data["cues"]:
            if not isinstance(item, dict) or set(item) != {"start", "end", "text"}:
                raise ValueError("Each TTS cue requires start/end/text")
            if any(isinstance(item[k], bool) or not isinstance(item[k], (int, float)) or not math.isfinite(item[k]) for k in ("start", "end")):
                raise ValueError("TTS cue timestamps must be finite numbers")
            if not isinstance(item["text"], str) or not item["text"].strip():
                raise ValueError("TTS cue text must be nonempty")
            cues.append(Cue(item["start"], item["end"], item["text"]))
    if not cues:
        raise ValueError("TTS timestamp input must contain at least one cue")
    previous = 0
    for cue in cues:
        if not 0 <= previous <= cue.start < cue.end:
            raise ValueError("TTS timestamps must be positive-length, ordered and non-overlapping")
        previous = cue.end
    return cues


def ass_time(value):
    cs = round(value * 100)
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def ass_text(value, width):
    # User text is data: prevent ASS override tags or injected dialogue lines.
    safe = value.replace("\\", "＼").replace("{", "｛").replace("}", "｝")
    safe = "".join(ch for ch in safe if ch == "\n" or ord(ch) >= 32)
    return r"\N".join(line for paragraph in safe.splitlines()
                       for line in (textwrap.wrap(paragraph, width=width, break_long_words=True, break_on_hyphens=False) or [""]))


def overlay_times(overlay, total):
    display = overlay.get("display")
    length = min(total, overlay.get("duration", 4))
    if display == "all":
        return 0, total
    if display == "intro":
        return 0, length
    if display == "outro":
        return total - length, total
    return (overlay.get("start", max(0, total - 3) if overlay.get("_role") == "cta" else 0),
            overlay.get("end", total))


def ass_color(value, opacity=1):
    value = value.lstrip("#")
    return f"&H{round(255 * (1 - opacity)):02X}{value[4:6]}{value[2:4]}{value[0:2]}".upper()


def position(style, w, h):
    align = style.get("align", "center")
    vertical = style.get("position", "bottom")
    margin = style.get("margin", 10) / 100
    x = w * (margin if align == "left" else 1 - margin if align == "right" else .5)
    y = h * (margin if vertical == "top" else 1 - margin if vertical == "bottom" else .5)
    anchor = {"top": 7, "center": 4, "bottom": 1}[vertical] + {"left": 0, "center": 1, "right": 2}[align]
    return anchor, x, y


def animation_tags(style, x, y, span_ms, scale, *, plate=False):
    kind = style.get("animation", "none")
    fade = min(180, span_ms // 4)
    end_fade = min(200, span_ms // 4)
    xy = f"\\pos({x:.2f},{y:.2f})"
    if kind == "none":
        return xy
    tags = f"\\fad({fade},{end_fade})"
    if kind == "slide":
        time = min(320, span_ms // 3)
        return tags + f"\\move({x:.2f},{y + 44 * scale:.2f},{x:.2f},{y:.2f},0,{time})"
    if kind == "pop" and not plate:
        first, second = min(130, span_ms // 4), min(280, span_ms // 2)
        tags += f"\\fscx82\\fscy82\\t(0,{first},\\fscx106\\fscy106)\\t({first},{second},\\fscx100\\fscy100)"
    return xy + tags


def write_ass(path: Path, config, cues, total):
    settings = config["settings"]
    w, h = settings["width"], settings["height"]
    scale = w / 1080
    family = config["font"]["family"]
    lines = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}",
             "WrapStyle: 0", "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
             "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding"]
    events = []
    styles = [("Caption", config["subtitles"])] + [(f"Overlay{i}", o) for i, o in enumerate(config["overlays"])]
    for name, style in styles:
        boxed = style.get("appearance", "plain") == "box"
        outline = ass_color(style.get("backgroundColor", "#111827"), style.get("backgroundOpacity", .8)) if boxed else ass_color(style.get("outlineColor", "#101010"))
        border = 12 * scale if boxed else style.get("outlineWidth", 3) * scale
        anchor, _, _ = position(style, w, h)
        lines.append(f"Style: {name},{style.get('fontFamily', family)},{style['fontSize'] * scale:.2f},"
                     f"{ass_color(style.get('color', '#FFFFFF'))},&H00FFFFFF,{outline},&H90000000,"
                     f"{-1 if style.get('bold', True) else 0},0,0,0,100,100,{style.get('letterSpacing', 0) * scale:.2f},0,"
                     f"{3 if boxed else 1},{border:.2f},{style.get('shadow', 1) * scale:.2f},{anchor},0,0,0,1")

    def add_event(name, style, content, start, end, layer):
        if not 0 <= start < end <= total + .05:
            raise ValueError(f"Text [{start:.3f}, {end:.3f}] exceeds video duration {total:.3f}")
        end = min(end, total)
        span = max(1, round((end - start) * 1000))
        anchor, x, y = position(style, w, h)
        size = style["fontSize"] * scale
        available = w * (1 - 2 * style.get("margin", 10) / 100)
        char_width = max(8, int(available / max(1, size * .62 + style.get("letterSpacing", 0) * scale)))
        if name == "Caption":
            char_width = min(char_width, style["maxChars"])
        content = ass_text(content, char_width)
        if style.get("appearance") == "band":
            padding = 18 * scale
            text_height = (content.count(r"\N") + 1) * size * 1.25
            top = y - (0 if style["position"] == "top" else text_height if style["position"] == "bottom" else text_height / 2) - padding
            left = w * style.get("margin", 10) / 100 - padding
            width = available + 2 * padding
            height = text_height + 2 * padding
            color = ass_color(style["backgroundColor"], style["backgroundOpacity"])
            plate = (f"{{\\an7{animation_tags(style, left, top, span, scale, plate=True)}\\bord0\\shad0"
                     f"\\1c&H{color[4:]}&\\1a&H{color[2:4]}&\\p1}}"
                     f"m 0 0 l {width:.2f} 0 l {width:.2f} {height:.2f} l 0 {height:.2f}{{\\p0}}")
            events.append(f"Dialogue: {layer},{ass_time(start)},{ass_time(end)},{name},,0,0,0,,{plate}")
        tags = f"{{\\an{anchor}{animation_tags(style, x, y, span, scale)}}}"
        events.append(f"Dialogue: {layer + 1},{ass_time(start)},{ass_time(end)},{name},,0,0,0,,{tags}{content}")

    for cue in cues:
        add_event("Caption", config["subtitles"], cue.text, cue.start, cue.end, 0)
    for i, overlay in enumerate(config["overlays"]):
        start, end = overlay_times(overlay, total)
        add_event(f"Overlay{i}", overlay, overlay["text"], start, end, 2)
    lines += ["", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text", *events]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
