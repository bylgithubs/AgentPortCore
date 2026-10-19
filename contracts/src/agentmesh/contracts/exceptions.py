class EngineError(Exception):
    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.message = message
        self.code = code


class RunNotFoundError(EngineError):
    def __init__(self, run_id: str):
        super().__init__(f"Run not found: {run_id}", code="RUN_NOT_FOUND")
        self.run_id = run_id


class RunFailedError(EngineError):
    def __init__(self, run_id: str, reason: str | None = None):
        super().__init__(f"Run failed: {run_id} - {reason or 'unknown'}", code="RUN_FAILED")
        self.run_id = run_id
        self.reason = reason


class RunCancelledError(EngineError):
    def __init__(self, run_id: str):
        super().__init__(f"Run cancelled: {run_id}", code="RUN_CANCELLED")
        self.run_id = run_id


class EngineUnavailableError(EngineError):
    def __init__(self, engine_url: str):
        super().__init__(f"Engine unavailable: {engine_url}", code="ENGINE_UNAVAILABLE")
        self.engine_url = engine_url
