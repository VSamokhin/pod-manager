"""Resolve the package and typed values submitted by a template form."""

from fastapi import HTTPException

from .. import config
from . import store
from .expr import PackageError
from .lifecycle import CLASSIC
from .schema import resolve_values


def package_for(ident):
    try:
        return store.load(ident or CLASSIC)
    except PackageError as error:
        raise HTTPException(400, str(error)) from error


def editor(tpl, package_id=None):
    pkg = package_for(tpl.package_id if tpl else package_id or CLASSIC)
    params = resolve_values(pkg, tpl.params if tpl else {})
    params["shape_source"] = tpl.params.get("shape_source", "auto") if tpl else "auto"
    return {"package": pkg, "params": params, "fonts": config.FONTS}


def submitted(form):
    pkg = package_for(str(form.get("package_id") or CLASSIC))
    raw = {p["key"]: form.get(p["key"], False if p["type"] == "bool" else p["default"]) for p in pkg["params"]}
    vals = resolve_values(pkg, raw)
    vals["shape_source"] = str(form.get("shape_source", "auto"))
    return pkg, vals
