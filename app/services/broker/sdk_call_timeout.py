"""moomoo SDK の同期呼び出しに上限時間を設ける（OpenD 未起動時の API ハング防止）。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from typing import Callable, TypeVar

from app.core.trading_constants import BROKER_SDK_CALL_TIMEOUT_SEC

T = TypeVar("T")

_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="moomoo-sdk")


def run_with_opend_timeout(
    fn: Callable[[], T],
    *,
    action: str,
    timeout_sec: float | None = None,
) -> T:
    """別スレッドで fn を実行し、制限時間を超えたら TimeoutError を投げる。

    Args:
        fn: OpenD / moomoo SDK を呼ぶ同期関数。
        action: ログ・エラーメッセージ用のアクション名。
        timeout_sec: 秒。未指定時は BROKER_SDK_CALL_TIMEOUT_SEC。

    Returns:
        fn の戻り値。

    Raises:
        TimeoutError: OpenD 応答待ちが上限を超えた場合。
    """
    limit = timeout_sec if timeout_sec is not None else BROKER_SDK_CALL_TIMEOUT_SEC
    future = _EXECUTOR.submit(fn)
    try:
        return future.result(timeout=limit)
    except FuturesTimeoutError as exc:
        raise TimeoutError(
            f"{action} timed out after {limit}s waiting for OpenD",
        ) from exc