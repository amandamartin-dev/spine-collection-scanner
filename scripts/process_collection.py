#!/usr/bin/env python3
"""
Plan and run chunked spine-image processing for large collections.

Examples:
  python scripts/process_collection.py plan --input-dir ./photos --output-format xlsx
  python scripts/process_collection.py run-chunk --manifest runs/spines-123/run_manifest.json --chunk-index 1
  python scripts/process_collection.py cleanup --manifest runs/spines-123/run_manifest.json
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import cv2

from edge_detect import detect_spines

if sys.version_info < (3, 10):
    sys.exit(
        "Error: process_collection.py requires Python 3.10 or newer. "
        "Create your virtual environment with python3.10+ and try again."
    )

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Plan and run chunked spine collection processing")
    subparsers = parser.add_subparsers(dest="command", required=True)

    plan = subparsers.add_parser("plan", help="Create a run manifest with adaptive chunking")
    plan.add_argument("--input", action="append", default=[], help="Image file or directory to include")
    plan.add_argument("--input-dir", help="Directory containing images to process")
    plan.add_argument(
        "--run-root",
        help="Parent directory for disposable run folders. Defaults to a temporary system directory.",
    )
    plan.add_argument(
        "--output-format",
        required=True,
        choices=("json", "csv", "xlsx"),
        help="Preferred final output format",
    )
    plan.add_argument(
        "--chunk-size",
        type=int,
        help="Override adaptive chunk sizing. Must be between 3 and 5 unless fewer images exist.",
    )

    run_chunk = subparsers.add_parser("run-chunk", help="Run edge detection for one planned chunk")
    run_chunk.add_argument("--manifest", required=True, help="Path to run_manifest.json")
    run_chunk.add_argument("--chunk-index", required=True, type=int, help="1-based chunk number")
    run_chunk.add_argument("--expected", type=int, help="Fallback expected spine count for all images")
    run_chunk.add_argument(
        "--expected-file",
        help="Optional JSON mapping of image basename or absolute path to expected spine count",
    )
    run_chunk.add_argument("--threshold", type=float, help="Optional edge-detection threshold override")
    run_chunk.add_argument("--min-dist", type=int, help="Optional edge-detection min distance override")

    run_image = subparsers.add_parser(
        "run-image",
        help="Re-run edge detection for one image from an existing manifest",
    )
    run_image.add_argument("--manifest", required=True, help="Path to run_manifest.json")
    run_image.add_argument("--image-index", type=int, help="1-based image number from the manifest")
    run_image.add_argument("--image-name", help="Image basename from the manifest")
    run_image.add_argument("--expected", type=int, help="Override expected spine count for the selected image")
    run_image.add_argument("--threshold", type=float, help="Optional edge-detection threshold override")
    run_image.add_argument("--min-dist", type=int, help="Optional edge-detection min distance override")

    cleanup = subparsers.add_parser("cleanup", help="Delete temporary work products for a run")
    cleanup.add_argument("--manifest", required=True, help="Path to run_manifest.json")
    cleanup.add_argument("--chunk-index", type=int, help="Delete only one chunk instead of the full work dir")
    cleanup.add_argument(
        "--keep-run-dir",
        action="store_true",
        help="Keep the run directory and manifest after cleanup for debugging",
    )

    return parser.parse_args()


def iter_image_paths(inputs: list[str], input_dir: str | None) -> list[Path]:
    raw_paths = [Path(item) for item in inputs]
    if input_dir:
        raw_paths.append(Path(input_dir))
    if not raw_paths:
        sys.exit("Error: provide at least one image with --input or a folder with --input-dir")

    images: list[Path] = []
    for raw_path in raw_paths:
        if not raw_path.exists():
            sys.exit(f"Error: input path does not exist: {raw_path}")
        if raw_path.is_dir():
            for child in sorted(raw_path.iterdir()):
                if child.suffix.lower() in SUPPORTED_EXTENSIONS and child.is_file():
                    images.append(child.resolve())
        elif raw_path.suffix.lower() in SUPPORTED_EXTENSIONS:
            images.append(raw_path.resolve())

    deduped: list[Path] = []
    seen: set[Path] = set()
    for image in images:
        if image not in seen:
            deduped.append(image)
            seen.add(image)
    if not deduped:
        sys.exit("Error: no supported image files were found")
    return deduped


def inspect_image(path: Path) -> dict:
    size_bytes = path.stat().st_size
    image = cv2.imread(str(path))
    if image is None:
        sys.exit(f"Error: could not read image '{path}'")
    height, width = image.shape[:2]
    megapixels = round((height * width) / 1_000_000, 2)
    return {
        "path": str(path),
        "name": path.name,
        "size_bytes": size_bytes,
        "width_px": width,
        "height_px": height,
        "megapixels": megapixels,
    }


def estimate_expected_spines(image: dict) -> int:
    """Estimate a realistic book-count target from shelf image width.

    This keeps detection from overfitting to an arbitrary constant like 32.
    The heuristic intentionally stays conservative because merged crops are
    easier for a reviewer to fix than dozens of false boundaries.
    """
    width_px = int(image.get("width_px") or 0)
    if width_px <= 0:
        return 12
    estimate = round(width_px / 170)
    return max(8, min(24, estimate))


def choose_chunk_size(images: list[dict], override: int | None) -> int:
    if override is not None:
        if len(images) >= 3 and not 3 <= override <= 5:
            sys.exit("Error: --chunk-size must be between 3 and 5 unless fewer images exist")
        return min(max(1, override), len(images))

    if len(images) <= 3:
        return len(images)

    avg_mb = sum(image["size_bytes"] for image in images) / len(images) / (1024 * 1024)
    avg_mp = sum(image["megapixels"] for image in images) / len(images)
    if avg_mb >= 8 or avg_mp >= 10:
        return 3
    if avg_mb >= 4 or avg_mp >= 5:
        return 4
    return 5


def chunk_images(images: list[dict], chunk_size: int) -> list[dict]:
    chunks: list[dict] = []
    for offset in range(0, len(images), chunk_size):
        batch = images[offset : offset + chunk_size]
        chunks.append(
            {
                "index": len(chunks) + 1,
                "images": batch,
            }
        )
    return chunks


def unique_run_dir(run_root: Path) -> Path:
    run_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = run_root / f"spines-{stamp}"
    if not base.exists():
        return base
    counter = 2
    while True:
        candidate = run_root / f"spines-{stamp}-{counter:02d}"
        if not candidate.exists():
            return candidate
        counter += 1


def default_run_root() -> Path:
    return Path(tempfile.gettempdir()) / "codex-spine-collection-scanner"


def load_manifest(path: Path) -> dict:
    with path.open() as handle:
        return json.load(handle)


def save_manifest(path: Path, manifest: dict) -> None:
    with path.open("w") as handle:
        json.dump(manifest, handle, indent=2)
        handle.write("\n")


def expected_lookup(path: str, mapping: dict[str, int], fallback: int | None) -> int | None:
    image_path = Path(path)
    if path in mapping:
        return int(mapping[path])
    if image_path.name in mapping:
        return int(mapping[image_path.name])
    return fallback


def command_plan(args: argparse.Namespace) -> None:
    image_paths = iter_image_paths(args.input, args.input_dir)
    images = []
    for index, path in enumerate(image_paths, start=1):
        image = inspect_image(path)
        image["index"] = index
        image["expected_spines"] = estimate_expected_spines(image)
        images.append(image)

    chunk_size = choose_chunk_size(images, args.chunk_size)
    run_root = (
        Path(args.run_root).expanduser().resolve()
        if args.run_root
        else default_run_root().resolve()
    )
    run_dir = unique_run_dir(run_root)
    run_dir.mkdir(parents=True, exist_ok=False)
    manifest = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "run_dir": str(run_dir),
        "output_format": args.output_format,
        "chunk_size": chunk_size,
        "images": images,
        "chunks": chunk_images(images, chunk_size),
    }
    manifest_path = run_dir / "run_manifest.json"
    save_manifest(manifest_path, manifest)

    print(f"Run manifest: {manifest_path}")
    print(f"Images: {len(images)}")
    print(f"Adaptive chunk size: {chunk_size}")
    print(f"Chunks: {len(manifest['chunks'])}")


def command_run_chunk(args: argparse.Namespace) -> None:
    manifest_path = Path(args.manifest).resolve()
    manifest = load_manifest(manifest_path)
    chunks = manifest.get("chunks", [])
    chunk = next((item for item in chunks if item["index"] == args.chunk_index), None)
    if not chunk:
        sys.exit(f"Error: chunk {args.chunk_index} not found in {manifest_path}")

    expected_map: dict[str, int] = {}
    if args.expected_file:
        with Path(args.expected_file).open() as handle:
            expected_map = json.load(handle)

    run_dir = Path(manifest["run_dir"])
    chunk_dir = run_dir / "work" / f"chunk_{args.chunk_index:02d}"
    chunk_dir.mkdir(parents=True, exist_ok=True)

    outputs = []
    for image in chunk["images"]:
        outputs.append(
            process_image(
                image=image,
                parent_dir=chunk_dir,
                expected_override=expected_lookup(image["path"], expected_map, args.expected),
                threshold=args.threshold,
                min_dist=args.min_dist,
            )
        )

    output_manifest = chunk_dir / "chunk_manifest.json"
    save_manifest(
        output_manifest,
        {
            "chunk_index": args.chunk_index,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "outputs": outputs,
        },
    )
    print(f"Chunk output: {chunk_dir}")
    print(f"Chunk manifest: {output_manifest}")


def find_manifest_image(manifest: dict, image_index: int | None, image_name: str | None) -> dict:
    images = manifest.get("images", [])
    if image_index is not None:
        image = next((item for item in images if item["index"] == image_index), None)
        if image:
            return image
        sys.exit(f"Error: image index {image_index} not found in manifest")

    if image_name:
        image = next((item for item in images if item["name"] == image_name), None)
        if image:
            return image
        sys.exit(f"Error: image name '{image_name}' not found in manifest")

    sys.exit("Error: provide either --image-index or --image-name")


def process_image(
    image: dict,
    parent_dir: Path,
    expected_override: int | None,
    threshold: float | None,
    min_dist: int | None,
) -> dict:
    image_path = Path(image["path"])
    output_dir = parent_dir / f"{image['index']:03d}_{image_path.stem}"
    expected = expected_override if expected_override is not None else int(
        image.get("expected_spines", estimate_expected_spines(image))
    )
    spans = detect_spines(
        str(image_path),
        str(output_dir),
        expected=expected,
        threshold=threshold,
        min_dist=min_dist,
    )
    return {
        "image": image["path"],
        "output_dir": str(output_dir),
        "detected_spines": len(spans),
        "expected": expected,
    }


def command_run_image(args: argparse.Namespace) -> None:
    manifest_path = Path(args.manifest).resolve()
    manifest = load_manifest(manifest_path)
    image = find_manifest_image(manifest, args.image_index, args.image_name)

    run_dir = Path(manifest["run_dir"])
    image_dir = run_dir / "work" / "single_image"
    image_dir.mkdir(parents=True, exist_ok=True)

    result = process_image(
        image=image,
        parent_dir=image_dir,
        expected_override=args.expected,
        threshold=args.threshold,
        min_dist=args.min_dist,
    )

    output_manifest = image_dir / f"{image['index']:03d}_{Path(image['path']).stem}_manifest.json"
    save_manifest(
        output_manifest,
        {
            "image_index": image["index"],
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "result": result,
        },
    )
    print(f"Single-image output: {result['output_dir']}")
    print(f"Single-image manifest: {output_manifest}")


def command_cleanup(args: argparse.Namespace) -> None:
    manifest_path = Path(args.manifest).resolve()
    manifest = load_manifest(manifest_path)
    run_dir = Path(manifest["run_dir"])
    target = run_dir / "work"
    if args.chunk_index is not None:
        target = target / f"chunk_{args.chunk_index:02d}"
    if target.exists():
        shutil.rmtree(target)
        print(f"Removed: {target}")
    else:
        print(f"Nothing to remove at: {target}")

    if not args.keep_run_dir and run_dir.exists():
        try:
            if not any(run_dir.iterdir()):
                run_dir.rmdir()
                print(f"Removed empty run dir: {run_dir}")
            else:
                shutil.rmtree(run_dir)
                print(f"Removed run dir: {run_dir}")
        except FileNotFoundError:
            pass


def main() -> None:
    args = parse_args()
    if args.command == "plan":
        command_plan(args)
    elif args.command == "run-chunk":
        command_run_chunk(args)
    elif args.command == "run-image":
        command_run_image(args)
    else:
        command_cleanup(args)


if __name__ == "__main__":
    main()
