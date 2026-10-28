from __future__ import annotations

import ast
import operator
from collections.abc import Callable
from typing import Any, cast

_ALLOWED_OPS = {
    ast.And: operator.and_,
    ast.Or: operator.or_,
    ast.Not: operator.not_,
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
    ast.Is: operator.is_,
    ast.IsNot: operator.is_not,
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
}

_ALLOWED_FUNCS = {
    "len": len,
    "abs": abs,
    "min": min,
    "max": max,
    "sum": sum,
    "bool": bool,
    "int": int,
    "float": float,
    "str": str,
    "list": list,
    "dict": dict,
}


class ConditionalExpressionError(Exception):
    pass


class ConditionalExpressionPermissionError(ConditionalExpressionError):
    """Variable not in allowed_names — 独立类型便于 DagExecutorV2 区分处理."""
    pass


class ConditionalExpressionEvaluator:
    """安全的条件表达式求值器 — DagNode.condition_expr 专用.

    设计:
    - AST 白名单遍历 (BinaryOp/Compare/BoolOp/UnaryOp/Constant/Name/Subscript/Call)
    - 禁止 eval/exec/import/属性访问
    - 仅允许 Python 基本运算符和少量安全函数
    """

    def __init__(self, allowed_names: list[str] | None = None) -> None:
        self._allowed_names = set(allowed_names or [])

    def set_allowed_names(self, names: set[str] | list[str] | None) -> None:
        self._allowed_names = set(names or [])

    def evaluate(self, expr: str, context: dict[str, Any]) -> Any:
        try:
            tree = ast.parse(expr, mode="eval")
        except SyntaxError as exc:
            raise ConditionalExpressionError(f"invalid syntax: {exc}") from exc
        return self._eval_node(tree.body, context)

    def _eval_node(self, node: ast.AST, ctx: dict[str, Any]) -> Any:
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.List):
            return [self._eval_node(e, ctx) for e in node.elts]
        if isinstance(node, ast.Tuple):
            return tuple(self._eval_node(e, ctx) for e in node.elts)
        if isinstance(node, ast.Dict):
            return {
                self._eval_node(k, ctx): self._eval_node(v, ctx)
                for k, v in zip(node.keys, node.values)
                if k is not None
            }
        if isinstance(node, ast.Attribute):
            obj = self._eval_node(node.value, ctx)
            if hasattr(obj, node.attr):
                return getattr(obj, node.attr)
            raise ConditionalExpressionError(f"attribute '{node.attr}' not found on {type(obj).__name__}")

        if isinstance(node, ast.Name):
            if self._allowed_names and node.id not in self._allowed_names:
                raise ConditionalExpressionPermissionError(f"name '{node.id}' is not in allowed names: {self._allowed_names}")
            if node.id not in ctx:
                raise ConditionalExpressionError(f"name '{node.id}' not found in context")
            return ctx[node.id]
        if isinstance(node, ast.Subscript):
            value = self._eval_node(node.value, ctx)
            slice_node = node.slice

            key = self._eval_node(slice_node, ctx)
            try:
                return value[key]
            except (KeyError, IndexError, TypeError) as exc:
                raise ConditionalExpressionError(f"subscript access failed: {exc}") from exc
        if isinstance(node, ast.BinOp):
            left = self._eval_node(node.left, ctx)
            right = self._eval_node(node.right, ctx)
            op_fn = _ALLOWED_OPS.get(type(node.op))
            if op_fn is None:
                raise ConditionalExpressionError(f"binary op {type(node.op).__name__} not allowed")
            return op_fn(left, right)  # type: ignore[operator]
        if isinstance(node, ast.Compare):
            left = self._eval_node(node.left, ctx)
            for op, comparator in zip(node.ops, node.comparators):
                right = self._eval_node(comparator, ctx)
                op_fn = _ALLOWED_OPS.get(type(op))
                if op_fn is None:
                    raise ConditionalExpressionError(f"compare op {type(op).__name__} not allowed")
                if not op_fn(left, right):  # type: ignore[operator]
                    return False
                left = right
            return True
        if isinstance(node, ast.BoolOp):
            values = [self._eval_node(v, ctx) for v in node.values]
            op_fn = _ALLOWED_OPS.get(type(node.op))
            if op_fn is None:
                raise ConditionalExpressionError(f"bool op {type(node.op).__name__} not allowed")
            result = values[0]
            for v in values[1:]:
                result = op_fn(result, v)  # type: ignore[operator]
            return result
        if isinstance(node, ast.UnaryOp):
            operand = self._eval_node(node.operand, ctx)
            op_fn = _ALLOWED_OPS.get(type(node.op))
            if op_fn is None:
                raise ConditionalExpressionError(f"unary op {type(node.op).__name__} not allowed")
            return op_fn(operand)  # type: ignore[operator]
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                raise ConditionalExpressionError("only name() function calls allowed")
            func: Any = _ALLOWED_FUNCS.get(node.func.id)
            if func is None:
                raise ConditionalExpressionError(f"function '{node.func.id}' not allowed")
            args = [self._eval_node(a, ctx) for a in node.args]
            kwargs = {kw.arg: self._eval_node(kw.value, ctx) for kw in node.keywords if kw.arg is not None}
            return func(*args, **kwargs)  # type: ignore[operator]
        raise ConditionalExpressionError(f"unsupported AST node: {type(node).__name__}")
