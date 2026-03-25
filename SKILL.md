---
name: spine-collection-scanner
description: >
  Processes shelf or collection photos where items are identified by their spines:
  books, records, CDs, games, movies, comics, or mixed collections. Use
  this skill when a user provides one or more spine images or a folder of images
  and wants structured output in JSON, CSV, or XLSX. The workflow handles edge
  detection, visual identification, adaptive chunking for large batches, and
  cleanup of temporary work folders after processing.
---

# Spine Collection Scanner

Use this skill for any spine-based collection. The user must provide at least
one image file or a folder of images before you start.

## Required inputs

Before doing work, confirm these two things:

1. There is at least one image or an image folder to process.
2. The preferred final output format is `json`, `csv`, or `xlsx`.

If the user has not chosen an output format, ask once before proceeding.

## Output schema

Choose the smallest schema that matches what is consistently visible on the
spines. Smaller schemas produce better accuracy because they avoid forced guesses.

Always include:

- `confidence`
- `file`

Infer the collection type from the first 1–3 images, then choose fields using
[references/field-selection.md](references/field-selection.md).

Good defaults:

- Books: `title`, `author`, `confidence`, `file`
- Music: `artist`, `title`, `confidence`, `file`
- Mixed or unclear collections: `item_name`, `creator`, `confidence`, `file`

Do not add extra fields like publisher, year, edition, or label unless they are
clearly visible on a large share of the spines and useful to the user.

## Environment

Use the project-local virtual environment and Python 3.10+.

```bash
python3.11 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
```

Prefer invoking the interpreter directly as `.venv/bin/python` instead of
relying on shell activation. This is more reliable in agent and sandboxed runs.

## Large batches

For many images, do not process everything at once. Plan the run first and work
chunk by chunk so the agent only handles a few images at a time.

Use:

```bash
.venv/bin/python scripts/process_collection.py plan \
  --input-dir /path/to/images \
  --output-format xlsx
```

Or with explicit files:

```bash
.venv/bin/python scripts/process_collection.py plan \
  --input /path/to/shelf-01.jpg \
  --input /path/to/shelf-02.jpg \
  --output-format csv
```

By default, run folders are created in a temporary system directory, not in the
user's working directory and not in the installed skill folder. The only files
left behind after a normal run should be the output the user requested.

The planner automatically chooses a chunk size between 3 and 5 based on file
size and image dimensions. If there are fewer than 3 images, it uses the full set.

Run one chunk at a time:

```bash
.venv/bin/python scripts/process_collection.py run-chunk \
  --manifest /path/to/run_manifest.json \
  --chunk-index 1
```

If you know expected spine counts for specific images, pass a JSON mapping with
`--expected-file` or a single fallback count with `--expected`.

If only one image needs different detection settings, re-run just that image:

```bash
.venv/bin/python scripts/process_collection.py run-image \
  --manifest /path/to/run_manifest.json \
  --image-index 2 \
  --threshold 0.32 \
  --min-dist 24
```

## Edge detection workflow

Each chunk command writes disposable outputs under the temporary run folder:

- `work/chunk_XX/.../_overlay.jpg`
- `work/chunk_XX/.../spine_01.jpg`
- `work/chunk_XX/.../spine_01_read.jpg`
- `work/chunk_XX/.../spine_01_read_alt.jpg`
- `work/chunk_XX/.../spine_01_read_bw.jpg`
- `work/chunk_XX/.../_contact_sheet_01.jpg`
- `work/chunk_XX/.../_manifest.json`

Read the overlay, at least the first contact sheet, and the original source
photo before identifying items. If boundaries are clearly wrong, re-run the
chunk or just the affected image with adjusted `--threshold` or `--min-dist`.

## Identification rules

Read every crop before marking it unknown. Use the variants in this order:

1. `_contact_sheet_*.jpg`
2. `_manifest.json`
3. `*_read.jpg`
4. `*_read_alt.jpg`
5. `*_read_bw.jpg`

The identification step should rely on the agent's vision abilities. The crops
and contact sheets are aids for the vision model, not a replacement for it.
When the crops are ambiguous, compare them against the original shelf photo and
use the vision model to read the spine directly.

Use the central, continuous text as the main signal. Ignore obvious neighbor
bleed-through at the edges.

When a crop is only partly readable, prefer partial identifications over a full
unknown row. Examples:

- `{"title": "Dune", "author": "Unknown", "confidence": 0.45, "file": "shelf-01.jpg"}`
- `{"artist": "Prince", "title": "Unknown", "confidence": 0.45, "file": "shelf-01.jpg"}`

Reserve all-unknown rows for truly unreadable spines.

Do not create speculative duplicate rows. Only add a second row when there is
actual evidence for a distinct second item.

## Export

Write your identified records to JSON, then export to the user’s requested format:

```bash
.venv/bin/python scripts/export_collection.py \
  --output /path/to/collection.xlsx \
  --section shelf-01.jpg \
  --records shelf-01-records.json
```

Supported outputs:

- `.json`
- `.csv`
- `.xlsx`

The exporter is schema-agnostic. It preserves the fields present in your records
and always works best when each row includes `confidence` and `file`.

For multi-image runs, continue exporting each completed image or section into the
same output file. Re-running with `--section` replaces that file’s prior rows.

## Cleanup

Temporary work folders and manifests should be removed after processing is
complete unless the user explicitly wants to keep them for debugging.

Run:

```bash
.venv/bin/python scripts/process_collection.py cleanup \
  --manifest /path/to/run_manifest.json
```

This removes the run's temporary files. By default it also removes the run
directory and manifest, so only the user-requested output remains. Use
`--keep-run-dir` only for debugging.
