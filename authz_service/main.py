from __future__ import annotations

import os

import uvicorn


def main() -> None:
    host = os.getenv("AUTHZ_SERVICE_HOST", "0.0.0.0")
    port = int(os.getenv("AUTHZ_SERVICE_PORT", "5052"))
    uvicorn.run("authz_service.app:create_app", factory=True, host=host, port=port)


if __name__ == "__main__":
    main()
