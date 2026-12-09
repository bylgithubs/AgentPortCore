#!/usr/bin/env python3
"""把本地 judge prompt 源单向同步到 Langfuse v4 Prompt Management（版本化）。

权威源在 Git：``evaluation/src/agentportcore/evaluation/scorers/llm_judge.py``
的 ``JUDGE_PROMPT`` 模板 + ``DIMENSION_RUBRICS`` 维度 rubric。本脚本只做
Git → 平台的单向推送，平台绝不反向覆盖本地；内容 hash 不变则跳过，变了则
创建新版本（v2/prompts 同名 POST 自动 increment version），实现平台侧版本化。

用途：
  push   同步全部维度 judge prompt 到平台（幂等）
  list   列出平台现有 judge-* prompt 及最新版本 / hash
  diff   比对本地与平台 hash 差异，CI 可据此校验（退出码 1 = 有差异）

零外部依赖，仅用标准库 + 已安装的 evaluation 包；任何异常不影响门禁。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
EVAL_SRC = PROJECT_ROOT / "evaluation" / "src"
if str(EVAL_SRC) not in sys.path:
    sys.path.insert(0, str(EVAL_SRC))

try:
    from dotenv import load_dotenv

    load_dotenv(PROJECT_ROOT / ".env")
except Exception:
    pass

from agentportcore.evaluation.scorers.llm_judge import (
    DIMENSION_RUBRICS,
    JUDGE_PROMPT,
    LLM_JUDGE_DIMENSIONS,
)

STATE_FILE = PROJECT_ROOT / "eval" / "reports" / "prompt-sync-state.json"
PROMPT_PREFIX = "judge-"
SOURCE_FILE = "evaluation/src/agentportcore/evaluation/scorers/llm_judge.py"


def _git_commit() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=str(PROJECT_ROOT), stderr=subprocess.DEVNULL
        )
        return out.decode().strip()
    except Exception:
        return "unknown"


def _content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _build_prompt_text(slug: str, rubric: str) -> str:
    template = JUDGE_PROMPT.replace("{expected}", "{{expected}}").replace("{output}", "{{output}}")
    return template.format(slug=slug, rubric=rubric)


def _load_state() -> dict[str, Any]:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_state(state: dict[str, Any]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


class LangfusePrompts:
    def __init__(self) -> None:
        base = os.environ.get("LANGFUSE_BASE_URL", "").rstrip("/")
        pk = os.environ.get("LANGFUSE_PUBLIC_KEY", "")
        sk = os.environ.get("LANGFUSE_SECRET_KEY", "")
        self.base = base
        self.auth = base64.b64encode(f"{pk}:{sk}".encode()).decode() if pk and sk else ""
        self.disabled = not (base and self.auth)

    def _req(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            self.base + path,
            data=data,
            method=method,
            headers={"Authorization": f"Basic {self.auth}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.getcode(), json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode("utf-8"))
            except Exception:
                return exc.code, {"raw": exc.read(300).decode(errors="ignore")}

    def list_prompts(self, name_prefix: str) -> list[dict[str, Any]]:
        if self.disabled:
            return []
        code, data = self._req("GET", "/api/public/v2/prompts?limit=50")
        if code != 200:
            return []
        items = data.get("data", []) if isinstance(data, dict) else []
        return [it for it in items if str(it.get("name", "")).startswith(name_prefix)]

    def get_version(self, name: str, version: int) -> dict[str, Any] | None:
        if self.disabled:
            return None
        code, data = self._req("GET", f"/api/public/v2/prompts/{name}?version={version}")
        return data if code == 200 else None

    def create(self, name: str, prompt: str, tags: list[str], config: dict[str, Any]) -> dict[str, Any] | None:
        if self.disabled:
            return None
        body: dict[str, Any] = {
            "name": name,
            "prompt": prompt,
            "type": "text",
            "tags": tags,
            "labels": ["latest"],
            "config": config,
        }
        code, data = self._req("POST", "/api/public/v2/prompts", body)
        return data if code in (200, 201) else None


def local_prompts() -> list[dict[str, Any]]:
    commit = _git_commit()
    out: list[dict[str, Any]] = []
    for slug in LLM_JUDGE_DIMENSIONS:
        rubric = DIMENSION_RUBRICS.get(slug, slug)
        text = _build_prompt_text(slug, rubric)
        out.append(
            {
                "name": f"{PROMPT_PREFIX}{slug}",
                "slug": slug,
                "prompt": text,
                "content_hash": _content_hash(text),
                "tags": ["judge", f"dimension:{slug}", "source:git"],
                "config": {
                    "git_commit": commit,
                    "content_hash": _content_hash(text),
                    "source_file": SOURCE_FILE,
                    "slug": slug,
                },
            }
        )
    return out


def platform_latest(lf: LangfusePrompts, name: str) -> tuple[int | None, str | None]:
    """返回平台最新版本号与内容 hash；不存在则 (None, None)。"""
    for meta in lf.list_prompts(PROMPT_PREFIX):
        if meta.get("name") != name:
            continue
        versions = meta.get("versions") or []
        if not versions:
            return None, None
        latest = max(int(v) for v in versions)
        detail = lf.get_version(name, latest)
        if not detail:
            return latest, None
        return latest, _content_hash(str(detail.get("prompt", "")))
    return None, None


def cmd_push(args: argparse.Namespace) -> int:
    lf = LangfusePrompts()
    if lf.disabled:
        print("[skip] LANGFUSE_BASE_URL / keys 未配置，跳过 prompt 同步")
        return 0
    state = _load_state()
    state.setdefault("prompts", {})
    state["git_commit"] = _git_commit()
    state["synced_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    changed = 0
    for p in local_prompts():
        plat_version, plat_hash = platform_latest(lf, p["name"])
        if plat_hash == p["content_hash"]:
            state["prompts"][p["name"]] = {
                "version": plat_version,
                "content_hash": p["content_hash"],
                "action": "skipped",
                "synced_at": state["synced_at"],
            }
            print(f"[skip] {p['name']} v{plat_version} hash 未变")
            continue
        created = lf.create(p["name"], p["prompt"], p["tags"], p["config"])
        new_version = created.get("version") if created else None
        state["prompts"][p["name"]] = {
            "version": new_version,
            "content_hash": p["content_hash"],
            "action": "created",
            "synced_at": state["synced_at"],
        }
        changed += 1
        print(f"[push] {p['name']} -> v{new_version} (hash {p['content_hash'][:10]})")
    _save_state(state)
    print(f"done: {changed} changed, {len(local_prompts()) - changed} unchanged")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    lf = LangfusePrompts()
    if lf.disabled:
        print("[skip] LANGFUSE_BASE_URL / keys 未配置")
        return 0
    for meta in lf.list_prompts(PROMPT_PREFIX):
        name = meta.get("name")
        versions = meta.get("versions") or []
        latest = max(int(v) for v in versions) if versions else None
        detail = lf.get_version(name, latest) if latest else None
        ph = _content_hash(str(detail.get("prompt", ""))) if detail else None
        print(f"{name}: versions={versions} latest={latest} hash={ph[:10] if ph else '?'} tags={meta.get('tags')}")
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    lf = LangfusePrompts()
    if lf.disabled:
        print("[skip] LANGFUSE_BASE_URL / keys 未配置，无法 diff")
        return 0
    local = {p["name"]: p["content_hash"] for p in local_prompts()}
    diffs = 0
    for name, local_hash in local.items():
        _, plat_hash = platform_latest(lf, name)
        status = "OK" if plat_hash == local_hash else "DIFF"
        if plat_hash != local_hash:
            diffs += 1
        print(f"{name}: local={local_hash[:10]} platform={(plat_hash or 'absent')[:10]} [{status}]")
    if diffs:
        print(f"{diffs} prompt(s) 与平台不一致，运行 `sync_prompts.py push` 同步")
        return 1
    print("all prompts in sync")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="同步本地 judge prompt 到 Langfuse Prompt Management")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("push", help="幂等同步全部 judge prompt 到平台")
    sub.add_parser("list", help="列平台现有 judge-* prompt")
    sub.add_parser("diff", help="比对本地与平台 hash 差异（退出码 1=有差异）")
    args = parser.parse_args()
    return {"push": cmd_push, "list": cmd_list, "diff": cmd_diff}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
