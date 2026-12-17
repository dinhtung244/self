"""Loopback-only UI for the existing JSON/FFmpeg engine. One render at a time.

No queue, database, external service or additional renderer. Uploads and outputs
are ordinary local files; the render runs as an isolated CLI subprocess.
"""

import importlib.util
from importlib.metadata import distribution, PackageNotFoundError
import json
import mimetypes
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4
import webbrowser

from .config import load
from .render_backend import FFmpegBackend, binary
from .upstream import atomic_json
from . import subtitle, video

STATIC = Path(__file__).with_name("web")
MAX_UPLOAD = 2 * 1024 ** 3


class LocalApp:
    def __init__(self, directory):
        self.directory = directory.resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.session_id = uuid4().hex
        self.assets = {}
        self.jobs = {}
        self.current = None
        self.lock = threading.RLock()
        self.preview_lock = threading.Lock()
        self.restore_files()

    def restore_files(self):
        # Ordinary files only: preserve imported assets when restarting the UI.
        kinds = {".mp4": "video", ".ttf": "font", ".otf": "font"}
        for folder in (self.directory / "assets").glob("*"):
            if not re.fullmatch(r"[0-9a-f]{32}", folder.name):
                continue
            source = next(folder.glob("source.*"), None)
            if not source or not source.is_file():
                continue
            try:
                saved = json.loads((folder / "asset.json").read_text(encoding="utf-8")) if (folder / "asset.json").is_file() else {}
                self.register_asset(folder.name, kinds.get(source.suffix.lower(), "audio"), saved.get("name", source.name), source)
            except Exception:
                continue
        completed = []
        for report_path in (self.directory / "renders").glob("*/*.report.json"):
            try:
                report = json.loads(report_path.read_text(encoding="utf-8"))
                folder = report_path.parent
                if report.get("status") != "complete" or not re.fullmatch(r"[0-9a-f]{32}", folder.name):
                    continue
                output = folder / Path(report["output"]).name
                if not output.is_file() or not (folder / "project.json").is_file():
                    continue
                now = time.monotonic()
                state = {"id": folder.name, "state": "complete", "started": now - report.get("total_seconds", 0),
                         "finished": now, "folder": folder, "output": output, "config": folder / "project.json",
                         "stage_count": len(report.get("stages", [])) or 7, "process": None, "error": None, "report": report}
                self.jobs[folder.name] = state
                completed.append((report_path.stat().st_mtime, state))
            except (OSError, ValueError, KeyError):
                continue
        if completed:
            self.current = max(completed, key=lambda pair: pair[0])[1]

    def info(self):
        voices = ["Hải Đăng"]
        try:
            path = distribution("vieneu").locate_file("vieneu/assets/voices_v3_turbo.json")
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            voices = list(data.get("presets", {})) or voices
        except (PackageNotFoundError, OSError, ValueError):
            pass
        return {"session_id": self.session_id, "tts_installed": importlib.util.find_spec("vieneu") is not None,
                "asr_installed": importlib.util.find_spec("faster_whisper") is not None,
                "whisper_model_ready": (Path.cwd() / "models/whisper-small/model.bin").is_file(),
                "asset_ids": list(self.assets), "voices": voices, "busy": self.current is not None and self.current["state"] == "rendering"}

    def register_asset(self, identifier, kind, name, path):
        info = {"id": identifier, "kind": kind, "name": name, "path": str(path),
                "url": f"/media/{identifier}", "bytes": path.stat().st_size}
        if kind != "font":
            backend = FFmpegBackend({"timeout": 30}, path.parent, {"stages": [], "warnings": []}, path.parent / "probe.jsonl")
            probed = backend.probe(path)
            if kind == "video":
                videos = [s for s in probed["streams"] if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")]
                if not videos:
                    raise ValueError("File không có luồng video hợp lệ.")
                v = videos[0]
                info.update(duration=float(v.get("duration") or probed["format"]["duration"]),
                            width=v["width"], height=v["height"], fps=v.get("avg_frame_rate"), codec=v["codec_name"],
                            hasAudio=any(s["codec_type"] == "audio" for s in probed["streams"]))
                thumb = path.parent / "thumbnail.jpg"
                try:
                    if not thumb.is_file():
                        backend.run([binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                                 "-ss", "0", "-i", str(path), "-frames:v", "1", "-vf", "scale=180:-2", str(thumb)], timeout=30)
                    info["thumbnail"] = f"/thumbnail/{identifier}"
                except Exception:
                    pass  # A missing thumbnail must not reject a valid video.
            elif not any(s["codec_type"] == "audio" for s in probed["streams"]):
                raise ValueError("File nhạc không có luồng âm thanh hợp lệ.")
        with self.lock:
            self.assets[identifier] = info
            atomic_json(path.parent / "asset.json", info)
        return {k: v for k, v in info.items() if k != "path"}

    def resolve_asset(self, value, kind):
        if not isinstance(value, str) or not value.startswith("asset:"):
            raise ValueError("Hãy import file từ giao diện trước khi render.")
        asset = self.assets.get(value[6:])
        if not asset or asset["kind"] != kind:
            raise ValueError("File đã chọn không còn trong phiên làm việc. Hãy import lại.")
        return asset["path"]

    def resolve_project(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("Cấu hình phải là JSON object")
        job = json.loads(json.dumps(payload, allow_nan=False))
        if not isinstance(job.get("clips"), list):
            raise ValueError("Hãy thêm ít nhất một clip.")
        for clip in job["clips"]:
            if not isinstance(clip, dict):
                raise ValueError("Clip không hợp lệ.")
            clip["path"] = self.resolve_asset(clip.get("path"), "video")
        if "music" in job:
            job["music"]["path"] = self.resolve_asset(job["music"].get("path"), "audio")
        if job.get("font", {}).get("file"):
            job["font"]["file"] = self.resolve_asset(job["font"]["file"], "font")
        # The UI cannot send arbitrary filesystem paths to the engine.
        if job.get("voiceover", {}).get("file") or job.get("subtitles", {}).get("path"):
            raise ValueError("Giao diện hiện nhận lời thoại và phụ đề tự động; hãy dùng CLI để import WAV/SRT.")
        settings = job.setdefault("settings", {})
        settings["measureResources"] = False
        settings["requireEncoder"] = False
        sub = job.setdefault("subtitles", {})
        if sub.get("mode") == "auto":
            sub["model"] = str((Path.cwd() / "models/whisper-small").resolve())
        elif "model" in sub:
            sub.pop("model")
        return job

    def start_render(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("Cấu hình video phải là JSON object.")
        with self.lock:
            if self.current and self.current["state"] == "rendering":
                raise RuntimeError("Một video đang được render. Hãy đợi hoàn tất.")
            job = self.resolve_project(payload)
            identifier = uuid4().hex
            folder = self.directory / "renders" / identifier
            folder.mkdir(parents=True)
            name = str(job.get("output", "affiliate.mp4"))
            name = re.sub(r"[^\w. -]", "_", name, flags=re.UNICODE).strip(" .")[:90] or "affiliate.mp4"
            if not name.lower().endswith(".mp4"):
                name += ".mp4"
            job["output"] = str(folder / name)
            config = folder / "project.json"
            atomic_json(config, job)
            load(config)  # Reuse Phase 1 schema validation; FFmpeg checks follow in child.
            state = {"id": identifier, "state": "rendering", "started": time.monotonic(),
                     "folder": folder, "output": Path(job["output"]), "config": config,
                     "stage_count": len(job["clips"]) + 7, "process": None, "error": None}
            self.jobs[identifier] = state
            self.current = state
            thread = threading.Thread(target=self._render, args=(state,), daemon=True)
            thread.start()
            return self.status()

    def preview(self, payload):
        target = payload.get("target", "product")
        if target not in ("product", "cta", "extra", "caption"):
            raise ValueError("Phần xem thử không hợp lệ")
        if self.current and self.current["state"] == "rendering":
            raise RuntimeError("Hãy đợi render hoàn tất trước khi xem khung hình")
        if not self.preview_lock.acquire(blocking=False):
            raise RuntimeError("Đang tạo khung hình. Hãy đợi một chút.")
        try:
            job = self.resolve_project(payload.get("project"))
            identifier = uuid4().hex
            folder = self.directory / "previews" / identifier
            folder.mkdir(parents=True)
            job["output"] = str(folder / "unused.mp4")
            # Layout preview uses supplied typography, never generates speech.
            job["audio"] = {"mode": "original"}
            job["voiceover"] = {"enabled": False}
            job["subtitles"]["mode"] = "none"
            config_path = folder / "preview.json"
            atomic_json(config_path, job)
            config = load(config_path)
            backend = FFmpegBackend(config["settings"], folder, {"warnings": [], "stages": []}, folder / "commands.jsonl")
            total = video.plan(config, backend)
            overlay = next((o for o in config["overlays"] if o.get("_role") == target), None)
            if target == "extra":
                overlay = next((o for o in config["overlays"] if not o.get("_role")), None)
            if target != "caption" and not overlay:
                raise ValueError("Nhập nội dung cho phần chữ này trước khi xem bố cục.")
            start, end = subtitle.overlay_times(overlay, total) if overlay else (0, total)
            timestamp = start + min(.8, (end - start) / 2)
            if not 0 <= start < end <= total + .001:
                raise ValueError("Thời gian hiển thị chữ phải nằm trong video.")
            cues = []
            if target == "caption":
                content = config["script"].strip().split("\n")[0][:100] or "Phụ đề tiếng Việt rõ ràng, dễ đọc"
                cues = [subtitle.Cue(0, total, content)]
            clip = next((c for c in reversed(config["clips"]) if c["startFrame"] / config["settings"]["fps"] <= timestamp), config["clips"][0])
            local_time = max(0, min(clip["duration"] - .01, timestamp - clip["startFrame"] / config["settings"]["fps"])) + clip["sourceIn"]
            # Scale the composition, preserving the exact ASS layout proportions.
            import math
            factor = max(1, math.ceil(max(config["settings"]["width"], config["settings"]["height"]) / 800))
            w = max(2, round(config["settings"]["width"] / factor / 2) * 2)
            h = max(2, round(config["settings"]["height"] / factor / 2) * 2)
            config["settings"].update(width=w, height=h)
            subtitle.write_ass(folder / "layout.ass", config, cues, total)
            font_filter = ""
            if config["font"].get("file"):
                import shutil
                fonts = folder / "fonts"
                fonts.mkdir()
                source = Path(config["font"]["file"])
                shutil.copyfile(source, fonts / ("custom" + source.suffix))
                font_filter = ":fontsdir=fonts"
            filters = [f"scale={w}:{h}:force_original_aspect_ratio=increase", f"crop={w}:{h}", "setsar=1",
                       f"setpts=PTS-STARTPTS+{timestamp:.9f}/TB", *video.look_filters(config["settings"]),
                       "ass=filename=layout.ass" + font_filter]
            for kind, length in [("in", config["settings"].get("fadeIn", 0)), ("out", config["settings"].get("fadeOut", 0))]:
                if length:
                    length = min(length, total / 2)
                    filters.append(f"fade=t={kind}:st={0 if kind == 'in' else total-length:.9f}:d={length:.9f}")
            backend.run(backend.base() + ["-ss", str(local_time), "-i", clip["path"], "-vf", ",".join(filters),
                                         "-frames:v", "1", "-q:v", "2", str(folder / "frame.jpg")])
            return {"url": f"/previews/{identifier}.jpg", "time": timestamp,
                    "label": {"product": "Tên sản phẩm", "cta": "CTA", "extra": "Text bổ sung", "caption": "Phụ đề mẫu"}[target]}
        finally:
            self.preview_lock.release()

    def _render(self, state):
        try:
            env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
            kwargs = {"start_new_session": True} if os.name != "nt" else {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
            with (state["folder"] / "console.log").open("wb") as log:
                with self.lock:
                    if state["state"] == "cancelled":
                        return
                    process = subprocess.Popen([sys.executable, "-m", "video_composer", "render", str(state["config"])],
                                               stdout=log, stderr=subprocess.STDOUT, env=env, **kwargs)
                    state["process"] = process
                code = process.wait()
            report_path = state["output"].with_suffix(".report.json")
            report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
            with self.lock:
                if state["state"] == "cancelled":
                    return
                state["state"] = "complete" if code == 0 and report.get("status") == "complete" else "failed"
                state["report"] = report
                if state["state"] == "failed":
                    state["error"] = report.get("error") or (state["folder"] / "console.log").read_text(encoding="utf-8", errors="replace")[-4000:]
                state["finished"] = time.monotonic()
        except Exception as exc:
            with self.lock:
                state.update(state="failed", error=str(exc), finished=time.monotonic())

    def cancel(self):
        with self.lock:
            state = self.current
            if not state or state["state"] != "rendering":
                return
            process = state.get("process")
            state.update(state="cancelled", finished=time.monotonic())
        if process and process.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=15)
            else:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass

    def status(self):
        with self.lock:
            state = self.current
            if not state:
                return {"state": "idle"}
            stage, completed = "preflight", 0
            events = state["output"].with_suffix(".log.jsonl")
            if events.is_file():
                for line in events.read_text(encoding="utf-8", errors="replace").splitlines():
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if event.get("event") == "start":
                        stage = event["stage"]
                    if event.get("event") == "end" and event.get("status") == "ok":
                        completed += 1
            result = {"id": state["id"], "state": state["state"], "stage": stage,
                      "completed_stages": completed, "total_stages": state["stage_count"],
                      "progress": 100 if state["state"] == "complete" else min(99, round(completed / state["stage_count"] * 100)),
                      "elapsed_seconds": round(state.get("finished", time.monotonic()) - state["started"], 1),
                      "error": state.get("error")}
            if state["state"] == "complete":
                result.update(video_url=f"/renders/{state['id']}/video", download_url=f"/renders/{state['id']}/download",
                              config_url=f"/renders/{state['id']}/config", report_url=f"/renders/{state['id']}/report",
                              filename=state["output"].name,
                              duration=state.get("report", {}).get("media", {}).get("duration_seconds"),
                              warnings=state.get("report", {}).get("warnings", []))
            return result


class Handler(BaseHTTPRequestHandler):
    server_version = "VideoComposerLocal/1"

    def log_message(self, *_):
        pass

    @property
    def app(self):
        return self.server.app

    def trusted(self):
        expected = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        if self.headers.get("Host", "") not in expected:
            self.json_response({"error": "Local access only"}, 403)
            return False
        origin = self.headers.get("Origin")
        if origin and origin not in {f"http://{host}" for host in expected}:
            self.json_response({"error": "Origin not allowed"}, 403)
            return False
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            self.json_response({"error": "Cross-site request blocked"}, 403)
            return False
        return True

    def json_response(self, value, code=200):
        body = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path, *, download=False, head=False):
        if not path.is_file():
            self.json_response({"error": "File not found"}, 404)
            return
        size = path.stat().st_size
        start, end, code = 0, size - 1, 200
        requested = self.headers.get("Range")
        if requested:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", requested)
            if not match or not any(match.groups()):
                self.send_error(416)
                return
            first, last = match.groups()
            if first:
                start, end = int(first), min(int(last), size - 1) if last else size - 1
            else:
                start = max(0, size - int(last))
            if not 0 <= start <= end < size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(max(0, end - start + 1)))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if download:
            from urllib.parse import quote
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(path.name)}")
        self.end_headers()
        if not head:
            try:
                with path.open("rb") as file:
                    file.seek(start)
                    remaining = end - start + 1
                    while remaining:
                        data = file.read(min(1024 * 1024, remaining))
                        if not data:
                            break
                        self.wfile.write(data)
                        remaining -= len(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def do_HEAD(self):
        self.get(head=True)

    def do_GET(self):
        self.get()

    def get(self, head=False):
        if not self.trusted():
            return
        path = urlsplit(self.path).path
        if path in ("/", "/app.js", "/app.css", "/design.js"):
            self.send_file(STATIC / {"/": "index.html", "/app.js": "app.js", "/app.css": "app.css", "/design.js": "design.js"}[path], head=head)
        elif re.fullmatch(r"/previews/[0-9a-f]{32}\.jpg", path):
            identifier = path.rsplit("/", 1)[-1][:-4]
            self.send_file(self.app.directory / "previews" / identifier / "frame.jpg", head=head)
        elif path == "/api/info":
            self.json_response(self.app.info())
        elif path == "/api/status":
            self.json_response(self.app.status())
        elif re.fullmatch(r"/(media|thumbnail)/[0-9a-f]{32}", path):
            kind, identifier = path.strip("/").split("/")
            asset = self.app.assets.get(identifier)
            if not asset:
                self.json_response({"error": "Asset not found"}, 404)
                return
            file = Path(asset["path"]) if kind == "media" else Path(asset["path"]).parent / "thumbnail.jpg"
            self.send_file(file, head=head)
        elif re.fullmatch(r"/renders/[0-9a-f]{32}/(video|download|config|report)", path):
            _, identifier, kind = path.strip("/").split("/")
            job = self.app.jobs.get(identifier)
            if not job or job["state"] != "complete":
                self.json_response({"error": "Video chưa sẵn sàng"}, 404)
                return
            file = job["config"] if kind == "config" else job["output"].with_suffix(".report.json") if kind == "report" else job["output"]
            self.send_file(file, download=kind in ("download", "config", "report"), head=head)
        else:
            self.json_response({"error": "Not found"}, 404)

    def do_POST(self):
        if not self.trusted():
            return
        self.connection.settimeout(90)
        parts = urlsplit(self.path)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if parts.path == "/api/assets":
                query = parse_qs(parts.query)
                kind = query.get("kind", [""])[0]
                name = query.get("name", ["file"])[0][:240]
                extension = Path(name).suffix.lower()
                allowed = {"video": {".mp4"}, "audio": {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}, "font": {".ttf", ".otf"}}
                if kind not in allowed or extension not in allowed[kind]:
                    raise ValueError("Định dạng file chưa được hỗ trợ.")
                if not 0 < length <= MAX_UPLOAD:
                    raise ValueError("File phải có dữ liệu và nhỏ hơn 2 GB.")
                identifier = uuid4().hex
                folder = self.app.directory / "assets" / identifier
                folder.mkdir(parents=True)
                target = folder / ("source" + extension)
                try:
                    with target.open("wb") as file:
                        remaining = length
                        while remaining:
                            data = self.rfile.read(min(1024 * 1024, remaining))
                            if not data:
                                raise ValueError("Import bị ngắt. Hãy thử lại file này.")
                            file.write(data)
                            remaining -= len(data)
                    asset = self.app.register_asset(identifier, kind, name, target)
                except BaseException:
                    target.unlink(missing_ok=True)
                    raise
                self.json_response(asset, 201)
            elif parts.path in ("/api/render", "/api/cancel", "/api/preview"):
                if not 0 <= length <= 2 * 1024 ** 2:
                    raise ValueError("Cấu hình quá lớn.")
                payload = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                if parts.path == "/api/preview":
                    self.json_response(self.app.preview(payload))
                elif parts.path == "/api/render":
                    self.json_response(self.app.start_render(payload), 202)
                else:
                    self.app.cancel()
                    self.json_response(self.app.status())
            else:
                self.json_response({"error": "Not found"}, 404)
        except RuntimeError as exc:
            self.json_response({"error": str(exc)}, 409)
        except Exception as exc:
            self.json_response({"error": str(exc)}, 400)


def serve(port=8765, open_browser=True, directory=None):
    app = LocalApp(directory or Path("outputs/local-ui"))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.app = app
    url = f"http://127.0.0.1:{server.server_port}"
    print(f"Video Composer: {url}\nGiữ cửa sổ này mở. Nhấn Ctrl+C để dừng.", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever(poll_interval=.25)
    except KeyboardInterrupt:
        pass
    finally:
        app.cancel()
        server.server_close()
