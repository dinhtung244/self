"""One local FFmpeg mix: original sound + narration + looped/ducked BGM."""


def mix(assembly, narration, config, total, backend):
    args = ["-i", str(assembly)]
    graph = [f"[0:a]aresample=48000,apad,atrim=duration={total},asetpts=PTS-STARTPTS[original]"]
    tracks = ["original"]
    duck_original = bool(config.get("music", {}).get("duck") and not narration
                         and any(c["keepAudio"] and c["hasAudio"] for c in config["clips"]))
    if duck_original:
        graph += ["[original]asplit=2[source][duck]"]
        tracks = ["source"]
    if narration:
        args += ["-i", str(narration)]
        delay = round(config["voiceover"]["start"] * 1000)
        graph += [f"[1:a]volume={config['voiceover']['volume']},adelay={delay}:all=1,apad,atrim=duration={total}[voice]"]
        if config.get("music", {}).get("duck"):
            graph += ["[voice]asplit=2[narration][duck]"]
            tracks.append("narration")
        else:
            tracks.append("voice")
    if config.get("music"):
        m = config["music"]
        index = 2 if narration else 1
        args += ["-stream_loop", "-1", "-i", m["path"]]
        # Normalize each music source before applying user gain. Source volume
        # remains explicitly user-controlled; final limiter prevents overload.
        graph += [f"[{index}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=duration={total},asetpts=PTS-STARTPTS,"
                  f"loudnorm=I=-18:TP=-2:LRA=11,volume={m['volume']},"
                  f"afade=t=in:st=0:d={min(total, m['fadeIn'])},"
                  f"afade=t=out:st={max(0, total - m['fadeOut'])}:d={min(total, m['fadeOut'])}[music]"]
        if m["duck"] and (narration or duck_original):
            graph += ["[music][duck]sidechaincompress=threshold=0.025:ratio=8:attack=20:release=300[ducked]"]
            tracks.append("ducked")
        else:
            tracks.append("music")
    labels = "".join(f"[{t}]" for t in tracks)
    graph += [f"{labels}amix=inputs={len(tracks)}:duration=first:normalize=0,"
              f"alimiter=limit=0.95:level=0:latency=1,aresample=48000,apad,atrim=duration={total}[mixed]"]
    (backend.work / "audio.filters").write_text(";\n".join(graph), encoding="utf-8")
    output = backend.work / "mix.wav"
    backend.run(backend.base() + args + ["-filter_complex", ";".join(graph), "-map", "[mixed]",
                "-vn", "-t", str(total), "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(output)])
    return output
