import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from video_composer.metrics import gpu_row, maximum
from video_composer.render_backend import FFmpegBackend, MediaError


class MetricsTests(unittest.TestCase):
    def test_gpu_unavailable_is_null_not_zero_and_csv_names_are_supported(self):
        row = gpu_row('0, "NVIDIA T1200 Laptop GPU", GPU-123, 550.00, 512, 4096, N/A, 56')
        self.assertEqual(row["memory_used_mib"], 512)
        self.assertIsNone(row["gpu_utilization_percent"])
        self.assertIsNone(maximum([None, None]))

    def test_strict_nvenc_cannot_report_cpu_as_gpu(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            backend = FFmpegBackend({"encoder": "h264_nvenc", "requireEncoder": True}, root,
                                     {"warnings": [], "stages": []}, root / "log.jsonl")
            with patch.object(backend, "run", return_value="no available NVIDIA encoder"):
                with self.assertRaisesRegex(MediaError, "Strict NVENC run unavailable"):
                    backend.choose_encoder(False)

    def test_strict_runtime_nvenc_failure_does_not_fall_back(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            backend = FFmpegBackend({"crf": 20, "threads": 2, "requireEncoder": True}, root,
                                     {"warnings": [], "stages": []}, root / "log.jsonl")
            backend.encoder = "h264_nvenc"
            with patch.object(backend, "run", side_effect=MediaError("driver failed")) as invoke:
                with self.assertRaisesRegex(MediaError, "driver failed"):
                    backend.encode([], root / "out.mp4")
                self.assertEqual(invoke.call_count, 1)
