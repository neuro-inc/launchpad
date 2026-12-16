import logging
from collections import deque
from unittest.mock import patch

import pytest

from launchpad.auth import login_monitor


def test_repeated_failures_raise_one_alert_per_group(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        patch.object(login_monitor, "_recent_failures", deque(maxlen=5)),
        patch.object(
            login_monitor, "monotonic", side_effect=[0, 301, 302, 303, 304, 305, 306]
        ),
    ):
        for _ in range(5):
            login_monitor.login_failed("callback", "missing_verifier")
        assert "login_failure_spike" not in caplog.text
        login_monitor.login_failed("handoff", "missing_nonce")
        login_monitor.login_failed("callback", "missing_code")
    assert caplog.text.count("login_failure_spike") == 1
    assert caplog.records[-2].levelno == logging.ERROR


@pytest.mark.parametrize("path", ["/auth/callback", "/auth/static-hostname/finish"])
def test_access_logs_omit_auth_query(path: str) -> None:
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("client", "GET", f"{path}?code=private&state=private", "1.1", 403),
        None,
    )
    assert login_monitor.redact_auth_query(record)
    assert record.getMessage() == f'client - "GET {path} HTTP/1.1" 403'
