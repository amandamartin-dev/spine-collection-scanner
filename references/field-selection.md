# Field Selection

Pick the smallest schema that matches what is consistently visible on the spines.
That produces the best accuracy because it reduces forced guesses.

Use this order:

1. Infer the collection type from the first 1–3 images.
2. Choose a minimal schema for that type.
3. Keep `confidence` and `file` in every record.
4. Only add extra fields when they are legible on most spines in the set.

Recommended schemas:

- Books: `title`, `author`, `confidence`, `file`
- Records, CDs, cassettes: `artist`, `title`, `confidence`, `file`
- Movies or games: `title`, `platform` or `format`, `confidence`, `file`
- Comics or manga: `series`, `volume`, `confidence`, `file`
- Mixed or unclear collections: `item_name`, `creator`, `confidence`, `file`

Avoid adding fields like `publisher`, `edition`, `year`, `label`, or `ISBN` unless
they are both useful to the user and clearly readable on a large share of the spines.

When a spine only reveals one side of the identification, keep the schema and use a
partial record rather than switching formats. Examples:

- Book with only the title visible: `{"title": "Dune", "author": "Unknown", ...}`
- Record with only the artist visible: `{"artist": "Prince", "title": "Unknown", ...}`
- Generic fallback: `{"item_name": "Unknown", "creator": "Unknown", ...}` only when
  the spine is genuinely unreadable.
