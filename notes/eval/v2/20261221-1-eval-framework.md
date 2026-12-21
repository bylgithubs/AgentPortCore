```
企业级多Agent平台评测与可观测一体化实施方案
适配：AgentPortCore（固定 DAG + 自主规划多 Agent 混合平台）
核心底座约定
- 追踪体系核心：Prometheus + Grafana（时序指标、SLO、告警、大盘）
- 评估体系核心：Langfuse v4（Trace 语义、评测集、Judge、人工评审、实验基线）
- 统一采集：OpenTelemetry
- 配置治理：Git 管理评测用例 / rubric；Nacos 管理运行时阈值、采样率、门禁开关

> 核心心智：一条 trace，两路消费。OTel 作为统一采集入口；原始 trace 树送入 Langfuse 做语义评估，结构化指标提取送入 Prometheus；Grafana 承载运维与 SLO 监控，Langfuse v4 作为 Agent 质量评估事实源。

## 1. 组件角色定位 & 边界
| 组件 | 角色定位 | 职责范围 | 明确边界 |
|---|---|---|---|
| OpenTelemetry Collector | 统一采集网关 | 接收 Agent 运行时 span、log、metric；过滤、批处理、路由分发 | 不做业务判断、不存储评估结果 |
| Prometheus | 时序指标存储 + 告警引擎 | 保存量化指标：延迟、错误率、调用量、重试、成本、评测通过率、Judge 统计指标，提供 SLO 告警 | 不存完整 trace、不做语义打分、不管理评测集 |
| Grafana | 可视化大盘、告警通知入口 | 面向研发、SRE、平台负责人：平台健康、门禁趋势、容量、异常告警 | 不维护 rubric、人工标注、评测基线对比 |
| Langfuse v4 | 评估体系核心 | 存储完整 trace 树、提示词、LLM 输入输出；管理数据集、rubric、LLM Judge、人工评审、实验对比、基线版本；输出语义评估得分 | 不作为通用配置中心；高频率机器指标告警不在此处承载 |
| AgentPortCore 运行时 | 业务源 | 输出标准化 OTel 语义 span：Agent 规划、工具调用、子 Agent 委托、状态机跳转、租约、断点事件 | 不直接写 Prometheus / Langfuse，统一走 OTel 链路 |
| 评测调度器（CI + 定时任务） | 执行控制器 | PR、发布、定时窗口触发 L1/L2/故障注入；调用 Langfuse 评估 API；评估统计指标回写到 Prometheus | 负责编排，不替代评估规则本身 |

## 2. 整体数据收集链路
```

AgentPortCore 运行时（OTel SDK）
↓
OTel Collector
├─→ 完整 Trace 树 → Langfuse v4（评估、人工评审、实验基线）
└─→ 提取结构化 Metric → Prometheus（时序指标、SLO、告警）

```

### 2.1 统一埋点规范（OTel）
所有 span 必须携带统一属性，用于跨系统关联：
- `trace_id`：全局唯一，作为 Langfuse 与 Prometheus 指标关联键
- `run_mode`：ci / batch_eval / production / chaos
- `agent_version`、`prompt_version`、`llm_model`、`workflow_id`
- `eval_case_id`：评测用例 ID（仅 CI / 批量评测）
- `eval_level`：L1 / L2 / L3 / chaos

Span 分类：
- 状态机流转、DAG 分支、任务租约、幂等校验
- 工具调用（MCP、业务接口）
- LLM 调用（规划、回答、Judge）
- 子 Agent 委托、跨 Agent 消息传递

### 2.2 流向 1：Langfuse v4 评估链路
Collector 投递完整 trace 到 Langfuse v4，承载：
1. 原始 trace 树：多 Agent 协作链路、工具调用顺序、输入输出原文
2. 数据集：黄金集、回归用例、线上回流候选 case
3. 评估项：
   - L1 断言结果：代码侧执行，结果绑定 trace 上报
   - L2：内置 LLM Judge + 自定义 rubric、多 judge 投票、置信度
   - L3：人工评审面板、标注、打标签、Judge 校准、Kappa 统计
4. 实验：版本对比、提示变更、模型切换对比，持久化基线

### 2.3 流向 2：Prometheus + Grafana 指标链路
OTel 从 span 提取结构化指标，示例：
- `agent_run_total{level="L1",result="pass/fail"}`
- `agent_judge_score{rubric="instruction_follow"}`
- `agent_latency_seconds`
- `agent_chaos_failure_total{type="deadlock/timeout/tool_error"}`
- `langfuse_judge_kappa`

Prometheus 持久化时序，Grafana 提供大盘、SLO 告警。

## 3. 分层评测实施方案
### L1：确定性零 LLM 评测
执行位置：CI 评测调度器 / Agent 运行时断言
执行逻辑：
- 读取 trace 结构化字段（schema、顺序、状态、权限、步数、成本）做断言
- 断言结果绑定 trace_id，上报 Langfuse 标记 L1 结果；同时通过率指标推送到 Prometheus
- 门禁策略：L1 任意用例断言失败 → 阻断 PR 合并
- 检索：Langfuse 按 `eval_level=L1` 筛选失败用例，关联 trace；Grafana 查看 L1 通过率趋势、失败分布、单用例耗时

### L2：LLM Judge 语义评测（Langfuse v4 核心）
执行位置：Langfuse 评估流水线
配置要点：
- 在 Langfuse 定义 rubric 评估卡：指令遵循、接地性、多 Agent 协作合理性、幻觉风险
- 独立 Judge 模型，支持多 judge 投票、输出置信度
- 绑定评测数据集批量评估，自动对比历史基线（Langfuse Experiment）
- 低置信度、异常得分自动打标签，进入人工评审队列

结果回流：
- 评估得分、置信度、Judge 一致性指标输出到 Prometheus
- 门禁策略：相对基线统计显著劣化 + 超过阈值 → 拦截发布；小幅波动告警，送入人工复核

展示划分：
- Grafana：L2 各项得分趋势、Judge 置信度分布、Judge 与人工 Kappa 曲线
- Langfuse：单条 trace 评估详情、Judge 理由、版本对比实验报表

### L3：人工评审 + 黄金集闭环
执行位置：Langfuse 人工评审面板
流程：
1. 来源：L2 低置信 case、线上抽样异常 case、故障注入高危 case
2. 标注人员在 Langfuse 内评审，打黄金真值；双人标注，记录分歧，计算 Kappa
3. 评审通过 case 回流数据集：
   - 可形式化断言：下沉补充 L1 用例
   - 语义类：作为 L2 Judge 校准样本
4. 标注结果版本绑定，作为后续 Judge 校准基线

展示：Grafana 展示人工评审堆积量、标注吞吐量、Kappa 一致性趋势；Langfuse 维护评审队列与黄金集。

### 专项：混沌故障注入评测
执行位置：独立混沌测试套件，同样走 OTel 埋点
注入场景：
- 工具层：超时、脏返回、报错、随机延迟
- Agent 通信层：消息丢失、乱序、Agent 实例失联
- 提示层：提示扰动、恶意注入、噪声干扰
- 调度层：并发抢占、租约抢占、资源耗尽

评估目标：验证降级策略、错误隔离、循环抑制、断点续跑、任务不丢失、错误不扩散。

门禁策略：
- 高危：死锁、无限循环、任务永久挂起、数据损坏 → 阻断发布
- 一般异常：延迟上升、局部重试、可自愈 → 告警留存报告，不阻断

展示：Grafana 大盘展示混沌测试成功率、各类异常发生次数；Langfuse 查看异常场景下 Agent 规划与降级行为。

### 线上评估 + 漂移检测闭环
执行方式：
- Nacos 控制采样比例，对生产 trace 采样，保留 trace_id
- 采样 trace 进入 Langfuse，自动执行 L1 + L2 评估
- Prometheus 持续监控得分分布、幻觉率、工具调用模式漂移
- 漂移超出阈值 → Grafana 告警；可疑 case 自动进入 Langfuse 人工评审候选池
- 人工确认后回流评测数据集，补充回归用例

边界：线上评估仅观测、告警、回流，不阻塞用户请求。

## 4. 展示与联合查询划分
### Grafana 看板（面向 SRE、平台负责人、运维）
1. 平台总览：Agent 调用量、延迟、错误率、成本 SLO
2. 评测门禁看板：L1 通过率、L2 得分趋势、Judge Kappa、混沌测试结果
3. 告警面板：L1 连续失败、L2 显著退化、漂移告警、异常传播告警
4. 资源与队列：Worker 堆积、LLM 调用队列、OTel 采集吞吐量

### Langfuse v4 面板（面向 Agent 开发、评测工程师）
1. Trace 详情：完整多 Agent 协作链路、每一步输入输出、工具调用
2. 数据集管理：黄金集、回归集、线上回流 case 管理
3. 评估报表：单维度得分分布、Judge 明细、人工评审队列
4. 实验对比：版本/提示词/模型变更前后质量对比基线
5. 校准报表：Judge 与人工标注一致性、rubric 变更影响

### 双向关联
通过 `trace_id` 关联：
- 在 Grafana 异常指标点，跳转至 Langfuse 对应 trace
- 在 Langfuse 异常评估 trace，查看 Grafana 对应时间窗口指标趋势

## 5. 工具链编排
- 采集：OpenTelemetry SDK + Collector
- 时序指标：Prometheus
- 大盘告警：Grafana
- 评估、trace 语义、Judge、人工评审、实验基线：Langfuse v4
- 评测用例、rubric：Git 版本管理
- 阈值、采样率、门禁开关、Judge 策略：Nacos 热配置
- 调度：CI（PR 触发 L1 + 轻量 L2）、定时任务（全量回归、混沌、线上重评）

## 6. 门禁判定逻辑（伪代码）
```

if L1 断言失败:
阻断合并，推送告警到 Grafana
else:
run L2 评估 in Langfuse
baseline_score = Langfuse 数据集历史基线
current_score = 本次评估聚合得分
delta = current_score - baseline_score
if delta < 阈值 and 统计检验显著:
阻断发布
elif 低置信 case 过多:
告警，送入 Langfuse 人工队列
else:
通过
混沌测试单独判定高危规则；线上采样只告警、回流，不阻断业务

```

## 7. 降级 & 回退策略
1. Langfuse v4 服务不可用：L2 门禁临时关闭，保留 L1 + 人工抽检；Prometheus/Grafana 指标链路独立继续工作
2. Judge 漂移、Kappa 过低：Nacos 关闭 L2 自动拦截，保留评估记录与人工复核
3. OTel 链路异常：降级为本地日志落盘，不阻断业务运行，评测链路延迟恢复

## 8. 迭代节奏
- PR：L1 必跑 + 小批量 L2 快速评估，结果写入 Langfuse，指标进 Prometheus
- 发布前：全量 L1 + L2 + 基础混沌集，Langfuse 生成实验对比报告
- 周/双周：人工校准 Judge、扩充黄金集、全量混沌测试
- 持续：生产采样、漂移监控、案例回流
```