class DefaultSandbox:
    async def create_session(self, **kwargs) -> str:
        import uuid

        return f"sandbox-{uuid.uuid4().hex[:8]}"

    async def exec(self, session_id: str, command: str, **kwargs) -> dict:
        return {"stdout": "", "stderr": "", "exit_code": 0}

    async def destroy(self, session_id: str) -> None:
        pass
