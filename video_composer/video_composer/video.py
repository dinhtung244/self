"""Scene normalization adapted from MPT video_project.py; graph assembly is new.

Copyright (c) 2024 Harry; MIT, see third_party/MoneyPrinterTurbo.LICENSE.
"""

import math
from pathlib import Path


def duration(info):
    value = float(info["format"]["duration"])
    if not math.isfinite(value) or value <= 0:
        raise ValueError("Media duration must be finite and positive")
    return value


def has_audio(info):
    return any(s["codec_type"] == "audio" for s in info["streams"])


def plan(config, backend):
    clips = config["clips"]
    fps = config["settings"]["fps"]
    for i, clip in enumerate(clips):
        info = backend.probe(clip["path"])
        videos = [s for s in info["streams"] if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")]
        if not videos:
            raise ValueError(f"Clip {i + 1} has no video stream")
        if videos[0].get("color_transfer") in ("smpte2084", "arib-std-b67"):
            raise ValueError(f"Clip {i + 1} is HDR; convert to SDR before this POC (no implicit tone mapping)")
        # Prefer the visual duration to the container duration (audio may extend it).
        source_duration = float(videos[0].get("duration") or duration(info))
        end = clip.get("sourceOut", source_duration)
        if end > source_duration + 0.001:
            raise ValueError(f"Clip {i + 1}: sourceOut={end} exceeds video duration={source_duration}")
        frame_count = round((end - clip["sourceIn"]) * fps)
        if frame_count < 1:
            raise ValueError(f"Clip {i + 1}: trim must retain at least one frame")
        clip.update(duration=frame_count / fps, frames=frame_count, hasAudio=has_audio(info),
                    sourceInfo={"video_duration": source_duration,
                                "video": {key: videos[0].get(key) for key in
                                          ("codec_name", "width", "height", "avg_frame_rate", "r_frame_rate", "color_transfer")},
                                "audio": [{key: a.get(key) for key in ("codec_name", "sample_rate", "channels", "duration")}
                                          for a in info["streams"] if a["codec_type"] == "audio"]})
        transition = clip["transition"]
        transition["duration"] = round(transition["duration"] * fps) / fps
        if transition["type"] != "none" and transition["duration"] == 0:
            raise ValueError("Transition must last at least one output frame")
    for i, clip in enumerate(clips):
        incoming = clips[i - 1]["transition"]["duration"] if i else 0
        outgoing = clip["transition"]["duration"]
        if incoming + outgoing >= clip["duration"]:
            raise ValueError(f"Clip {i + 1}: incoming + outgoing transitions must be shorter than the clip")
    cursor = 0
    for clip in clips:
        clip["startFrame"] = cursor
        cursor += clip["frames"]
        clip["endFrame"] = cursor
        cursor -= round(clip["transition"]["duration"] * fps)
    return cursor / fps


def normalize(clip, index, settings, backend):
    w, h, fps = settings["width"], settings["height"], settings["fps"]
    # Upstream cover/crop in display coordinates, square pixels, fixed FPS.
    aspect = "if(gt(sar,0),dar,a)"
    vf = (f"scale=w='max({w},2*ceil({h}*{aspect}/2))':"
          f"h='max({h},2*ceil({w}/{aspect}/2))':out_color_matrix=bt709:out_range=tv,"
          f"crop={w}:{h},setsar=1,fps={fps},format=yuv420p,"
          f"tpad=stop_mode=clone:stop_duration={1 / fps:.9f},trim=duration={clip['duration']},setpts=PTS-STARTPTS")
    args = ["-ss", str(clip["sourceIn"]), "-t", str(clip["duration"]), "-i", clip["path"]]
    if clip["keepAudio"] and clip["hasAudio"]:
        norm = (f"loudnorm=I={clip['targetLufs']}:TP=-2:LRA=11,aresample=48000,"
                if clip.get("normalizeAudio") else "")
        audio = f"[0:a:0]aresample=48000,aformat=channel_layouts=stereo,{norm}volume={clip['volume']},apad,atrim=duration={clip['duration']},asetpts=PTS-STARTPTS[a]"
    else:
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        audio = f"[1:a]atrim=duration={clip['duration']},asetpts=PTS-STARTPTS[a]"
    args += ["-filter_complex", f"[0:v:0]{vf}[v];{audio}", "-map", "[v]", "-map", "[a]",
             "-t", str(clip["duration"]), "-r", str(fps), "-video_track_timescale", "90000"]
    output = backend.work / f"scene-{index:03d}.mp4"
    backend.encode(args, output)
    return output


def assemble(paths, clips, total, backend):
    output = backend.work / "assembly.mp4"
    if len(paths) == 1:
        return paths[0]
    if all(c["transition"]["type"] == "none" for c in clips):
        # Numeric generated filenames avoid concat escaping on Windows and spaces/apostrophes.
        listing = backend.work / "concat.txt"
        listing.write_text("".join(f"file '{p.name}'\n" for p in paths), encoding="utf-8")
        backend.run(backend.base() + ["-f", "concat", "-safe", "1", "-i", str(listing),
                    "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", "-t", str(total),
                    "-movflags", "+faststart", str(output)])
        return output
    args = []
    graph = []
    for i, path in enumerate(paths):
        args += ["-threads", "1", "-i", str(path)]
        graph += [f"[{i}:v]settb=AVTB,setpts=PTS-STARTPTS[v{i}]",
                  f"[{i}:a]atrim=duration={clips[i]['duration']},asetpts=PTS-STARTPTS[a{i}]"]
    v, a = "v0", "a0"
    elapsed = clips[0]["duration"]
    for i in range(1, len(paths)):
        t = clips[i - 1]["transition"]
        nv, na = f"joinedv{i}", f"joineda{i}"
        if t["type"] == "none":
            graph += [f"[{v}][v{i}]concat=n=2:v=1:a=0[{nv}]",
                      f"[{a}][a{i}]concat=n=2:v=0:a=1[{na}]"]
        else:
            graph += [f"[{v}][v{i}]xfade=transition={t['type']}:duration={t['duration']}:offset={elapsed - t['duration']:.9f}[{nv}]",
                      f"[{a}][a{i}]acrossfade=d={t['duration']}:c1=tri:c2=tri[{na}]"]
        elapsed += clips[i]["duration"] - t["duration"]
        v, a = nv, na
    graph += [f"[{v}]format=yuv420p[outv]", f"[{a}]apad,atrim=duration={total}[outa]"]
    (backend.work / "assembly.filters").write_text(";\n".join(graph), encoding="utf-8")
    backend.encode(args + ["-filter_complex", ";".join(graph), "-map", "[outv]",
                          "-map", "[outa]", "-t", str(total)], output)
    return output


def look_filters(settings):
    return {
        "original": [],
        "crisp": ["eq=contrast=1.07:saturation=1.06:brightness=0.005"],
        "warm": ["colorbalance=rs=0.03:bs=-0.025:rm=0.02:bm=-0.015", "eq=saturation=1.04"],
        "cinema": ["eq=contrast=1.08:saturation=0.9:brightness=-0.012", "colorbalance=bs=0.025:rs=-0.01"]
    }[settings.get("look", "original")]
