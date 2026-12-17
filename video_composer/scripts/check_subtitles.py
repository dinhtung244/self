"""Compare caption text against an explicit reference; inspect timing coverage.

WER/CER are text comparisons, not proof of spoken pronunciation or perceptual sync.
"""

import argparse
import json
from pathlib import Path
import re
import sys
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from video_composer.subtitle import read_srt
from video_composer.upstream import atomic_json


def normalized(text):
    text = unicodedata.normalize("NFC", text).lower()
    return " ".join(re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE).split())


def distance(a, b):
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        current = [i]
        for j, y in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[-1] + 1, previous[j - 1] + (x != y)))
        previous = current
    return previous[-1]


def check(reference, subtitle, duration=None):
    cues = read_srt(subtitle)
    expected = normalized(reference.read_text(encoding="utf-8-sig"))
    actual = normalized(" ".join(c.text for c in cues))
    words, chars = expected.split(), expected.replace(" ", "")
    previous = 0
    issues = []
    for i, cue in enumerate(cues, 1):
        if cue.start < previous - .001:
            issues.append(f"cue {i}: overlap or unsorted")
        if cue.start < 0 or (duration is not None and cue.end > duration + .025):
            issues.append(f"cue {i}: outside video duration")
        if cue.end - cue.start < .35:
            issues.append(f"cue {i}: shorter than 350 ms, inspect readability")
        previous = cue.end
    return {"reference": str(reference), "subtitle": str(subtitle), "reference_text": expected,
            "caption_text": actual, "word_error_rate": distance(words, actual.split()) / max(1, len(words)),
            "character_error_rate": distance(chars, actual.replace(" ", "")) / max(1, len(chars)),
            "cues": len(cues), "last_cue_end": previous, "timing_issues": issues,
            "limitation": "Script-derived TTS captions can score 0 by construction. This does not verify pronunciation or word-level alignment. Independent ASR/manual listening is required."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("reference", type=Path)
    parser.add_argument("subtitle", type=Path)
    parser.add_argument("--duration", type=float)
    parser.add_argument("--output", type=Path, default=Path("outputs/subtitle-check.json"))
    args = parser.parse_args()
    report = check(args.reference, args.subtitle, args.duration)
    atomic_json(args.output, report)
    print(json.dumps(report, ensure_ascii=True, indent=2))
