from agentmesh.shared.logging.logger import get_logger
from agentmesh.shared.observability.metrics import incr_metric
from agentmesh.shared.observability.tracer import start_span


class DefaultObservability:
    def __init__(self):
        self.logger = get_logger()

    def start_span(self, name: str, attributes: dict | None = None):
        return start_span(name, attributes)

    def incr_metric(self, name: str, value: float = 1.0, labels: dict[str, str] | None = None):
        incr_metric(name, value, labels)

    def log(self, level: str, message: str, **kwargs):
        extra = ", ".join(f"{k}={v}" for k, v in kwargs.items())
        msg = f"{message} ({extra})" if kwargs else message
        getattr(self.logger, level.lower(), self.logger.info)(msg)
