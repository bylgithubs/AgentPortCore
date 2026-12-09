"""Langfuse 客户端接入层（主平台）。

设计原则：
  * 懒加载单例：仅在首次调用时构造，避免未启用 Langfuse 时产生任何开销或副作用。
  * best-effort：所有发射方法捕获异常并降级，绝不阻断业务流程；单元测试无需服务端即可运行。
  * 配置优先读 SDK 标准环境变量 ``LANGFUSE_*``，其次读引擎前缀 ``AGENTPORTCORE_LANGFUSE_*``，
    与 ``engine.infrastructure.observability.setup_langfuse`` 注入的环境变量保持一致。
"""

from __future__ import annotations

import datetime as _dt
import logging
import os
import threading
from typing import Any, Callable, Iterable, Mapping, Sequence

from agentportcore.shared.observability import run_id_to_trace_id_hex

logger = logging.getLogger(__name__)

_CLIENT: Any | None = None
_CLIENT_LOCK = threading.Lock()
_DISABLED = False  # 鉴权失败/未配置后置位，避免反复重试

DEFAULT_BASE_URL = "http://localhost:3001"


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
    if not langfuse_configured():
        # 配置缺失（含运行中被移除）：即使存在缓存客户端也不再使用，
        # 保证 best-effort 降级契约在所有入口一致。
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
            trace_id=run_id_to_trace_id_hex(run_id),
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


def emit_dimension_score(
    run_id: str,
    slug: str,
    value: float,
    *,
    level: str | None = None,
    sample_id: str | None = None,
    extra_metadata: Mapping[str, Any] | None = None,
) -> bool:
    """统一维度分落库入口：能力评测维度分的唯一发射路径（A1 单一事实来源）。

    命名约定：``name=slug``（纯 slug，不带层级前缀），层级信息放 metadata.level。
    所有维度分（judge / adapter / specialist）必须经此入口发射，避免双发射路径
    导致重复 score 与命名不一致。Langfuse 未配置/失败时返回 False（no-op），
    不阻断主流程。
    """
    metadata: dict[str, Any] = {}
    if level is not None:
        metadata["level"] = level
    if sample_id is not None:
        metadata["sample_id"] = sample_id
    if extra_metadata:
        metadata.update(extra_metadata)
    return emit_run_score(run_id, name=slug, value=value, metadata=metadata or None)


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
            trace_id=run_id_to_trace_id_hex(run_id),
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
    trace_id 统一取 ``run_id_to_trace_id_hex(run_id)``（SDK v5 要求 32-hex，且与 OTel/Tempo
    链路一致），业务 run_id 写入 metadata.run_id 便于 UI 检索。

    注意：Langfuse SDK v5 的 ``start_as_current_observation`` 不再接受 ``tags`` 关键字
    （v4 读模型中 trace 级 tags 归属于 root observation，创建侧无对应入参），传入的
    tags 降级写入 metadata.tags 保留信息，避免触发 TypeError 导致整条 trace 创建失败。
    """
    c = get_client()
    if c is None:
        return False
    try:
        trace_metadata: dict[str, Any] = {"run_id": run_id}
        if metadata:
            trace_metadata.update(metadata)
        if tags:
            trace_metadata["tags"] = list(tags)
        with c.start_as_current_observation(
            name=name,
            input=input,
            output=output,
            metadata=trace_metadata,
            trace_context={"trace_id": run_id_to_trace_id_hex(run_id)},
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


# ── 分数拉取（漂移检测 / 人工标注回收） ────────────────────────────────────


def _score_to_dict(item: Any) -> dict[str, Any]:
    subject = getattr(item, "subject", None)
    trace_id = None
    observation_id = None
    if subject is not None:
        trace_id = getattr(subject, "trace_id", None) or getattr(subject, "id", None)
        observation_id = getattr(subject, "observation_id", None)
    return {
        "id": getattr(item, "id", None),
        "name": getattr(item, "name", None),
        "value": getattr(item, "value", None),
        "data_type": getattr(getattr(item, "data_type", None), "value", None) or getattr(item, "data_type", None),
        "source": getattr(item, "source", None),
        "queue_id": getattr(item, "queue_id", None),
        "author_user_id": getattr(item, "author_user_id", None),
        "timestamp": getattr(item, "timestamp", None),
        "trace_id": trace_id,
        "observation_id": observation_id,
        "metadata": getattr(item, "metadata", None),
    }


def fetch_scores(
    *,
    name: str | None = None,
    trace_id: str | None = None,
    queue_id: str | None = None,
    source: str | None = None,
    data_type: str | None = None,
    limit: int = 100,
    from_timestamp: _dt.datetime | None = None,
    to_timestamp: _dt.datetime | None = None,
) -> list[dict[str, Any]]:
    """从 Langfuse 拉取分数列表（best-effort，失败返回空列表）。"""
    c = get_client()
    if c is None:
        return []
    try:
        dt = data_type
        if data_type is not None:
            try:
                from langfuse.api.commons.types.score_data_type import ScoreDataType

                dt = _enum_value(ScoreDataType, data_type, data_type)
            except Exception:  # noqa: BLE001
                pass
        resp = c.api.scores.get_many(
            name=name,
            trace_id=trace_id,
            queue_id=queue_id,
            source=source,
            data_type=dt,
            limit=limit,
            from_timestamp=from_timestamp,
            to_timestamp=to_timestamp,
        )
        return [_score_to_dict(item) for item in getattr(resp, "data", []) or []]
    except Exception as exc:  # noqa: BLE001
        logger.debug("langfuse fetch_scores failed: %s", exc)
        return []


# ── Annotation Queue（HITL 人工标注 UI 接入） ──────────────────────────────


def _enum_value(enum_cls: Any, value: str | None, default: Any) -> Any:
    if value is None:
        return default
    try:
        for member in enum_cls:
            if member.value == value or str(member.name).lower() == str(value).lower():
                return member
    except Exception:  # noqa: BLE001
        pass
    return default


def ensure_score_config(
    name: str,
    *,
    data_type: str = "NUMERIC",
    min_value: float = 0.0,
    max_value: float = 1.0,
    description: str | None = None,
) -> str | None:
    """确保一个 score config 存在，返回其 id；未配置/失败返回 None。"""
    c = get_client()
    if c is None:
        return None
    try:
        from langfuse.api.commons.types.score_config_data_type import ScoreConfigDataType

        dt = _enum_value(ScoreConfigDataType, data_type, ScoreConfigDataType.NUMERIC)
        cfg = c.api.score_configs.create(
            name=name, data_type=dt, min_value=min_value, max_value=max_value, description=description
        )
        return getattr(cfg, "id", None)
    except Exception as exc:  # noqa: BLE001
        logger.debug("langfuse ensure_score_config(%s) failed: %s", name, exc)
        return None


def _find_annotation_queue_id(name: str) -> str | None:
    c = get_client()
    if c is None:
        return None
    try:
        resp = c.api.annotation_queues.list_queues(limit=100)
        for q in getattr(resp, "data", []) or []:
            if getattr(q, "name", None) == name:
                return getattr(q, "id", None)
    except Exception as exc:  # noqa: BLE001
        logger.debug("langfuse list_queues failed: %s", exc)
    return None


def ensure_annotation_queue(
    name: str,
    score_names: list[str],
    *,
    description: str | None = None,
) -> str | None:
    """确保人工标注队列存在并绑定到指定 score config，返回 queue id。

    ``score_names`` 对应评审时需要填写的分数字段（0-1 NUMERIC）。
    已存在同名队列直接复用（官方优先，避免重复创建）。
    """
    existing = _find_annotation_queue_id(name)
    if existing:
        return existing
    config_ids: list[str] = []
    for sname in score_names:
        cid = ensure_score_config(sname, description=f"annotation field for queue {name}")
        if cid:
            config_ids.append(cid)
    if not config_ids:
        return None
    c = get_client()
    if c is None:
        return None
    try:
        q = c.api.annotation_queues.create_queue(
            name=name, score_config_ids=config_ids, description=description
        )
        return getattr(q, "id", None)
    except Exception as exc:  # noqa: BLE001
        logger.warning("langfuse create_annotation_queue(%s) failed: %s", name, exc)
        return None


def enqueue_annotation(queue_id: str, object_id: str, *, object_type: str = "TRACE") -> bool:
    """把一条 trace/observation 推入人工标注队列（Langfuse UI 可见）。"""
    c = get_client()
    if c is None:
        return False
    try:
        from langfuse.api.annotation_queues.types.annotation_queue_object_type import (
            AnnotationQueueObjectType,
        )

        ot = _enum_value(AnnotationQueueObjectType, object_type, AnnotationQueueObjectType.TRACE)
        c.api.annotation_queues.create_queue_item(queue_id=queue_id, object_id=object_id, object_type=ot)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("langfuse enqueue_annotation(%s) failed: %s", object_id, exc)
        return False


def list_annotation_items(
    queue_id: str, *, status: str | None = None, limit: int = 100
) -> list[dict[str, Any]]:
    """列出队列中的标注条目（PENDING / COMPLETED）。"""
    c = get_client()
    if c is None:
        return []
    try:
        from langfuse.api.annotation_queues.types.annotation_queue_status import (
            AnnotationQueueStatus,
        )

        st = _enum_value(AnnotationQueueStatus, status, None) if status else None
        resp = c.api.annotation_queues.list_queue_items(queue_id=queue_id, status=st, limit=limit)
        out: list[dict[str, Any]] = []
        for it in getattr(resp, "data", []) or []:
            out.append(
                {
                    "id": getattr(it, "id", None),
                    "object_id": getattr(it, "object_id", None),
                    "object_type": getattr(getattr(it, "object_type", None), "value", None)
                    or getattr(it, "object_type", None),
                    "status": getattr(getattr(it, "status", None), "value", None) or getattr(it, "status", None),
                    "completed_at": getattr(it, "completed_at", None),
                    "created_at": getattr(it, "created_at", None),
                }
            )
        return out
    except Exception as exc:  # noqa: BLE001
        logger.debug("langfuse list_annotation_items(%s) failed: %s", queue_id, exc)
        return []


def fetch_completed_annotations(queue_id: str, *, limit: int = 500) -> list[dict[str, Any]]:
    """回收某队列已完成人工标注产生的分数（= 拉取带 queue_id 的分数）。"""
    return fetch_scores(queue_id=queue_id, limit=limit)


# ── 漂移检测（生产采样闭环） ───────────────────────────────────────────────


def check_drift(
    metric_name: str,
    baseline_mean: float,
    baseline_std: float,
    *,
    window_hours: int = 24,
    limit: int = 500,
    threshold_z: float = 2.0,
    min_samples: int = 5,
) -> Any | None:
    """拉取近 ``window_hours`` 的 metric 分数，对比 baseline 判定漂移。

    返回 :class:`agentportcore.evaluation.drift.DriftResult` 或 None（无数据/未配置）。
    """
    from agentportcore.evaluation.drift import detect_drift

    since = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(hours=window_hours)
    scores = fetch_scores(name=metric_name, data_type="NUMERIC", limit=limit, from_timestamp=since)
    values: list[float] = []
    for s in scores:
        v = s.get("value")
        if isinstance(v, (int, float)):
            values.append(float(v))
    if not values:
        return None
    return detect_drift(
        values,
        baseline_mean,
        baseline_std,
        threshold_z=threshold_z,
        min_samples=min_samples,
        metric=metric_name,
    )