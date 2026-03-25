#!/usr/bin/env python3
"""
Export spine-identification records to JSON, CSV, or XLSX.

Usage:
  python export_collection.py --output collection.xlsx --records records.json
  python export_collection.py --output collection.csv --records records.json
  python export_collection.py --output collection.json --records records.json

  # Replace rows for one source image/file in an existing output:
  python export_collection.py --output collection.xlsx \
      --section shelf-01.jpg --records shelf-01-records.json

  # Re-apply XLSX formatting without changing data:
  python export_collection.py --output collection.xlsx --reformat-only
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

if sys.version_info < (3, 10):
    sys.exit(
        "Error: export_collection.py requires Python 3.10 or newer. "
        "Create your virtual environment with python3.10+ and try again."
    )

GREEN_FILL = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")
YELLOW_FILL = PatternFill(start_color="FFEB9C", end_color="FFEB9C", fill_type="solid")
GREY_FILL = PatternFill(start_color="D9D9D9", end_color="D9D9D9", fill_type="solid")

NORMAL_FONT = Font(name="Arial", size=11)
HEADER_FONT = Font(name="Arial", size=11, bold=True)
GREY_ITALIC_FONT = Font(name="Arial", size=11, italic=True, color="808080")

META_FIELDS = ("confidence", "file")
LEGACY_KEY_MAP = {
    "Confidence Score": "confidence",
    "File Name": "file",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export spine-identification records to JSON, CSV, or XLSX"
    )
    parser.add_argument(
        "--output",
        help="Output path. Extension may be .json, .csv, or .xlsx",
    )
    parser.add_argument(
        "--catalog",
        help="Backward-compatible alias for --output",
    )
    parser.add_argument("--section", help="Source image/file name to replace, e.g. shelf-01.jpg")
    parser.add_argument("--records", help="Path to the records file to import")
    parser.add_argument(
        "--output-format",
        choices=("json", "csv", "xlsx"),
        help="Output format. Defaults to the output file extension.",
    )
    parser.add_argument(
        "--reformat-only",
        action="store_true",
        help="Re-apply XLSX formatting without changing data",
    )
    args = parser.parse_args()

    if not args.output:
        args.output = args.catalog
    if not args.output:
        sys.exit("Error: --output is required")
    if not args.reformat_only and not args.records:
        sys.exit("Error: --records is required unless --reformat-only is set")
    return args


def resolve_output_path(raw_output: str, output_format: str | None) -> tuple[Path, str]:
    output_path = Path(raw_output)
    suffix = output_path.suffix.lower().lstrip(".")
    fmt = output_format or suffix or "xlsx"
    if fmt not in {"json", "csv", "xlsx"}:
        sys.exit("Error: output format must be json, csv, or xlsx")
    if not suffix:
        output_path = output_path.with_suffix(f".{fmt}")
    return output_path, fmt


def _clean_key(key: str) -> str:
    return LEGACY_KEY_MAP.get(str(key).strip(), str(key).strip())


def _parse_confidence(value) -> float:
    if value in (None, "", "Unknown"):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def normalize_record(record: dict, default_file: str | None = None) -> dict:
    normalized: dict[str, object] = {}
    for raw_key, value in record.items():
        normalized[_clean_key(raw_key)] = value

    if default_file and not normalized.get("file"):
        normalized["file"] = default_file
    normalized["file"] = str(normalized.get("file", "") or "")
    normalized["confidence"] = _parse_confidence(normalized.get("confidence"))
    return normalized


def load_json_records(path: Path, default_file: str | None = None) -> list[dict]:
    with path.open() as handle:
        raw = json.load(handle)
    if not isinstance(raw, list):
        sys.exit(f"Error: expected a JSON array in '{path}'")
    return [normalize_record(record, default_file=default_file) for record in raw]


def load_csv_records(path: Path) -> list[dict]:
    with path.open(newline="") as handle:
        reader = csv.DictReader(handle)
        return [normalize_record(dict(row)) for row in reader]


def load_xlsx_records(path: Path) -> list[dict]:
    wb = load_workbook(path)
    ws = wb.active
    header_cells = [cell.value for cell in ws[1]]
    headers = [_clean_key(value) for value in header_cells if value is not None]
    rows: list[dict] = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        if not any(value not in (None, "") for value in row):
            continue
        record = {
            headers[idx]: row[idx]
            for idx in range(min(len(headers), len(row)))
            if headers[idx]
        }
        rows.append(normalize_record(record))
    return rows


def load_records(path: Path, default_file: str | None = None) -> list[dict]:
    suffix = path.suffix.lower()
    if suffix == ".json":
        return load_json_records(path, default_file=default_file)
    if suffix == ".csv":
        return load_csv_records(path)
    if suffix == ".xlsx":
        return load_xlsx_records(path)
    sys.exit(f"Error: unsupported records format '{suffix}'")


def merge_records(existing: list[dict], incoming: list[dict], section: str | None) -> list[dict]:
    if section:
        kept = [record for record in existing if str(record.get("file", "")) != section]
    else:
        kept = existing
    return kept + incoming


def collect_headers(records: list[dict]) -> list[str]:
    headers: list[str] = []
    for record in records:
        for key in record:
            if key in META_FIELDS or key in headers:
                continue
            headers.append(key)
    headers.extend(META_FIELDS)
    return headers


def is_unknown_record(record: dict, descriptor_fields: list[str]) -> bool:
    for field in descriptor_fields:
        value = record.get(field)
        if value is None:
            continue
        text = str(value).strip()
        if text and text.lower() != "unknown":
            return False
    return True


def row_fill_and_font(record: dict, descriptor_fields: list[str]) -> tuple[PatternFill, Font]:
    if is_unknown_record(record, descriptor_fields):
        return GREY_FILL, GREY_ITALIC_FONT
    if _parse_confidence(record.get("confidence")) >= 0.50:
        return GREEN_FILL, NORMAL_FONT
    return YELLOW_FILL, NORMAL_FONT


def column_width(headers: list[str], records: list[dict], header: str) -> int:
    longest = len(header)
    for record in records:
        longest = max(longest, len(str(record.get(header, "") or "")))
    return max(12, min(55, longest + 2))


def save_json(path: Path, records: list[dict]) -> None:
    with path.open("w") as handle:
        json.dump(records, handle, indent=2)
        handle.write("\n")


def save_csv(path: Path, headers: list[str], records: list[dict]) -> None:
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        for record in records:
            writer.writerow({header: record.get(header, "") for header in headers})


def save_xlsx(path: Path, headers: list[str], records: list[dict]) -> None:
    wb = Workbook()
    ws = wb.active

    for col, header in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = HEADER_FONT

    descriptor_fields = [field for field in headers if field not in META_FIELDS]
    for row_idx, record in enumerate(records, start=2):
        fill, font = row_fill_and_font(record, descriptor_fields)
        for col_idx, header in enumerate(headers, start=1):
            value = record.get(header, "")
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            cell.fill = fill
            cell.font = font

    for col_idx, header in enumerate(headers, start=1):
        ws.column_dimensions[ws.cell(row=1, column=col_idx).column_letter].width = column_width(
            headers, records, header
        )

    wb.save(path)


def print_summary(records: list[dict]) -> None:
    total = len(records)
    identified = sum(
        1 for record in records if not is_unknown_record(record, [key for key in record if key not in META_FIELDS])
    )
    strong = sum(1 for record in records if _parse_confidence(record.get("confidence")) >= 0.65)
    if not total:
        print("Saved 0 records")
        return
    print(f"Saved {total} records")
    print(f"Identified: {identified}/{total} ({identified / total * 100:.1f}%)")
    print(f"Strong IDs >= 0.65: {strong}/{total} ({strong / total * 100:.1f}%)")


def main() -> None:
    args = parse_args()
    output_path, output_format = resolve_output_path(args.output, args.output_format)

    if args.reformat_only:
        if output_format != "xlsx":
            sys.exit("Error: --reformat-only is only supported for XLSX output")
        if not output_path.exists():
            sys.exit(f"Error: cannot reformat missing file '{output_path}'")
        records = load_xlsx_records(output_path)
        headers = collect_headers(records)
        save_xlsx(output_path, headers, records)
        print(f"Reformatted: {output_path}")
        print_summary(records)
        return

    incoming = load_records(Path(args.records), default_file=args.section)
    if args.section:
        incoming = [record for record in incoming if str(record.get("file", "")) == args.section]
    existing = load_records(output_path) if output_path.exists() else []
    records = merge_records(existing, incoming, args.section)
    headers = collect_headers(records)

    if output_format == "json":
        save_json(output_path, records)
    elif output_format == "csv":
        save_csv(output_path, headers, records)
    else:
        save_xlsx(output_path, headers, records)

    print(f"Saved: {output_path}")
    print_summary(records)


if __name__ == "__main__":
    main()
