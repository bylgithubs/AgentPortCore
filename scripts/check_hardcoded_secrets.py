"""硬编码密钥检测脚本 (CI 安全扫描卡点).

检测源码中是否存在硬编码的密钥/密码/token，避免敏感信息泄露到代码仓库。

检测规则:
  - 形如 `key = "sk-..."` 的字符串字面量赋值（API key 模式）
  - 形如 `password = "..."` / `secret = "..."` / `token = "..."` 的非空赋值
  - AWS Access Key ID 模式 (AKIA...)
  - 私钥块 (-----BEGIN ... PRIVATE KEY-----)

排除:
  - 测试文件 (tests/)
  - 示例配置 (.env.example, .env.production.example)
  - 已知占位值 (xxx, placeholder, example, your_, changeme, <...>)

用法:
  python scripts/check_hardcoded_secrets.py            # 扫描 engine/src + contracts/src
  python scripts/check_hardcoded_secrets.py --all      # 扫描整个仓库（排除 tests/ 和示例文件）
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SK_PATTERN = re.compile(r"sk-[A-Za-z0-9]{16,}")
AWS_KEY_PATTERN = re.compile(r"AKIA[0-9A-Z]{16}")
PRIVATE_KEY_PATTERN = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")

ASSIGN_SECRET_NAMES = (
    "password", "passwd", "pwd", "secret", "token", "api_key", "apikey",
    "access_key", "secret_key", "private_key", "auth_token", "bearer",
)

PLACEHOLDER_VALUES = {
    "xxx", "xxxx", "xxxxx", "placeholder", "example", "changeme",
    "your_password", "your_secret", "your_token", "your_api_key",
    "none", "null", "true", "false", "test", "dev", "local",
}

DEFAULT_SCAN_DIRS = ["engine/src", "contracts/src"]
EXCLUDE_DIRS = {"tests", "__pycache__", ".venv", "node_modules", ".git", "migrations"}
EXCLUDE_FILES = {".env.example", ".env.production.example", ".env.production.secrets.example"}


def _is_placeholder(value: str) -> bool:
    v = value.strip().strip("'\"").lower()
    if not v:
        return True
    if v in PLACEHOLDER_VALUES:
        return True
    if v.startswith("your_") or v.startswith("<") or v.endswith("_here"):
        return True
    if v.startswith("${") and v.endswith("}"):
        return True
    return False


def _scan_file(filepath: Path) -> list[str]:
    findings: list[str] = []
    try:
        text = filepath.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return findings

    lines = text.splitlines()
    for lineno, line in enumerate(lines, 1):
        stripped = line.strip()

        if SK_PATTERN.search(line):
            findings.append(f"{filepath}:{lineno}: API key pattern (sk-...)")

        if AWS_KEY_PATTERN.search(line):
            findings.append(f"{filepath}:{lineno}: AWS Access Key ID pattern")

        if PRIVATE_KEY_PATTERN.search(line):
            findings.append(f"{filepath}:{lineno}: Private key block")

        lower = stripped.lower()
        for name in ASSIGN_SECRET_NAMES:
            pattern = re.compile(
                rf"\b{re.escape(name)}\b\s*[:=]\s*['\"]([^'\"]+)['\"]",
                re.IGNORECASE,
            )
            match = pattern.search(stripped)
            if match:
                value = match.group(1)
                if not _is_placeholder(value):
                    if value.lower().replace("_", "") == name.lower().replace("_", ""):
                        continue
                    if any(skip in stripped for skip in (
                        "os.getenv", "os.environ", "getenv", "kwargs.get",
                        "req.get", "request.get", "config.get", "settings.",
                        ".get(", "environ[",
                    )):
                        continue
                    findings.append(
                        f"{filepath}:{lineno}: hardcoded {name}="
                    )
                break

    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description="Hardcoded secret scanner")
    parser.add_argument("--all", action="store_true", help="scan entire repo")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    scan_roots = [repo_root] if args.all else [repo_root / d for d in DEFAULT_SCAN_DIRS]

    all_findings: list[str] = []
    for root in scan_roots:
        if not root.exists():
            continue
        for filepath in root.rglob("*"):
            if not filepath.is_file():
                continue
            rel = filepath.relative_to(repo_root)
            parts = set(rel.parts)
            if parts & EXCLUDE_DIRS:
                continue
            if filepath.name in EXCLUDE_FILES:
                continue
            if filepath.suffix not in (".py", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".env"):
                continue
            all_findings.extend(_scan_file(filepath))

    if all_findings:
        print(f"FAIL: found {len(all_findings)} potential hardcoded secret(s):")
        for f in all_findings:
            print(f"  {f}")
        return 1

    print("PASS: no hardcoded secrets detected")
    return 0


if __name__ == "__main__":
    sys.exit(main())