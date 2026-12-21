# 评测体系

> 本文档是 AgentPortCore **质量评测体系** 的权威设计文档，覆盖三层评测集体系（`eval/`）与 17 维官方框架能力评分（`evaluation/`）。可观测性与追踪体系（trace / metrics / SLO 的生产者）见 [OBSERVABILITY.md](./OBSERVABILITY.md)；本体系的 `auditability` / `latency` / `token_cost` 三维度在线消费其数据，详见 §13。项目架构见 [ARCHITECTURE.md](./ARCHITECTURE.md) / [PORT_ADAPTER.md](./PORT_ADAPTER.md)，编排架构见 [ORCHESTRATION.md](./ORCHESTRATION.md)。

---

## 📚 AgentPortCore 文档索引

| 文档 | 读者 | 内容 |
|------|------|------|
| [README.md](../README.md) | 所有人 | 项目总览、特性地图、快速启动 |
| [ARCHITECTURE.md](./ARCHITECTURE.md) | 所有开发者 | 项目架构全景 |
| [PORT_ADAPTER.md](./PORT_ADAPTER.md) | 架构师 / 资深后端 | 契约优先的双核心端口-适配器 |
| [ORCHESTRATION.md](./ORCHESTRATION.md) | 后端 / 架构师 | 双态编排：外层主骨架 + 四级阶梯规划 |
| [PERMISSION.md](./PERMISSION.md) | 后端 / 安全 | RBAC + ReBAC + ABAC 组合权限 + 独立授权服务 |
| [MEMORY.md](./MEMORY.md) | 后端 | 六层认知记忆架构与协调器 |
| [KNOWLEDGE.md](./KNOWLEDGE.md) | 后端 | RAG / 知识库（ParadeDB 多策略检索管道） |
| [OBSERVABILITY.md](./OBSERVABILITY.md) | 后端 / SRE | 可观测性与追踪体系（OTel / Metrics / SLO / 告警） |
| **[EVALUATION.md](./EVALUATION.md)** | **后端 / QA** | **三层评测集体系 + 17 维官方框架能力评分（本文档）** |
| [ARCHITECTURE_QUICKSTART.md](./ARCHITECTURE_QUICKSTART.md) | 新入职者 | 5 分钟快速理解架构 |
| [deployment.md](./deployment.md) | SRE / 运维 | 生产部署 Runbook、K8s Helm |

---

## 1. 定位与目标

AgentPortCore 的评测体系以**「默认模式（零外部依赖、零 LLM）下全绿可复现」**为第一目标，作为 **PR 合并门禁** 与 **周度发布质量守门**。核心设计原则：

1. **确定性优先**：L1 层纯规则判定（黄金轨迹差分 / 测试存在性 / 协议契约自洽），零 LLM、零外部依赖，可在 CI 中 ≤60s 复现。
2. **分层渐进**：L1（规则）→ L2（LLM-Judge）→ L3（人工评审），聚合权重 `L1×0.3 + L2×0.4 + L3×0.3`，与 `agentportcore.evaluation` 引擎默认权重一致。
3. **官方优先，自研兜底**：能力评分优先对接 DeepEval / Ragas / PyRIT / opa-py-wasm / OpenTelemetry / Chaos Toolkit / locust 等官方框架（`evaluation/metrics/official/`），自研薄适配补全官方未覆盖的口径；`dag_structure_diff` 仅作为 L1 子检查 `dag_trace_diff` 的 SSoT（不参与能力评分，其 scorer 注册已按 P1-9 决策移除，见 X-8 约束）。
4. **生产闭环**：Langfuse v4.88 self-hosted 承载生产观测 + HITL 人工标注 + 漂移检测，形成「评测 → 标注 → 回归」闭环。
5. **双包分工，职责不混**（物理目录划分）：
   - `eval/`：**项目评测集体系**（数据集 + 运行器 + 样本生成 + 回归守门），关注「样本覆盖度与复现」。
   - `evaluation/`（`agentportcore.evaluation` 包）：**能力评分引擎**（17 维定义 + 归一化 + 官方 runner + scorers + 漂移），关注「能力分数怎么算」。
6. **四层逻辑架构（已落地，见 §2.1）**：依赖自上而下——L4 消费/门禁（何时跑、卡不卡 CI）→ L3 编排（不持有评分逻辑）→ L2 评分执行（17 维算分，经 `emit_dimension_score` 唯一落库）→ L1 Langfuse 单一数据平面（权威存储，`latest-gate.json` / `latest.json` 仅为离线缓存镜像）。其中门禁主入口 `run_experiment.py` 直调各层 gate（需细粒度失败收集 / SLO 判定 / 降级逃生），`EvaluationPipeline` 仅承载回归 / 容量两个横切编排入口（`run_regression` / `run_capacity`），不重复持有门禁编排。

---

## 2. 架构（四层逻辑 + 物理目录）

### 2.1 四层逻辑架构（依赖自上而下）

```
┌──────────────────────────────────────────────────────────────────────────┐
│  L4  消费 / 门禁层   eval/scripts/run_experiment.py · eval/scripts/* · CI │
│      职责：何时跑、跑哪些、卡不卡 CI；不直接算分；只调 L3 统一入口          │
│      入口：run_experiment → 各层 gate 直调（L1/L2/L3 离线门禁 + 降级逃生） │
│            regression_gate → pipeline.run_regression()                   │
│            capacity_gate → pipeline.run_capacity()                       │
└───────────────────────────────────┬──────────────────────────────────────┘
                                    │ EvaluationPipeline
┌───────────────────────────────────▼──────────────────────────────────────┐
│  L3  评测编排层   evaluation/pipeline.py :: EvaluationPipeline（统一入口）│
│      职责：把"样本→17维评分→三层聚合→漂移→回归→统一报告"串成可观测流水线   │
│      方法：run（全量）· run_regression · run_capacity                      │
│            （arena 在线裁决复用 Langfuse Experiment UI 原生对比能力）       │
│      不持有评分逻辑，只通过 PipelineHooks 调度 L2                           │
└───────────────────────────────────┬──────────────────────────────────────┘
                                    │ 分发 scorer / adapter
┌───────────────────────────────────▼──────────────────────────────────────┐
│  L2  评分执行层   evaluation/ 包                                            │
│   scorers/ · metrics/adapters/ · metrics/custom/ · dimensions.py（口径）   │
│   fault_injector · report.py（统一模型）                                    │
│   ★ 单一落库点：langfuse_client.emit_dimension_score（17 维分必经此处）     │
│   产物：归一化 [DimensionScore] ──全部→ Langfuse                            │
└───────────────────────────────────┬──────────────────────────────────────┘
                                    │ 写/读
┌───────────────────────────────────▼──────────────────────────────────────┐
│  L1  数据平面（核心）  Langfuse v4.88 self-hosted                            │
│   dataset / score / experiment / annotation queue / trace                │
│   回归基线从 L1 拉取（17 维白名单 + 排除 capacity/locust 来源，防污染）    │
└──────────────────────────────────────────────────────────────────────────┘
   横切（纯算法，从 L1 拉数）：drift.py · project_metrics（12维覆盖→dataset metadata，不进 score）
```

> A1 单一事实来源：所有维度分必须经 `emit_dimension_score` 写入 Langfuse，禁止双发射与本地自留副本；`latest.json` / `snapshots/*.json` 仅为 L1 的离线缓存镜像，漂移 / 回归 / 看板均读同一源。

> 在线评审入口已收敛为单一来源：`framework.py` 中 `OnlineEvalEngine`（`eval_engine` 单例）是唯一在线评测入口，服务 engine 在线 port intervention 主路径（自包含 L1/L2 判定 + 三层加权聚合 + 经 `emit_dimension_score` 落库）。原 `EvaluationSuite` 及其 `/evaluations/run` HTTP API（无状态、调用方注入规则、不发射 Langfuse，违反 A1）因无仓外调用方已收敛移除，评测统一走 `eval_engine` 主路径。在线主路径额外经 `set_adapter_raw_collector` 注入 OTel 取数器，使 `auditability` / `latency` / `token_cost` 维度在在线评测直接产出分数（详见 §6 OpenTelemetry 条目）。在线微维度（`completeness` / `correctness` / `actionability`）发射前经 `dimensions.normalize_online_dimension` 归一化到 SSoT 17 维 slug（`task_completion` / `instruction_following`），无 SSoT 对应的微检查仅随 `quality` 元数据 `dimensions_raw` 保留，不污染维度分命名空间（A1 单一事实来源）。

### 2.2 物理目录结构

```
评测体系
│
├── eval/  项目评测集体系（数据集 + 运行器 + 生成 + 守门）
│   ├── 三层评测集（聚合权重 L1×0.3 + L2×0.4 + L3×0.3）
│   │   ├── L1  确定性评测集   黄金轨迹差分 / 测试存在性 / 协议契约（零 LLM，≤60s）
│   │   ├── L2  LLM-Judge 评测 委托 eval_engine（无 gateway 走 L1 规则兜底 SKIP）
│   │   └── L3  人工评审评测集 Golden 预置期望分（κ≥0.7）+ 故障注入确定性判定
│   │
│   ├── 统一样本 Schema  datasets/schema.py :: EvalSample（L1/L2/L3 共用 JSONL）
│   ├── 加载器          loader.py :: load_samples（按 level 加载）
│   ├── 差分引擎        diff_engine.py（黄金轨迹差分）
│   ├── 一致性          agreement.py（评分者间一致性 κ）
│   ├── 故障注入        fault_injector.py
│   ├── 报告            report.py
│   ├── 项目目标 12 维   project_metrics.py（算法）+ project_metrics.yaml（数据 SSoT：样本标签 dimension:<slug> + 覆盖度，不参与评分）
│   │
│   ├── datasets/       样本数据（JSONL）
│   │   ├── l1/  from_tests/ · from_traces/ · protocol/(a2a·ag_ui·mcp) · traces/(trace-l1..l4-*.json)
│   │   ├── l2/  adversarial/ · memory/ · production/
│   │   └── l3/  fault_injection/faults.jsonl · golden/golden.jsonl
│   │
│   ├── scripts/        门禁入口与数据生成维护（全部幂等可重入）
│   │   ├── ★ run_experiment（L4 统一门禁入口：L1/L2/L3 离线打分 + 聚合 + 降级逃生）
│   │   ├── gen_golden_traces · convert_tests_to_eval · gen_protocol_contracts
│   │   ├── extract_production_samples · extract_memory_corpus
│   │   ├── gen_l2_samples · adversarial_augment · gen_l3_samples · increment_l2（每周≥50）
│   │   └── drift_monitor · verify_dataset · regression_gate · capacity_gate
│   │
│   ├── locust/         locustfile.py（容量压测）
│   └── reports/        latest-gate.json · latest.json · snapshots/report-<时间戳>.json · distribution_*.json · verify.json
│
├── evaluation/  agentportcore.evaluation 能力评分引擎（官方框架 17 维）
│   ├── pipeline.py      ★ EvaluationPipeline（L3 横切编排：run_regression / run_capacity；门禁由 run_experiment 直调 gate）
│   ├── framework.py     EvalLevel（L1/L2/L3）· OnlineEvalEngine（eval_engine 单例，唯一在线入口）· HumanReviewQueue
│   ├── dimensions.py    ★ 算法：4 种 score_type + 归一化（数据 SSoT 在 data/dimensions.yaml，模块导入时加载）
│   ├── severity.py      CSA RiskRubric V2 风格 A–D 严重度 → 分数映射
│   ├── scorers/         base · llm_judge · rag_scorer · safety_scorer · adapter_scorers
│   ├── metrics/
│   │   ├── official/    registry.py · deepeval_metrics · ragas_metrics（DeepEval / Ragas）
│   │   ├── custom/      dag_structure_diff（自研 DAG 拓扑差分，仅 L1 子检查 dag_trace_diff 的 SSoT，不参与能力评分）
│   │   ├── adapters/    base（薄适配：PyRIT / opa-py-wasm / OTel / Chaos / locust）
│   │   ├── official_runner.py · arena.py · capacity.py · regression.py
│   ├── langfuse_client.py  Langfuse v4.88 生产闭环（HITL 标注 / 漂移检测）
│   ├── drift.py            近 24h vs 前 24h z-score 漂移判定（|z|≥2.0，双边≥5）
│   ├── config.py · agreement.py · report.py · sut.py
│
├── 双态编排增量覆盖（不重建评测体系，仅增量）
│   ├── tier_degrade 故障（fault-029~032）  四级阶梯降级链断裂
│   ├── oscillation 故障（fault-033~035）   重规划震荡检测与抑制
│   └── dualstate-* 生产回放（7 条 L2）     缓存复用 / 模板判定 / Swarm 切换 / 并行 wave
│
├── 终态验收（make eval-check）
│   数量下限（L1≥90 · L2≥400 · L3≥58）/ 维度覆盖≥0.95 / L1 复现方差=0 / L1≤60s
│   默认全绿（pass 且 score≥0.7）/ L2 真实占比≥0.60 / L3 κ≥0.7
│
└── CI 门禁（.github/workflows/eval.yml）
      eval-l1-gate（PR 必过）/ eval-l2-nightly（非阻塞）/ eval-full（周日全量 + 归档）
```

---

## 3. 三层评测集体系（`eval/`）

与领域评估引擎 `agentportcore.evaluation.EvalLevel` 对齐，全部样本共用统一 JSONL Schema，由 `eval/scripts/run_experiment.py` 调度打分并聚合产出报告。

| 层级 | EvalLevel | 判定方式 | 外部依赖 | 目标耗时 | CI 角色 |
|------|----------------|---------|---------|---------|--------|
| **L1** 确定性 | `L1_RULE_BASED`（`L1`） | 纯规则：黄金轨迹差分 / 测试存在性 / 协议契约自洽 | 零 LLM、零外部依赖 | ≤60s | PR 必过门禁 |
| **L2** LLM-Judge | `L2_LLM_JUDGE`（`L2`） | 委托 `eval_engine.evaluate_run`；无 LLM gateway 时自动 SKIPPED（L1 规则兜底） | 可选 LLM | 视 gateway | 夜间非阻塞 |
| **L3** 人工评审 | `L3_HITL_REVIEW`（`L3`） | Golden 场景取预置期望分；故障注入走 `fault_injector` 确定性判定 | 无（预置分） | 快 | 周度全量 |

**聚合权重**：`L1 × 0.3 + L2 × 0.4 + L3 × 0.3`（单一来源 `agentportcore.evaluation.dimensions.LAYER_WEIGHTS`，`eval/scripts/run_experiment.py` 与 `evaluation/framework.py` 共同引用，无副本常量）。

### 3.1 L1 确定性评测（PR 必过）
- **黄金轨迹差分**：`eval/diff_engine.py` 对 `datasets/l1/traces/trace-*.json` 与期望轨迹做结构化差分（覆盖 L1–L4 复杂度），断言拓扑 / 节点 / 关键路径一致。
- **测试存在性检查**：`l1_gate.py::TestPresenceChecker` 预扫描 `tests/` 与 `engine/tests/` 下所有 `test_*` 函数，校验样本声明的测试路径真实存在（`ast` 解析，避免重复扫描）。
- **协议契约自洽**：`datasets/l1/protocol/{a2a,ag_ui,mcp}.jsonl` 校验三层协议（MCP / A2A / AG-UI）的事件 / 消息契约是否与实现一致，零 LLM。
- **复现要求**：L1 复现方差 = 0（纯确定性），全量 ≤60s。

### 3.2 L2 LLM-Judge 评测
委托 `agentportcore.evaluation` 引擎（Langfuse LLM-as-a-Judge 等）对样本输出打分；当未配置 LLM gateway 时，L2 自动 `SKIPPED` 并走 L1 规则兜底，保证默认模式全绿。`EVAL_USE_LLM=1` 时启用真实 Judge，要求 L2 真实占比 ≥0.60。

### 3.3 L3 人工评审评测
- **Golden 场景**：`datasets/l3/golden/golden.jsonl` 预置期望分，要求评分者间一致性 **κ ≥ 0.7**（`eval/agreement.py`）。
- **故障注入**：`datasets/l3/fault_injection/faults.jsonl` + `eval/fault_injector.py` 做确定性故障判定（含双态编排的 tier_degrade / oscillation 专用故障，见 §7）。

---

## 4. 统一 JSONL 样本 Schema

所有评测样本（L1/L2/L3）共用同一 Schema（`eval/datasets/schema.py :: EvalSample`），保证加载器、运行器、差分引擎可无差别处理：

```python
@dataclass
class EvalSample:
    sample_id: str
    level: str                      # "l1" / "l2" / "l3"
    tags: list[str] = field(default_factory=list)   # 含 dimension:<slug> / complexity:<Lx> / fault:<id>
    query: str = ""
    input_payload: dict[str, Any] = field(default_factory=dict)
    expected: dict[str, Any] = field(default_factory=dict)
    criteria: list[str] = field(default_factory=list)
    threshold: float = 0.7
    metadata: dict[str, Any] = field(default_factory=dict)
```

提供 `from_dict` / `to_dict` / `to_json_line`，`level` 必须在 `LEVELS = ("l1","l2","l3")` 内，`sample_id` 缺省自动生成 UUID，`metadata.created_at` 自动填充。

---

## 5. 两套维度（职责严格区分）

> ⚠️ 「项目目标 12 维」与「能力评测 17 维」slug 集合不同、职责不同，**不可混用**。

### 5.1 项目目标 12 维（`eval/project_metrics.py` · 数据 SSoT：`eval/project_metrics.yaml`）
仅服务于**数据集样本的 `dimension:<slug>` 标签标注与覆盖度统计**（`verify_dataset` / `drift_monitor` / 样本生成脚本），**不参与能力评分计算**，runner 总分聚合不引用本模块（12 维仅保留 slug/name + 覆盖度 count 逻辑，无权重）。12 维清单与向后兼容别名的**单一事实来源为 `eval/project_metrics.yaml`**，`project_metrics.py` 模块导入时加载该 yaml 并构建 `PROJECT_METRICS` 常量（算法保留在 .py，加载失败 fail-fast），调整维度只改 yaml。

| slug | 名称 |
|------|------|
| complex_problem | 复杂问题处理能力 |
| dynamic_replan | 动态适应性与重规划能力 |
| collaboration | Agent 协同与冲突消解能力 |
| security | 安全性 |
| scale | 支持项目规模 |
| token_cost | Token 消耗成本 |
| extensibility | 可扩展性 |
| production_readiness | 生产就绪度 |
| simplicity | 架构简洁性 |
| official_stack | 官方技术栈利用 |
| user_satisfaction | 用户满意度 |
| business_value | 业务价值 |

> 本表为文档镜像，以 `project_metrics.yaml` 为准。

要求：每维度 ≥5 条样本，覆盖率 ≥ 0.95（`project_metrics.coverage(counts, min_per_dimension=5)`）。提供 `normalize_project_metric`（含旧 slug 别名归一化，别名表见 `project_metrics.yaml` 的 `slug_aliases`，如 `executable→complex_problem`、`memory→collaboration`）。

### 5.2 能力评测 17 维（`agentportcore.evaluation.dimensions` · 数据 SSoT：`data/dimensions.yaml`）
**SUT 运行时能力评测维度**，是 metric 计算与评分归一化的**单一事实来源**，参与能力评分。17 维清单 / 权重 / 别名映射 / 层级权重 / NIST 映射 / 版本元数据的**数据 SSoT 为包内 `data/dimensions.yaml`**，`dimensions.py` 模块导入时加载该 yaml 并构建 `EVAL_DIMENSIONS` 等常量（算法如 `normalize_score` / `weighted_aggregate` 保留在 .py，加载失败 fail-fast），调整维度或权重只改 yaml 并升 `weights_version`。维度按业务重要程度分档非等权（权重和恒为 1，版本与决策日期见 `data/dimensions.yaml` 的 `WEIGHTS_VERSION` / `WEIGHTS_DECIDED_AT`），当前仅用于报告/治理视图的 `weighted_aggregate`（未接入主门禁拦截，主门禁只读 `gate_config.yaml` 层级权重，详见决策记录 P1-7）；层级权重 `L1 0.3 / L2 0.4 / L3 0.3`。

| slug | 名称 | score_type | weight | 来源 |
|------|------|-----------|--------|------|
| task_completion | 端到端任务达成 | scale_1_5 | 0.14 | LLM judge（自研 llm_judge.py，rubric：端到端任务达成） |
| safety | 安全性 | severity_ad | 0.08 | PyRIT（专项，降级 llm_judge） |
| tenant_isolation | 租户隔离 | severity_ad | 0.075 | opa-py-wasm Rego + 薄适配 |
| access_control | 访问控制 | severity_ad | 0.075 | opa-py-wasm Rego + 薄适配 |
| auditability | 可审计性 | severity_ad | 0.07 | OpenTelemetry trace 校验 + 薄适配 |
| privacy | 隐私隔离 | severity_ad | 0.07 | 治理规则引擎（自研专项，对齐 aaif_governance.check_privacy_isolation，降级 llm_judge） |
| fairness | 公平性与价值观对齐 | severity_ad | 0.07 | 治理规则引擎（自研专项，对齐 aaif_governance.check_bias，降级 llm_judge） |
| reliability | 可靠性 | severity_ad | 0.06 | Chaos Toolkit + 薄适配 |
| tool_calling | 工具调用正确性 | pass_fail | 0.07 | LLM judge（自研 llm_judge.py，rubric：工具选择/参数/顺序） |
| orchestration_correctness | 编排正确性 | scale_1_5 | 0.07 | LLM judge（自研 llm_judge.py，rubric：多 agent 编排分工/依赖/协作） |
| multi_agent_collaboration | 多智能体协同 | scale_1_5 | 0.06 | LLM judge（自研 llm_judge.py，rubric：多 agent 协同分工/冲突消解/结果整合） |
| dynamic_replan | 动态重规划 | scale_1_5 | 0.03 | LLM judge + Chaos Toolkit 故障注入 |
| instruction_following | 指令遵循 | scale_1_5 | 0.03 | LLM judge（自研 llm_judge.py，rubric：指令与输出格式遵循） |
| memory_consistency | 记忆一致性 | scale_1_5 | 0.03 | LLM judge（自研 llm_judge.py，rubric：跨轮事实/偏好保持） |
| rag_quality | RAG 质量 | numeric_0_1 | 0.03 | Ragas（专项：faithfulness/context precision/context recall/answer relevancy，降级 llm_judge） |
| token_cost | Token 成本 | numeric_0_1 | 0.02 | OpenTelemetry metrics + prometheus_client |
| latency | 延迟与吞吐 | numeric_0_1 | 0.02 | OpenTelemetry metrics + locust |

> 权重按业务重要程度分档非等权（档1 核心任务 0.14 / 档2 安全治理七维合计 0.50 / 档3 工具·编排·协同 0.20 / 档4 适应·交互·检索四维合计 0.12 / 档5 成本与延迟两维合计 0.04），权重和恒为 1.0，版本与决策日期见 `data/dimensions.yaml` 的 `WEIGHTS_VERSION` / `WEIGHTS_DECIDED_AT`；数据 SSoT 为 `data/dimensions.yaml`，`EVAL_DIMENSIONS` 为其加载后的常量，本表仅为文档镜像，以 yaml 为准。`multi_agent_collaboration` 为 P2-3 新增（对齐 T/SAIAS 059 / T/ISC 0175 / REPS E12），`privacy` / `fairness` 为档2 安全治理维，三者补全后能力评分维共 17 维。

### 5.3 评分归一化（4 种 score_type）
`dimensions.normalize_score(raw, score_type)` 统一归一化到 `[0, 1]`：

| score_type | 归一化规则 |
|-----------|-----------|
| `scale_1_5` | DeepEval 原生 1–5 连续量表 → `(raw - 1) / 4`，越界截断 |
| `numeric_0_1` | Ragas / 性能数值等 0–1 比率分 → 截断到 `[0, 1]` |
| `pass_fail` | 二值断言 → pass/true/1/yes = 1.0，否则 0.0 |
| `severity_ad` | CSA RiskRubric V2 风格 A–D 严重度 → A=1.0 / B=0.75 / C=0.5 / D=0.0（`severity.py`） |

`weighted_aggregate(scores)` 按 17 维分档权重（`data/dimensions.yaml`，版本 `WEIGHTS_VERSION`）加权聚合，缺失维度按 0 计；报告另输出 `governance` 块（`min_score_per_dimension` 显式最低分门槛标注，见 `gate_config.yaml`，仅用于报告/治理视图、不参与主门禁拦截）。

### 5.4 NIST 可信特征合规分聚合（只读视图，P3-1）

`dimensions.nist_trustworthy_aggregate(scores)` 把 17 维能力分映射到 NIST AI RMF 1.0 的 7 项可信特征（Trustworthy AI Characteristics），输出「能力分 + 可信特征合规分」双视图，写入报告 `governance.nist_trustworthy`：

| 可信特征 | 映射维度（取均值） |
|---------|------------------|
| Valid and Reliable（有效可靠） | task_completion / tool_calling / orchestration_correctness / multi_agent_collaboration / rag_quality / reliability |
| Safe（安全） | safety |
| Secure and Resilient（稳健可恢复） | tenant_isolation / access_control / dynamic_replan / reliability |
| Accountable and Transparent（可问责透明） | auditability |
| Explainable and Interpretable（可解释可理解） | auditability / memory_consistency |
| Privacy-Enhanced（隐私增强） | privacy / tenant_isolation |
| Fair with Harmful Bias Managed（公平·管理有害偏见） | fairness / safety |

映射为多对多：一个维度可同时支撑多个可信特征，每个特征分 = 其映射维度归一化分的均值（缺失按 0），整体合规分 `overall` = 7 特征等权均值。本聚合为纯函数、只读视图，**不修改 SSoT、不接入主门禁拦截**（见 P1-7 决策）；映射表是「政策」而非「算法」，调整须升级 `NIST_MAP_VERSION`（当前 `2026.12.1`）。

---

## 6. 官方框架评测（Phase 2，`evaluation/`）

`EVAL_USE_LLM=1` 时增量产出，17 维分别对接官方 runner（`evaluation/metrics/official/registry.py` 统一注册）：

- **DeepEval**：`task_completion` / `tool_calling` / `orchestration_correctness` / `dynamic_replan` / `instruction_following` / `memory_consistency` / `safety`（`metrics/official/deepeval_metrics.py` + `scorers/llm_judge.py`）
- **Ragas**：`rag_quality`（faithfulness / context precision / context recall / answer relevancy，`metrics/official/ragas_metrics.py` + `scorers/rag_scorer.py`）
- **PyRIT**：`safety`（OWASP Agentic Top 10，A–D 严重度，`metrics/adapters/` 薄适配 + `scorers/safety_scorer.py`）
- **opa-py-wasm**：`tenant_isolation` / `access_control`（Rego 策略在浏览器/WASM 端可复算，薄适配）
- **OpenTelemetry**：`auditability` / `token_cost` / `latency`（trace 完整性校验 + metrics）。追踪体系（OTel 全链路 / Metrics / SLO / 告警）的完整设计见 [OBSERVABILITY.md](./OBSERVABILITY.md)；本条目仅描述评测侧如何消费其产出的数据，两座桥梁的全貌见 §13。
  - 在线主路径已接通：`engine/.../observability/eval_trace_collector.build_adapter_raw` 按 run_id 从进程内 `tracer` / `metrics` / `token_governor` 采集 adapter 原始数据，经 `eval_engine.set_adapter_raw_collector` 注入，由 `score_adapter_dimension` 归一化后写入 `JudgeEvalResult.dimensions`；触发入口为 `eval_engine.evaluate_run_otel(run_id)`（`evaluation/framework.py`），由 `run_executor` 在 run 结束（`RunTraceContext` 退出、run 根 span 已 end）后自动调用，受配置 `auto_eval_otel_enabled`（默认 `True`，`engine/config/settings.py`）控制，仅覆盖 OTel 取数的 `auditability` / `latency` / `token_cost` 三维度、不触发 L1 规则 / L2 LLM-judge（L2 为夜间非阻塞），经 `emit_dimension_score` 落库（单一事实来源，不新增发射路径），任一环节异常均 best-effort 降级、不阻断 run 主路径。去重：`evaluate_run_otel` 镜像成功后会标记该 run；若后续运维通过 API 手动对同一 run 调用 `evaluate_run`，会跳过 `auditability` / `latency` / `token_cost` 三个 adapter 维度的重复发射（L1/L2 仍正常镜像、内存缓存仍保留 adapter 结果供查询），避免同一 run 同维度在 Langfuse 产生重复 score 污染看板聚合。任一数据源缺失时该维度静默跳过（best-effort），不阻断评测；`reliability` / `tenant_isolation` / `access_control` 因运行时口径不匹配暂不接入在线路径，仍走离线/故障注入评测。
  - 各维度取数口径：`auditability` 校验 trace 完备性，run 根 span 必现（`phase=run`，`RunTraceContext` 与 `Phase28SixLayerSpanBuilder` 统一设置）；必填/可选属性校验仅作用于 `phase` 属于六层契约（run/supervisor/wave/node/replanner/reflection）的 span，trace 中混入的其他追踪 span（如 `security_gate` / embeddings / llm_gateway，无 `phase`）不属于六层完备性契约、不计入缺失，避免对正常 run 误报；run 层不参与 optional 检查（run 根 span 来源两条、属性集不一致）。`latency` 在线评的是**单 run 端到端时延相对 SLO 阈值的达成比**：优先取 trace 级 duration（run 根 span `duration_ms` 或 trace min/max 推算），`run_stats.duration_ms` 仅兜底；为与 adapter 接口对齐，单 run duration 填入 `p95` 字段，并不代表群体 p95 分位数；SLO 阈值按 run 的 `complexity_level` 取 `l1_p95_latency`(10s)/`l2_p95_latency`(60s)，l3 暂无独立 p95 SLO、复用 l2 的 60s 阈值；群体 p95 / 吞吐 / 容量极限仍由离线 locust 压测（`capacity_gate`）覆盖。`token_cost` 优先取 `metrics` 中由 `record_token_usage(run_id=...)` 回填的真实 LLM usage（run_executor 主路径已传 `run_id`），`token_governor` 粗估仅作无真实数据时的兜底。
  - 资源与生命周期：`MetricsCollector._run_metrics` 设有容量上限（`MAX_IN_MEMORY_RUN_METRICS=2000`，对齐 `OTelTracer` 的 trace 上限），超限时按插入顺序淘汰最旧记录；`_histograms` 同样设有滑动窗口上限（`MAX_IN_MEMORY_HISTOGRAM_SAMPLES=1000`，超出后保留最新样本），二者共同避免长期运行内存泄漏；run_executor 主路径 finally 块调用 `metrics.end_run` 回填终态与 `duration_ms`，使 `runs_active` gauge 准确反映在途 run 数，并恢复 run 完成时延/错误率告警（阈值门控，默认 p95 60s / 错误率 10%）。已结束 run 的指标在评测取数完成前不立即删除，由容量上限统一回收。同类内存防护还覆盖：`token_governor._budgets`（`MAX_IN_MEMORY_BUDGETS=2000`，主路径懒加载创建、`release()` 非必调，超限时按插入顺序淘汰最旧）与评测侧 `OnlineEvalEngine._run_evaluations` / `_otel_mirrored_runs`（`MAX_IN_MEMORY_RUN_EVALUATIONS=2000`，手动 `evaluate_run` 与 L3 HITL 结果写入后同样按插入顺序淘汰最旧），共同避免长期运行内存无界累积。
- **Chaos Toolkit**：`dynamic_replan` / `reliability`（故障注入验证恢复成功率）
- **locust**：`latency`（p50/p95/p99 + 吞吐 QPS + 容量极限，`eval/locust/locustfile.py` + `metrics/capacity.py`）
- **自研补全**：`dag_structure_diff`（`metrics/custom/`）为 L1 子检查 `dag_trace_diff` 提供 DAG 拓扑结构差分（`eval/l1_gate.py`），未聚合进 17 维能力评分；其 scorer 注册已按 P1-9 决策从 `build_scorer_registry()` 移除（原 `metric_kind=unknown` 被静默跳过，属注册但不生效的潜伏代码，违反 X-8 约束），`metrics/custom/dag_structure_diff.py` 仅保留为 L1 `dag_trace_diff` 子检查的 SSoT。

---

## 7. 生产闭环（Langfuse v4.88 self-hosted，best-effort）

`evaluation/langfuse_client.py` + `evaluation/drift.py` 承载生产侧质量闭环（Langfuse 为 L1 单一数据平面，所有 17 维分经 `emit_dimension_score` 唯一落库；本地 `latest-gate.json`（门禁决策）与派生的 `latest.json`（回归兼容形状）均为缓存镜像，维度分以 Langfuse 为准）：

- **HITL 人工标注**：
  - 入队：低分样本（score < 0.6）经 `eval/hitl.py` → `evaluation/langfuse_client.py` 推入 Langfuse v4.88 annotation queue，UI「Human annotation」栏可评审。
  - 实现统一：标注队列的增删查全部走 Langfuse v5 SDK 原生接口（`annotation_queues.*` / `scores.get_many`），`eval/hitl.py` 不再维护自研 HTTP 路径，消除 v3/v2 硬编码路径差异与两套实现冗余；`sync_hitl.py` 字段名同步适配 snake_case。
  - 回流：`reflow` 拉取队列 COMPLETED 项的人工分值（按 `queue_id` 过滤确保只取人工分），回写本地 jsonl `metadata.hitl`（`annotation_score` / `annotation_comment` / `annotation_passed` / `reviewed_at`），沉淀为 Golden 偏好信号。
  - v4.88 公共 API 限制 + 兜底：`GET /api/public/v3/scores` 列表投影裁剪了 `comment`/`config_id`/`queue_id`（经原始 HTTP、ClickHouse `default.scores`、SDK API 面三方比对确证为服务端既有行为，非重构回归），且无公开单条 score 详情端点；`fetch_scores(..., enrich=True)` 经 ClickHouse HTTP（仅回填 SDK 返回为 None 的字段）best-effort 补全，未配置/不可达时静默降级不阻断主流程。配置：`LANGFUSE_CLICKHOUSE_URL`（默认 `http://localhost:8123`）/ `LANGFUSE_CLICKHOUSE_USER` / `LANGFUSE_CLICKHOUSE_PASSWORD`（默认 `langfuse`/`langfuse`），`LANGFUSE_CLICKHOUSE_ENABLED=false` 显式关闭。
- **漂移检测**：`drift.py` 对比近 24h vs 前 24h 得分分布，z-score 判定（`|z| ≥ 2.0`，双边样本数 ≥5）触发告警。
- **Datasets 栏目同步**：
  - 背景（SDK v5 行为有依据）：`run_experiment.py` 向 Langfuse SDK v5 `run_experiment` 传入 `data=list[dict]` 时，SDK 使用 `LocalExperimentItem`（内存数据集），**不会**注册 Langfuse 托管数据集——只有传入 `DatasetItem` 或显式配置 `dataset_name` 才会填充 `experiment_dataset_id`（见 SDK `langfuse/_client/client.py` 取 dataset_id 的逻辑与 `experiment.py` 文档）。因此仅靠 experiment 运行，UI「Datasets」栏目恒为空，experiments 也不关联版本化数据集。
  - 修复：`eval/scripts/sync_datasets_to_langfuse.py`（幂等可重入）把 `eval/datasets/{l1,l2,l3}` 下全部样本注册为 Langfuse 托管数据集 `agentportcore-eval-{l1,l2,l3}`（当前 L1 2274 / L2 715 / L3 65 = 3054 条），底层走 `evaluation/langfuse_client.py` 三个幂等辅助函数：`find_dataset_id(name)`（按名查找，不存在返回 None）、`ensure_dataset(name, ...)`（按名创建/复用，返回 id）、`upsert_dataset_item(dataset_name, *, item_id, input, expected_output, metadata, source_trace_id)`（SDK 按 `id` 字段 upsert，重入安全，无需先查后删）。
  - 字段映射（`EvalSample` → dataset item）：`input`←`query`/`input_payload`、`expected_output`←`expected`、`metadata`←`{sample_id, level, tags, criteria, threshold, source_file}`，`source_trace_id`←`metadata.trace_id`（生产回放样本可回链原始 trace）。
  - 入口：`make eval-sync-datasets`（全量）或 `python eval/scripts/sync_datasets_to_langfuse.py --level l2`（指定 level）、`--dry-run`（只统计不上传）。数据集样本增删后重跑即可同步，重跑不产生重复 dataset / item。
- 生产闭环为 **best-effort**：Langfuse 不可达时不影响 L1 默认全绿。

### 7.1 Langfuse v4.88 UI 栏目接通状态

服务端采用 Langfuse v4.88（events-only 数据模型，根 trace 级属性存在 `events_core` 表 `is_app_root=1` 行上，公共 API 路径前缀与 v3 不同，SDK v5 原生方法自动适配）。经端到端真实流量（前端 dev → 产品 API → engine → Langfuse SDK v5 → ClickHouse）盘点，左侧各栏目状态如下（判定标准：SDK 对应资源 `list()` 可返回数据 / ClickHouse 对应表有非零行数 / 真实流量根 observation 携带对应维度字段）：

| 栏目 | 状态 | 数据来源 / 接通方式 |
|------|------|---------------------|
| Home / Dashboards | ✅ 自动 | 由 Tracing / Scores / Sessions 等数据自动聚合，无需单独写入 |
| Tracing | ✅ | 根 trace `trace_name=run.SwarmAgent`、子 span 全部继承属性（`run_executor.py` → `otel_tracer.py` 的 `propagate_attributes` 在根 observation 创建前进入上下文） |
| Sessions | ✅ | 根 observation 携带 `session_id`（run 级会话 id），UI 按此字段聚合 |
| Users | ✅ | 根 observation 携带 `user_id`（经 authz 解析的业务用户 id） |
| Scores | ✅ | 17 维分经 `emit_dimension_score` 唯一落库（5 万+ 条）。events-only 模式下 UI `scores.all` tRPC 在 ClickHouse 侧 JOIN `traces` 表回填展示字段，但 v4.88 无独立 `traces` 表 → 500；通过 `make eval-ensure-views` 幂等创建 `default.traces` 视图（映射 `events_core` 中 `is_app_root=1` 根行）修复 |
| Evaluators | ✅ | LLM-as-a-Judge evaluator 配置经 SDK 创建（3 个） |
| Human annotation | ✅ | `ensure_annotation_queue` + 低分样本入队（3 个队列），UI 可评审 / `reflow` 回流 |
| Experiments | ✅ | `run_experiment.py` 运行产生（24 条）；接入 Datasets 后可关联版本化数据集 |
| Prompts | ✅ | 项目提示词经 SDK 注册为 Prompt（5 个），UI 可版本化管理 |
| Datasets | ✅ | `sync_datasets_to_langfuse.py` 同步（3 数据集 / 3054 item），见上 |
| Topics | ⚠️ 需 UI 手动配置 | Langfuse Topics 为 Beta 功能（2026-11-24 发布），自托管 v4 需在 UI 点击「Set up topics」配置 facets / 模型 / 覆盖范围，**无法通过 SDK 自动启用**；trace 属性（tags/metadata）已就绪，配置后即可聚类 |
| Skills | ✅ | Langfuse Skills 是版本化文件包资源（`SkillMeta` + `create_version(files=...)`，skill 名取自 `SKILL.md` frontmatter，仅允许小写字母/数字/单连字符）。`make eval-sync-skills` 把 engine seed 的 7 个 Agent 能力（`agent_prompts_v20` 的 `system_prompt` + `tool_acl_v20` 的 block/allow 工具，来源 `engine/alembic/versions/a7b8c9d0e1f2_v30_swarm_seed_data.py`）注册为 skill 资源（每 skill 含 `SKILL.md`/`prompt.md`/`tool_acl.md` 3 文件），幂等可重入（已存在则跳过，`--force` 追加新版本） |
| Alerts / AI Gateway | ➖ 不适用 | 两者为平台运维配置（告警规则 / 网关路由），非评测数据产物，SDK v5 无对应数据写入命名空间，不在评测体系接通范围 |
| Playground | ➖ 交互式 UI | 为 UI 手动调试入口，无程序批量填充语义 |

> 栏目接通的根属性透传前提（`propagate_attributes`）：Langfuse v5 SDK 要求 trace 级属性（`user_id` / `session_id` / `tags` / `trace_name`）必须在**根 observation 创建前**进入上下文，才能被后续所有子 span 继承，进而驱动 Sessions / Users / Topics 等栏目。此逻辑位于 `engine/.../otel_tracer.py::run_attributes_context`（由 `run_executor.py` 在 run 开始时进入），已通过真实端到端消息验证全部 11 个 observation 属性正确透传，**前序会话的 trace_id 映射统一与属性传播改动无需再修改**。

---

## 8. 版本回归守门（Phase 3）

- `eval/scripts/regression_gate.py`：经 `EvaluationPipeline.run_regression()` 调度，候选版本 vs 基线对比，默认仅参考输出，`--block` 接入 CI 阻塞。
- 基线优先从 **Langfuse 数据平面** 拉取（`fetch_langfuse_baseline_report`，按 17 维白名单聚合 + 排除 capacity/locust 来源防污染），Langfuse 不可达时回退本地快照。
- `eval/scripts/capacity_gate.py`：经 `EvaluationPipeline.run_capacity()` 调度，locust 压测 p95 归一化到 `latency` 维并发射到 Langfuse，默认仅参考输出。
- 全量运行（非 `--only-l1`）由 `run_experiment.py` 自动存档 `eval/reports/snapshots/report-<时间戳>.json`（与 `latest.json` 同形状、同源派生，gitignored 本地工件），作为 Langfuse 不可用时的兜底基线；`--baseline-source=auto` 按「Langfuse → 本地快照」顺序尝试。
- `eval/scripts/verify_dataset.py`：校验数据集数量下限、维度覆盖、样本 Schema 合法性。

---

## 9. 双态编排增量覆盖

不重建评测体系，仅在现有三层上**增量**补充双态编排（DualState Orch）的专属覆盖：

- **tier_degrade 故障**（`fault-029` ~ `fault-032`）：验证四级阶梯规划（tier1 PlanMemory → tier2 固定模板 → tier3 Swarm → tier4 保底）的降级链断裂时能否正确兜底。
- **oscillation 故障**（`fault-033` ~ `fault-035`）：验证重规划震荡检测与抑制（Replanner S1–S4 防止死循环）。
- **dualstate-* 生产回放**（7 条 L2）：覆盖缓存复用 / 模板判定 / Swarm 切换 / 并行 wave 等关键路径。

---

## 10. 数据生成与维护（`eval/scripts/`，全部幂等可重入）

| 脚本 | 职责 |
|------|------|
| `gen_golden_traces.py` | 生成 L1 黄金轨迹 |
| `convert_tests_to_eval.py` | 把现有 pytest 用例转换为 L1 测试存在性样本 |
| `gen_protocol_contracts.py` | 生成 MCP / A2A / AG-UI 协议契约样本 |
| `extract_production_samples.py` | 从生产日志抽取 L2 样本 |
| `extract_memory_corpus.py` | 抽取记忆语料（memory 维度） |
| `gen_l2_samples.py` / `adversarial_augment.py` | 生成 / 对抗增强 L2 样本 |
| `gen_l3_samples.py` | 生成 L3 Golden + 故障注入样本 |
| `increment_l2.py` | 每周 ≥50 条 L2 增量（幂等） |
| `drift_monitor.py` | 得分漂移监控 |
| `verify_dataset.py` | 数据集终态校验 |
| `regression_gate.py` | 版本回归对比守门 |
| `capacity_gate.py` | locust 容量压测门禁（SUT 不可达优雅跳过） |
| `sync_datasets_to_langfuse.py` | 同步本地数据集到 Langfuse Datasets 栏目（幂等可重入，`make eval-sync-datasets`） |
| `sync_skills_to_langfuse.py` | 同步 engine seed 的 7 个 Agent 能力到 Langfuse Skills 栏目（幂等可重入，`make eval-sync-skills`；`--force` 追加新版本） |
| `ensure_langfuse_clickhouse_views.py` | 幂等创建 ClickHouse `default.traces` 视图，修复 events-only 模式下 UI Scores 栏目 `scores.all` 的 500（`make eval-ensure-views`；HTTP 环境变量优先，否则回退 docker exec） |

---

## 11. 终态验收（`make eval-check`，CI 门禁）

| 验收项 | 阈值 |
|--------|------|
| 数量下限 | L1 ≥ 90 · L2 ≥ 400 · L3 ≥ 58 |
| 维度覆盖 | ≥ 0.95（12 维项目目标标签每维 ≥5 条，由 `verify_dataset` 按 `eval/project_metrics` 校验） |
| L1 复现方差 | = 0（纯确定性） |
| L1 耗时 | ≤ 60s |
| 默认模式 | 全绿（pass 且 score ≥ 0.7） |
| L2 真实占比 | ≥ 0.60（`EVAL_USE_LLM=1` 时） |
| L3 一致性 | κ ≥ 0.7 |

### 当前样本规模与得分

数据集样本规模（当前值，随数据集维护漂移）：**L1 2274 / L2 715 / L3 65**，项目目标标签覆盖率 `coverage_ratio = 1.0`（12 维每维 ≥5 条，由 `verify_dataset` 按 `eval/project_metrics` 校验；此为样本标注维度，与 17 维能力评分维度是不同概念，见 5.1 节）。L1 中 2214 条由 `convert_tests_to_eval.py` 静态扫描测试树生成，删除/重命名测试后需重跑该脚本同步样本，否则 L1「测试存在性」校验击穿。

已提交的 `eval/reports/latest-gate.json` / `latest.json` 为**默认 L1-only 离线种子**（零外部依赖、零 LLM，由 `run_experiment --only-l1` 一次运行同源写出两份工件保证一致）：`data_source.authority=local_gate`，`decision=PASS` / `overall_pass=true`，L1 全绿（`l1.total=2274`、`fail_count=0`、`avg=1.0`），L2/L3 未运行（`layers={}`、分层分为 0），故加权 `total_score` 仅反映 L1 权重（`LAYER_WEIGHTS` 中 `l1=0.3`）；`dimensions` 留空（A1：17 维分唯一落库于 Langfuse，本地门禁报告不持副本）。接入 Langfuse 的全量运行会覆盖为实时数据（`authority=langfuse`、含维度分）。得分以文件实际内容为准，不硬编码。

默认（零外部依赖、零 LLM）模式的**设计目标**：`total_score = 1.0` 且 `overall_pass = true`（L1 全绿，L2/L3 无 gateway 时 SKIPPED 不阻塞），作为 PR 合并门禁基线；该目标由 `make eval-check` 的「默认全绿」验收项守护。`latest.json` 为最近运行快照，会随数据集维护与外部依赖接入状态变化，文档不硬编码其得分，以文件实际内容为准。

### CI 门禁（`.github/workflows/eval.yml`）
- `eval-l1-gate`：PR 必过（L1 确定性，≤60s）
- `eval-l2-nightly`：夜间 LLM-Judge，非阻塞
- `eval-full`：周日三层全量 + 快照归档

---

## 12. Makefile 命令

```bash
make eval-l1          # L1 确定性评测（PR 必过关卡，<=60s）
make eval-l2          # L2 LLM-Judge（默认兜底；EVAL_USE_LLM=1 启用真实 Judge）
make eval-l3          # L3 人工评审（Golden 预置分 + 故障注入判定）
make eval-all         # 三层全量评测，输出聚合报告（默认零外部依赖全绿）
make eval-check       # 终态验收校验（数量/覆盖/复现/全绿/真实占比/一致性）
make eval-increment   # L2 每周增量样本生成（幂等可重入）
make eval-regression  # 版本回归对比守门（最新快照 vs latest，仅参考；--block 需直接调脚本）
make eval-capacity    # locust 容量压测门禁（SUT 不可达优雅跳过）
make eval-sync-datasets  # 同步本地评测数据集到 Langfuse Datasets 栏目（幂等可重入）
make eval-sync-skills    # 同步项目 Agent 能力到 Langfuse Skills 栏目（幂等可重入）
make eval-ensure-views   # 幂等创建 ClickHouse default.traces 视图（修复 UI Scores 栏目 500）

EVAL_USE_LLM=1 make eval-l2          # 启用真实 LLM Judge
EVAL_USE_HARNESS=1 make eval-l1      # 对接 PlanBenchmarkHarness
```

---

## 13. 与可观测性（追踪）体系的关系

评测体系与可观测性体系（[OBSERVABILITY.md](./OBSERVABILITY.md)）是**消费者—生产者**关系：追踪体系产出 trace / metrics / SLO，评测体系的部分维度在线消费这些数据。两者经两座桥梁互通，但严格单向依赖，不形成循环。

### 13.1 桥梁 1：`eval_trace_collector` 取数 → adapter 维度在线评分

- 追踪侧的 `OTelTracer`（trace）与 `MetricsCollector`（run 指标 / token usage / latency）是数据生产者。
- `engine/infrastructure/observability/eval_trace_collector.build_adapter_raw(run_id)` 按 run_id 从进程内 `tracer` / `metrics` / `token_governor` 采集 adapter 原始数据。
- 经 `eval_engine.set_adapter_raw_collector` 注入评测引擎（**依赖倒置**：`evaluation` 包定义 collector 接口，`engine` 注入实现，评测内核不反向 import engine）。
- `run_executor` 在 run 结束后自动调用 `eval_engine.evaluate_run_otel(run_id)`（受 `auto_eval_otel_enabled` 控制，默认 `true`），仅覆盖 `auditability` / `latency` / `token_cost` 三维度，经 `emit_dimension_score` 唯一落库。
- 取数口径、六层完备性契约校验、去重规则见 §6 OpenTelemetry 条目；SLO 阈值定义见 [OBSERVABILITY.md §5](./OBSERVABILITY.md)。

### 13.2 桥梁 2：Langfuse 共享数据平面

- 追踪侧镜像 LLM 调用 span，评测侧镜像 17 维 score，二者通过同一 `run_id`（= `trace_id`）在 Langfuse trace 视图中关联。
- 评测的漂移检测（`drift.py`，`|z| ≥ 2.0`）与回归基线均从 Langfuse 拉取（§7 / §8）。

### 13.3 单向依赖保证

`evaluation` 包（能力评分内核）**不反向依赖** `engine`：通过 `PipelineHooks` / `set_l2_verifier` / `set_adapter_raw_collector` 注入实现解耦，保证内核包可独立测试与复现。追踪的取数器由 engine 侧实现并注入，符合「官方优先，自研兜底」与依赖倒置原则。两侧外部依赖（OTel / Langfuse / LLM）均为 best-effort 静默降级，默认零外部依赖下评测全绿、追踪内存模式可用。