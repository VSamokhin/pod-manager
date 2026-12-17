"""Bounded, declarative expressions used by package manifests."""

import ast
import math
import operator
import re
from collections.abc import Callable
from functools import lru_cache
from typing import Any

REF = re.compile(r"\$([a-zA-Z][a-zA-Z0-9_]*)")
BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
COMPARE = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}
FUNCS: dict[str, Callable[..., Any]] = {
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
    "clamp": lambda x, lo, hi: min(hi, max(lo, x)),
}


class PackageError(ValueError):
    """Invalid package or parameter expression."""


@lru_cache(maxsize=1024)
def parse(source: str) -> ast.expr:
    if len(source) > 200:
        raise PackageError("expression exceeds 200 characters")
    try:
        tree = ast.parse(REF.sub(r"\1", source), mode="eval")
    except (SyntaxError, ValueError) as error:
        raise PackageError("invalid expression") from error
    allowed = (
        ast.Expression,
        ast.Name,
        ast.Load,
        ast.Constant,
        ast.Call,
        ast.BinOp,
        ast.UnaryOp,
        ast.USub,
        ast.Not,
        ast.BoolOp,
        ast.And,
        ast.Or,
        ast.Compare,
        ast.IfExp,
        *BINARY,
        *COMPARE,
    )
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.BinOp)
            and isinstance(node.op, ast.Pow)
            and isinstance(node.right, ast.Constant)
            and (not isinstance(node.right.value, (int, float)) or abs(node.right.value) > 8)
        ):
            raise PackageError("exponent outside supported range")
        if not isinstance(node, allowed):
            raise PackageError("unsupported expression")
        if isinstance(node, ast.Constant) and type(node.value) not in (int, float, bool, str):
            raise PackageError("unsupported literal")
        if isinstance(node, ast.Call) and (not isinstance(node.func, ast.Name) or node.func.id not in FUNCS):
            raise PackageError("unsupported function")
    return tree.body


def bounded(value):
    if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 1e12:
        raise PackageError("arithmetic outside supported range")
    return value


def evaluate(node, env):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return env[node.id]
    if isinstance(node, ast.BinOp):
        left, right = bounded(evaluate(node.left, env)), bounded(evaluate(node.right, env))
        if isinstance(node.op, ast.Pow) and abs(right) > 8:
            raise PackageError("exponent outside supported range")
        return bounded(BINARY[type(node.op)](left, right))
    if isinstance(node, ast.UnaryOp):
        value = evaluate(node.operand, env)
        return not value if isinstance(node.op, ast.Not) else -bounded(value)
    if isinstance(node, ast.BoolOp):
        values = (evaluate(n, env) for n in node.values)
        return all(values) if isinstance(node.op, ast.And) else any(values)
    if isinstance(node, ast.IfExp):
        return evaluate(node.body if evaluate(node.test, env) else node.orelse, env)
    if isinstance(node, ast.Compare):
        left = evaluate(node.left, env)
        for op, other in zip(node.ops, node.comparators, strict=True):
            right = evaluate(other, env)
            if not COMPARE[type(op)](left, right):
                return False
            left = right
        return True
    args = [bounded(evaluate(n, env)) for n in node.args]
    return bounded(FUNCS[node.func.id](*args))


def expression(source, env):
    try:
        return evaluate(parse(source), env)
    except (ArithmeticError, KeyError, TypeError, ValueError) as error:
        raise PackageError(f"invalid expression {source!r}: {error}") from error


def value(raw, env):
    if isinstance(raw, dict) and "expr" in raw:
        return expression(raw["expr"], env)
    if isinstance(raw, str) and REF.fullmatch(raw):
        return env[raw[1:]]
    return raw
