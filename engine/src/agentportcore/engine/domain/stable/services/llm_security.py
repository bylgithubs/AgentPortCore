from __future__ import annotations

from agentportcore.engine.domain.ports.logger import LoggerPort


class _NullLogger(LoggerPort):
    def debug(self, msg: str, *args, **kwargs) -> None:
        pass

    def info(self, msg: str, *args, **kwargs) -> None:
        pass

    def warning(self, msg: str, *args, **kwargs) -> None:
        pass

    def error(self, msg: str, *args, **kwargs) -> None:
        pass

    def exception(self, msg: str, *args, **kwargs) -> None:
        pass


_logger: LoggerPort = _NullLogger()


def set_logger(logger: LoggerPort) -> None:
    global _logger
    _logger = logger
