"""エントリー戦略の紐付けと損切後の再エントリー抑制。"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

_lock = threading.Lock()

_DEFAULT_COOLDOWN_MIN = 45
_entry_by_symbol: dict[str, dict[str, str]] = {}
_stop_loss_cooldown_until: dict[str, datetime] = {}


def record_entry(symbol: str, strategy_name: Optional[str], strategy_type: Optional[str]) -> None:
    """約定したエントリー注文の戦略を銘柄に紐付ける。"""
    if not symbol or not strategy_name:
        return
    with _lock:
        _entry_by_symbol[symbol] = {
            "strategy_name": strategy_name,
            "strategy_type": strategy_type or "",
        }


def get_entry(symbol: str) -> Optional[dict[str, str]]:
    """銘柄に紐づく直近エントリー戦略を返す。"""
    with _lock:
        return _entry_by_symbol.get(symbol)


def clear_entry(symbol: str) -> None:
    """ポジション解消後に紐付けを削除する。"""
    with _lock:
        _entry_by_symbol.pop(symbol, None)


def record_stop_loss(symbol: str, cooldown_minutes: int = _DEFAULT_COOLDOWN_MIN) -> None:
    """損切発動後、同一銘柄の新規エントリーを一定時間ブロックする。"""
    if not symbol:
        return
    until = datetime.now(timezone.utc) + timedelta(minutes=cooldown_minutes)
    with _lock:
        _stop_loss_cooldown_until[symbol] = until
        _entry_by_symbol.pop(symbol, None)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _cooldown_remaining(until: datetime) -> tuple[bool, str]:
    now = datetime.now(timezone.utc)
    until = _as_utc(until)
    if now >= until:
        return False, ""
    remaining = int((until - now).total_seconds() // 60) + 1
    return True, f"損切後クールダウン中（あと約{remaining}分）"


def is_entry_blocked(
    symbol: str,
    *,
    db: Optional[Session] = None,
    cooldown_minutes: int = _DEFAULT_COOLDOWN_MIN,
) -> tuple[bool, str]:
    """損切後クールダウン中なら (True, 理由) を返す。

    メモリ上の状態に加え、DB の直近損切イベントからも復元する（再起動後も有効）。
    """
    with _lock:
        until = _stop_loss_cooldown_until.get(symbol)
    if until is not None:
        blocked, reason = _cooldown_remaining(until)
        if blocked:
            return True, reason
        with _lock:
            _stop_loss_cooldown_until.pop(symbol, None)

    if db is not None and cooldown_minutes > 0:
        from app.repositories.trade_analytics_repository import TradeAnalyticsRepository

        since = datetime.now(timezone.utc) - timedelta(minutes=cooldown_minutes + 5)
        sl_at = TradeAnalyticsRepository(db).latest_stop_loss_at(symbol, since=since)
        if sl_at is not None:
            until = _as_utc(sl_at) + timedelta(minutes=cooldown_minutes)
            blocked, reason = _cooldown_remaining(until)
            if blocked:
                with _lock:
                    _stop_loss_cooldown_until[symbol] = until
                return True, reason

    return False, ""
