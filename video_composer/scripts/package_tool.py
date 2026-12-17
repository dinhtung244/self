"""Build a small source toolkit ZIP, without models, media, venv or local caches."""

import argparse
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def package(output):
    files = [ROOT / name for name in ["README.md", "pyproject.toml", "uv.lock", "setup.cmd", "run.cmd",
                                    "docs/WINDOWS.md", "docs/LICENSES.md",
                                    "scripts/package_tool.py", "scripts/audit_licenses.py",
                                    "scripts/check_subtitles.py"]]
    files += sorted((ROOT / "video_composer").glob("*.py"))
    files += sorted(p for p in (ROOT / "video_composer/web").iterdir() if p.is_file())
    files += sorted((ROOT / "tests").glob("test_*.py"))
    files += [ROOT / "third_party/MoneyPrinterTurbo.LICENSE", ROOT / "third_party/PROVENANCE.md",
              ROOT / "third_party/python-license-inventory.json"]
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, Path("video-composer-local") / path.relative_to(ROOT))
        archive.writestr("video-composer-local/sample/PUT_MP4_FILES_HERE.txt",
                         "Put MP4 clips here in storyboard order: scene1.mp4, scene2.mp4, ...\n")
    print(f"Toolkit: {output.resolve()} ({output.stat().st_size:,} bytes)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "dist/video-composer-local.zip")
    package(parser.parse_args().output)
