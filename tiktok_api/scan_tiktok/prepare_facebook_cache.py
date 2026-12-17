#!/usr/bin/env python3
"""Reuse previous SandBase results and test responses without network requests."""
import argparse, hashlib, json, shutil
from pathlib import Path
from scan_facebook_ads_v3 import parse, save

def prepare(previous, output, tests):
    if previous.resolve() == output.resolve():
        raise ValueError("Use a separate output directory to preserve old results.")
    if not (previous / "raw").is_dir():
        raise ValueError("Previous raw cache directory not found.")
    copied = imported = skipped = 0
    for folder in ("raw", "errors"):
        target = output / folder
        target.mkdir(parents=True, exist_ok=True)
        for f in (previous / folder).glob("*.json"):
            dest = target / f.name
            if not dest.exists():
                shutil.copy2(f, dest)
                copied += 1
    for test in tests:
        for item in json.loads(test.read_text(encoding="utf-8")):
            body, raw = item["request"], item["response"]
            if raw.get("model") != "facebook/ads-search":
                raise ValueError("Unexpected API model")
            parse(raw)
            digest = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            dest = output / "raw" / (digest + ".json")
            if dest.exists():
                # Keep the original valid cached response.
                parse(json.loads(dest.read_text(encoding="utf-8")))
                skipped += 1
            else:
                save(dest, raw)
                imported += 1
    print(f"Copied old cache/error files: {copied}; imported tests: {imported}; already cached: {skipped}")

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--previous", type=Path, default=Path("facebook_scan_results"))
    p.add_argument("--output", type=Path, default=Path("facebook_short_scan_results"))
    p.add_argument("--test-file", type=Path, action="append", required=True)
    a = p.parse_args()
    prepare(a.previous, a.output, a.test_file)
