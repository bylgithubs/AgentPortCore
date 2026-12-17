"""Langfuse 客户端接入层（主平台）。

设计原则：
  * 懒加载单例：仅在首次调用时构造，避免未启用 Langfuse 时产生任何开销或副作用。
  * best-effort：所有发射方法捕获异常并降级，绝不阻断业务流程；单元测试无需服务端即可运行。
  * 配置优先读 SDK 标准环境变量 ``LANGFUSE_*``，其次读引擎前缀 ``AGENTPORTCORE_LANGFUSE_*``，
    与 ``engine.infrastructure.observability.setup_langfuse`` 注入的环境变量保持一致。
"""

from __future__ import annotations

import contextlib
import datetime as _dt
import logging
import os
import re
import threading
from collections.abc import Mapping, Sequence
from typing import Any

from agentportcore.shared.observability import run_id_to_trace_id_hex

logger = logging.getLogger(__name__)

_CLIENT: Any | None = None
_CLIENT_LOCK = threading.Lock()
_DISABLED = False  # 鉴权失败/未配置后置位，避免反复重试

_HEX32_RE = re.compile(r"^[0-9a-f]{32}$")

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
                host=_env("LANGFUSE_HOST", "AGENTPORTCORE_")
                or _env("LANGFUSE_BASE_URL", "AGENTPORTCORE_")
                or DEFAULT_BASE_URL,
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


def run_attributes_context(
    *,
    run_id: str,
    user_id: str | None = None,
    session_id: str | None = None,
    tags: Sequence[str] | None = None,
    trace_name: str | None = None,
    metadata: Mapping[str, Any] | None = None,
):
    """建立 Langfuse trace 级属性传播上下文（v5 SDK 官方 ``propagate_attributes``）。

    在 ``with`` 块内创建的所有 observation（含 LangChain CallbackHandler 产生的）
    自动继承 user_id / session_id / tags / trace_name / metadata，使 Langfuse UI 的
    Sessions / Users / Topics / Tracing 栏目可按这些维度检索与聚合。

    依据：Langfuse Python SDK v5 observations-first 数据模型 —— trace 级属性必须
    通过 ``propagate_attributes`` 在根 span 创建前进入上下文；官方文档明确只有当前
    活动 span 及之后创建的 span 才会获得属性，``trace_context`` dict 仅透传
    trace_id / parent_span_id，传入其他 key 会被静默忽略。未配置 Langfuse 或 SDK
    缺失时返回空上下文（no-op），绝不阻断主流程。
    """
    if not langfuse_configured():
        return contextlib.nullcontext()
    try:
        from langfuse import propagate_attributes
    except ImportError:
        return contextlib.nullcontext()
    trace_meta: dict[str, Any] = {"run_id": run_id}
    if metadata:
        trace_meta.update({k: v for k, v in metadata.items() if v is not None})
    return propagate_attributes(
        user_id=user_id or None,
        session_id=session_id or None,
        tags=list(tags) if tags else None,
        trace_name=trace_name or None,
        metadata=trace_meta or None,
    )


def emit_run_trace(
    run_id: str,
    name: str,
    *,
    input: Any = None,
    output: Any = None,
    metadata: Mapping[str, Any] | None = None,
    tags: Sequence[str] | None = None,
    user_id: str | None = None,
    session_id: str | None = None,
) -> bool:
    """创建/更新一条 run trace（带 input/output/metadata/trace 级属性）。

    使用 ``start_as_current_observation`` 惰性建立 trace 上下文；调用方无需手动管理 span。
    trace_id 统一取 ``run_id_to_trace_id_hex(run_id)``（SDK v5 要求 32-hex，且与 OTel/Tempo
    链路一致），业务 run_id 写入 metadata.run_id 便于 UI 检索。

    user_id / session_id / tags 通过 ``propagate_attributes`` 写入 trace 级属性（v5
    observations-first 官方方式），接通 Langfuse UI 的 Sessions / Users / Topics 栏目，
    不再降级写入 metadata.tags。
    """
    c = get_client()
    if c is None:
        return False
    try:
        trace_metadata: dict[str, Any] = {"run_id": run_id}
        if metadata:
            trace_metadata.update({k: v for k, v in metadata.items() if v is not None})
        with run_attributes_context(
            run_id=run_id,
            user_id=user_id,
            session_id=session_id,
            tags=tags,
            trace_name=name,
            metadata=metadata,
        ):
            with c.start_as_current_observation(
                name=name,
                input=input,
                output=output,
                metadata=trace_metadata or None,
                trace_context={"trace_id": run_id_to_trace_id_hex(run_id)},
            ):
                pass
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("langfuse start_as_current_observation(%s) failed: %s", name, exc)
        return False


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
        "comment": getattr(item, "comment", None),
        "config_id": getattr(item, "config_id", None),
    }


def _clickhouse_config() -> tuple[str, str, str] | None:
    """返回 ClickHouse HTTP 连接 (base_url, user, password)；显式禁用时返回 None。

    用于兜底回填 v4.88 公共 API score 列表投影省略的字段，完全 best-effort：
    未配置或不可达时调用方拿到空结果即等价于关闭回填，不阻断主流程。
    """
    if os.environ.get("LANGFUSE_CLICKHOUSE_ENABLED", "").lower() in ("0", "false", "no", "off"):
        return None
    url = os.environ.get("LANGFUSE_CLICKHOUSE_URL") or "http://localhost:8123"
    user = os.environ.get("LANGFUSE_CLICKHOUSE_USER") or "langfuse"
    pwd = os.environ.get("LANGFUSE_CLICKHOUSE_PASSWORD") or "langfuse"
    return url.rstrip("/"), user, pwd


def _clickhouse_query(sql: str) -> list[dict[str, Any]]:
    """执行 ClickHouse HTTP 查询，返回 JSONEachRow 解析后的行；失败返回空列表。"""
    cfg = _clickhouse_config()
    if not cfg:
        return []
    import json
    import urllib.parse
    import urllib.request

    base_url, user, pwd = cfg
    full = (
        f"{base_url}/?query={urllib.parse.quote(sql)}"
        f"&user={urllib.parse.quote(user)}&password={urllib.parse.quote(pwd)}"
    )
    try:
        with urllib.request.urlopen(full, timeout=8) as resp:  # noqa: S310
            raw = resp.read().decode("utf-8")
        return [json.loads(line) for line in raw.splitlines() if line.strip()]
    except Exception as exc:  # noqa: BLE001
        logger.debug("clickhouse enrichment query failed: %s", exc)
        return []


def _enrich_scores_from_clickhouse(scores: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """回填 v4.88 公共 score 列表省略的 comment/config_id/queue_id/author_user_id。

    仅当 SDK 已返回值为 None 时才用 ClickHouse 值覆盖，避免覆盖已有数据；
    不配置/不可达时原样返回，保证 best-effort 降级契约。
    """
    if not scores:
        return scores
    ids = [s.get("id") for s in scores]
    safe = [i for i in ids if isinstance(i, str) and re.fullmatch(r"[A-Za-z0-9_-]{6,64}", i)]
    if not safe:
        return scores
    in_clause = ",".join(f"'{i}'" for i in safe)
    sql = (
        "SELECT id, comment, config_id, queue_id, author_user_id "
        f"FROM default.scores WHERE id IN ({in_clause}) FORMAT JSONEachRow"
    )
    rows = _clickhouse_query(sql)
    if not rows:
        return scores
    by_id = {r.get("id"): r for r in rows}
    for s in scores:
        row = by_id.get(s.get("id"))
        if not row:
            continue
        for key in ("comment", "config_id", "queue_id", "author_user_id"):
            if s.get(key) is None and row.get(key) not in (None, ""):
                s[key] = row.get(key)
    return scores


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
    enrich: bool = False,
) -> list[dict[str, Any]]:
    """从 Langfuse 拉取分数列表（best-effort，失败返回空列表）。

    ``enrich=True`` 时用 ClickHouse 兜底回填 v4.88 公共列表投影省略的
    comment/config_id/queue_id/author_user_id 字段（仅 HITL 回收路径需要）。
    """
    c = get_client()
    if c is None:
        return []
    try:
        dt = data_type
        if data_type is not None:
            try:
                from langfuse.api.commons.types.score_data_type import ScoreDataType

                dt = _enum_value(ScoreDataType, data_type, data_type)
            except Exception as exc:  # noqa: BLE001
                logger.debug("langfuse ScoreDataType resolve failed: %s", exc)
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
        out = [_score_to_dict(item) for item in getattr(resp, "data", []) or []]
        if enrich:
            out = _enrich_scores_from_clickhouse(out)
        return out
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
    except Exception as exc:  # noqa: BLE001
        logger.debug("enum resolve failed: %s", exc)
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


def find_annotation_queue_id(name: str) -> str | None:
    """按名称查找标注队列 id（遍历全部页，未找到/未配置返回 None）。"""
    c = get_client()
    if c is None:
        return None
    try:
        page = 1
        while True:
            resp = c.api.annotation_queues.list_queues(limit=100, page=page)
            batch = getattr(resp, "data", []) or []
            for q in batch:
                if getattr(q, "name", None) == name:
                    return getattr(q, "id", None)
            if len(batch) < 100:
                break
            page += 1
    except Exception as exc:  # noqa: BLE001
        logger.debug("langfuse list_queues failed: %s", exc)
    return None


def get_annotation_queue(queue_id: str) -> dict[str, Any] | None:
    """获取标注队列详情（含绑定的 score config id 列表），未配置/失败返回 None。"""
    c = get_client()
    if c is None:
        return None
    try:
        q = c.api.annotation_queues.get_queue(queue_id=queue_id)
        return {
            "id": getattr(q, "id", None),
            "name": getattr(q, "name", None),
            "description": getattr(q, "description", None),
            "score_config_ids": list(getattr(q, "score_config_ids", []) or []),
            "created_at": getattr(q, "created_at", None),
            "updated_at": getattr(q, "updated_at", None),
        }
    except Exception as exc:  # noqa: BLE001
        logger.debug("langfuse get_annotation_queue(%s) failed: %s", queue_id, exc)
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
    existing = find_annotation_queue_id(name)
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
        q = c.api.annotation_queues.create_queue(name=name, score_config_ids=config_ids, description=description)
        return getattr(q, "id", None)
    except Exception as exc:  # noqa: BLE001
        logger.warning("langfuse create_annotation_queue(%s) failed: %s", name, exc)
        return None


def normalize_trace_object_id(object_id: str) -> str:
    """把业务 run_id / 业务 trace_id 归一为 Langfuse 32-hex trace id。

    已是 32-hex 时原样返回（幂等），与 ``emit_run_score`` / ``emit_run_trace``
    共用 ``run_id_to_trace_id_hex`` 同一映射，确保队列 ``object_id`` 与 trace/score
    存储键一致，避免 UI 点击队列项时报 ``Trace not found``。
    """
    return object_id if _HEX32_RE.match(object_id) else run_id_to_trace_id_hex(object_id)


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
        if ot == AnnotationQueueObjectType.TRACE:
            object_id = normalize_trace_object_id(object_id)
        c.api.annotation_queues.create_queue_item(queue_id=queue_id, object_id=object_id, object_type=ot)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("langfuse enqueue_annotation(%s) failed: %s", object_id, exc)
        return False


def find_dataset_id(name: str) -> str | None:
    """按名称查找 Langfuse 托管数据集，返回 dataset id；不存在返回 None。"""
    c = get_client()
    if c is None:
        return None
    try:
        ds = c.api.datasets.get(dataset_name=name)
        return getattr(ds, "id", None)
    except Exception as exc:  # noqa: BLE001
        logger.debug("langfuse get dataset(%s) not found: %s", name, exc)
        return None


def ensure_dataset(
    name: str,
    *,
    description: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> str | None:
    """确保 Langfuse 托管数据集存在（按 name 幂等），返回 dataset id。

    已存在同名数据集直接复用（官方优先，避免重复创建）。把 ``eval/datasets``
    下的本地 jsonl 注册到 Langfuse Datasets 栏目，使 experiment 可关联版本化数据集。
    """
    existing = find_dataset_id(name)
    if existing:
        return existing
    c = get_client()
    if c is None:
        return None
    try:
        ds = c.api.datasets.create(name=name, description=description, metadata=metadata or {})
        return getattr(ds, "id", None)
    except Exception as exc:  # noqa: BLE001
        logger.warning("langfuse create dataset(%s) failed: %s", name, exc)
        return None


def upsert_dataset_item(
    dataset_name: str,
    *,
    item_id: str,
    input: Any,
    expected_output: Any = None,
    metadata: dict[str, Any] | None = None,
    source_trace_id: str | None = None,
) -> bool:
    """幂等写入一条 dataset item（SDK 按 id upsert，重入安全）。"""
    c = get_client()
    if c is None:
        return False
    try:
        c.api.dataset_items.create(
            dataset_name=dataset_name,
            input=input,
            expected_output=expected_output,
            metadata=metadata,
            source_trace_id=source_trace_id,
            id=item_id,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("langfuse upsert dataset_item(%s/%s) failed: %s", dataset_name, item_id, exc)
        return False


def list_dataset_items(dataset_name: str, *, limit: int = 100) -> list[dict[str, Any]]:
    """列出数据集当前活跃 item（自动翻页），仅返回当前有效版本。

    用于同步前的内容哈希比对，避免未变更样本被重复 create 产生冗余历史版本。
    Langfuse 服务端强制 ``limit <= 100``，这里自动夹紧。
    """
    c = get_client()
    if c is None:
        return []
    limit = min(limit, 100)
    out: list[dict[str, Any]] = []
    page = 1
    try:
        while page <= 1000:
            resp = c.api.dataset_items.list(dataset_name=dataset_name, limit=limit, page=page)
            data = getattr(resp, "data", []) or []
            for it in data:
                out.append(
                    {
                        "id": getattr(it, "id", None),
                        "input": getattr(it, "input", None),
                        "expected_output": getattr(it, "expected_output", None),
                        "metadata": getattr(it, "metadata", None) or {},
                    }
                )
            if len(data) < limit:
                break
            page += 1
    except Exception as exc:  # noqa: BLE001
        logger.warning("langfuse list dataset_items(%s) failed: %s", dataset_name, exc)
    return out


def delete_dataset_item(item_id: str) -> bool:
    """删除一条 dataset item（按 id，幂等：不存在视为成功）。"""
    c = get_client()
    if c is None:
        return False
    try:
        c.api.dataset_items.delete(item_id)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("langfuse delete dataset_item(%s) failed: %s", item_id, exc)
        return False


def list_annotation_items(queue_id: str, *, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    """列出队列中的全部标注条目（PENDING / COMPLETED，自动翻页）。"""
    c = get_client()
    if c is None:
        return []
    try:
        from langfuse.api.annotation_queues.types.annotation_queue_status import (
            AnnotationQueueStatus,
        )

        st = _enum_value(AnnotationQueueStatus, status, None) if status else None
        out: list[dict[str, Any]] = []
        page = 1
        while True:
            resp = c.api.annotation_queues.list_queue_items(queue_id=queue_id, status=st, limit=limit, page=page)
            batch = getattr(resp, "data", []) or []
            for it in batch:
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
            if len(batch) < limit:
                break
            page += 1
        return out
    except Exception as exc:  # noqa: BLE001
        logger.debug("langfuse list_annotation_items(%s) failed: %s", queue_id, exc)
        return []


def fetch_completed_annotations(queue_id: str, *, limit: int = 500) -> list[dict[str, Any]]:
    """回收某队列已完成人工标注产生的分数（= 拉取带 queue_id 的分数）。

    启用 enrich 以便通过 ClickHouse 取回 v4.88 公共列表省略的 comment/config_id。
    """
    return fetch_scores(queue_id=queue_id, limit=limit, enrich=True)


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

    since = _dt.datetime.now(_dt.UTC) - _dt.timedelta(hours=window_hours)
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


# ── Skills（Langfuse v4.88 UI Skills 栏目，版本化文件包资源） ────────────────


def list_skill_names(*, limit: int = 100) -> list[str]:
    """返回 Langfuse 已注册的 skill 名称列表（幂等判断用），未配置/失败返回空。

    对应 SDK ``api.skills.list`` / 公共 API ``GET /api/public/skills``。
    """
    c = get_client()
    if c is None:
        return []
    try:
        names: list[str] = []
        page = 1
        while True:
            resp = c.api.skills.list(limit=limit, page=page)
            batch = getattr(resp, "data", []) or []
            for s in batch:
                nm = getattr(s, "name", None)
                if nm:
                    names.append(nm)
            if len(batch) < limit:
                break
            page += 1
        return names
    except Exception as exc:  # noqa: BLE001
        logger.debug("langfuse list_skills failed: %s", exc)
        return []


def create_skill_version(files: list[dict[str, str]], *, commit_message: str | None = None) -> bool:
    """创建一个 skill 版本（文件包），skill 名取自 ``SKILL.md`` 的 frontmatter ``name``。

    背景（有依据）：Langfuse v4.88 UI 的 Skills 栏目读 Postgres
    ``skills/skill_files/skill_blobs`` 三张表，数据只能通过版本化文件包注册产生；
    SDK v5 提供 ``api.skills.create_version``（公共 API ``POST /api/public/skills``，
    ``files`` 为 ``[{path, content}]`` 数组，skill 名由主文件 frontmatter 决定）。
    成功返回 True，未配置/失败返回 False。
    """
    c = get_client()
    if c is None:
        return False
    try:
        c.api.skills.create_version(files=files, commit_message=commit_message)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("langfuse create_skill_version failed: %s", exc)
        return False