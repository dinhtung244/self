"""Behavior tests with real FFmpeg media; no paid API or model download."""

from contextlib import redirect_stdout
import io
import json
import math
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from video_composer.config import load
from video_composer.render_backend import FFmpegBackend, binary
from video_composer.subtitle import ass_text, read_srt, read_tts_timing
from video_composer.video_project import render


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "clip.mp4").touch()
        self.path = self.root / "job.json"
        self.config = {"version": 1, "output": "out.mp4", "clips": [{"path": "clip.mp4"}]}

    def read(self):
        self.path.write_text(json.dumps(self.config), encoding="utf-8")
        return load(self.path)

    def test_local_relative_paths_and_fixed_defaults(self):
        c = self.read()
        self.assertEqual(c["clips"][0]["path"], str((self.root / "clip.mp4").resolve()))
        self.assertEqual((c["settings"]["width"], c["settings"]["height"], c["settings"]["fps"]), (1080, 1920, 30))

    def test_reject_mistyped_field_not_silent_default(self):
        self.config["clips"][0]["source_in"] = 1
        with self.assertRaisesRegex(ValueError, "unknown fields"):
            self.read()

    def test_reject_invalid_trim_and_nonfinite(self):
        for clip in [{"sourceIn": 3, "sourceOut": 2}, {"sourceIn": float("nan")}, {"keepAudio": "false"}]:
            with self.subTest(clip=clip):
                self.config["clips"] = [{"path": "clip.mp4", **clip}]
                with self.assertRaises(ValueError):
                    self.read()

    def test_reject_output_replacing_source(self):
        self.config["output"] = "clip.mp4"
        with self.assertRaisesRegex(ValueError, "overwrite an input"):
            self.read()

    def test_sidecar_cannot_overwrite_imported_subtitle(self):
        (self.root / "out.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nXin chào\n", encoding="utf-8")
        self.config["subtitles"] = {"mode": "srt", "path": "out.srt"}
        with self.assertRaisesRegex(ValueError, "sidecars cannot overwrite"):
            self.read()

    def test_duplicate_json_keys(self):
        self.path.write_text('{"version":1,"version":2}')
        with self.assertRaisesRegex(ValueError, "Duplicate JSON key"):
            load(self.path)

    def test_auto_subtitle_requires_narration_or_original_selection(self):
        self.config["subtitles"] = {"mode": "auto"}
        with self.assertRaisesRegex(ValueError, "require voiceover"):
            self.read()

    def test_subtitle_text_cannot_inject_ass_commands(self):
        value = ass_text("Mua {\\pos(0,0)} ngay\nGiá 199.000đ", 32)
        self.assertNotIn("{", value)
        self.assertNotIn(r"\pos", value)
        self.assertIn(r"\N", value)

    def test_srt_reject_reversed_timing(self):
        path = self.root / "bad.srt"
        path.write_text("1\n00:00:02,000 --> 00:00:01,000\nXin chào", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "end must be after"):
            read_srt(path)

    def test_audio_modes_are_exclusive_and_original_defaults_to_kept_sound(self):
        self.config["audio"] = {"mode": "original"}
        self.assertTrue(self.read()["clips"][0]["keepAudio"])
        self.config["voiceover"] = {"enabled": True, "file": "clip.mp4"}
        with self.assertRaisesRegex(ValueError, "conflicts"):
            self.read()
        self.config.pop("voiceover")
        self.config["audio"] = {"mode": "music"}
        with self.assertRaisesRegex(ValueError, "requires music"):
            self.read()
        self.config["music"] = {"path": "clip.mp4"}
        self.assertFalse(self.read()["clips"][0]["keepAudio"])
        self.config["audio"] = {"mode": "tts"}
        self.config["script"] = "Xin chào."
        self.assertTrue(self.read()["voiceover"]["enabled"])
        self.config["clips"][0]["keepAudio"] = True
        with self.assertRaisesRegex(ValueError, "conflicts"):
            self.read()

    def test_tts_timing_rejects_overlap_nonfinite_and_empty(self):
        timing = self.root / "timing.json"
        for cues in [[], [{"start": 0, "end": 2, "text": "Một"}, {"start": 1, "end": 3, "text": "Hai"}],
                     [{"start": 0, "end": float("nan"), "text": "Ba"}]]:
            timing.write_text(json.dumps({"version": 1, "cues": cues}), encoding="utf-8")
            with self.assertRaises(ValueError):
                read_tts_timing(timing)

    def test_overlay_style_and_duration_are_validated(self):
        self.config["cta"] = {"text": "Xem ưu đãi", "display": "outro", "duration": 5,
                              "appearance": "band", "backgroundColor": "#FFD447", "animation": "pop",
                              "fontSize": 72, "align": "center", "margin": 12}
        c = self.read()
        self.assertEqual(c["overlays"][0]["backgroundColor"], "#FFD447")
        self.assertEqual(c["overlays"][0]["position"], "bottom")
        for key, value in [("backgroundOpacity", 2), ("fontFamily", "Arial,Injected"), ("animation", "arbitrary"), ("color", "red")]:
            with self.subTest(key=key):
                invalid = dict(self.config["cta"], **{key: value})
                saved = self.config["cta"]
                self.config["cta"] = invalid
                with self.assertRaises(ValueError):
                    self.read()
                self.config["cta"] = saved

    def test_timing_presets_clamp_to_short_video(self):
        from video_composer.subtitle import overlay_times
        self.assertEqual(overlay_times({"display": "outro", "duration": 5}, 2), (0, 2))
        self.assertEqual(overlay_times({"display": "intro", "duration": 3}, 10), (0, 3))
        self.assertEqual(overlay_times({"display": "all"}, 10), (0, 10))


class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="composer-test-")
        cls.root = Path(cls.tmp.name)
        cls.ffmpeg = binary("ffmpeg")
        try:
            subprocess.run([cls.ffmpeg, "-version"], check=True, capture_output=True)
        except (OSError, subprocess.CalledProcessError):
            cls.tmp.cleanup()
            raise unittest.SkipTest("FFmpeg unavailable")
        # First source changes red→green at 4s. A correct 4–6s trim must be green.
        cls.ff(["-f", "lavfi", "-i", "color=c=red:s=160x90:r=24:d=4",
                "-f", "lavfi", "-i", "color=c=green:s=160x90:r=24:d=4",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=8",
                "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-map", "2:a",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(cls.root / "first clip's.mp4")])
        cls.ff(["-f", "lavfi", "-i", "color=c=blue:s=90x160:r=25:d=8",
                "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=8",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(cls.root / "blue.mp4")])
        cls.ff(["-i", str(cls.root / "blue.mp4"), "-an", "-c:v", "copy", str(cls.root / "silent.mp4")])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @classmethod
    def ff(cls, args):
        return subprocess.run([cls.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args],
                              check=True, capture_output=True).stdout

    def job(self, name, transition="none"):
        c = {"version": 1, "output": f"{name}.mp4",
             "settings": {"width": 270, "height": 480, "fps": 30, "encoder": "libx264", "threads": 2},
             "clips": [{"path": "first clip's.mp4", "sourceIn": 4, "sourceOut": 6, "keepAudio": True},
                       {"path": "blue.mp4", "sourceIn": 1, "sourceOut": 3, "keepAudio": False}]}
        if transition != "none":
            c["clips"][0]["transition"] = {"type": transition, "duration": .4}
        path = self.root / f"{name}.json"
        return c, path

    def execute(self, c, path, **kwargs):
        path.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            report = render(path, **kwargs)
        self.assertEqual(report["status"], "complete")
        return report, self.root / c["output"]

    def color(self, path, second):
        raw = self.ff(["-ss", str(second), "-i", str(path), "-frames:v", "1", "-vf", "crop=2:2:10:10,format=rgb24",
                       "-f", "rawvideo", "-"])
        return tuple(raw[:3])

    def rms(self, path, second):
        raw = self.ff(["-ss", str(second), "-i", str(path), "-t", "0.2", "-vn", "-ac", "1", "-ar", "48000",
                       "-f", "s16le", "-"])
        samples = struct.unpack(f"<{len(raw) // 2}h", raw)
        return math.sqrt(sum(v * v for v in samples) / len(samples))

    def test_real_trim_storyboard_original_audio_and_silent_clip(self):
        c, path = self.job("cut")
        report, output = self.execute(c, path)
        self.assertAlmostEqual(report["media"]["duration_seconds"], 4, delta=.06)
        r, g, b = self.color(output, .5)
        self.assertGreater(g, max(r, b) + 70, "sourceIn=4 should select green, not red")
        r, g, b = self.color(output, 2.5)
        self.assertGreater(b, max(r, g) + 100, "second clip must follow first")
        self.assertGreater(self.rms(output, .5), 1000)
        self.assertLess(self.rms(output, 2.5), 5, "keepAudio=false must remove the original tone")

    def test_crossfade_overlap_changes_duration_and_blends_pixels(self):
        c, path = self.job("fade", "fade")
        report, output = self.execute(c, path)
        self.assertAlmostEqual(report["media"]["duration_seconds"], 3.6, delta=.06)
        r, g, b = self.color(output, 1.8)
        self.assertGreater(g, 20)
        self.assertGreater(b, 40)
        self.assertLess(r, 15)

    def test_mixed_cuts_fades_wipes_silent_input_and_text(self):
        c, path = self.job("mixed")
        c["clips"] += [dict(c["clips"][0]), dict(c["clips"][1])]
        c["clips"][1]["transition"] = {"type": "fade", "duration": .3}
        c["clips"][2]["transition"] = {"type": "wipeleft", "duration": .3}
        c["clips"][3].update(path="silent.mp4", keepAudio=True)
        c["cta"] = {"text": "Ưu đãi hôm nay · 199.000đ"}
        report, _ = self.execute(c, path)
        self.assertAlmostEqual(report["media"]["duration_seconds"], 7.4, delta=.06)

    def test_music_loops_and_ducks_during_delayed_narration(self):
        c, path = self.job("duck")
        for clip in c["clips"]:
            clip["keepAudio"] = False
        music, narration = self.root / "music.wav", self.root / "narration.wav"
        self.ff(["-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=1", str(music)])
        self.ff(["-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000:duration=1", str(narration)])
        c["music"] = {"path": music.name, "volume": .3, "duck": True, "fadeIn": 0, "fadeOut": 0}
        c["voiceover"] = {"enabled": True, "file": narration.name, "start": .5}
        _, output = self.execute(c, path)

        def amplitude(second, frequency):
            raw = self.ff(["-ss", str(second), "-i", str(output), "-t", "0.2", "-vn", "-ac", "1", "-ar", "48000", "-f", "s16le", "-"])
            samples = struct.unpack(f"<{len(raw) // 2}h", raw)
            real = sum(v * math.cos(2 * math.pi * frequency * i / 48000) for i, v in enumerate(samples))
            imag = sum(v * math.sin(2 * math.pi * frequency * i / 48000) for i, v in enumerate(samples))
            return math.hypot(real, imag) / len(samples)

        during = amplitude(.9, 220)
        after = amplitude(2.8, 220)  # Past music's 1-second source: must be looping.
        self.assertGreater(after, 100)
        self.assertLess(during, after * .7)
        self.assertGreater(amplitude(.9, 1000), amplitude(2.8, 1000) * 5)

    def test_invalid_source_out_fails_before_render(self):
        c, path = self.job("invalid")
        c["clips"][0]["sourceOut"] = 9
        path.write_text(json.dumps(c))
        with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, "exceeds video duration"):
            render(path)
        self.assertFalse((self.root / c["output"]).exists())

    def test_existing_tts_timestamps_bypass_whisper_and_follow_audio_start(self):
        c, path = self.job("timed-tts")
        narration, timing = self.root / "timed-voice.wav", self.root / "timing.json"
        self.ff(["-f", "lavfi", "-i", "sine=duration=1", str(narration)])
        timing.write_text(json.dumps({"version": 1, "cues": [{"start": .1, "end": .9, "text": "Ưu đãi 199.000đ"}]}, ensure_ascii=False), encoding="utf-8")
        for clip in c["clips"]:
            clip["keepAudio"] = False
        c["audio"] = {"mode": "tts"}
        c["voiceover"] = {"file": narration.name, "start": .5}
        c["subtitles"] = {"mode": "tts", "path": timing.name, "model": "nonexistent-whisper"}
        with patch("video_composer.subtitle.transcribe", side_effect=AssertionError("Whisper must not run")):
            report, output = self.execute(c, path)
        self.assertFalse(report["whisper_used"])
        self.assertEqual(report["subtitle_timing"], "provided_tts_timestamps")
        cue = read_srt(output.with_suffix(".srt"))[0]
        self.assertAlmostEqual(cue.start, .6, places=3)
        self.assertAlmostEqual(cue.end, 1.4, places=3)
        self.assertEqual(cue.text, "Ưu đãi 199.000đ")

    def test_original_mode_normalizes_different_source_levels(self):
        c, path = self.job("normalize-levels")
        quiet = self.root / "quiet.mp4"
        self.ff(["-i", str(self.root / "blue.mp4"), "-c:v", "copy", "-af", "volume=0.03", "-c:a", "aac", str(quiet)])
        c["clips"][1].update(path=quiet.name, keepAudio=True)
        c["audio"] = {"mode": "original", "normalizeOriginal": True}
        _, output = self.execute(c, path)
        first, second = self.rms(output, .5), self.rms(output, 2.5)
        self.assertGreater(min(first, second), 1000)
        self.assertLess(max(first, second) / min(first, second), 1.5)

    def test_styled_cta_color_position_and_outro_timing_are_burned_into_mp4(self):
        c, path = self.job("styled-cta")
        c["cta"] = {"text": "XEM ƯU ĐÃI", "display": "outro", "duration": 1,
                    "appearance": "band", "backgroundColor": "#FFD447", "backgroundOpacity": 1,
                    "color": "#182235", "fontSize": 72, "position": "bottom", "margin": 10,
                    "animation": "pop", "outlineWidth": 0, "shadow": 0}
        report, output = self.execute(c, path)
        def pixel(second):
            return tuple(self.ff(["-ss", str(second), "-i", str(output), "-frames:v", "1",
                                  "-vf", "crop=2:2:30:430,format=rgb24", "-f", "rawvideo", "-"])[:3])
        before, after = pixel(2.5), pixel(3.6)
        self.assertGreater(before[2], 180, "CTA should not yet cover the blue video")
        self.assertGreater(after[0], 200)
        self.assertGreater(after[1], 150)
        self.assertLess(after[2], 110)
        self.assertEqual(report["media"]["frames"], 120)

    def test_long_voiceover_failure_preserves_existing_output(self):
        c, path = self.job("preserve")
        c["clips"] = [c["clips"][0]]
        voice = self.root / "too-long.wav"
        self.ff(["-f", "lavfi", "-i", "sine=duration=3", str(voice)])
        c["voiceover"] = {"enabled": True, "file": voice.name}
        output = self.root / c["output"]
        output.write_bytes(b"previous successful artifact")
        path.write_text(json.dumps(c))
        with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, "narration is never silently cut"):
            render(path, overwrite=True)
        self.assertEqual(output.read_bytes(), b"previous successful artifact")
        self.assertEqual(json.loads(output.with_suffix(".report.json").read_text())["status"], "failed")

    def test_output_lock_rejects_another_writer(self):
        from video_composer.upstream import output_lock

        c, path = self.job("locked")
        path.write_text(json.dumps(c))
        with output_lock((self.root / c["output"]).with_suffix(".lock")):
            with self.assertRaisesRegex(ValueError, "Another render"):
                render(path)


if __name__ == "__main__":
    unittest.main()
