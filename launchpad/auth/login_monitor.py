import logging
from collections import deque
from time import monotonic


logger = logging.getLogger(__name__)
_recent_failures: deque[float] = deque(maxlen=5)


def login_failed(stage: str, reason: str, *, status: int | None = None) -> None:
    logger.warning(
        "login_failed stage=%s reason=%s upstream_status=%s",
        stage,
        reason,
        status if status is not None else "none",
    )
    now = monotonic()
    _recent_failures.append(now)
    if (
        len(_recent_failures) == _recent_failures.maxlen
        and now - _recent_failures[0] <= 300
    ):
        logger.error("login_failure_spike failures=5 window_seconds=300")
        _recent_failures.clear()


def redact_auth_query(record: logging.LogRecord) -> bool:
    # Uvicorn passes the request target as the third access log argument.
    args = record.args
    if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
        path = args[2].partition("?")[0]
        if path.startswith("/auth/"):
            record.args = (*args[:2], path, *args[3:])
    return True
