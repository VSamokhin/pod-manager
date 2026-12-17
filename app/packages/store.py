"""Preflight complete archives in memory before publishing validated packages."""

import io
import os
import re
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path
from threading import RLock

from PIL import Image

from .. import config
from .expr import PackageError
from .schema import read_manifest, valid_id
from .svgsafe import sanitize
from .version import precedence

LOCK = RLock()
REQUIRED = {"template.json", "preview.png", "LICENSE"}


def zip_bytes(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    return stream.getvalue()


def unpack(data):
    if len(data) > 10 * 1024**2:
        raise PackageError("archive exceeds 10 MiB")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 200 or sum(i.file_size for i in entries) > 30 * 1024**2:
                raise PackageError("archive exceeds expansion limits")
            files = {}
            for i in entries:
                name = i.filename
                if (
                    name in files
                    or stat.S_ISLNK(i.external_attr >> 16)
                    or not (name in REQUIRED | {"README.md"} or re.fullmatch(r"assets/[A-Za-z0-9_-][\w.-]*\.svg", name))
                ):
                    raise PackageError("invalid archive entry: " + name)
                content = archive.read(i)
                files[name] = sanitize(content) if name.startswith("assets/") else content
        if not files.keys() >= REQUIRED:
            raise PackageError("missing required package files")
        m = read_manifest(files["template.json"])
        for layer in m["layers"]:
            if "src" in layer and layer["src"] not in files:
                raise PackageError("missing asset: " + layer["src"])
        with Image.open(io.BytesIO(files["preview.png"]), formats=["PNG"]) as preview:
            if max(preview.size) > 600:
                raise PackageError("preview exceeds 600 px")
            buf = io.BytesIO()
            preview.convert("RGBA").save(buf, "PNG")
            files["preview.png"] = buf.getvalue()
        return m, files
    except (zipfile.BadZipFile, OSError, RuntimeError, Image.DecompressionBombError) as error:
        raise PackageError("invalid package archive or preview") from error


def root():
    return config.DATA_DIR / "packages"


def directory(package_id):
    if not valid_id(package_id):
        raise PackageError("invalid package id")
    # realpath + prefix check keeps the path inside the packages folder (and is what CodeQL recognises).
    base = os.path.realpath(root())
    resolved = os.path.realpath(os.path.join(base, package_id))  # noqa: PTH118
    if not resolved.startswith(base + os.sep):
        raise PackageError("invalid package id")
    parent = Path(resolved)
    entries = sorted(p for p in parent.glob("*") if p.is_dir() and (p / "template.json").is_file())
    if not entries:
        raise PackageError("package is not installed")
    return max(entries, key=lambda p: precedence(p.name))


def load(package_id):
    with LOCK:
        return read_manifest((directory(package_id) / "template.json").read_bytes())


def list_packages():
    return [load(p.name) for p in sorted(root().glob("*")) if p.is_dir() and valid_id(p.name)]


def import_zip(data, *, replace=False):
    manifest, files = unpack(data)
    with LOCK:
        parent = root() / manifest["id"]
        parent.mkdir(parents=True, exist_ok=True)
        current = directory(manifest["id"]) if any(parent.glob("*/template.json")) else None
        version = manifest["version"]
        if current and precedence(version) <= precedence(current.name) and not replace:
            raise PackageError("select Replace to install an equal or older version")
        with tempfile.TemporaryDirectory(dir=root(), prefix=".install-") as tmp:
            stage = Path(tmp) / "new"
            for name, content in files.items():
                dest = stage / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(content)
            backup = Path(tmp) / "old"
            if current:
                current.rename(backup)
            try:
                stage.rename(parent / version)
            except OSError:
                if current:
                    backup.rename(current)
                raise
    return manifest


def download(package_id):
    with LOCK:
        base = directory(package_id)
        return zip_bytes({p.relative_to(base).as_posix(): p.read_bytes() for p in base.rglob("*") if p.is_file()})


def remove(package_id):
    with LOCK:
        shutil.rmtree(directory(package_id).parent)
