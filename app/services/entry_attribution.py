"""エントリー戦略の紐付けと損切後の再エントリー抑制。"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

from app.core.trading_constants import ENTRY_COOLDOWN_AFTER_STOP_LOSS_MIN

_lock = threading.Lock()
_entry_by_symbol: dict[str, dict[str, str]] = {}
_stop_loss_cooldown_until: dict[str, datetime] = {}


def record_entry(symbol: str, strategy_name: str | None, strategy_type: str | None) -> None:
    """約定したエントリー注文の戦略を銘柄に紐付ける。"""
    if not symbol or not strategy_name:
        return
    with _lock:
        _entry_by_symbol[symbol] = {
            "strategy_name": strategy_name,
            "strategy_type": strategy_type or "",
        }


def get_entry(symbol: str) -> dict[str, str] | None:
    """銘柄に紐づく直近エントリー戦略を返す。"""
    with _lock:
        return _entry_by_symbol.get(symbol)


def clear_entry(symbol: str) -> None:
    """ポジション解消後に紐付けを削除する。"""
    with _lock:
        _entry_by_symbol.pop(symbol, None)


def record_stop_loss(symbol: str, cooldown_minutes: int = ENTRY_COOLDOWN_AFTER_STOP_LOSS_MIN) -> None:
    """損切発動後、同一銘柄の新規エントリーを一定時間ブロックする。"""
    if not symbol:
        return
    until = datetime.now(timezone.utc) + timedelta(minutes=cooldown_minutes)
    with _lock:
        _stop_loss_cooldown_until[symbol] = until
        _entry_by_symbol.pop(symbol, None)


def is_entry_blocked(symbol: str) -> tuple[bool, str]:
    """損切後クールダウン中なら (True, 理由) を返す。"""
    with _lock:
        until = _stop_loss_cooldown_until.get(symbol)
    if until is None:
        return False, ""
    now = datetime.now(timezone.utc)
    if now >= until:
        with _lock:
            _stop_loss_cooldown_until.pop(symbol, None)
        return False, ""
    remaining = int((until - now).total_seconds() // 60) + 1
    return True, f"損切後クールダウン中（あと約{remaining}分）"
