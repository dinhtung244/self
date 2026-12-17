"""Opt-in sampled RAM and NVIDIA board VRAM; no monitoring service or SDK."""

import csv
import math
import os
import shutil
import subprocess
import threading


def maximum(values):
    values = [v for v in values if v is not None]
    return max(values) if values else None


def gpu_row(line):
    cells = next(csv.reader([line]))
    if len(cells) != 8:
        return None
    def numeric(value):
        try:
            result = float(value.strip())
            return result if math.isfinite(result) else None
        except ValueError:
            return None
    return {"index": cells[0].strip(), "name": cells[1].strip(), "uuid": cells[2].strip(),
            "driver_version": cells[3].strip(), "memory_used_mib": numeric(cells[4]),
            "memory_total_mib": numeric(cells[5]), "gpu_utilization_percent": numeric(cells[6]),
            "temperature_c": numeric(cells[7])}


class ResourceSampler:
    def __init__(self, gpu_index=0):
        try:
            import psutil
        except ImportError as exc:
            raise ValueError('Resource measurement requires pip install ".[benchmark]"') from exc
        self.psutil = psutil
        self.parent = psutil.Process()
        self.stop = threading.Event()
        self.ram, self.available, self.gpu = [], [], []
        self.errors = set()
        self.gpu_process = None
        self.gpu_thread = None
        smi = shutil.which("nvidia-smi")
        if not smi and os.name == "nt":
            from pathlib import Path
            candidate = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "NVIDIA Corporation/NVSMI/nvidia-smi.exe"
            smi = str(candidate) if candidate.is_file() else None
        if smi:
            try:
                self.gpu_process = subprocess.Popen([
                    smi, "--query-gpu=index,name,uuid,driver_version,memory.used,memory.total,utilization.gpu,temperature.gpu",
                    "--format=csv,noheader,nounits", "-i", str(gpu_index), "-lms", "500"],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                    encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                self.gpu_thread = threading.Thread(target=self.read_gpu, daemon=True)
                self.gpu_thread.start()
            except OSError as exc:
                self.errors.add("nvidia-smi: " + str(exc))
        else:
            self.errors.add("nvidia-smi unavailable; VRAM is unmeasured (null), not zero")
        self.sample_ram()
        self.thread = threading.Thread(target=self.read_ram, daemon=True)
        self.thread.start()

    def sample_ram(self):
        try:
            processes = [self.parent, *self.parent.children(recursive=True)]
            rss = 0
            for process in processes:
                try:
                    rss += process.memory_info().rss
                except (self.psutil.NoSuchProcess, self.psutil.AccessDenied):
                    continue
            self.ram.append(rss / (1024 * 1024))
            self.available.append(self.psutil.virtual_memory().available / (1024 * 1024))
        except (self.psutil.Error, OSError) as exc:
            self.errors.add("RAM sampling: " + str(exc))

    def read_ram(self):
        while not self.stop.wait(.1):
            self.sample_ram()

    def read_gpu(self):
        for line in self.gpu_process.stdout:
            row = gpu_row(line)
            if row:
                self.gpu.append(row)

    def finish(self):
        self.sample_ram()
        self.stop.set()
        self.thread.join(timeout=2)
        if self.gpu_process:
            if self.gpu_process.poll() is None:
                self.gpu_process.terminate()
            try:
                self.gpu_process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.gpu_process.kill()
                self.gpu_process.wait()
            self.gpu_thread.join(timeout=2)
            self.gpu_process.stdout.close()
            if not self.gpu:
                self.errors.add("nvidia-smi returned no usable sample; VRAM is null")
        try:
            total_ram = self.psutil.virtual_memory().total / (1024 * 1024)
        except (self.psutil.Error, OSError):
            total_ram = None
        return {"ram_scope": "sum of RSS/Windows working sets of composer and live descendants; shared pages may be counted twice",
                "ram_sampling_interval_seconds": .1, "ram_samples": len(self.ram),
                "peak_tree_rss_mib": maximum(self.ram),
                "system_total_mib": total_ram,
                "min_system_available_mib": min(self.available) if self.available else None,
                "vram_scope": "entire NVIDIA board, includes desktop/other apps; NOT per-process allocation",
                "vram_sampling_interval_seconds": .5, "vram_samples": len(self.gpu),
                "gpu": self.gpu[0] if self.gpu else None,
                "peak_board_vram_mib": maximum([g["memory_used_mib"] for g in self.gpu]),
                "peak_gpu_utilization_percent": maximum([g["gpu_utilization_percent"] for g in self.gpu]),
                "peak_temperature_c": maximum([g["temperature_c"] for g in self.gpu]),
                "limitations": sorted(self.errors)}
