"""Langfuse 客户端接入层（主平台）。

设计原则：
  * 懒加载单例：仅在首次调用时构造，避免未启用 Langfuse 时产生任何开销或副作用。
  * best-effort：所有发射方法捕获异常并降级，绝不阻断业务流程；单元测试无需服务端即可运行。
  * 配置优先读 SDK 标准环境变量 ``LANGFUSE_*``，其次读引擎前缀 ``AGENTPORTCORE_LANGFUSE_*``，
    与 ``engine.infrastructure.observability.setup_langfuse`` 注入的环境变量保持一致。
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any, Callable, Iterable, Mapping, Sequence

logger = logging.getLogger(__name__)

_CLIENT: Any | None = None
_CLIENT_LOCK = threading.Lock()
_DISABLED = False  # 鉴权失败/未配置后置位，避免反复重试

DEFAULT_BASE_URL = "http://localhost:3000"


def _env(name: str, prefix: str = "") -> str | None:
    """优先读 LANGFUSE_* 标准变量，其次读 AGENTPORTCORE_LANGFUSE_*。"""
    v = os.environ.get(name)
    if v:
        return v
    if prefix:
        v = os.environ.get(f"{prefix}{name}")
        return v or None
    return None


def langfuse_configured() -> bool:
    pub = _env("LANGFUSE_PUBLIC_KEY", "AGENTPORTCORE_")
    sec = _env("LANGFUSE_SECRET_KEY", "AGENTPORTCORE_")
    return bool(pub and sec)


def get_client(*, force: bool = False) -> Any | None:
    """返回全局 Langfuse 单例；未配置或不可用时返回 None。

    首次成功构造后缓存；若鉴权失败则置位 ``_DISABLED``，后续直接返回 None。
    """
    global _CLIENT, _DISABLED
    if _DISABLED and not force:
        return None
    if _CLIENT is not None and not force:
        return _CLIENT
    with _CLIENT_LOCK:
        if _CLIENT is not None and not force:
            return _CLIENT
        if _DISABLED and not force:
            return None
        if not langfuse_configured():
            logger.debug("Langfuse not configured (public/secret key missing), skip client init")
            return None
        try:
            from langfuse import Langfuse
        except ImportError:
            logger.warning("langfuse package not installed; install 'agentportcore-evaluation[langfuse]' to enable")
            _DISABLED = True
            return None
        try:
            client = Langfuse(
                public_key=_env("LANGFUSE_PUBLIC_KEY", "AGENTPORTCORE_"),
                secret_key=_env("LANGFUSE_SECRET_KEY", "AGENTPORTCORE_"),
                host=_env("LANGFUSE_HOST", "AGENTPORTCORE_") or _env("LANGFUSE_BASE_URL", "AGENTPORTCORE_") or DEFAULT_BASE_URL,
            )
            client.auth_check()
        except Exception as exc:  # noqa: BLE001 - best-effort
            logger.warning("Langfuse client init/auth failed, disabling emit: %s", exc)
            _DISABLED = True
            return None
        _CLIENT = client
        return client


def reset_client() -> None:
    """清空单例与禁用位（主要供测试/配置变更后使用）。"""
    global _CLIENT, _DISABLED
    with _CLIENT_LOCK:
        _CLIENT = None
        _DISABLED = False


def flush() -> None:
    c = _CLIENT
    if c is not None:
        try:
            c.flush()
        except Exception as exc:  # noqa: BLE001
            logger.debug("langfuse flush failed: %s", exc)


# ── 发射辅助（全部 best-effort） ──────────────────────────────────────────


def emit_run_score(
    run_id: str,
    name: str,
    value: float,
    *,
    comment: str | None = None,
    metadata: Mapping[str, Any] | None = None,
    data_type: str = "NUMERIC",
) -> bool:
    """向指定 trace 发射一条分数。trace 不存在时由 Langfuse ingestion 惰性创建。

    返回是否发射成功（仅代表本地调用未抛错，不代表服务端已落库）。
    """
    c = get_client()
    if c is None:
        return False
    try:
        c.create_score(
            trace_id=run_id,
            name=name,
            value=float(value),
            data_type=data_type,
            comment=comment,
            metadata=dict(metadata) if metadata else None,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("langfuse create_score(%s) failed: %s", name, exc)
        return False


def emit_categorical_score(
    run_id: str,
    name: str,
    value: str,
    *,
    comment: str | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> bool:
    """发射 CATEGORICAL 分数（如严重度等级 A/B/C/D）。"""
    c = get_client()
    if c is None:
        return False
    try:
        c.create_score(
            trace_id=run_id,
            name=name,
            value=value,
            data_type="CATEGORICAL",
            comment=comment,
            metadata=dict(metadata) if metadata else None,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("langfuse categorical create_score(%s) failed: %s", name, exc)
        return False


def emit_run_trace(
    run_id: str,
    name: str,
    *,
    input: Any = None,
    output: Any = None,
    metadata: Mapping[str, Any] | None = None,
    tags: Sequence[str] | None = None,
) -> bool:
    """创建/更新一条 run trace（带 input/output/metadata）。

    使用 ``start_as_current_observation`` 惰性建立 trace 上下文；调用方无需手动管理 span。
    """
    c = get_client()
    if c is None:
        return False
    try:
        with c.start_as_current_observation(
            name=name,
            input=input,
            output=output,
            metadata=dict(metadata) if metadata else None,
            tags=list(tags) if tags else None,
            trace_id=run_id,
        ):
            pass
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("langfuse start_as_current_observation(%s) failed: %s", name, exc)
        return False


# ── Dataset / Experiment 辅助 ─────────────────────────────────────────────


def _item_field(item: Any, name: str, default: Any = None) -> Any:
    """兼容 dict / DatasetItem / LocalExperimentItem 的字段读取。"""
    if isinstance(item, Mapping):
        return item.get(name, default)
    return getattr(item, name, default)


def ensure_dataset(
    name: str,
    items: Iterable[Mapping[str, Any]] | None = None,
    *,
    description: str | None = None,
) -> Any | None:
    """确保 Langfuse 数据集存在，可选 upsert 数据项。返回 dataset 对象或 None。"""
    c = get_client()
    if c is None:
        return None
    ds: Any | None = None
    try:
        ds = c.get_dataset(name)
    except Exception as exc:  # noqa: BLE001
        logger.debug("get_dataset(%s) not found, will create: %s", name, exc)
    if ds is None:
        try:
            c.create_dataset(name=name, description=description)
            ds = c.get_dataset(name)
        except Exception as exc:  # noqa: BLE001
            logger.warning("create_dataset(%s) failed: %s", name, exc)
            return None
    if items is not None:
        for item in items:
            try:
                c.create_dataset_item(
                    dataset_name=name,
                    input=_item_field(item, "input"),
                    expected_output=_item_field(item, "expected_output"),
                    metadata=_item_field(item, "metadata"),
                    id=str(item["id"]) if isinstance(item, Mapping) and item.get("id") else None,
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("create_dataset_item(%s) failed: %s", name, exc)
    return ds


def run_experiment(
    name: str,
    *,
    task: Callable[..., Any],
    dataset_name: str | None = None,
    data: Sequence[Any] | None = None,
    evaluators: Sequence[Callable[..., Any]] | None = None,
    run_name: str | None = None,
    max_concurrency: int = 10,
    metadata: Mapping[str, Any] | None = None,
) -> Any | None:
    """运行一次 Langfuse 实验（A/B / 回归对比的统一入口）。失败返回 None。

    ``dataset_name`` 走服务端数据集（``DatasetClient.run_experiment``），
    ``data`` 走本地条目列表；二者二选一，``data`` 优先。
    """
    c = get_client()
    if c is None:
        return None
    evals = list(evaluators) if evaluators else []
    md = dict(metadata) if metadata else None
    try:
        if data is not None:
            return c.run_experiment(
                name=name,
                data=list(data),
                task=task,
                evaluators=evals,
                run_name=run_name,
                max_concurrency=max_concurrency,
                metadata=md,
            )
        if not dataset_name:
            raise ValueError("run_experiment requires dataset_name or data")
        ds = c.get_dataset(dataset_name)
        return ds.run_experiment(
            name=name,
            task=task,
            evaluators=evals,
            run_name=run_name,
            max_concurrency=max_concurrency,
            metadata=md,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("langfuse run_experiment(%s) failed: %s", name, exc)
        return None


def run_batched_evaluation(
    *,
    mapper: Callable[..., Any],
    evaluators: Sequence[Callable[..., Any]],
    max_concurrency: int = 5,
    filter: str | None = None,
    max_items: int | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> Any | None:
    """对已落库 trace 批量重打分（在线生产采样闭环）。失败返回 None。"""
    c = get_client()
    if c is None:
        return None
    try:
        return c.run_batched_evaluation(
            mapper=mapper,
            evaluators=list(evaluators),
            max_concurrency=max_concurrency,
            filter=filter,
            max_items=max_items,
            metadata=dict(metadata) if metadata else None,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("langfuse run_batched_evaluation failed: %s", exc)
        return None