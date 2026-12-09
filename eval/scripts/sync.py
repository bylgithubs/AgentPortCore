#!/usr/bin/env python3
"""把本地 Git 权威源单向同步到 Langfuse v4（Prompt Management + Skills + Evaluators）。

覆盖四类资产，全部以 Git 为唯一权威源，平台仅做版本化与在线复用，绝不反向覆盖本地：

  * judge prompt  —— ``evaluation/src/.../scorers/llm_judge.py`` 的模板 + 维度 rubric
  * agent prompt  —— ``engine/src/.../agents/prompt_registry.py`` 的 9 个人设 system prompt
  * skill         —— ``engine/src/.../agents/skills/**/skill.yaml``（运行时与本脚本共用同一解析器）
  * evaluator     —— ``eval/executor/*_source.py``（L1/L2 code evaluator，供在线评估规则复用，
                      线上线下同口径：与离线门禁共享同一核心函数）

幂等规则：内容 SHA256 不变则跳过，变了则升级版本。
  * prompt：同名 POST 自动 increment version，hex hash 比对 ``prompt`` 文本。
  * skill：base64 hash 比对平台 ``files[].sha256Hash``（Skills API hash 为 base64 编码）。
  * evaluator（v4.88 stable API）：POST 同名总是新建 evaluator（不自动升版），故按 name 匹配后
    用 PATCH ``/api/public/v2/evaluators/{id}`` 完整替换 sourceCode 以升版本，避免产生重复 evaluator；
    hex hash 比对平台回显的 ``sourceCode`` 原文。

命令：
  push        幂等同步全部 prompt + skill + evaluator 到平台
  list        列出平台现有 prompt / skill / evaluator 及最新版本 / hash
  diff        比对本地与平台 hash 差异，CI 可据此校验（退出码 1 = 有差异）
  均支持 --only {prompts,skills,evaluators,all}（默认 all）

零外部依赖，仅用标准库 + 已安装的 evaluation/engine 包；任何异常不影响门禁。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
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
ENGINE_SRC = PROJECT_ROOT / "engine" / "src"
if str(ENGINE_SRC) not in sys.path:
    sys.path.insert(0, str(ENGINE_SRC))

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
from agentportcore.engine.agents.prompt_registry import AGENT_PROMPTS
from agentportcore.engine.agents.skills.base import load_manifest_from_yaml

STATE_FILE = PROJECT_ROOT / "eval" / "reports" / "sync-state.json"
LEGACY_STATE_FILE = PROJECT_ROOT / "eval" / "reports" / "prompt-sync-state.json"
JUDGE_SOURCE = "evaluation/src/agentportcore/evaluation/scorers/llm_judge.py"
AGENT_SOURCE = "engine/src/agentportcore/engine/agents/prompt_registry.py"
SKILLS_DIR = ENGINE_SRC / "agentportcore" / "engine" / "agents" / "skills"
SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
EXECUTOR_DIR = PROJECT_ROOT / "eval" / "executor"
# (平台注册名, 本地源文件, 描述, 标签)；平台 name 非唯一标识，匹配后用 PATCH 升版避免重复
EVALUATOR_SOURCES = [
    (
        "l1-deterministic-gate",
        EXECUTOR_DIR / "l1_evaluator_source.py",
        "L1 确定性硬门禁：JSON 可解析 / 必含字段 / 黑名单（与本地离线门禁同口径）",
        ["l1", "gate", "source:git"],
    ),
    (
        "l2-judge",
        EXECUTOR_DIR / "l2_judge_evaluator_source.py",
        "L2 LLM-Judge 数值分（0~1）；与本地 score_l2_sample 同口径复算",
        ["l2", "judge", "source:git"],
    ),
    (
        "l2-decision",
        EXECUTOR_DIR / "l2_decision_evaluator_source.py",
        "L2 决策分类（PASS/FAIL，CATEGORICAL）；decision-model evaluator 同口径落库",
        ["l2", "decision", "source:git"],
    ),
]


def _git_commit() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=str(PROJECT_ROOT), stderr=subprocess.DEVNULL
        )
        return out.decode().strip()
    except Exception:
        return "unknown"


def _content_hash_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _content_hash_b64(text: str) -> str:
    return base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


def _build_judge_text(slug: str, rubric: str) -> str:
    template = JUDGE_PROMPT.replace("{expected}", "{{expected}}").replace("{output}", "{{output}}")
    return template.format(slug=slug, rubric=rubric)


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug


def _load_state() -> dict[str, Any]:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    if LEGACY_STATE_FILE.exists():
        try:
            legacy = json.loads(LEGACY_STATE_FILE.read_text(encoding="utf-8"))
            return {"prompts": legacy.get("prompts", {})}
        except Exception:
            return {}
    return {}


def _save_state(state: dict[str, Any]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


class LangfuseClient:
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

    # ---- prompts ----
    def list_prompts(self) -> list[dict[str, Any]]:
        if self.disabled:
            return []
        code, data = self._req("GET", "/api/public/v2/prompts?limit=100")
        if code != 200:
            return []
        return data.get("data", []) if isinstance(data, dict) else []

    def get_prompt_version(self, name: str, version: int) -> dict[str, Any] | None:
        if self.disabled:
            return None
        code, data = self._req("GET", f"/api/public/v2/prompts/{name}?version={version}")
        return data if code == 200 else None

    def create_prompt(self, name: str, prompt: str, tags: list[str], config: dict[str, Any]) -> dict[str, Any] | None:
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

    # ---- skills ----
    def list_skills(self) -> list[dict[str, Any]]:
        if self.disabled:
            return []
        code, data = self._req("GET", "/api/public/skills?limit=100")
        if code != 200:
            return []
        return data.get("data", []) if isinstance(data, dict) else []

    def get_skill(self, name: str, version: int) -> dict[str, Any] | None:
        if self.disabled:
            return None
        code, data = self._req("GET", f"/api/public/skills/{name}?version={version}")
        return data if code == 200 else None

    def create_skill(self, content: str, commit_message: str) -> dict[str, Any] | None:
        if self.disabled:
            return None
        body = {"files": [{"path": "SKILL.md", "content": content}], "commitMessage": commit_message}
        code, data = self._req("POST", "/api/public/skills", body)
        return data if code in (200, 201) else None

    # ---- evaluators (v4.88 stable API) ----
    def list_evaluators(self) -> list[dict[str, Any]]:
        if self.disabled:
            return []
        code, data = self._req("GET", "/api/public/v2/evaluators?limit=100")
        if code != 200:
            return []
        return data.get("data", []) if isinstance(data, dict) else []

    def create_evaluator(self, name: str, source_code: str, description: str) -> dict[str, Any] | None:
        if self.disabled:
            return None
        body = {
            "name": name,
            "type": "code",
            "sourceCode": source_code,
            "sourceCodeLanguage": "PYTHON",
            "description": description,
        }
        code, data = self._req("POST", "/api/public/v2/evaluators", body)
        return data if code in (200, 201) else None

    def update_evaluator(self, evaluator_id: str, source_code: str, description: str) -> dict[str, Any] | None:
        if self.disabled:
            return None
        # PATCH 完整替换 sourceCode 以升版本（POST 同名不会升版，会新建重复 evaluator）
        body = {
            "type": "code",
            "sourceCode": source_code,
            "sourceCodeLanguage": "PYTHON",
            "description": description,
        }
        code, data = self._req("PATCH", f"/api/public/v2/evaluators/{evaluator_id}", body)
        return data if code in (200, 201) else None


def local_evaluators() -> list[dict[str, Any]]:
    commit = _git_commit()
    out: list[dict[str, Any]] = []
    for name, path, description, tags in EVALUATOR_SOURCES:
        if not path.exists():
            print(f"[warn] evaluator 源文件不存在，跳过: {path}")
            continue
        source_code = path.read_text(encoding="utf-8")
        rel = path.relative_to(PROJECT_ROOT).as_posix()
        out.append(
            {
                "name": name,
                "kind": "evaluator",
                "source_code": source_code,
                "content_hash": _content_hash_hex(source_code),
                "description": description,
                "tags": tags,
                "source_file": rel,
                "git_commit": commit,
            }
        )
    return out


def platform_evaluator_latest(lf: LangfuseClient, name: str) -> tuple[str | None, int | None, str | None]:
    """返回 (evaluator_id, 最新版本号, 平台 sourceCode 的 hex hash)；未注册则全 None。

    平台 name 非唯一标识，若存在同名多条，取 version 最大者。
    """
    matches = [m for m in lf.list_evaluators() if m.get("name") == name]
    if not matches:
        return None, None, None
    latest = max(matches, key=lambda m: int(m.get("version") or 0))
    eid = latest.get("id")
    version = int(latest["version"]) if latest.get("version") else None
    plat_source = latest.get("sourceCode")
    plat_hash = _content_hash_hex(str(plat_source)) if plat_source is not None else None
    return eid, version, plat_hash


def local_prompts() -> list[dict[str, Any]]:
    commit = _git_commit()
    out: list[dict[str, Any]] = []
    for slug in LLM_JUDGE_DIMENSIONS:
        rubric = DIMENSION_RUBRICS.get(slug, slug)
        text = _build_judge_text(slug, rubric)
        h = _content_hash_hex(text)
        out.append(
            {
                "name": f"judge-{slug}",
                "kind": "prompt",
                "prompt": text,
                "content_hash": h,
                "tags": ["judge", f"dimension:{slug}", "source:git"],
                "config": {
                    "git_commit": commit,
                    "content_hash": h,
                    "source_file": JUDGE_SOURCE,
                    "slug": slug,
                },
            }
        )
    for spec in AGENT_PROMPTS:
        h = _content_hash_hex(spec.text)
        out.append(
            {
                "name": spec.key,
                "kind": "prompt",
                "prompt": spec.text,
                "content_hash": h,
                "tags": list(spec.tags),
                "config": {
                    "git_commit": commit,
                    "content_hash": h,
                    "source_file": AGENT_SOURCE,
                    "key": spec.key,
                },
            }
        )
    return out


def platform_prompt_latest(lf: LangfuseClient, name: str) -> tuple[int | None, str | None]:
    for meta in lf.list_prompts():
        if meta.get("name") != name:
            continue
        versions = meta.get("versions") or []
        if not versions:
            return None, None
        latest = max(int(v) for v in versions)
        detail = lf.get_prompt_version(name, latest)
        if not detail:
            return latest, None
        return latest, _content_hash_hex(str(detail.get("prompt", "")))
    return None, None


def _render_skill_markdown(manifest: Any) -> str:
    caps = sorted({c for c in (manifest.capabilities or []) if c})
    tags = ["source:git", *caps]
    lines = ["---", f"name: {_slugify(manifest.name)}", f"description: {manifest.description}", "tags:"]
    lines.extend(f"  - {t}" for t in tags)
    lines.append("---")
    lines.append("")
    lines.append(f"# {manifest.name}")
    lines.append("")
    lines.append(manifest.description or "")
    if caps:
        lines.append("")
        lines.append("## Capabilities")
        lines.extend(f"- {c}" for c in caps)
    lines.append("")
    lines.append("## Metadata")
    lines.append(f"- skill_id: {manifest.skill_id}")
    lines.append(f"- version: {manifest.version}")
    lines.append(f"- install_mode: {manifest.install_mode}")
    if manifest.entry_point:
        lines.append(f"- entry_point: {manifest.entry_point}")
    lines.append("")
    return "\n".join(lines)


def local_skills() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not SKILLS_DIR.exists():
        return out
    for manifest_file in sorted(SKILLS_DIR.rglob("skill.yaml")):
        try:
            manifest = load_manifest_from_yaml(manifest_file.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[warn] 解析 skill 清单失败 {manifest_file}: {exc}")
            continue
        slug = _slugify(manifest.name)
        if not SKILL_NAME_RE.match(slug):
            print(f"[warn] skill name 无法生成合法 slug，跳过: {manifest_file} (name={manifest.name!r})")
            continue
        content = _render_skill_markdown(manifest)
        rel = manifest_file.relative_to(PROJECT_ROOT).as_posix()
        out.append(
            {
                "name": slug,
                "kind": "skill",
                "content": content,
                "content_hash": _content_hash_b64(content),
                "source_file": rel,
                "manifest_name": manifest.name,
            }
        )
    return out


def platform_skill_latest(lf: LangfuseClient, name: str) -> tuple[int | None, str | None]:
    for meta in lf.list_skills():
        if meta.get("name") != name:
            continue
        latest = meta.get("latestVersion")
        if not latest:
            return None, None
        latest = int(latest)
        detail = lf.get_skill(name, latest)
        if not detail:
            return latest, None
        files = detail.get("files") or []
        plat_hash = files[0].get("sha256Hash") if files else None
        return latest, plat_hash
    return None, None


def cmd_push(args: argparse.Namespace) -> int:
    lf = LangfuseClient()
    if lf.disabled:
        print("[skip] LANGFUSE_BASE_URL / keys 未配置，跳过同步")
        return 0
    only = args.only
    state = _load_state()
    state.setdefault("prompts", {})
    state.setdefault("skills", {})
    state.setdefault("evaluators", {})
    state["git_commit"] = _git_commit()
    state["synced_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    changed = 0
    total = 0

    if only in ("prompts", "all"):
        print("== prompts (judge + agent) ==")
        for p in local_prompts():
            total += 1
            plat_version, plat_hash = platform_prompt_latest(lf, p["name"])
            if plat_hash == p["content_hash"]:
                state["prompts"][p["name"]] = {
                    "version": plat_version,
                    "content_hash": p["content_hash"],
                    "action": "skipped",
                    "synced_at": state["synced_at"],
                }
                print(f"[skip] {p['name']} v{plat_version} hash 未变")
                continue
            created = lf.create_prompt(p["name"], p["prompt"], p["tags"], p["config"])
            new_version = created.get("version") if created else None
            state["prompts"][p["name"]] = {
                "version": new_version,
                "content_hash": p["content_hash"],
                "action": "created",
                "synced_at": state["synced_at"],
            }
            changed += 1
            print(f"[push] {p['name']} -> v{new_version} (hash {p['content_hash'][:10]})")

    if only in ("skills", "all"):
        print("== skills ==")
        skills = local_skills()
        if not skills:
            print("(本地无 skill.yaml，跳过 skill 同步)")
        for s in skills:
            total += 1
            plat_version, plat_hash = platform_skill_latest(lf, s["name"])
            if plat_hash == s["content_hash"]:
                state["skills"][s["name"]] = {
                    "version": plat_version,
                    "content_hash": s["content_hash"],
                    "action": "skipped",
                    "synced_at": state["synced_at"],
                }
                print(f"[skip] skill {s['name']} v{plat_version} hash 未变")
                continue
            commit_msg = f"sync from git ({state['git_commit']})"
            created = lf.create_skill(s["content"], commit_msg)
            new_version = created.get("version") if created else None
            state["skills"][s["name"]] = {
                "version": new_version,
                "content_hash": s["content_hash"],
                "action": "created",
                "source_file": s["source_file"],
                "synced_at": state["synced_at"],
            }
            changed += 1
            print(f"[push] skill {s['name']} -> v{new_version} (source {s['source_file']})")

    if only in ("evaluators", "all"):
        print("== evaluators (l1/l2 code evaluator, v4.88 stable API) ==")
        evaluators = local_evaluators()
        if not evaluators:
            print("(本地无 evaluator 源文件，跳过 evaluator 同步)")
        for e in evaluators:
            total += 1
            eid, plat_version, plat_hash = platform_evaluator_latest(lf, e["name"])
            if plat_hash == e["content_hash"]:
                state["evaluators"][e["name"]] = {
                    "id": eid,
                    "version": plat_version,
                    "content_hash": e["content_hash"],
                    "action": "skipped",
                    "source_file": e["source_file"],
                    "synced_at": state["synced_at"],
                }
                print(f"[skip] evaluator {e['name']} v{plat_version} hash 未变")
                continue
            if eid:
                updated = lf.update_evaluator(eid, e["source_code"], e["description"])
                new_version = updated.get("version") if updated else None
                action = "updated"
            else:
                created = lf.create_evaluator(e["name"], e["source_code"], e["description"])
                eid = created.get("id") if created else None
                new_version = created.get("version") if created else None
                action = "created"
            state["evaluators"][e["name"]] = {
                "id": eid,
                "version": new_version,
                "content_hash": e["content_hash"],
                "action": action,
                "source_file": e["source_file"],
                "synced_at": state["synced_at"],
            }
            changed += 1
            print(f"[{action}] evaluator {e['name']} -> v{new_version} (source {e['source_file']})")

    _save_state(state)
    print(f"done: {changed} changed, {total - changed} unchanged (total {total})")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    lf = LangfuseClient()
    if lf.disabled:
        print("[skip] LANGFUSE_BASE_URL / keys 未配置")
        return 0
    only = args.only
    if only in ("prompts", "all"):
        print("== prompts ==")
        for meta in lf.list_prompts():
            name = meta.get("name")
            versions = meta.get("versions") or []
            latest = max(int(v) for v in versions) if versions else None
            detail = lf.get_prompt_version(name, latest) if latest else None
            ph = _content_hash_hex(str(detail.get("prompt", ""))) if detail else None
            print(f"  {name}: versions={versions} latest={latest} hash={ph[:10] if ph else '?'} tags={meta.get('tags')}")
    if only in ("skills", "all"):
        print("== skills ==")
        for meta in lf.list_skills():
            name = meta.get("name")
            latest = meta.get("latestVersion")
            detail = lf.get_skill(name, int(latest)) if latest else None
            files = (detail or {}).get("files") or []
            fh = files[0].get("sha256Hash") if files else None
            print(f"  {name}: latestVersion={latest} hash={fh[:10] if fh else '?'} desc={(detail or {}).get('description')}")
    if only in ("evaluators", "all"):
        print("== evaluators ==")
        for meta in lf.list_evaluators():
            name = meta.get("name")
            version = meta.get("version")
            src = meta.get("sourceCode")
            eh = _content_hash_hex(str(src))[:10] if src is not None else "?"
            print(f"  {name}: id={meta.get('id')} v={version} type={meta.get('type')} hash={eh} status={meta.get('status')}")
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    lf = LangfuseClient()
    if lf.disabled:
        print("[skip] LANGFUSE_BASE_URL / keys 未配置，无法 diff")
        return 0
    only = args.only
    diffs = 0

    if only in ("prompts", "all"):
        local = {p["name"]: p["content_hash"] for p in local_prompts()}
        print("== prompts ==")
        for name, local_hash in local.items():
            _, plat_hash = platform_prompt_latest(lf, name)
            status = "OK" if plat_hash == local_hash else "DIFF"
            if plat_hash != local_hash:
                diffs += 1
            print(f"  {name}: local={local_hash[:10]} platform={(plat_hash or 'absent')[:10]} [{status}]")

    if only in ("skills", "all"):
        local = {s["name"]: s["content_hash"] for s in local_skills()}
        plat_names = {m.get("name") for m in lf.list_skills()}
        print("== skills ==")
        for name, local_hash in local.items():
            _, plat_hash = platform_skill_latest(lf, name)
            status = "OK" if plat_hash == local_hash else "DIFF"
            if plat_hash != local_hash:
                diffs += 1
            print(f"  {name}: local={local_hash[:10]} platform={(plat_hash or 'absent')[:10]} [{status}]")
        for orphan in sorted(plat_names - set(local)):
            print(f"  {orphan}: platform-only (本地无对应 skill.yaml，不自动删除)")

    if only in ("evaluators", "all"):
        local = {e["name"]: e["content_hash"] for e in local_evaluators()}
        plat_names = {m.get("name") for m in lf.list_evaluators()}
        print("== evaluators ==")
        for name, local_hash in local.items():
            _, _, plat_hash = platform_evaluator_latest(lf, name)
            status = "OK" if plat_hash == local_hash else "DIFF"
            if plat_hash != local_hash:
                diffs += 1
            print(f"  {name}: local={local_hash[:10]} platform={(plat_hash or 'absent')[:10]} [{status}]")
        for orphan in sorted(plat_names - set(local)):
            print(f"  {orphan}: platform-only (本地无对应 source，不自动删除)")

    if diffs:
        print(f"{diffs} 项与平台不一致，运行 `sync.py push` 同步")
        return 1
    print("all in sync")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="同步本地 prompt + skill + evaluator 到 Langfuse（Git 单向权威源）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for cmd in ("push", "list", "diff"):
        p = sub.add_parser(cmd)
        p.add_argument("--only", choices=["prompts", "skills", "evaluators", "all"], default="all")
    args = parser.parse_args()
    return {"push": cmd_push, "list": cmd_list, "diff": cmd_diff}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())