"""Download the pinned front-end files listed in app/vendor.json into app/static/vendor/.

Run it once after cloning (``python app/fetch_vendor.py``); the Docker build runs it too. The files are
third-party (htmx, Alpine.js, the Inter and Fraunces fonts), so they are not stored in the repository.
Every file is checked against its sha256 and a mismatch stops with an error. Standard library only.
"""

import hashlib
import json
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "vendor.json"
DEST = HERE / "static" / "vendor"


def fetch(dest: Path = DEST) -> int:
    dest.mkdir(parents=True, exist_ok=True)
    fetched = 0
    for entry in json.loads(MANIFEST.read_text())["files"]:
        target = dest / entry["name"]
        if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == entry["sha256"]:
            continue
        if not entry["url"].startswith("https://"):
            raise SystemExit(f"{entry['name']}: only https URLs are allowed")
        # Only https URLs from the manifest reach here, and the content is checked against its sha256.
        with urllib.request.urlopen(entry["url"], timeout=60) as resp:  # noqa: S310  # nosec B310
            data = resp.read()
        digest = hashlib.sha256(data).hexdigest()
        if digest != entry["sha256"]:
            raise SystemExit(f"{entry['name']}: sha256 {digest} does not match the manifest")
        target.write_bytes(data)
        fetched += 1
    return fetched


if __name__ == "__main__":
    n = fetch()
    sys.stderr.write(f"vendor files ready in {DEST} ({n} downloaded)\n")
