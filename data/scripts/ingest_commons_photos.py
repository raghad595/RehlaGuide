"""Fetch and store attribution metadata for the attraction photo manifest.

Preview the Commons matches without writing:
    .venv\\Scripts\\python.exe data/scripts/ingest_commons_photos.py

Upsert the metadata into SQLite:
    .venv\\Scripts\\python.exe data/scripts/ingest_commons_photos.py --write

The CSV maps stable internal attraction IDs to reviewed Commons filenames. This
script enriches those choices; it does not discover or automatically approve images.
"""
from __future__ import annotations

import argparse
import csv
import html
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from sqlmodel import Session

MANIFEST = Path(__file__).resolve().parents[1] / "raw_csv" / "attraction_photos.csv"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from app.db.database import engine, init_db
from app.models import AttractionPhoto

API_URL = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "RehlaGuide/1.0 (attraction photo attribution importer)"


def _plain_text(value: Any) -> str | None:
    if not value:
        return None
    text = re.sub(r"<[^>]+>", " ", str(value))
    text = re.sub(r"\s+", " ", html.unescape(text)).strip()
    return text or None


def _metadata_value(metadata: dict[str, Any], field: str) -> str | None:
    item = metadata.get(field)
    return _plain_text(item.get("value")) if isinstance(item, dict) else None


def load_manifest() -> list[dict[str, str]]:
    with MANIFEST.open(encoding="utf-8-sig", newline="") as handle:
        return [
            {"attraction_id": row["attraction_id"].strip(),
             "filename": row["commons_filename"].strip()}
            for row in csv.DictReader(handle)
            if row.get("attraction_id") and row.get("commons_filename")
        ]


def _title_key(title: str) -> str:
    title = title.removeprefix("File:").replace("_", " ")
    return re.sub(r"\s+", " ", title).strip().casefold()


def fetch_metadata(rows: list[dict[str, str]]) -> tuple[list[dict[str, Any]], list[str]]:
    titles = [f"File:{row['filename']}" for row in rows]
    params = {
        "action": "query",
        "format": "json",
        "formatversion": 2,
        "prop": "imageinfo",
        "iiprop": "url|extmetadata",
        "iiurlwidth": 1200,
        "titles": "|".join(titles),
    }
    with httpx.Client(
        headers={"User-Agent": USER_AGENT}, timeout=30.0, follow_redirects=True
    ) as client:
        response = client.get(API_URL, params=params)
        response.raise_for_status()
        payload = response.json()

    pages = payload.get("query", {}).get("pages", [])
    pages_by_title = {_title_key(page.get("title", "")): page for page in pages}
    result: list[dict[str, Any]] = []
    missing: list[str] = []
    fetched_at = datetime.now(timezone.utc)

    for row in rows:
        page = pages_by_title.get(_title_key(row["filename"]))
        imageinfo = (page or {}).get("imageinfo") or []
        if not imageinfo:
            missing.append(f"{row['attraction_id']}: {row['filename']}")
            continue
        info = imageinfo[0]
        metadata = info.get("extmetadata") or {}
        result.append({
            "attraction_id": row["attraction_id"],
            "image_url": info.get("thumburl") or info["url"],
            "source_page_url": info.get("descriptionurl") or (
                "https://commons.wikimedia.org/wiki/File:"
                + quote(row["filename"].replace(" ", "_"), safe="()!,:.-_")
            ),
            "author": _metadata_value(metadata, "Artist"),
            "license_name": _metadata_value(metadata, "LicenseShortName"),
            "license_url": _metadata_value(metadata, "LicenseUrl"),
            "fetched_at": fetched_at,
        })
    return result, missing


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write", action="store_true",
        help="upsert fetched metadata into the local SQLite database",
    )
    args = parser.parse_args()

    rows = load_manifest()
    records, missing = fetch_metadata(rows)
    print(f"Commons matches: {len(records)}/{len(rows)}")
    for record in records:
        print(f"{record['attraction_id']}: {record['author'] or 'author not listed'}"
              f" · {record['license_name'] or 'license on source page'}")
    for title in missing:
        print(f"MISSING: {title}")

    if args.write:
        init_db()
        with Session(engine) as session:
            for record in records:
                session.merge(AttractionPhoto(**record))
            session.commit()
        print(f"Saved {len(records)} photo records to SQLite.")
    else:
        print("Preview only. Re-run with --write to update SQLite.")


if __name__ == "__main__":
    main()
