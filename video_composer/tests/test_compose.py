import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from video_composer.compose import compose, storyboard_paths


class QuickToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.clips = self.root / "clips"
        self.clips.mkdir()
        for name in ["scene10.mp4", "scene2.MP4", "scene1.mp4"]:
            (self.clips / name).touch()
        self.args = argparse.Namespace(clips_dir=self.clips, mode="original", output=self.root / "out/video.mp4",
            overwrite=False, keep_work=False, script_file=None, music=None, product="Sản phẩm",
            cta="Xem ưu đãi", font_family="Arial", font_file=None, encoder="auto", voice="Hải Đăng",
            music_volume=.12, transition="fade", transition_duration=.3)

    def test_storyboard_uses_natural_numeric_order(self):
        self.assertEqual([p.name for p in storyboard_paths(self.clips)], ["scene1.mp4", "scene2.MP4", "scene10.mp4"])

    def test_saves_reusable_valid_job_without_modifying_source(self):
        def inspect(path, **kwargs):
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(raw["audio"]["mode"], "original")
            self.assertEqual(raw["clips"][0]["path"], "../clips/scene1.mp4")
            self.assertEqual(raw["settings"]["width"], 1080)
            return {"job": str(path)}
        with patch("video_composer.compose.render", side_effect=inspect), redirect_stdout(io.StringIO()):
            result = compose(self.args)
        self.assertTrue(Path(result["job"]).is_file())
        self.assertEqual(len(list(self.clips.iterdir())), 3)

    def test_modes_require_real_input_music_and_script(self):
        self.args.mode = "tts"
        with self.assertRaisesRegex(ValueError, "script-file"):
            compose(self.args)
        self.args.mode = "music"
        with self.assertRaisesRegex(ValueError, "requires --music"):
            compose(self.args)

    def test_existing_output_is_protected(self):
        self.args.output.parent.mkdir(parents=True)
        self.args.output.write_bytes(b"previous")
        with self.assertRaisesRegex(ValueError, "Output exists"):
            compose(self.args)
        self.assertEqual(self.args.output.read_bytes(), b"previous")
