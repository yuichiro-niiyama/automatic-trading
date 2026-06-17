"""moomoo 注文行の変換・未決済数量計算ヘルパー。"""

import logging
import time
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional, Any, Protocol
from zoneinfo import ZoneInfo

from app.core.trading_constants import (
    CLOSE_ORDER_SYNC_ATTEMPTS,
    CLOSE_ORDER_SYNC_INTERVAL_SEC,
    MOOMOO_ORDER_STATUS_MAP,
    OPEN_ORDER_STATUSES,
)
from app.schemas.order import OrderResponse

logger = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")
_MOOMOO_TIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%d %H:%M:%S",
)


def map_moomoo_status(moomoo_status: str) -> str:
    """moomoo order_status を内部ステータスへ変換する。

    Args:
        moomoo_status: moomoo SDK の order_status 文字列。

    Returns:
        内部ステータス（FILLED / PENDING 等）。未登録時は PENDING。
    """
    return MOOMOO_ORDER_STATUS_MAP.get(moomoo_status, "PENDING")


def session_label(session: str) -> str:
    """注文セッションを表示ラベルへ変換する。

    Args:
        session: SDK の session 文字列（RTH / ETH / ALL 等）。

    Returns:
        日本語表示ラベル。未知の値はそのまま返す。
    """
    normalized = (session or "").upper()
    if normalized == "RTH":
        return "立会"
    if normalized == "ALL":
        return "全セッション"
    if normalized == "ETH":
        return "立会+市場前•後"
    if normalized == "NONE":
        return "指定なし"
    return session


def parse_moomoo_time(value: Any) -> Optional[datetime]:
    """moomoo の日時フィールドを ET timezone 付き datetime に変換する。

    SDK の create_time / updated_time は US 株では ET 基準の文字列
    （例: ``2021-09-06 10:17:52`` または ``2021-09-06 10:17:52.465``）で返る。

    Args:
        value: moomoo の日時フィールド（str / datetime / None）。

    Returns:
        ET タイムゾーン付き datetime。パース不能時は None。
    """
    if value is None:
        return None

    if isinstance(value, datetime):
        # 既に datetime の場合は ET へ正規化
        if value.tzinfo is None:
            return value.replace(tzinfo=ET)
        return value.astimezone(ET)

    text = str(value).strip()
    if not text or text.lower() in {"nat", "none", "nan"}:
        # pandas NaT 等の無効値
        return None

    for fmt in _MOOMOO_TIME_FORMATS:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=ET)
        except ValueError:
            continue

    try:
        # ISO 8601 形式のフォールバック
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=ET)
        return parsed.astimezone(ET)
    except ValueError:
        logger.warning("moomoo 日時のパースに失敗: %s", value)
        return None


def parse_moomoo_create_time(create_time_str: str) -> Optional[datetime]:
    """後方互換の create_time パーサ。

    Args:
        create_time_str: moomoo の create_time 文字列。

    Returns:
        ET タイムゾーン付き datetime。パース不能時は None。
    """
    return parse_moomoo_time(create_time_str)


def broker_row_to_response(row: dict) -> Optional[OrderResponse]:
    """moomoo 注文行を OrderResponse に変換する。

    Args:
        row: moomoo order_list_query の1行。

    Returns:
        変換成功時は OrderResponse。order_id が無い場合は None。
    """
    broker_order_id = str(row.get("order_id", ""))
    if not broker_order_id:
        # order_id 欠落行はスキップ
        return None

    moomoo_status = str(row.get("order_status", ""))
    internal_status = map_moomoo_status(moomoo_status)
    qty = Decimal(str(row.get("qty", 0) or 0))
    price = float(row.get("price", 0) or 0)
    dealt_qty = Decimal(str(row.get("dealt_qty", 0) or 0))
    dealt_avg = float(row.get("dealt_avg_price", 0) or 0)
    created_at = parse_moomoo_time(row.get("create_time"))
    updated_at = parse_moomoo_time(row.get("updated_time")) or created_at
    session = str(row.get("session", ""))

    return OrderResponse(
        broker_order_id=broker_order_id,
        symbol=str(row.get("code", "")),
        side=str(row.get("trd_side", "")),
        order_type=str(row.get("order_type", "NORMAL")),
        qty=qty,
        limit_price=Decimal(str(price)) if price > 0 else None,
        filled_qty=dealt_qty,
        filled_price=Decimal(str(dealt_avg)) if dealt_avg > 0 else None,
        status=internal_status,
        message=f"{moomoo_status} [{session_label(session)}]",
        created_at=created_at,
        updated_at=updated_at,
    )


def is_open_order_status(status: str) -> bool:
    """未決済ステータスか。

    Args:
        status: 内部ステータス文字列。

    Returns:
        OPEN_ORDER_STATUSES に含まれる場合 True。
    """
    return status in OPEN_ORDER_STATUSES


def pending_qty_for_symbol(orders: list[dict], symbol: str, side: str) -> float:
    """同一銘柄・方向の未約定数量を集計する。

    Args:
        orders: moomoo 注文行のリスト。
        symbol: 銘柄コード。
        side: BUY または SELL。

    Returns:
        未約定数量の合計。
    """
    total = 0.0
    for row in orders:
        if str(row.get("code", "")) != symbol:
            continue
        if str(row.get("trd_side", "")).upper() != side.upper():
            continue
        status = map_moomoo_status(str(row.get("order_status", "")))
        if not is_open_order_status(status):
            # 約定済み・キャンセル済みは未約定数量に含めない
            continue
        qty = float(row.get("qty", 0) or 0)
        dealt = float(row.get("dealt_qty", 0) or 0)
        total += max(0.0, qty - dealt)
    return total


def filter_open_orders(orders: list[dict]) -> list[dict]:
    """未決済注文のみ返す。

    Args:
        orders: moomoo 注文行のリスト。

    Returns:
        未決済ステータスの行のみを含む新規リスト。
    """
    result: list[dict] = []
    for row in orders:
        status = map_moomoo_status(str(row.get("order_status", "")))
        if is_open_order_status(status):
            result.append(row)
    return result


class OrderStatusSyncBroker(Protocol):
    """注文状態照会を行うブローカー。"""

    def sync_order_status(self, *, broker_order_id: str) -> list[dict]: ...


def sync_order_with_retry(
    broker: OrderStatusSyncBroker,
    broker_order_id: str,
    *,
    attempts: int = CLOSE_ORDER_SYNC_ATTEMPTS,
    interval_sec: float = CLOSE_ORDER_SYNC_INTERVAL_SEC,
) -> Optional[OrderResponse]:
    """決済注文の状態をリトライ付きで照会する。

    Args:
        broker: sync_order_status を実装するブローカー。
        broker_order_id: 照会対象の moomoo 注文 ID。
        attempts: 最大照会回数。
        interval_sec: リトライ間隔（秒）。

    Returns:
        約定または部分約定時は OrderResponse。タイムアウト時は最後の照会結果または None。
    """
    synced: Optional[OrderResponse] = None
    for attempt in range(max(attempts, 1)):
        rows = broker.sync_order_status(broker_order_id=broker_order_id)
        if rows and rows[0].get("status") != "error":
            synced = broker_row_to_response(rows[0])
            if synced.status in ("FILLED", "PARTIAL"):
                # 約定確認できたら即返却
                return synced
        if attempt < attempts - 1:
            # 次回照会まで待機
            time.sleep(interval_sec)
    return synced
