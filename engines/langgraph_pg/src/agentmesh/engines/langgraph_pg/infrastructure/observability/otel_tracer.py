from agentmesh.shared.observability.tracer import start_span
from agentmesh.engines.langgraph_pg.infrastructure.observability import prometheus_metrics as pm


class DefaultObservability:
    def start_span(self, name: str, attributes: dict | None = None):
        return start_span(name, attributes)

    _COUNTER_MAP = {
        "agentmesh_runs_created": "run_created",
        "agentmesh_runs_completed": "run_completed",
        "agentmesh_runs_failed": "run_failed",
        "agentmesh_runs_retrying": "run_retrying",
        "agentmesh_runs_cancelled": "run_cancelled",
    }

    def incr_metric(self, name: str, value: float = 1.0, labels: dict[str, str] | None = None):
        attr = self._COUNTER_MAP.get(name)
        if not attr or not hasattr(pm, attr):
            return
        counter = getattr(pm, attr)
        if labels:
            counter.labels(**labels).inc(value)
        else:
            counter.inc(value)

    def log(self, level: str, message: str, **kwargs):
        import loguru
        extra = ", ".join(f"{k}={v}" for k, v in kwargs.items())
        msg = f"{message} ({extra})" if kwargs else message
        getattr(loguru.logger, level.lower(), loguru.logger.info)(msg)