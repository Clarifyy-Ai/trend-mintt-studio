"""Safe condition expressions for conditional routine triggers.

A condition is a small Python-like expression evaluated against the trigger context, e.g.

    payload.size > 1000 and endswith(payload.name, ".pdf")
    payload.status == "failed" or "urgent" in lower(payload.subject)
    trigger.type == "webhook" and payload.amount >= 500

Only literals, names from the context (payload, trigger, routine, now), attribute / item access
on dicts, comparisons, boolean logic, arithmetic and a short whitelist of functions are allowed.
Anything else (calls to other functions, lambdas, comprehensions, dunder access) is rejected at
parse time, so a condition can never execute code.
"""

from __future__ import annotations

import ast
import operator
import re
from typing import Any


class ConditionError(ValueError):
    pass


MAX_LEN = 500

_FUNCS = {
    "len": lambda x: len(x) if x is not None else 0,
    "lower": lambda x: str(x or "").lower(),
    "upper": lambda x: str(x or "").upper(),
    "str": lambda x: "" if x is None else str(x),
    "int": lambda x: int(float(x)),
    "float": float,
    "abs": abs,
    "contains": lambda h, n: (str(n).lower() in str(h or "").lower()) if not isinstance(h, (list, dict)) else n in h,
    "startswith": lambda s, p: str(s or "").startswith(str(p)),
    "endswith": lambda s, p: str(s or "").lower().endswith(str(p).lower()),
    "matches": lambda s, pat: re.search(str(pat), str(s or "")) is not None,
    "exists": lambda x: x is not None,
}
_CMP = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
        ast.Gt: operator.gt, ast.GtE: operator.ge,
        ast.In: lambda a, b: a in b if b is not None else False,
        ast.NotIn: lambda a, b: a not in b if b is not None else True,
        ast.Is: operator.is_, ast.IsNot: operator.is_not}
_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Mod: operator.mod}
_ALLOWED = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub, ast.Compare,
            ast.Name, ast.Load, ast.Attribute, ast.Subscript, ast.Constant, ast.List, ast.Tuple, ast.Call,
            ast.BinOp, *_CMP, *_BIN)


class _Missing:
    """Absent value: compares False with everything, so missing fields never raise."""

    def __bool__(self):
        return False

    def __eq__(self, other):
        return other is None or isinstance(other, _Missing)

    def __hash__(self):
        return 0


MISSING = _Missing()


def compile_condition(expr: str) -> ast.Expression:
    expr = (expr or "").strip()
    if not expr:
        raise ConditionError("empty condition")
    if len(expr) > MAX_LEN:
        raise ConditionError(f"condition longer than {MAX_LEN} characters")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as e:
        raise ConditionError(f"bad condition syntax: {e.msg}") from None
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise ConditionError(f"not allowed in a condition: {type(node).__name__}")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise ConditionError("private attributes are not allowed")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise ConditionError("private names are not allowed")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCS or node.keywords:
                raise ConditionError(f"only these functions are allowed: {', '.join(sorted(_FUNCS))}")
    return tree


def _get(obj, key):
    if isinstance(obj, dict):
        return obj.get(key, MISSING)
    if isinstance(obj, (list, tuple)) and isinstance(key, int):
        return obj[key] if -len(obj) <= key < len(obj) else MISSING
    return MISSING


def _eval(node, ctx: dict):
    if isinstance(node, ast.Expression):
        return _eval(node.body, ctx)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in ("true", "True"):
            return True
        if node.id in ("false", "False"):
            return False
        if node.id in ("null", "None"):
            return None
        return ctx.get(node.id, MISSING)
    if isinstance(node, ast.Attribute):
        return _get(_eval(node.value, ctx), node.attr)
    if isinstance(node, ast.Subscript):
        return _get(_eval(node.value, ctx), _eval(node.slice, ctx))
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_eval(e, ctx) for e in node.elts]
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(_eval(v, ctx) for v in node.values)
        return any(_eval(v, ctx) for v in node.values)
    if isinstance(node, ast.UnaryOp):
        v = _eval(node.operand, ctx)
        return (not v) if isinstance(node.op, ast.Not) else -v
    if isinstance(node, ast.BinOp):
        return _BIN[type(node.op)](_eval(node.left, ctx), _eval(node.right, ctx))
    if isinstance(node, ast.Compare):
        left = _eval(node.left, ctx)
        for op, comp in zip(node.ops, node.comparators):
            right = _eval(comp, ctx)
            if isinstance(left, _Missing) or isinstance(right, _Missing):
                if type(op) in (ast.Eq, ast.Is):
                    ok = (left is None or isinstance(left, _Missing)) and (right is None or isinstance(right, _Missing))
                elif type(op) in (ast.NotEq, ast.IsNot, ast.NotIn):
                    ok = not ((left is None or isinstance(left, _Missing)) and (right is None or isinstance(right, _Missing)))
                else:
                    ok = False
            else:
                try:
                    ok = _CMP[type(op)](left, right)
                except TypeError:
                    ok = False
            if not ok:
                return False
            left = right
        return True
    if isinstance(node, ast.Call):
        args = [None if isinstance(a, _Missing) else a for a in (_eval(x, ctx) for x in node.args)]
        return _FUNCS[node.func.id](*args)
    raise ConditionError(f"unsupported expression: {type(node).__name__}")


def evaluate(expr: str, context: dict[str, Any]) -> bool:
    """Evaluate a condition; raises ConditionError for invalid expressions or runtime errors."""
    tree = compile_condition(expr)
    try:
        return bool(_eval(tree, context))
    except ConditionError:
        raise
    except Exception as e:  # noqa: BLE001 - bad data (e.g. int("x")) is a condition error
        raise ConditionError(f"condition failed: {type(e).__name__}: {e}") from None
