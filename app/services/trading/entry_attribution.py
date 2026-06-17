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
_stop_loss_block_side: dict[str, str] = {}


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


def record_stop_loss(
    symbol: str,
    cooldown_minutes: int = _DEFAULT_COOLDOWN_MIN,
    *,
    blocked_entry_side: str = "BUY",
) -> None:
    """損切発動後、同一銘柄の新規エントリー（建玉方向）を一定時間ブロックする。

    Args:
        blocked_entry_side: ブロックする新規建玉の side。ロング損切後は BUY、ショート損切後は SELL。
    """
    if not symbol:
        return
    until = datetime.now(timezone.utc) + timedelta(minutes=cooldown_minutes)
    with _lock:
        _stop_loss_cooldown_until[symbol] = until
        _stop_loss_block_side[symbol] = blocked_entry_side.upper()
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
    entry_side: str = "BUY",
) -> tuple[bool, str]:
    """損切後クールダウン中なら (True, 理由) を返す。

    entry_side は新規建玉の注文 side（ロング=BUY、ショート=SELL）。
    """
    want = entry_side.upper()
    with _lock:
        until = _stop_loss_cooldown_until.get(symbol)
        block_side = _stop_loss_block_side.get(symbol, "BUY")
    if until is not None and block_side == want:
        blocked, reason = _cooldown_remaining(until)
        if blocked:
            return True, reason
        with _lock:
            _stop_loss_cooldown_until.pop(symbol, None)
            _stop_loss_block_side.pop(symbol, None)

    if db is not None and cooldown_minutes > 0:
        from app.repositories.trade_analytics_repository import TradeAnalyticsRepository

        since = datetime.now(timezone.utc) - timedelta(minutes=cooldown_minutes + 5)
        repo = TradeAnalyticsRepository(db)
        sl_at = repo.latest_stop_loss_at(symbol, since=since)
        if sl_at is not None:
            # 直近損切の決済 side からブロック対象を推定
            sl_event = repo.latest_stop_loss_event(symbol, since=since)
            inferred_block = "BUY"
            if sl_event is not None:
                inferred_block = "SELL" if (sl_event.side or "").upper() == "BUY" else "BUY"
            if inferred_block == want:
                until = _as_utc(sl_at) + timedelta(minutes=cooldown_minutes)
                blocked, reason = _cooldown_remaining(until)
                if blocked:
                    with _lock:
                        _stop_loss_cooldown_until[symbol] = until
                        _stop_loss_block_side[symbol] = inferred_block
                    return True, reason

    return False, ""
