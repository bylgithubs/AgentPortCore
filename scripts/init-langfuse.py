#!/usr/bin/env python3
"""Langfuse 自托管实例一键初始化（双模式共用）。

在基础设施 langfuse-web 已启动的前提下，程序化确保默认 organization / project /
project 级 API key 存在，并把 public/secret key 写回 .env，使 docker compose 一键部署
与 PyCharm 本地调试两种模式都能直接上报 trace。

设计要点：
- Langfuse v4 自托管社区版的 Instance Management API（/api/admin/...）被 plan 锁定（403），
  故走「管理员 session + 内部 tRPC」创建资源；project 级 apiKey 的 procedure 路径为
  projectApiKeys.create，tRPC 输入必须包装为 {"json": {...}}。
- v4.88 的 tRPC list/get 端点（organizations.list / projects.list 等）均 NOT_FOUND，
  无法经 HTTP 枚举已有资源，因此 org / project 的 id 通过查询 langfuse 库获得。
- 幂等：.env 中已有可校验通过的 project key 时直接复用，不重复创建。

用法：
    python3 scripts/init-langfuse.py
依赖：stdlib（urllib）+ docker（用于查询 langfuse 库，避免引入 pg 驱动）。
"""
import json
import os
import re
import subprocess
import sys
import time
from urllib import error, parse, request
from http.cookiejar import CookieJar

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(ROOT, ".env")

ORG_NAME = "agentportcore"
PROJECT_NAME = "agentportcore"
KEY_NOTE = "agentportcore-init"  # 本脚本创建的 key 统一标记，便于幂等清理


def read_env_file():
    with open(ENV_PATH, "r", encoding="utf-8") as f:
        return f.read()


def get_env(name, default=None):
    for line in read_env_file().splitlines():
        line = line.strip()
        if line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() == name:
            return v.strip()
    return default


def set_env(name, value):
    """原地更新 .env 中的变量；不存在则追加到文件末尾。"""
    text = read_env_file()
    pattern = re.compile(rf"(?m)^{re.escape(name)}=.*$")
    if pattern.search(text):
        text = pattern.sub(f"{name}={value}", text)
    else:
        if not text.endswith("\n"):
            text += "\n"
        text += f"{name}={value}\n"
    with open(ENV_PATH, "w", encoding="utf-8") as f:
        f.write(text)


class Langfuse:
    def __init__(self, base, email, password):
        self.base = base.rstrip("/")
        self.email = email
        self.password = password
        self.cj = CookieJar()
        self.opener = request.build_opener(request.HTTPCookieProcessor(self.cj))

    def _call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        try:
            with self.opener.open(req, timeout=20) as r:
                return r.status, r.read().decode()
        except error.HTTPError as e:
            return e.code, e.read().decode()

    def wait_ready(self, timeout=120):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                st, _ = self._call("GET", "/api/public/health")
                if st == 200:
                    return True
            except Exception:
                pass
            time.sleep(2)
        return False

    def login(self):
        st, txt = self._call("GET", "/api/auth/csrf")
        m = re.search(r'"csrfToken":"([^"]+)"', txt)
        if not m:
            raise RuntimeError(f"无法获取 csrf token: {txt[:200]}")
        csrf = m.group(1)
        form = parse.urlencode({
            "csrfToken": csrf, "email": self.email, "password": self.password,
            "redirect": "false", "callbackUrl": self.base, "json": "true",
        }).encode()
        req = request.Request(self.base + "/api/auth/callback/credentials", data=form, method="POST")
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
        try:
            with self.opener.open(req, timeout=20) as r:
                return r.status == 200
        except error.HTTPError as e:
            body = e.read().decode()
            print(f"[login] 失败 HTTP {e.code}: {body[:200]}", file=sys.stderr)
            return False

    def trpc(self, proc, payload):
        """内部 tRPC 调用：输入包在 json 字段中。"""
        return self._call("POST", f"/api/trpc/{proc}", body={"json": payload})

    def verify_key(self, secret):
        req = request.Request(self.base + "/api/public/projects")
        req.add_header("Authorization", f"Bearer {secret}")
        try:
            with self.opener.open(req, timeout=20) as r:
                return r.status == 200
        except Exception:
            return False

    def create_org(self):
        st, txt = self.trpc("organizations.create", {"name": ORG_NAME, "aiFeaturesEnabled": True})
        return st, txt

    def create_project(self, org_id):
        st, txt = self.trpc("projects.create", {"name": PROJECT_NAME, "orgId": org_id})
        return st, txt

    def create_api_key(self, project_id):
        st, txt = self.trpc("projectApiKeys.create", {"projectId": project_id, "note": KEY_NOTE})
        return st, txt

    def delete_api_key(self, project_id, key_id):
        return self.trpc("projectApiKeys.delete", {"projectId": project_id, "id": key_id})


def pg_query(sql):
    """经 docker exec 查询 langfuse 库，返回行列表。"""
    pg = subprocess.run(["docker", "ps", "-qf", "name=postgres"],
                        capture_output=True, text=True).stdout.strip()
    if not pg:
        raise RuntimeError("未找到 postgres 容器，请先启动基础设施。")
    r = subprocess.run(
        ["docker", "exec", pg, "psql", "-U", "langfuse", "-d", "langfuse", "-t", "-A", "-c", sql],
        capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"psql 查询失败: {r.stderr.strip()}")
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


def main():
    base = get_env("LANGFUSE_BASE_URL") or "http://localhost:3001"
    email = get_env("LANGFUSE_ADMIN_EMAIL") or "admin123@qq.com"
    password = get_env("LANGFUSE_ADMIN_PASSWORD") or "admin123@"
    lf = Langfuse(base, email, password)

    print(f"[1/6] 等待 Langfuse 就绪 ({base}) ...")
    if not lf.wait_ready():
        print("  ✗ Langfuse 超时未就绪，请确认 langfuse-web 容器已启动。", file=sys.stderr)
        return 1

    cur_pub = get_env("LANGFUSE_PUBLIC_KEY")
    cur_sec = get_env("LANGFUSE_SECRET_KEY")
    if cur_pub and cur_sec and lf.verify_key(cur_sec):
        print("  ✓ .env 中已有可用的 Langfuse project key，跳过创建。")
        return 0

    print("[2/6] 管理员登录 ...")
    if not lf.login():
        print("  ✗ 登录失败。若为全新部署，请先在浏览器打开 Langfuse UI "
              f"({base}) 注册管理员账号（{email}），再重跑本脚本。", file=sys.stderr)
        return 1
    print("  ✓ 登录成功")

    print("[3/6] 确保 organization 存在 ...")
    rows = pg_query(f"SELECT id FROM organizations WHERE name='{ORG_NAME}' ORDER BY created_at LIMIT 1;")
    if rows:
        org_id = rows[0].split("|")[0]
        print(f"  ✓ 已存在 org: {org_id}")
    else:
        st, txt = lf.create_org()
        m = re.search(r'"id":"(cm[a-z0-9]+)"', txt)
        org_id = m.group(1) if m else None
        if st != 200 or not org_id:
            print(f"  ✗ 创建 org 失败 HTTP {st}: {txt[:200]}", file=sys.stderr)
            return 1
        print(f"  ✓ 新建 org: {org_id}")

    print("[4/6] 确保 project 存在 ...")
    rows = pg_query(f"SELECT id FROM projects WHERE name='{PROJECT_NAME}' ORDER BY created_at LIMIT 1;")
    if rows:
        project_id = rows[0].split("|")[0]
        print(f"  ✓ 已存在 project: {project_id}")
    else:
        st, txt = lf.create_project(org_id)
        if st != 200 and "already exists" not in txt:
            print(f"  ✗ 创建 project 失败 HTTP {st}: {txt[:200]}", file=sys.stderr)
            return 1
        rows = pg_query(f"SELECT id FROM projects WHERE name='{PROJECT_NAME}' ORDER BY created_at LIMIT 1;")
        project_id = rows[0].split("|")[0] if rows else None
        if not project_id:
            print("  ✗ 无法获取 project id", file=sys.stderr)
            return 1
        print(f"  ✓ 新建 project: {project_id}")

    print("[5/6] 创建 project API key ...")
    old = pg_query(
        f"SELECT id FROM api_keys WHERE project_id='{project_id}' AND note='{KEY_NOTE}';")
    for kid in old:
        kid = kid.split("|")[0]
        lf.delete_api_key(project_id, kid)
        print(f"  · 清理旧 key: {kid}")
    st, txt = lf.create_api_key(project_id)
    if st != 200:
        print(f"  ✗ 创建 key 失败 HTTP {st}: {txt[:300]}", file=sys.stderr)
        return 1
    data = json.loads(txt)["result"]["data"]["json"]
    pub = data.get("publicKey")
    sec = data.get("secretKey")
    if not pub or not sec or not lf.verify_key(sec):
        print(f"  ✗ 生成的 key 校验失败: {txt[:200]}", file=sys.stderr)
        return 1
    print(f"  ✓ publicKey={pub}")

    print("[6/6] 写回 .env ...")
    for k, v in [
        ("AGENTPORTCORE_LANGFUSE_PUBLIC_KEY", pub),
        ("AGENTPORTCORE_LANGFUSE_SECRET_KEY", sec),
        ("AGENTPORTCORE_LANGFUSE_PROJECT_ID", project_id),
        ("LANGFUSE_PUBLIC_KEY", pub),
        ("LANGFUSE_SECRET_KEY", sec),
    ]:
        set_env(k, v)
    print("  ✓ .env 已更新（engine 与 SDK 两套变量）")
    print("\n完成。重启 api/worker 后 Langfuse 即可上报 trace。")
    return 0


if __name__ == "__main__":
    sys.exit(main())