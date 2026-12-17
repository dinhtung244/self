"""Inventory installed wheels, including transitive dependencies and license files.

This is evidence for review, not automatic legal approval. Run inside .venv.
"""

from importlib.metadata import distributions
import json
from pathlib import Path
import sys


def main():
    records = []
    for dist in sorted(distributions(), key=lambda d: d.metadata["Name"].lower()):
        m = dist.metadata
        classifiers = [x for x in m.get_all("Classifier", []) if x.startswith("License ::")]
        declaration = (m.get("License-Expression") or "; ".join(x.rsplit(" :: ", 1)[-1] for x in classifiers)
                       or (m.get("License") or "UNKNOWN").split("\n")[0])
        files = [str(p) for p in (dist.files or []) if any(x in str(p).lower() for x in ("license", "copying", "notice"))]
        records.append({"name": m["Name"], "version": m["Version"], "declared_license": declaration,
                        "project_urls": m.get_all("Project-URL", []), "license_files_in_distribution": files})
    output = Path(sys.argv[1] if len(sys.argv) > 1 else "third_party/python-license-inventory.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"scope": "Installed Python wheels on the recorded development host; native libraries and models are reviewed separately in docs/LICENSES.md",
                                  "packages": records}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Inventoried {len(records)} distributions: {output}")


if __name__ == "__main__":
    main()
