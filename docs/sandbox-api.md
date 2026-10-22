# AgentPortCore Local Sandbox — Developer & API Reference

Sandbox 是 AgentPortCore 平台级能力，为每个 Agent 会话提供隔离的执行环境。
默认使用 local sandbox（基于 subprocess + resource.setrlimit），
可通过 settings.sandbox_mode 切换到 docker sandbox。

## 目录结构

```
engine/src/agentportcore/engine/
├── workspaces/local_sandbox/
│   ├── config.py      # LocalSandboxConfig 数据类
│   ├── workspace.py   # LocalWorkspace 目录隔离 + 文件 API
│   └── session.py     # LocalSandboxSession 会话生命周期 + 命令执行
└── infrastructure/sandbox/
    ├── adapter.py     # SandboxPort → SandboxManager 适配器
    └── manager.py     # SandboxManager 单例 + REST API 路由实现
```

## 核心架构

```
SandboxManager (单例)
    ├── acquire(uid, thread_id)      → SandboxSession
    ├── execute(sid, cmd, timeout)  → (exit_code, stdout, stderr)
    ├── destroy(sid)
    ├── list_sessions()              → [ {session_id, uid, active, disk_usage_bytes, ...} ]
    ├── get_session_status(sid)      → { active, execution_metrics, memory_limit_mb, ... }
    ├── get_session_history(sid, offset, limit, newest_first) → { total, items }
    ├── list_session_files(sid, path, recursive) → [ { path, is_dir, size, modified } ]
    ├── read_session_file(sid, path, as_bytes) → str | bytes
    ├── write_session_file(sid, path, content)  → { path, bytes }
    ├── upload_session_file(sid, path, bytes, overwrite) → { path, bytes, overwritten }
    ├── download_session_file(sid, path) → (bytes, filename)
    ├── delete_session_file(sid, path) → { path, existed_before_delete }
    ├── rename_session_file(sid, from, to) → { from, to }
    ├── create_session_file(sid, path, content) → { path, bytes }
    ├── create_session_directory(sid, path) → { path, created }
    ├── start_cleanup_loop() / stop_cleanup_loop()
    └── _cleanup_loop (asyncio task) → _gc_idle_sessions + _gc_dead_workspaces
```

## 资源限制 (LocalSandboxConfig)

| 参数 | 默认值 | 说明 |
|------|--------|------|
| max_session_memory_mb | 512 | resource.setrlimit(RLIMIT_AS + RLIMIT_RSS + RLIMIT_VMEM) |
| max_session_disk_mb | 500 | execute() 前检查 workspace.disk_usage() |
| max_commands_per_session | 100 | 单会话最大命令数 |
| command_timeout_seconds | 180 | 单命令超时 |
| enable_process_isolation | True | subprocess 放进独立进程组 + RLIMIT |
| enable_command_logging | True | 每次命令记录 rusage 差值 → CPU/user/sys/max_rss |

## 安全检查 (_check_command_safe)

- deny patterns: sudo / rm -rf / curl|bash / wget|bash / nc -l / chmod 777
- 多维度危险组合检测: curl/wget + | to bash/sh
- 空命令提前返回
- workspace.resolve_path 禁止绝对路径、NUL、N 层 .. 遍历

## 自动清理

| 参数 | 默认值 | 说明 |
|------|--------|------|
| auto_cleanup | True | destroy 时自动删 workspace |
| idle_timeout_seconds | 1800 | 30 分钟空闲自动回收 |
| gc_interval_seconds | 300 | 5 分钟一次 GC loop |

- `.keep` 标记目录跳过 GC

## REST API

全部在 `/api/v1/sandbox/sessions/*` (FastAPI router)

| Method | Path | 说明 |
|--------|------|------|
| GET | `/api/v1/sandbox/sessions` | 列出全部 sandbox 会话 |
| GET | `/api/v1/sandbox/sessions/{sid}/status` | 会话完整状态 + 运行指标 |
| GET | `/api/v1/sandbox/sessions/{sid}/history` | 命令历史分页 (offset/limit/newest_first) |
| DELETE | `/api/v1/sandbox/sessions/{sid}` | 销毁会话 |
| GET | `/api/v1/sandbox/sessions/{sid}/files` | 文件列表 (path/recursive) |
| GET | `/api/v1/sandbox/sessions/{sid}/files/content` | 读取文件内容 |
| PUT | `/api/v1/sandbox/sessions/{sid}/files/content` | 覆盖写入文件 |
| POST | `/api/v1/sandbox/sessions/{sid}/files/upload` | multipart/form-data 上传 |
| GET | `/api/v1/sandbox/sessions/{sid}/files/download` | 二进制下载 |
| DELETE | `/api/v1/sandbox/sessions/{sid}/files` | 删除文件/目录 |
| POST | `/api/v1/sandbox/sessions/{sid}/files/rename` | 重命名 |
| POST | `/api/v1/sandbox/sessions/{sid}/files/new` | 新建文件/目录 |

## 性能基准

详见 `tests/benchmarks/sandbox_stress_test.py`

```
20 并发会话 × 30 命令:
    总命令 600 / 3.15s → 190 cmd/s
    单命令 p50 = 103 ms

文件压力 100 × 10KB:
    写入 2852 files/s, 读完 11004 files/s, 删除 4848 files/s

GC idle 回收:
    5 个 idle 会话 → 3s 后全部回收
```

## 单元测试

| 文件 | 用例数 | 覆盖 |
|------|--------|------|
| tests/unit/test_local_workspace.py | 20 | 路径安全 / 文件读写 / 目录遍历 / 磁盘 |
| tests/unit/test_local_sandbox_session.py | 12 | 生命周期 / 命令执行 / 安全过滤 / rusage |
| tests/unit/test_sandbox_api_e2e.py | 9 | manager 层 + FastAPI TestClient + GC loop |
| tests/unit/test_sandbox_persistence.py | - | 沙箱持久化 |
