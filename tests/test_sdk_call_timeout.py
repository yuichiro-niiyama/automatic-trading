import time

import pytest

from app.services.broker.sdk_call_timeout import run_with_opend_timeout


def test_run_with_opend_timeout_returns_fn_result() -> None:
    assert run_with_opend_timeout(lambda: 42, action="test", timeout_sec=1.0) == 42


def test_run_with_opend_timeout_raises_on_slow_call() -> None:
    def slow() -> int:
        time.sleep(0.15)
        return 1

    with pytest.raises(TimeoutError, match="slow_action"):
        run_with_opend_timeout(slow, action="slow_action", timeout_sec=0.05)