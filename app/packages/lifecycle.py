"""Install packages and manage the saved presets that refer to them."""

import hashlib
import json
import logging
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import AppMeta, Template, TemplatePackage
from . import store
from .expr import PackageError
from .schema import resolve_values
from .version import precedence

BUNDLES = Path(__file__).resolve().parents[1] / "bundled_packages"
CLASSIC = "pod.classic.frame"
LOG = logging.getLogger("pod.packages")


def removed(db):
    row = db.get(AppMeta, "removed_bundled_packages")
    return set(json.loads(row.value)) if row else set()


def remember(db, ids):
    db.merge(AppMeta(key="removed_bundled_packages", value=json.dumps(sorted(ids))))


def install(db: Session, data: bytes, source: str, replace: bool = False) -> TemplatePackage:
    with store.LOCK:
        manifest, files = store.unpack(data)
        ident = manifest["id"]
        previous = db.get(TemplatePackage, ident)
        old = store.download(ident) if previous else None
        store.import_zip(data, replace=replace)
        try:
            row = previous or TemplatePackage(id=ident)
            row.name, row.version, row.source = manifest["name"], manifest["version"], source
            row.manifest_sha256 = hashlib.sha256(files["template.json"]).hexdigest()
            db.add(row)
            db.flush()
            if ident == CLASSIC and not db.get(AppMeta, "classic_package_migration"):
                for legacy in db.scalars(select(Template).where(Template.package_id.is_(None))):
                    legacy.package_id = CLASSIC
                db.merge(AppMeta(key="classic_package_migration", value="1"))
                db.flush()
            if previous:
                for preset in db.scalars(select(Template).where(Template.package_id == ident)):
                    preset.params_json = json.dumps(
                        {k: v for k, v in resolve_values(manifest, preset.params).items() if k in preset.params}
                    )
            # An upgrade only adds presets that are new in this version; ones the user deleted stay deleted.
            known = {p["name"] for p in store.unpack(old)[0]["presets"]} if old else set()
            for preset in manifest["presets"]:
                if preset["name"] in known:
                    continue
                name = preset["name"]
                existing = db.scalar(select(Template).where(Template.name == name))
                if existing and ident == CLASSIC and existing.package_id == CLASSIC:
                    continue
                n = 1
                while db.scalar(select(Template).where(Template.name == name)):
                    n += 1
                    name = f"{preset['name']} ({n})"
                db.add(
                    Template(
                        name=name,
                        description=manifest["description"],
                        package_id=ident,
                        params_json=json.dumps(preset["values"]),
                    )
                )
            remember(db, removed(db) - {ident})
            db.commit()
        except Exception:
            db.rollback()
            if old:
                store.import_zip(old, replace=True)
            else:
                store.remove(ident)
            raise
        LOG.info("Installed template package %s %s", ident, row.version)
        return row


def seed_packages(db):
    skip = removed(db)
    for bundle in sorted(BUNDLES.glob("*.podtpl")):
        data = bundle.read_bytes()
        manifest, _ = store.unpack(data)
        ident = manifest["id"]
        installed = db.get(TemplatePackage, ident)
        if ident in skip:
            continue
        if installed and precedence(installed.version) >= precedence(manifest["version"]):
            continue
        install(db, data, "bundled", replace=True)


def own_templates(db, ident):
    """Saved templates of a package that are not one of its presets, unchanged: the user's own work."""
    try:
        presets = {p["name"]: p["values"] for p in store.load(ident)["presets"]}
    except PackageError:
        presets = {}
    own = []
    for tpl in db.scalars(select(Template).where(Template.package_id == ident).order_by(Template.name)):
        base = re.sub(r" \(\d+\)$", "", tpl.name)
        if base not in presets or tpl.params != presets[base]:
            own.append(tpl)
    return own


def uninstall(db, ident):
    row = db.get(TemplatePackage, ident)
    if row is None:
        raise PackageError("package is not installed")
    own = own_templates(db, ident)
    if own:
        names = ", ".join(t.name for t in own[:5]) + (" …" if len(own) > 5 else "")
        raise PackageError(
            f"{len(own)} saved template(s) you created or changed use this package ({names}). "
            "Delete them first, so no work is lost by accident."
        )
    with store.LOCK:
        data = store.download(ident)
        for preset in db.scalars(select(Template).where(Template.package_id == ident)):
            db.delete(preset)
        db.flush()
        db.delete(row)
        remember(db, removed(db) | {ident})
        store.remove(ident)
        try:
            db.commit()
        except Exception:
            db.rollback()
            store.import_zip(data, replace=True)
            raise
