"""Import normalized HTTPS JSON feeds into Best Car Finder's inventory."""
import argparse
import json
import os
import tempfile
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from app import MAX_IMPORT_BYTES, parse_car

FEEDS = {
    "AUTOSCOUT24": "AutoScout24",
    "AUTOLINA": "Autolina",
    "COMPARIS": "Comparis",
    "TUTTI": "Tutti",
    "ANIBIS": "anibis",
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def download(url, token, source):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Use a direct HTTPS feed URL without embedded credentials")
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with build_opener(NoRedirect()).open(Request(url, headers=headers), timeout=30) as response:
        payload = response.read(MAX_IMPORT_BYTES + 1)
    if len(payload) > MAX_IMPORT_BYTES:
        raise ValueError("Feed exceeds 20 MB")
    rows = json.loads(payload)
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("Expected a JSON array of listing objects")
    for row in rows:
        row["source"] = source
        parse_car(row)
    return rows


def save_rows(directory, slug, rows):
    destination = directory / f"{slug.lower()}.json"
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory,
                                     delete=False) as output:
        temp = Path(output.name)
        try:
            json.dump(rows, output, ensure_ascii=False)
            output.close()
            temp.replace(destination)
        finally:
            temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    args = parser.parse_args()
    configured = [(slug, source, os.environ[f"{slug}_FEED_URL"])
                  for slug, source in FEEDS.items() if os.environ.get(f"{slug}_FEED_URL")]
    if not configured:
        parser.error("Configure at least one source's *_FEED_URL environment variable")
    args.inventory.mkdir(parents=True, exist_ok=True)
    failed = False
    for slug, source, url in configured:
        try:
            rows = download(url, os.environ.get(f"{slug}_FEED_TOKEN"), source)
            save_rows(args.inventory, slug, rows)
        except (OSError, URLError, ValueError, TypeError) as error:
            failed = True
            print(f"{source}: import failed ({type(error).__name__}); prior inventory retained")
        else:
            print(f"{source}: imported {len(rows)} listings")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
