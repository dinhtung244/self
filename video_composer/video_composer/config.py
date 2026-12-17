"""Strict, dependency-free validation. All paths are relative to the JSON."""

import json
import math
from pathlib import Path
import re


def obj(value, allowed, where):
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be an object")
    unknown = set(value) - set(allowed.split())
    if unknown:
        raise ValueError(f"{where}: unknown fields {sorted(unknown)}")
    return dict(value)


def number(value, low, high, where):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{where} must be a number")
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{where} must be finite, between {low} and {high}")
    return value


def boolean(value, where):
    if type(value) is not bool:
        raise ValueError(f"{where} must be true/false")
    return value


def choice(value, choices, where):
    if value not in choices:
        raise ValueError(f"{where} must be one of {choices}")
    return value


def text(value, where, maximum=10000):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f"{where} must be nonempty text, at most {maximum} characters")
    return value


def local_path(value, base, where, exists=True):
    text(value, where)
    if "://" in value:
        raise ValueError(f"{where}: only local paths are supported")
    path = (base / value).resolve()
    if exists and not path.is_file():
        raise ValueError(f"{where}: file not found: {path}")
    return str(path)


STYLE_FIELDS = "fontFamily bold align margin appearance backgroundColor backgroundOpacity outlineColor outlineWidth shadow animation letterSpacing"


def color(value, where):
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError(f"{where} must be #RRGGBB")
    return value


def style(value, where, *, subtitle=False):
    """Shared typography contract for product, CTA, extra text and subtitles."""
    if "fontFamily" in value:
        value["fontFamily"] = text(value["fontFamily"], where + ".fontFamily", 100)
        if any(x in value["fontFamily"] for x in ",\n\r{}\\"):
            raise ValueError(where + ".fontFamily contains unsupported characters")
    value["position"] = choice(value.get("position", "bottom" if subtitle else "top"), ["top", "center", "bottom"], where + ".position")
    value["align"] = choice(value.get("align", "center"), ["left", "center", "right"], where + ".align")
    value["appearance"] = choice(value.get("appearance", "plain"), ["plain", "box", "band"], where + ".appearance")
    value["animation"] = choice(value.get("animation", "none" if subtitle else "fade"), ["none", "fade", "slide", "pop"], where + ".animation")
    value["bold"] = boolean(value.get("bold", True), where + ".bold")
    value["color"] = color(value.get("color", "#FFFFFF"), where + ".color")
    value["backgroundColor"] = color(value.get("backgroundColor", "#111827"), where + ".backgroundColor")
    value["outlineColor"] = color(value.get("outlineColor", "#101010"), where + ".outlineColor")
    for key, default, low, high in [("margin", 20 if subtitle else 10, 0, 30),
                                     ("backgroundOpacity", .8, 0, 1), ("outlineWidth", 3, 0, 10),
                                     ("shadow", 1, 0, 10), ("letterSpacing", 0, 0, 12)]:
        value[key] = number(value.get(key, default), low, high, where + "." + key)
    return value


def load(path: Path) -> dict:
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result

    base = path.resolve().parent
    c = obj(json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_pairs),
            "version output script settings clips audio voiceover subtitles music overlays product cta font", "project")
    if type(c.get("version")) is not int or c["version"] != 1:
        raise ValueError("version must be 1")
    c["output"] = local_path(c.get("output"), base, "output", exists=False)
    if Path(c["output"]).suffix.lower() != ".mp4":
        raise ValueError("output must end in .mp4")
    c["script"] = c.get("script", "")
    if not isinstance(c["script"], str) or len(c["script"]) > 100000:
        raise ValueError("script must be text under 100000 characters")
    s = obj(c.get("settings", {}), "width height fps encoder threads crf timeout measureResources requireEncoder gpuIndex look fadeIn fadeOut", "settings")
    for key, default, low, high in [("width", 1080, 64, 3840), ("height", 1920, 64, 3840),
                                    ("fps", 30, 1, 60), ("threads", 4, 1, 16), ("crf", 20, 0, 40)]:
        s[key] = number(s.get(key, default), low, high, f"settings.{key}")
        if type(s[key]) is not int:
            raise ValueError(f"settings.{key} must be an integer")
    if s["width"] % 2 or s["height"] % 2:
        raise ValueError("width and height must be even")
    s["encoder"] = choice(s.get("encoder", "auto"), ["auto", "libx264", "h264_nvenc"], "encoder")
    s["timeout"] = number(s.get("timeout", 1800), 1, 86400, "timeout")
    s["measureResources"] = boolean(s.get("measureResources", False), "measureResources")
    s["requireEncoder"] = boolean(s.get("requireEncoder", False), "requireEncoder")
    s["gpuIndex"] = number(s.get("gpuIndex", 0), 0, 32, "gpuIndex")
    if type(s["gpuIndex"]) is not int:
        raise ValueError("gpuIndex must be an integer")
    c["settings"] = s
    s["look"] = choice(s.get("look", "original"), ["original", "crisp", "warm", "cinema"], "settings.look")
    for key in ("fadeIn", "fadeOut"):
        s[key] = number(s.get(key, 0), 0, 3, "settings." + key)
    audio = obj(c.get("audio", {}), "mode normalizeOriginal targetLufs", "audio")
    # Absent mode preserves existing POC JSON behavior. Explicit modes are exclusive.
    if "mode" in audio:
        choice(audio["mode"], ["original", "tts", "music"], "audio.mode")
    audio["normalizeOriginal"] = boolean(audio.get("normalizeOriginal", "mode" in audio), "normalizeOriginal")
    audio["targetLufs"] = number(audio.get("targetLufs", -16), -30, -10, "targetLufs")
    c["audio"] = audio
    clips = c.get("clips")
    if not isinstance(clips, list) or not 1 <= len(clips) <= 50:
        raise ValueError("clips must contain 1–50 entries in storyboard order")
    for i, raw in enumerate(clips):
        p = f"clips[{i}]"
        clip = obj(raw, "path sourceIn sourceOut keepAudio volume transition", p)
        clip["path"] = local_path(clip.get("path"), base, p + ".path")
        clip["sourceIn"] = number(clip.get("sourceIn", 0), 0, 86400, p + ".sourceIn")
        if "sourceOut" in clip:
            clip["sourceOut"] = number(clip["sourceOut"], 0, 86400, p + ".sourceOut")
            if clip["sourceOut"] <= clip["sourceIn"]:
                raise ValueError(p + ": sourceOut must exceed sourceIn")
        clip["keepAudio"] = boolean(clip.get("keepAudio", audio.get("mode") == "original"), p + ".keepAudio")
        if audio.get("mode") in ("tts", "music") and clip["keepAudio"]:
            raise ValueError(p + ": keepAudio=true conflicts with audio.mode=" + audio["mode"])
        clip["normalizeAudio"] = audio["normalizeOriginal"]
        clip["targetLufs"] = audio["targetLufs"]
        clip["volume"] = number(clip.get("volume", 1), 0, 4, p + ".volume")
        t = obj(clip.get("transition", {}), "type duration", p + ".transition")
        t["type"] = choice(t.get("type", "none"), ["none", "fade", "wipeleft", "slideright"], "transition.type")
        t["duration"] = number(t.get("duration", 0 if t["type"] == "none" else 0.3), 0, 2, "transition.duration")
        if (t["type"] == "none") != (t["duration"] == 0):
            raise ValueError("transition none requires duration=0; other transitions require duration>0")
        if i == len(clips) - 1 and t["type"] != "none":
            raise ValueError("The last clip cannot transition to a nonexistent next clip")
        clip["transition"] = t
        clips[i] = clip
    v = obj(c.get("voiceover", {}), "enabled file voice precision volume start", "voiceover")
    v["enabled"] = boolean(v.get("enabled", audio.get("mode") == "tts"), "voiceover.enabled")
    if audio.get("mode") in ("original", "music") and v["enabled"]:
        raise ValueError("voiceover.enabled conflicts with audio.mode=" + audio["mode"])
    if audio.get("mode") == "tts" and not v["enabled"]:
        raise ValueError("audio.mode=tts requires voiceover.enabled=true")
    if v.get("file"):
        v["file"] = local_path(v["file"], base, "voiceover.file")
    if v["enabled"] and not v.get("file") and not c["script"].strip():
        raise ValueError("TTS requires script, or supply voiceover.file")
    if "voice" in v:
        text(v["voice"], "voiceover.voice", 100)
    v["precision"] = choice(v.get("precision", "fp32"), ["fp32", "int8"], "voiceover.precision")
    v["volume"] = number(v.get("volume", 1), 0, 4, "voiceover.volume")
    v["start"] = number(v.get("start", 0), 0, 86400, "voiceover.start")
    c["voiceover"] = v
    sub = obj(c.get("subtitles", {}), "mode path model device computeType language source wordLevel maxChars fontSize position color " + STYLE_FIELDS, "subtitles")
    sub["mode"] = choice(sub.get("mode", "none"), ["none", "auto", "srt", "tts"], "subtitles.mode")
    if sub["mode"] == "srt" or (sub["mode"] == "tts" and "path" in sub):
        sub["path"] = local_path(sub.get("path"), base, "subtitles.path")
    if sub["mode"] == "tts" and not v["enabled"]:
        raise ValueError("subtitles.mode=tts requires voiceover.enabled=true")
    if sub["mode"] == "tts" and v.get("file") and not sub.get("path"):
        raise ValueError("Existing narration requires subtitles.path with real TTS timestamps (SRT or JSON)")
    sub["model"] = str((base / sub.get("model", "../models/whisper-small")).resolve())
    sub["device"] = choice(sub.get("device", "cpu"), ["cpu", "cuda"], "subtitles.device")
    sub["computeType"] = choice(sub.get("computeType", "int8"), ["int8", "float16", "float32", "int8_float16"], "subtitles.computeType")
    sub["language"] = text(sub.get("language", "vi"), "subtitles.language", 12)
    sub["source"] = choice(sub.get("source", "narration"), ["narration", "original"], "subtitles.source")
    if sub["mode"] == "auto" and sub["source"] == "original" and not any(p["keepAudio"] for p in clips):
        raise ValueError("Auto subtitles from original require audible source clips")
    if sub["mode"] == "auto" and sub["source"] == "narration" and not v["enabled"]:
        raise ValueError("Auto subtitles from narration require voiceover.enabled=true")
    sub["wordLevel"] = boolean(sub.get("wordLevel", False), "subtitles.wordLevel")
    sub["fontSize"] = number(sub.get("fontSize", 52), 12, 160, "subtitles.fontSize")
    sub["maxChars"] = number(sub.get("maxChars", 32), 8, 80, "subtitles.maxChars")
    if type(sub["maxChars"]) is not int:
        raise ValueError("subtitles.maxChars must be an integer")
    c["subtitles"] = style(sub, "subtitles", subtitle=True)
    if "music" in c:
        m = obj(c["music"], "path volume duck fadeIn fadeOut", "music")
        m["path"] = local_path(m.get("path"), base, "music.path")
        m["volume"] = number(m.get("volume", .12), 0, 2, "music.volume")
        m["duck"] = boolean(m.get("duck", True), "music.duck")
        m["fadeIn"] = number(m.get("fadeIn", .3), 0, 30, "music.fadeIn")
        m["fadeOut"] = number(m.get("fadeOut", 1), 0, 30, "music.fadeOut")
        c["music"] = m
    if audio.get("mode") == "music" and "music" not in c:
        raise ValueError("audio.mode=music requires music.path")
    overlays = c.get("overlays", [])
    if not isinstance(overlays, list) or len(overlays) > 100:
        raise ValueError("overlays must be a list with at most 100 entries")
    for name in ("product", "cta"):
        if name in c:
            overlays = [*overlays, {**obj(c[name], "text start end position fontSize color display duration " + STYLE_FIELDS, name), "_role": name}]
    for i, raw in enumerate(overlays):
        o = obj(raw, "text start end position fontSize color _role display duration " + STYLE_FIELDS, f"overlay[{i}]")
        o["text"] = text(o.get("text"), "overlay.text", 500)
        for key in ("start", "end"):
            if key in o:
                o[key] = number(o[key], 0, 86400, "overlay." + key)
        o["position"] = choice(o.get("position", "bottom" if o.get("_role") == "cta" else "top"), ["top", "center", "bottom"], "overlay.position")
        o["fontSize"] = number(o.get("fontSize", 64), 12, 160, "overlay.fontSize")
        if "display" in o:
            o["display"] = choice(o["display"], ["all", "intro", "outro"], "overlay.display")
            if "start" in o or "end" in o:
                raise ValueError("Use display/duration OR start/end for an overlay, not both")
            o["duration"] = number(o.get("duration", 4), .1, 120, "overlay.duration")
        overlays[i] = style(o, f"overlay[{i}]")
    c["overlays"] = overlays
    font = obj(c.get("font", {}), "family file", "font")
    font["family"] = text(font.get("family", "Arial"), "font.family", 100)
    if any(x in font["family"] for x in ",\n\r"):
        raise ValueError("font.family cannot contain commas or newlines")
    if "file" in font:
        font["file"] = local_path(font["file"], base, "font.file")
    c["font"] = font
    inputs = [p["path"] for p in clips]
    inputs += [v["file"]] if v.get("file") else []
    inputs += [c["music"]["path"]] if c.get("music") else []
    inputs += [sub["path"]] if sub.get("path") else []
    inputs += [font["file"]] if font.get("file") else []
    inputs.append(str(path.resolve()))
    output = Path(c["output"])
    destinations = [output, *(output.with_suffix(ext).resolve() for ext in
                              (".report.json", ".log.jsonl", ".srt", ".ass", ".lock"))]
    if any(str(destination) in inputs for destination in destinations):
        raise ValueError("output and its sidecars cannot overwrite an input or the JSON config")
    return c
