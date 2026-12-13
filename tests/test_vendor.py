"""The front-end files are third-party, so they are fetched at build time and pinned, never committed."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_vendor_manifest_is_pinned():
    files = json.loads((ROOT / "app" / "vendor.json").read_text())["files"]
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text()
    for f in files:
        assert f["url"].startswith("https://cdn.jsdelivr.net/npm/"), f
        assert re.search(r"@\d+\.\d+\.\d+/", f["url"]), f"{f['name']} must pin an exact version"
        assert re.fullmatch(r"[0-9a-f]{64}", f["sha256"]), f
        version = re.search(r"@(\d+\.\d+\.\d+)/", f["url"]).group(1)
        assert version in notices, f"{f['name']} {version} missing from THIRD_PARTY_NOTICES.md"
    assert "app/static/vendor/" in (ROOT / ".gitignore").read_text()


def test_pages_load_vendor_files_from_the_manifest():
    names = {f["name"] for f in json.loads((ROOT / "app" / "vendor.json").read_text())["files"]}
    used = set(re.findall(r"/static/vendor/([\w.-]+)", (ROOT / "app" / "templates" / "base.html").read_text()))
    used |= set(re.findall(r"/static/vendor/([\w.-]+)", (ROOT / "app" / "static" / "style.css").read_text()))
    assert used <= names and used
