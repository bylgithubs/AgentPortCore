"""AgentPortCore 评测集体系。

三层结构与现有评估引擎 ``evaluation_framework.EvaluationLevel`` 对齐：
  - L1: 确定性评测集（规则 / 轨迹差分 / 协议契约）
  - L2: LLM-Judge 评测集（生产回放 / 对抗扩增 / 记忆语料）
  - L3: 人工评审评测集（Golden 场景 / 故障注入）
"""

from __future__ import annotations

import os

EVAL_ROOT = os.path.dirname(os.path.abspath(__file__))
DATASETS_DIR = os.path.join(EVAL_ROOT, "datasets")
SCRIPTS_DIR = os.path.join(EVAL_ROOT, "scripts")
