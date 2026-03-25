# Spine Collection Scanner

This skill helps an agent turn photos of item spines into structured data.

Use it for shelves or collections that contain books, records, CDs, games,
movies, comics, or mixed media where the spine text is visible.

The skill is designed to:

- detect and crop individual spines from one image or a folder of images
- help the agent identify each item from the visible spine text
- export the results as JSON, CSV, or XLSX

It works best when the user provides:

- at least one image, or a folder of images
- the preferred output format: `json`, `csv`, or `xlsx`

Typical output includes a small set of fields such as title/author or
artist/title, plus `confidence` and the source `file`.
