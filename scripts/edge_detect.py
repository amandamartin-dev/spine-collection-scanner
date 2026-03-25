#!/usr/bin/env python3
"""
Edge detection pipeline for spine-based collection shelf images.
Detects spine boundaries and exports individual crops plus an overlay image.

Usage:
  python edge_detect.py --input section-2.jpg --output-dir spines/s2 --expected 36
  python edge_detect.py --input section-2.jpg --output-dir spines/s2 \
      --expected 36 --threshold 0.30 --min-dist 20
"""

import argparse
import json
import os
import sys

import cv2
import numpy as np

if sys.version_info < (3, 10):
    sys.exit(
        "Error: edge_detect.py requires Python 3.10 or newer. "
        "Create your virtual environment with python3.10+ and try again."
    )


def med_smooth(arr, k=9):
    pad = k // 2
    out = arr.copy()
    for i in range(pad, len(arr) - pad):
        out[i] = np.median(arr[i - pad : i + pad + 1])
    return out


def norm01(arr):
    mn, mx = arr.min(), arr.max()
    return (arr - mn) / (mx - mn + 1e-9)


def find_peaks(arr, min_dist=22, threshold=0.35):
    peaks = []
    n = len(arr)
    for i in range(1, n - 1):
        if arr[i] > threshold and arr[i] >= arr[i - 1] and arr[i] >= arr[i + 1]:
            if not peaks or i - peaks[-1] >= min_dist:
                peaks.append(i)
            elif arr[i] > arr[peaks[-1]]:
                peaks[-1] = i
    return peaks


def build_bounds(peaks, width, min_width=18):
    """Turn boundary peaks into monotonic crop bounds with tiny spans merged away."""
    raw_bounds = [0] + sorted(peaks) + [width]
    bounds = [0]
    for bound in raw_bounds[1:-1]:
        if bound - bounds[-1] >= min_width:
            bounds.append(bound)

    if width - bounds[-1] < min_width and len(bounds) > 1:
        bounds[-1] = width
    else:
        bounds.append(width)
    return bounds


def score_bounds(bounds, expected):
    """Prefer counts near expected, but penalise obviously merged or tiny spans."""
    widths = np.diff(bounds).astype(float)
    n = len(widths)
    if n == 0:
        return float("inf")

    median_width = float(np.median(widths))
    narrow = sum(w < max(18.0, median_width * 0.45) for w in widths)
    wide = sum(w > median_width * 1.8 for w in widths)
    spread = float(np.std(widths) / (median_width + 1e-9))
    return abs(n - expected) * 4.0 + wide * 2.5 + narrow * 1.5 + spread


def split_wide_spans(bounds, boundary_score, threshold, min_dist, min_width=18):
    """Add extra boundaries inside unusually wide spans using relaxed local settings."""
    widths = np.diff(bounds).astype(float)
    if len(widths) == 0:
        return bounds

    median_width = float(np.median(widths))
    new_bounds = [bounds[0]]
    for x0, x1 in zip(bounds[:-1], bounds[1:]):
        span_width = x1 - x0
        if span_width <= max(min_width * 4, median_width * 1.75):
            new_bounds.append(x1)
            continue

        local = boundary_score[x0:x1]
        local_peaks = find_peaks(
            local,
            min_dist=max(12, min_dist // 2),
            threshold=max(0.18, threshold * 0.7),
        )
        if not local_peaks:
            new_bounds.append(x1)
            continue

        target_parts = max(2, int(round(span_width / median_width)))
        ranked = sorted(local_peaks, key=lambda idx: local[idx], reverse=True)
        chosen = sorted(ranked[: target_parts - 1])

        last = x0
        inserted = False
        for local_x in chosen:
            absolute_x = x0 + local_x
            if absolute_x - last >= max(min_width, median_width * 0.45):
                new_bounds.append(absolute_x)
                last = absolute_x
                inserted = True

        if not inserted or x1 - last < max(min_width, median_width * 0.45):
            while new_bounds[-1] != x0:
                new_bounds.pop()
            new_bounds.append(x1)
            continue

        new_bounds.append(x1)

    return build_bounds(new_bounds[1:-1], bounds[-1], min_width=min_width)


def save_jpeg(path, image):
    ok = cv2.imwrite(path, image, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        sys.exit(f"Error: could not write image '{path}'")


def make_read_variant(rotated):
    """Create a higher-contrast horizontal read view for visual identification."""
    gray = cv2.cvtColor(rotated, cv2.COLOR_BGR2GRAY)
    gray = cv2.createCLAHE(clipLimit=3.5, tileGridSize=(8, 8)).apply(gray)
    gray = cv2.GaussianBlur(gray, (0, 0), 1.0)
    sharp = cv2.addWeighted(gray, 1.35, cv2.GaussianBlur(gray, (0, 0), 2.4), -0.35, 0)
    bw = cv2.adaptiveThreshold(
        sharp,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        31,
        11,
    )
    return cv2.cvtColor(bw, cv2.COLOR_GRAY2BGR)


def build_contact_sheet(read_images, labels, tile_size=(1000, 220), columns=2):
    """Arrange horizontal read crops into a small set of easy-to-scan contact sheets."""
    if not read_images:
        return []

    tile_w, tile_h = tile_size
    rows_per_page = 5
    page_h = rows_per_page * tile_h
    page_w = columns * tile_w
    pages = []

    for offset in range(0, len(read_images), rows_per_page * columns):
        page = np.full((page_h, page_w, 3), 245, dtype=np.uint8)
        batch = read_images[offset : offset + rows_per_page * columns]
        batch_labels = labels[offset : offset + rows_per_page * columns]
        for idx, (img, label) in enumerate(zip(batch, batch_labels)):
            row = idx // columns
            col = idx % columns
            x0 = col * tile_w
            y0 = row * tile_h

            canvas = np.full((tile_h, tile_w, 3), 255, dtype=np.uint8)
            max_w = tile_w - 24
            max_h = tile_h - 50
            img_h, img_w = img.shape[:2]
            if img_w > max_w or img_h > max_h:
                scale = min(max_w / img_w, max_h / img_h)
            else:
                scale = 1.0
            resized = cv2.resize(
                img,
                (max(1, int(img_w * scale)), max(1, int(img_h * scale))),
                interpolation=cv2.INTER_LANCZOS4,
            )
            ry, rx = resized.shape[:2]
            paste_x = (tile_w - rx) // 2
            paste_y = 30 + (tile_h - 30 - ry) // 2
            canvas[paste_y : paste_y + ry, paste_x : paste_x + rx] = resized
            cv2.putText(
                canvas,
                label,
                (12, 20),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (30, 30, 30),
                1,
                cv2.LINE_AA,
            )
            page[y0 : y0 + tile_h, x0 : x0 + tile_w] = canvas

        pages.append(page)
    return pages


def detect_spines(
    img_path: str,
    output_dir: str,
    expected: int = 32,
    threshold: float | None = None,
    min_dist: int | None = None,
) -> list[tuple[int, int]]:
    """
    Run the full edge-detection pipeline on a shelf image.

    Returns a list of (x0, x1) pixel spans for each detected spine.
    Saves crops and overlay to output_dir.
    """
    img_bgr = cv2.imread(img_path)
    if img_bgr is None:
        sys.exit(f"Error: could not read image '{img_path}'")

    h, w = img_bgr.shape[:2]
    print(f"Image: {w}x{h}")

    # Crop to active spine band (trim shelf edges)
    y0, y1 = int(h * 0.06), int(h * 0.94)
    shelf = img_bgr[y0:y1, :]

    # Grayscale + CLAHE contrast normalisation
    gray = cv2.cvtColor(shelf, cv2.COLOR_BGR2GRAY)
    clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
    gray = clahe.apply(gray)

    # Sobel-X: emphasises vertical edges (spine boundaries)
    sobelx = cv2.Sobel(gray, cv2.CV_64F, 1, 0, ksize=3)
    sobelx_abs = np.abs(sobelx)
    _, edges = cv2.threshold(sobelx_abs, 60, 255, cv2.THRESH_BINARY)
    edges = edges.astype(np.uint8)

    # Morphological closing: merge internal artwork/text noise
    h_kern = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 1))
    closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, h_kern, iterations=2)

    # Vertical Projection Profile (VPP)
    vpp = closed.sum(axis=0).astype(float)
    bright_vpp = gray.mean(axis=0).astype(float)

    vpp_s = med_smooth(vpp, k=9)
    bright_s = med_smooth(bright_vpp, k=9)

    # Combined boundary score: high edge energy + dark brightness = boundary
    boundary_score = norm01(vpp_s) * 0.6 + (1.0 - norm01(bright_s)) * 0.4

    # Try parameter combinations, pick closest to expected count
    if threshold is not None and min_dist is not None:
        # Caller specified exact params — use them directly
        peaks = find_peaks(boundary_score, min_dist=min_dist, threshold=threshold)
        best_bounds = build_bounds(peaks, w, min_width=18)
        best_bounds = split_wide_spans(
            best_bounds,
            boundary_score,
            threshold=threshold,
            min_dist=min_dist,
            min_width=18,
        )
        best_params = (threshold, min_dist, len(best_bounds) - 1)
    else:
        best_bounds, best_score = None, float("inf")
        best_params = None
        thr_range = [threshold] if threshold else [0.25, 0.30, 0.35, 0.40, 0.45, 0.50]
        md_range = [min_dist] if min_dist else [16, 18, 20, 22, 25, 28]
        for thr in thr_range:
            for md in md_range:
                peaks = find_peaks(boundary_score, min_dist=md, threshold=thr)
                candidate = build_bounds(peaks, w, min_width=18)
                candidate = split_wide_spans(
                    candidate,
                    boundary_score,
                    threshold=thr,
                    min_dist=md,
                    min_width=18,
                )
                score = score_bounds(candidate, expected)
                n = len(candidate) - 1
                if score < best_score:
                    best_score = score
                    best_bounds = candidate
                    best_params = (thr, md, n)

    print(
        f"Best params: threshold={best_params[0]}, min_dist={best_params[1]}"
        f" → {best_params[2]} spines detected"
    )

    # Save overlay
    os.makedirs(output_dir, exist_ok=True)
    vis = img_bgr.copy()
    for i, x in enumerate(best_bounds[:-1]):
        cv2.line(vis, (x, 0), (x, h), (0, 220, 0), 2)
        cv2.putText(
            vis, str(i + 1), (x + 3, 55),
            cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 220, 0), 1, cv2.LINE_AA,
        )
    overlay_path = os.path.join(output_dir, "_overlay.jpg")
    save_jpeg(overlay_path, vis)
    print(f"Overlay saved: {overlay_path}")

    # Extract individual spine crops at 4× zoom with CLAHE boost
    spines = list(zip(best_bounds[:-1], best_bounds[1:]))
    manifest = []
    read_images = []
    read_labels = []
    widths = [x1 - x0 for x0, x1 in spines]
    median_width = float(np.median(widths)) if widths else 0.0

    for i, (x0, x1) in enumerate(spines):
        crop = img_bgr[:, x0:x1]
        cw = x1 - x0
        scale = max(1.0, 120 / cw)
        nw = int(cw * scale * 4)
        nh = int(h * scale * 4)
        crop = cv2.resize(crop, (nw, nh), interpolation=cv2.INTER_LANCZOS4)
        lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB)
        l, a, b = cv2.split(lab)
        cl = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(l)
        crop = cv2.cvtColor(cv2.merge([cl, a, b]), cv2.COLOR_LAB2BGR)
        out_path = os.path.join(output_dir, f"spine_{i + 1:02d}.jpg")
        save_jpeg(out_path, crop)
        rotated_cw = cv2.rotate(crop, cv2.ROTATE_90_CLOCKWISE)
        rotated_ccw = cv2.rotate(crop, cv2.ROTATE_90_COUNTERCLOCKWISE)
        read_path = os.path.join(output_dir, f"spine_{i + 1:02d}_read.jpg")
        alt_path = os.path.join(output_dir, f"spine_{i + 1:02d}_read_alt.jpg")
        bw_path = os.path.join(output_dir, f"spine_{i + 1:02d}_read_bw.jpg")
        save_jpeg(read_path, rotated_cw)
        save_jpeg(alt_path, rotated_ccw)
        bw_variant = make_read_variant(rotated_cw)
        save_jpeg(bw_path, bw_variant)

        label = f"{i + 1:02d}  {cw}px"
        if median_width and cw > median_width * 1.6:
            label += "  wide"
        if median_width and cw < max(20, median_width * 0.55):
            label += "  thin"
        read_images.append(rotated_cw)
        read_labels.append(label)
        manifest.append(
            {
                "index": i + 1,
                "bounds_px": [x0, x1],
                "width_px": cw,
                "files": {
                    "crop": os.path.basename(out_path),
                    "read": os.path.basename(read_path),
                    "read_alt": os.path.basename(alt_path),
                    "read_bw": os.path.basename(bw_path),
                },
                "flags": {
                    "wide_candidate": bool(median_width and cw > median_width * 1.6),
                    "thin_candidate": bool(
                        median_width and cw < max(20, median_width * 0.55)
                    ),
                },
            }
        )

    pages = build_contact_sheet(read_images, read_labels)
    for page_idx, page in enumerate(pages, start=1):
        save_jpeg(os.path.join(output_dir, f"_contact_sheet_{page_idx:02d}.jpg"), page)

    manifest_path = os.path.join(output_dir, "_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "source_image": os.path.basename(img_path),
                "spine_count": len(spines),
                "median_width_px": round(median_width, 2),
                "spines": manifest,
            },
            f,
            indent=2,
        )

    print(f"Saved {len(spines)} spine crops to {output_dir}/")
    return spines


def main():
    parser = argparse.ArgumentParser(description="Vinyl spine edge detector")
    parser.add_argument("--input", required=True, help="Path to shelf image")
    parser.add_argument("--output-dir", required=True, help="Directory for outputs")
    parser.add_argument(
        "--expected", type=int, default=32,
        help="Expected number of records (used to tune detection params)",
    )
    parser.add_argument(
        "--threshold", type=float, default=None,
        help="Override boundary score threshold (0.0–1.0)",
    )
    parser.add_argument(
        "--min-dist", type=int, default=None,
        help="Override minimum pixel distance between boundaries",
    )
    args = parser.parse_args()

    detect_spines(
        img_path=args.input,
        output_dir=args.output_dir,
        expected=args.expected,
        threshold=args.threshold,
        min_dist=args.min_dist,
    )


if __name__ == "__main__":
    main()
