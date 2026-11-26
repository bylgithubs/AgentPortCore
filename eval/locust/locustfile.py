"""容量压测场景（locust）。

默认打无鉴权的轻量端点 ``/health/ready``，用于 CI 冒烟容量基线；
真实容量压测可通过环境变量切换到业务路径：

- ``EVAL_CAPACITY_PATH``：请求路径，默认 ``/health/ready``
- ``EVAL_CAPACITY_METHOD``：``GET`` 或 ``POST``，默认 ``GET``
- ``EVAL_CAPACITY_PAYLOAD``：POST 时的 JSON 载荷字符串，默认空

受控环境运行，host 由 ``--host`` 传入。
"""

from __future__ import annotations

import json
import os

from locust import HttpUser, between, task

PATH = os.environ.get("EVAL_CAPACITY_PATH", "/health/ready")
METHOD = os.environ.get("EVAL_CAPACITY_METHOD", "GET").upper()
PAYLOAD = os.environ.get("EVAL_CAPACITY_PAYLOAD", "")


class CapacityUser(HttpUser):
    wait_time = between(0.05, 0.2)

    @task
    def hit(self) -> None:
        if METHOD == "POST":
            body: dict | None = None
            if PAYLOAD:
                try:
                    body = json.loads(PAYLOAD)
                except json.JSONDecodeError:
                    body = None
            self.client.post(PATH, json=body, name=PATH)
        else:
            self.client.get(PATH, name=PATH)
