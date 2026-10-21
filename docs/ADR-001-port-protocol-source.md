# ADR-001: contracts/hexagon_ports.py 为唯一权威 Port 契约源

**状态**: 已采纳 (2026-10-21)  
**影响范围**: 全项目 Port 协议定义、Application 层 import 模式、架构边界检查器规则  
**替代决策**: domain/stable/ports/core_facade.py + domain/dynamic/ports/port_groups.py 各自独立定义

---

## 背景

三层六边形架构实施过程中，Port 协议出现两处重复定义：

| 位置 | 内容 | 目标消费者 |
|------|------|-----------|
| `contracts/hexagon_ports.py` | 6+4 Port 组 Protocol | Application 层 + Adapter 层（跨层调用） |
| `domain/stable/ports/core_facade.py` | 5 Port 组 + CoreFacadePort（独立定义） | Domain 层内部 |
| `domain/dynamic/ports/port_groups.py` | 4 Port 组（完整版，含 PlanState） | Domain 层内部 |

其中 `PermissionPort` 出现了**方法签名漂移**：domain 版本缺少 `set_role()` 方法，而实际实现 `_PermissionAdapter` 有这个方法——这是隐式契约漂移。

## 决策

### 1. `contracts/hexagon_ports.py` 为唯一权威 Port 契约源

- **shared 包**位置：contracts 是跨层依赖的 shared 包，engine 依赖 contracts，contracts 不能反向依赖 engine——天然适合做唯一契约源
- **最小跨层契约**：精简版 Protocol，只暴露 Application 层和 Adapter 层需要的方法签名
- **已更新**：2026-10-21 补齐 PermissionPort.set_role() + 新增 ToolRiskPort

### 2. `domain/stable/ports/core_facade.py` 改为纯 re-export

```python
# ✅ 现在 — domain/stable/ports/core_facade.py 只有 re-export
from agenthexcore.contracts.hexagon_ports import (
    CoreFacadePort, PermissionPort, QuotaPort, ...
)

# ❌ 之前 — 独立定义（会漂移）
@runtime_checkable
class PermissionPort(Protocol):
    def check(self, ...) -> bool: ...  # 缺 set_role！
```

### 3. `domain/dynamic/ports/port_groups.py` 保留完整版（非重复）

port_groups.py 是 **Core 内部完整接口**，包含 PlanState 枚举、insert_step/rollback 等细粒度方法，与 hexagon_ports.py 是合理分层而非重复定义。已加注释明确分工：

```
contracts/hexagon_ports.py   ← Layer2→Layer3 最小跨层契约
dynamic/ports/port_groups.py ← Core 内部完整实现接口
```

## 后果

**正面**:
- 消除隐式契约漂移风险（已捕获 PermissionPort.set_role 缺失）
- Application 层统一从 contracts 层 import，不感知 domain 内部组织
- 架构边界检查器规则更清晰（application_no_stable_service_reexport 只看顶层 re-export）

**需注意**:
- Domain 内部实现类可以 import 任一版本的 Protocol（签名一致即可）
- Application 层被约束为只能 import contracts 层（架构铁律 4/5）

## 相关

- 架构铁律规则 4 & 5：Application → stable/dynamic 顶层 re-export 收紧
- architecture_boundary_checker.py：ALLOWED_APP_STABLE_REEXPORTS / ALLOWED_APP_DYNAMIC_REEXPORTS 白名单
- Item P3：Port 协议源统一（已完成）


---

## 迭代记录 (2026-10-21 晚)

### 边界规则二次收紧

完成首轮 36 处违规清零后，新增两条 Adapter 层铁律：

| 规则名 | 描述 |
|--------|------|
| `adapter_no_dynamic_service_reexport` | Adapter/Agents 层不能从 `domain.dynamic` 顶层 import Service 类（`DagPlanBuilder`, `BoundedCollaborationOrchestrator`, `ComplexityEstimator`, `FederationRouter`, `Replanner`） |
| `adapter_no_stable_service_reexport` | Adapter/Agents 层不能从 `domain.stable` 顶层 import Service 类（`GovernanceEngine`, `TokenGovernor`, `AgentMarket`, `UnifiedReconciler` 等） |

Service 类只能通过以下途径被外部使用：
- Application 层：通过 `application/deps.py` 工厂函数（唯一合法的 Domain Service 延迟 import 路径）
- Adapter 层：通过 Port 协议 / 工厂函数
- Domain Core 内部：直接 import `services.*` 模块

### `__all__` 收敛

同步从 `domain.dynamic/__init__.py` 和 `domain.stable/__init__.py` 的 `__all__` 中移除 Service 类名，明确其为 Core 内部符号。Port 协议、工厂函数、DTO/Enum 保持公开。

### Service 类分级表

| 层级 | 类型 | 示例 | 对外暴露 |
|------|------|------|----------|
| 🔴 Service 类 | Core 内部实现 | `DagPlanBuilder`, `GovernanceEngine` | ❌ 已从 `__all__` 移除 |
| 🟠 单例/枚举 | 迁移中临时放行 | `governance`, `RiskLevel` | ⚠️ 白名单放行 |
| 🟡 DTO/Enum | Adapter 层构造需要 | `BuildPlanInput`, `ComplexityLevel` | ✅ 保持公开 |
| 🟢 Port + 工厂 | 架构契约 | `PlanningPort`, `get_dynamic_bundle` | ✅ 保持公开 |
