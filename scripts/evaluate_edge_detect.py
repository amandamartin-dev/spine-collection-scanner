#!/usr/bin/env python3
"""
Evaluate spine detection counts against known ground truth.

Usage:
  python scripts/evaluate_edge_detect.py
"""

import json
import tempfile
from pathlib import Path

from edge_detect import detect_spines


GROUND_TRUTH = {
    "section-1.jpg": 48,
    "section-2.jpg": 54,
    "section-3.jpg": 52,
}


def evaluate(image_name: str, expected: int):
    with tempfile.TemporaryDirectory(prefix="spine_eval_") as tmp_dir:
        spans = detect_spines(image_name, tmp_dir, expected=expected)
        widths = [x1 - x0 for x0, x1 in spans]

    detected = len(spans)
    missed = max(0, expected - detected)
    extra = max(0, detected - expected)
    recall = detected / expected if expected else 1.0
    return {
        "image": image_name,
        "expected": expected,
        "detected": detected,
        "missed": missed,
        "extra": extra,
        "recall": round(recall, 4),
        "min_width_px": min(widths) if widths else 0,
        "median_width_px": round(sorted(widths)[len(widths) // 2], 2) if widths else 0,
        "max_width_px": max(widths) if widths else 0,
    }


def main():
    base_dir = Path.cwd()
    results = []
    for image_name, expected in GROUND_TRUTH.items():
        image_path = base_dir / image_name
        results.append(evaluate(str(image_path), expected))

    avg_recall = sum(r["recall"] for r in results) / len(results)
    summary = {
        "results": results,
        "average_recall": round(avg_recall, 4),
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
