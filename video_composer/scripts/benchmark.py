"""Windows/macOS/Linux benchmark. Strict CPU/NVENC comparison; keeps every run."""

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from video_composer.config import load
from video_composer.metrics import maximum
from video_composer.upstream import atomic_json, digest


def summarize(reports):
    if not reports:
        return None
    def med(values):
        values = [v for v in values if v is not None]
        return statistics.median(values) if values else None
    names = list(dict.fromkeys(s["stage"] for r in reports for s in r["stages"]))
    stages = []
    for name in names:
        records = [s for r in reports for s in r["stages"] if s["stage"] == name]
        stages.append({"stage": name, "median_seconds": med([s["seconds"] for s in records]),
                       "peak_tree_rss_mib": maximum([s.get("resources", {}).get("peak_tree_rss_mib") for s in records]),
                       "peak_board_vram_mib": maximum([s.get("resources", {}).get("peak_board_vram_mib") for s in records])})
    return {"successful_runs": len(reports), "median_seconds": med([r["total_seconds"] for r in reports]),
            "median_realtime_factor": med([r["realtime_factor"] for r in reports]), "stages": stages,
            "peak_tree_rss_mib": maximum([s["peak_tree_rss_mib"] for s in stages]),
            "peak_board_vram_mib": maximum([s["peak_board_vram_mib"] for s in stages])}


def benchmark(args):
    source = args.config.resolve()
    normalized = load(source)
    raw = json.loads(source.read_text(encoding="utf-8-sig"))
    for i, clip in enumerate(raw["clips"]):
        clip["path"] = normalized["clips"][i]["path"]
    for section, field in [("voiceover", "file"), ("subtitles", "path"), ("font", "file"), ("music", "path")]:
        if field in raw.get(section, {}):
            raw[section][field] = normalized[section][field]
    if normalized["subtitles"]["mode"] == "auto":
        raw["subtitles"]["model"] = normalized["subtitles"]["model"]
    if not args.no_resources:
        try:
            import psutil
        except ImportError as exc:
            raise ValueError('Install benchmark extra: uv sync --locked --extra benchmark (plus AI extras when used)') from exc
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    runs_dir = Path(tempfile.mkdtemp(prefix=output.stem + "-runs-", dir=output.parent))
    summary = {"config": str(source), "config_sha256": digest(source),
               "host": {"system": platform.system(), "machine": platform.machine(), "processor": platform.processor()},
               "inputs": [{"path": c["path"], "sha256": digest(Path(c["path"]))} for c in normalized["clips"]],
               "runs_dir": str(runs_dir), "runs": [], "encoders": {}, "cpu_over_nvenc_speedup": None,
               "resource_measurement": not args.no_resources,
               "notes": ["RAM is sampled sum of process-tree RSS, not unique physical pages.",
                         "VRAM is whole-board usage, not allocation attributable to composer. Unsupported metrics are null.",
                         "NVENC runs require NVENC on EVERY encode call. CPU fallback is excluded from comparison.",
                         "libx264 CRF and NVENC CQ are not quality-equivalent; these are preset speed comparisons.",
                         "TTS/model loading runs afresh in each child. Downloads excluded; synthesis may vary between runs."]}
    reports = {encoder: [] for encoder in args.encoders}
    unavailable = set()
    for iteration in range(args.warmup + args.runs):
        order = args.encoders if iteration % 2 == 0 else list(reversed(args.encoders))
        warmup = iteration < args.warmup
        for encoder in order:
            if encoder in unavailable:
                continue
            label = f"{'warmup' if warmup else 'run'}-{iteration + 1:02d}-{encoder}"
            job = deepcopy(raw)
            job["output"] = str(runs_dir / (label + ".mp4"))
            job.setdefault("settings", {}).update(encoder=encoder, requireEncoder=True,
                                                 measureResources=not args.no_resources, gpuIndex=args.gpu_index)
            config = runs_dir / (label + ".json")
            atomic_json(config, job)
            console = runs_dir / (label + ".console.log")
            print(f"→ {label}", flush=True)
            started = time.perf_counter()
            env = dict(os.environ, PYTHONUTF8="1")
            with console.open("wb") as handle:
                process = subprocess.run([sys.executable, "-m", "video_composer", "render", str(config)],
                                         cwd=ROOT, stdout=handle, stderr=subprocess.STDOUT, env=env)
            report_path = Path(job["output"]).with_suffix(".report.json")
            report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {}
            record = {"encoder_requested": encoder, "warmup": warmup, "exit_code": process.returncode,
                      "wall_seconds": round(time.perf_counter() - started, 3),
                      "report": str(report_path), "console": str(console),
                      "status": report.get("status", "failed"), "error": report.get("error")}
            actual = {e["encoder"] for e in report.get("encode_calls", [])}
            if process.returncode == 0 and report.get("status") == "complete" and actual == {encoder}:
                if not warmup:
                    reports[encoder].append(report)
            else:
                record["status"] = "unavailable" if "Strict NVENC run unavailable" in report.get("error", "") else "failed"
                if record["status"] == "unavailable":
                    unavailable.add(encoder)
            summary["runs"].append(record)
            for name, completed in reports.items():
                summary["encoders"][name] = summarize(completed)
            cpu, gpu = summary["encoders"].get("libx264"), summary["encoders"].get("h264_nvenc")
            if cpu and gpu:
                summary["cpu_over_nvenc_speedup"] = cpu["median_seconds"] / gpu["median_seconds"]
            atomic_json(output, summary)
            print(f"  {record['status']}: {record['wall_seconds']}s", flush=True)
    print(f"Benchmark: {output}")
    print(json.dumps(summary["encoders"], indent=2))
    return summary


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Separate benchmark outputs; preserves the configured source output")
    parser.add_argument("config", type=Path)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--warmup", type=int, default=0)
    parser.add_argument("--encoders", nargs="+", choices=["libx264", "h264_nvenc"], default=["libx264", "h264_nvenc"])
    parser.add_argument("--gpu-index", type=int, default=0)
    parser.add_argument("--no-resources", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("outputs/benchmark.json"))
    args = parser.parse_args()
    if not 1 <= args.runs <= 20 or not 0 <= args.warmup <= 3 or len(set(args.encoders)) != len(args.encoders):
        parser.error("--runs must be 1–20, --warmup 0–3, encoders cannot repeat")
    try:
        summary = benchmark(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0 if all(summary["encoders"].get(name) for name in args.encoders) and not any(
        r["status"] == "failed" for r in summary["runs"]) else 2


if __name__ == "__main__":
    raise SystemExit(main())
