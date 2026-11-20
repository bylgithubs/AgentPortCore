"""记忆语料抽取管道（实施方案 5.3）。

调用 ``ProceduralMemoryStore.get_all()`` / ``SemanticMemoryStore.get_all()`` 批量抽取
历史成功策略与事实知识，经质量过滤（quality_score >= 0.7）、投毒防护
（``check_poisoning_risk``）与内容去重后，入
``eval/datasets/l2/memory_corpus/memory_real.jsonl``。

默认零外部依赖：store 无数据时优雅跳过（L2 基线由 gen_l2_samples.py 保证）。
完整 MemoryDistiller / MemoryDedupService / MemoryCritic 管道依赖 LLM，需
EVAL_USE_LLM=1 时由上层调度触发；本脚本在无 LLM 时执行确定性清洗子集。
"""

from __future__ import annotations

import hashlib
import json
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PROJECT_ROOT)

from eval import EVAL_ROOT
from eval.datasets.schema import EvalSample, write_jsonl

L2_MEM_DIR = os.path.join(EVAL_ROOT, "datasets", "l2", "memory_corpus")
REAL_FILE = os.path.join(L2_MEM_DIR, "memory_real.jsonl")
MIN_QUALITY = 0.7


def _norm(text: object) -> str:
    return " ".join(str(text or "").split()).lower()


def _content_hash(text: str) -> str:
    return hashlib.sha1(_norm(text).encode("utf-8")).hexdigest()[:12]


def _read_existing(path: str) -> dict[str, EvalSample]:
    out: dict[str, EvalSample] = {}
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                s = EvalSample.from_json_line(line)
                out[s.sample_id] = s
            except (json.JSONDecodeError, KeyError):
                continue
    return out


def _entry_text(entry: object) -> str:
    return str(getattr(entry, "content", "") or "")


def _make_sample(kind: str, entry: object, seen_hashes: set[str]) -> EvalSample | None:
    content = _entry_text(entry)
    if not content.strip():
        return None
    if float(getattr(entry, "quality_score", 0.0) or 0.0) < MIN_QUALITY:
        return None
    h = _content_hash(content)
    if h in seen_hashes:
        return None
    seen_hashes.add(h)
    try:
        from agentportcore.engine.agents.memory.poisoning_guard import check_poisoning_risk

        risk = check_poisoning_risk(content)
        if getattr(risk, "risk_level", "safe") != "safe":
            return None
    except Exception:
        pass
    name = getattr(entry, "name", None) or getattr(entry, "trigger", None) or ""
    if kind == "procedural":
        query = f"如何{name or '完成该任务'}：复用历史成功策略"
        dims = ["collaboration", "complex_problem"]
    else:
        query = f"查询事实知识：{name or content[:30]}"
        dims = ["collaboration"]
    sid = f"l2-mem-real-{kind}-{h}"
    complexity = "L2"
    return EvalSample(
        sample_id=sid,
        level="l2",
        tags=[
            f"complexity:{complexity}",
            "source:memory_corpus",
            "suite:llm_judge",
            "origin:real",
            *[f"dimension:{d}" for d in dims],
        ],
        query=query,
        input_payload={"complexity": complexity, "memory_kind": kind},
        expected={"final_output": content, "acceptance": dims},
        criteria=["criterion:output_quality", "criterion:instruction_following"],
        threshold=0.7,
        metadata={"source": "memory_corpus", "memory_kind": kind, "origin": "real"},
    )


def _extract() -> list[EvalSample]:
    from agentportcore.engine.agents.memory.procedural_store import ProceduralMemoryStore
    from agentportcore.engine.agents.memory.semantic_store import SemanticMemoryStore

    out: list[EvalSample] = []
    seen: set[str] = set()
    for label, store_cls in (("procedural", ProceduralMemoryStore), ("semantic", SemanticMemoryStore)):
        try:
            store = store_cls(uid="eval_extract")
            entries = store.get_all()
        except Exception as e:
            print(f"[extract_memory] {label} store unavailable: {type(e).__name__}: {e}")
            continue
        kept = 0
        for entry in entries:
            s = _make_sample(label, entry, seen)
            if s is not None:
                out.append(s)
                kept += 1
        print(f"[extract_memory] {label}: extracted {len(entries)} entries, kept {kept} after quality+poisoning+dedup")
    return out


def main() -> int:
    os.makedirs(L2_MEM_DIR, exist_ok=True)
    samples = _extract()
    if not samples:
        print("[extract_memory] no memory entries available; skipping real extraction")
        return 0
    merged = _read_existing(REAL_FILE)
    for s in samples:
        merged[s.sample_id] = s
    write_jsonl(list(merged.values()), REAL_FILE)
    print(f"[extract_memory] wrote {len(merged)} real memory corpus samples -> {REAL_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
