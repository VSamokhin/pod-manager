"""Build reproducible .podtpl archives from checked-in source folders."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.packages.store import unpack, zip_bytes  # noqa: E402


def build():
    target = ROOT / "app/bundled_packages"
    target.mkdir(exist_ok=True)
    for source in sorted((ROOT / "packages").glob("*/template.json")):
        folder = source.parent
        data = zip_bytes({p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()})
        m, _ = unpack(data)
        if folder.name != m["id"]:
            raise ValueError("directory must match package id")
        (target / f"{m['id']}-{m['version']}.podtpl").write_bytes(data)


if __name__ == "__main__":
    build()
