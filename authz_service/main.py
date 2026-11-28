from __future__ import annotations

import os

import uvicorn

from .app import create_app

# 模块级 app: 供静态/IDE 启动方式 `uvicorn authz_service.main:app --host 0.0.0.0 --port 5052 --reload` 使用。
# create_app() 仅构造 app 并注册 lifespan，网络调用在 lifespan 内执行，导入时无副作用。
app = create_app()


def main() -> None:
    host = os.getenv("AUTHZ_SERVICE_HOST", "0.0.0.0")
    port = int(os.getenv("AUTHZ_SERVICE_PORT", "5052"))
    uvicorn.run("authz_service.app:create_app", factory=True, host=host, port=port)


if __name__ == "__main__":
    main()