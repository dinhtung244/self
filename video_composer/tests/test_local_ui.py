"""Local UI integration: file serving, safe asset references and one active render."""

from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import subprocess
import unittest
from unittest.mock import patch

from video_composer.local_ui import Handler, LocalApp, ThreadingHTTPServer
from video_composer.render_backend import binary


class LocalUITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.app = LocalApp(self.root)
        self.asset = "a" * 32
        self.source = self.root / "source.mp4"
        self.source.write_bytes(b"test-video-bytes")
        self.app.assets[self.asset] = {"kind": "video", "path": str(self.source)}

    def job(self):
        return {"version": 1, "output": "affiliate.mp4", "clips": [{"path": "asset:" + self.asset}],
                "audio": {"mode": "original"}, "subtitles": {"mode": "none"}}

    def test_render_keeps_order_and_defaults_to_full_source_duration(self):
        with patch.object(self.app, "_render"):
            result = self.app.start_render(self.job())
        self.assertEqual(result["state"], "rendering")
        job = json.loads(self.app.current["config"].read_text(encoding="utf-8"))
        self.assertEqual(job["clips"][0]["path"], str(self.source))
        self.assertNotIn("sourceIn", job["clips"][0])
        self.assertNotIn("sourceOut", job["clips"][0])
        with self.assertRaisesRegex(RuntimeError, "đang được render"):
            self.app.start_render(self.job())
        self.app.cancel()
        self.assertEqual(self.app.status()["state"], "cancelled")

    def test_cannot_render_arbitrary_filesystem_input(self):
        job = self.job()
        job["clips"][0]["path"] = str(self.source)
        with self.assertRaisesRegex(ValueError, "import"):
            self.app.start_render(job)

    def test_layout_preview_uses_real_styles_without_generating_tts(self):
        folder = self.root / "assets" / self.asset
        folder.mkdir(parents=True)
        source = folder / "source.mp4"
        subprocess.run([binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", "color=c=blue:s=180x320:r=30:d=1",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source)], check=True)
        self.app.register_asset(self.asset, "video", "scene1.mp4", source)
        job = self.job()
        job.update(audio={"mode": "tts"}, voiceover={"enabled": True},
                   subtitles={"mode": "tts"}, cta={"text": "Ưu đãi hôm nay", "display": "outro",
                   "duration": 5, "appearance": "band", "backgroundColor": "#ffd447"})
        result = self.app.preview({"project": job, "target": "cta"})
        identifier = result["url"].split("/")[-1].split(".")[0]
        preview_folder = self.root / "previews" / identifier
        self.assertGreater((preview_folder / "frame.jpg").stat().st_size, 100)
        config = json.loads((preview_folder / "preview.json").read_text(encoding="utf-8"))
        self.assertFalse(config["voiceover"]["enabled"])
        self.assertEqual(config["subtitles"]["mode"], "none")
        self.assertIn("Ưu đãi hôm nay", (preview_folder / "layout.ass").read_text(encoding="utf-8"))
        restarted = LocalApp(self.root)
        self.assertEqual(restarted.assets[self.asset]["name"], "scene1.mp4")
        self.assertIn(self.asset, restarted.info()["asset_ids"])

    def test_output_name_cannot_escape_managed_directory(self):
        job = self.job()
        job["output"] = "../../outside.mp4"
        with patch.object(self.app, "_render"):
            self.app.start_render(job)
        self.assertEqual(self.app.current["output"].parent.parent, self.root / "renders")

    def test_static_ui_and_video_range_download(self):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        except PermissionError:
            self.skipTest("Loopback socket not permitted in this sandbox")
        server.app = self.app
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            client.request("GET", "/")
            response = client.getresponse()
            page = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn("Mốc thời gian tự động", page)
            self.assertNotIn('data-field="sourceIn"', page)
            self.assertNotIn('data-field="sourceOut"', page)
            client.request("GET", "/media/" + self.asset, headers={"Range": "bytes=2-6"})
            response = client.getresponse()
            self.assertEqual(response.status, 206)
            self.assertEqual(response.getheader("Content-Range"), "bytes 2-6/16")
            self.assertEqual(response.read(), b"st-vi")
            client.request("POST", "/api/render", body=json.dumps(self.job()),
                           headers={"Origin": "https://untrusted.example", "Content-Type": "application/json"})
            response = client.getresponse()
            self.assertEqual(response.status, 403)
            response.read()
            self.assertIsNone(self.app.current)
            client.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
