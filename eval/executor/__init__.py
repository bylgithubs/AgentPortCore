"""Langfuse v4 external code-eval executor（自托管在线执行器）。

实现 Langfuse ``LANGFUSE_CODE_EVAL_DISPATCHER=external`` 契约：
worker 将平台 code evaluator 源码 + 观测变量 POST 到本服务，本服务在
完整 engine 运行时中执行用户代码的 ``evaluate(ctx)`` 并返回 scores。

口径与本地离线 L1 完全一致（复用 ``eval.l1_gate`` 单一事实源），
确保 v4 落库测量与 CI 门禁判定无双轨。
"""