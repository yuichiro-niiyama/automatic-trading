"""通知サービス。

注文成立・損切発動・緊急停止などの重要イベントをログとコンソールに出力する。
将来の Slack/Email 拡張を想定したインターフェースを備える。
"""

import logging
from abc import ABC, abstractmethod
from enum import Enum
from typing import Optional, Any

logger = logging.getLogger("automatic-trading.notification")


class NotificationEvent(str, Enum):
    """通知イベント種別。"""

    ORDER_FILLED = "ORDER_FILLED"
    ORDER_REJECTED = "ORDER_REJECTED"
    ORDER_PENDING = "ORDER_PENDING"
    STOP_LOSS_TRIGGERED = "STOP_LOSS_TRIGGERED"
    TAKE_PROFIT_TRIGGERED = "TAKE_PROFIT_TRIGGERED"
    EMERGENCY_STOP_ACTIVATED = "EMERGENCY_STOP_ACTIVATED"
    EMERGENCY_STOP_DEACTIVATED = "EMERGENCY_STOP_DEACTIVATED"
    DAILY_LOSS_LIMIT_REACHED = "DAILY_LOSS_LIMIT_REACHED"
    POSITION_CLOSED = "POSITION_CLOSED"


class NotificationBackend(ABC):
    """通知バックエンドの抽象基底クラス。"""

    @abstractmethod
    def send(self, event: NotificationEvent, message: str, details: Optional[dict[str, Any]] = None) -> None:
        """通知を送信する。

        Args:
            event: イベント種別。
            message: 通知本文。
            details: 追加の詳細データ。
        """


class ConsoleNotificationBackend(NotificationBackend):
    """コンソール（logging）通知バックエンド。"""

    def send(self, event: NotificationEvent, message: str, details: Optional[dict[str, Any]] = None) -> None:
        """ログにイベントを出力する。

        Args:
            event: イベント種別。
            message: 通知本文。
            details: 追加の詳細データ。
        """
        extra = details or {}
        log_message = f"[{event.value}] {message}"
        if extra:
            log_message += f" | details={extra}"

        # 重大イベントは warning、それ以外は info で出力する。
        if event in (NotificationEvent.EMERGENCY_STOP_ACTIVATED, NotificationEvent.DAILY_LOSS_LIMIT_REACHED):
            logger.warning(log_message)
        elif event in (NotificationEvent.ORDER_REJECTED, NotificationEvent.STOP_LOSS_TRIGGERED):
            logger.warning(log_message)
        else:
            logger.info(log_message)


class NotificationService:
    """通知の送信を管理するサービス。

    複数バックエンドへの一斉送信をサポートする。
    """

    def __init__(self, backends: Optional[list[NotificationBackend]] = None) -> None:
        """通知バックエンド一覧で初期化する。

        Args:
            backends: 使用する通知バックエンドのリスト。省略時は ConsoleNotificationBackend のみ。
        """
        self._backends: list[NotificationBackend] = backends or [ConsoleNotificationBackend()]

    def add_backend(self, backend: NotificationBackend) -> None:
        """通知バックエンドを追加する。

        Args:
            backend: 追加するバックエンド。
        """
        self._backends.append(backend)
    def notify(self, event: NotificationEvent, message: str, details: Optional[dict[str, Any]] = None) -> None:
        """全バックエンドに通知を送信する。

        1 つのバックエンドが失敗しても他は継続する（例外はログのみ）。

        Args:
            event: イベント種別。
            message: 通知本文。
            details: 追加の詳細データ。
        """
        for backend in self._backends:
            try:
                backend.send(event, message, details)
            except Exception:
                logger.exception("Notification backend failed: %s", backend.__class__.__name__)
