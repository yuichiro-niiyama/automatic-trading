"""moomoo 履歴から実現損益を再構築する。

ローカル DB には約定を保存しないため、正式注文履歴を時系列で走査し、
銘柄ごとの平均建値（FIFO 相当）でクローズ取引の実現損益を算出する。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Optional

from app.services.pnl import market_time

if TYPE_CHECKING:
    from app.services.pnl.service import PnlService


class PnlRealizedCalculator:
    """注文履歴からクローズ取引・実現損益を算出する。"""

    def __init__(self, service: PnlService) -> None:
        """Args:
            service: ブローカー生成に必要な PnlService 本体。
        """
        self._svc = service

    def collect_closed_trades(
        self,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> list[dict[str, object]]:
        """moomoo 正式注文履歴からクローズ取引を再構築する。

        Args:
            start_date: この取引日以降のクローズのみ返す。None は下限なし。
            end_date: この取引日以前のクローズのみ返す。None は上限なし。

        Returns:
            {"symbol", "realized_pl"} のリスト（1クローズ = 1要素）。
        """
        broker = self._svc._make_broker()
        resp = broker.get_orders(history=True)
        if resp.status != "ok":
            return []

        # 約定済み注文のみ抽出（部分約定・取消は除外）
        filtered: list[dict[str, object]] = []
        for row in resp.orders:
            status = str(row.get("order_status", ""))
            dealt_qty = int(float(row.get("dealt_qty", 0) or 0))
            dealt_price = Decimal(str(row.get("dealt_avg_price", 0) or 0))
            if "FILLED" not in status or dealt_qty <= 0 or dealt_price <= 0:
                continue
            updated_at = market_time.parse_broker_et_time_to_utc(str(row.get("updated_time", "")))
            if updated_at is None:
                continue
            filtered.append({
                "symbol": str(row.get("code", "")),
                "side": str(row.get("trd_side", "")).upper(),
                "qty": dealt_qty,
                "price": dealt_price,
                "updated_at": updated_at,
            })
        # 時系列順に処理しないと平均建値が狂う
        filtered.sort(key=lambda x: (x["updated_at"], x["symbol"]))

        # 銘柄ごとの仮想ポジション（qty: 正=ロング, 負=ショート）
        position_qty: dict[str, int] = {}
        position_avg: dict[str, Decimal] = {}
        closed: list[dict[str, object]] = []

        for row in filtered:
            symbol = str(row["symbol"])
            side = str(row["side"])
            qty = int(row["qty"])
            price = Decimal(str(row["price"]))
            # 約定時刻を ET 4:00 区切りの取引日に変換（期間フィルタ用）
            trade_date = market_time.market_date_from_utc(row["updated_at"])

            current_qty = int(position_qty.get(symbol, 0))
            current_avg = position_avg.get(symbol, Decimal("0"))
            remaining = qty

            if side == "BUY":
                # ショート建玉がある場合、買いはまず買戻し（ショート決済）
                if current_qty < 0:
                    close_qty = min(abs(current_qty), remaining)
                    # ショートの実現損益 = (建値 - 買戻し価格) × 数量
                    realized = (current_avg - price) * close_qty
                    in_start = start_date is None or trade_date >= start_date
                    in_end = end_date is None or trade_date <= end_date
                    if in_start and in_end:
                        closed.append({"symbol": symbol, "realized_pl": realized})
                    current_qty += close_qty
                    remaining -= close_qty
                # 余った数量はロングの新規建玉または増し玉
                if remaining > 0:
                    if current_qty > 0:
                        # 加重平均で建値を更新
                        total_cost = current_avg * current_qty + price * remaining
                        current_qty += remaining
                        current_avg = total_cost / current_qty
                    else:
                        current_qty = remaining
                        current_avg = price

            elif side == "SELL":
                # ロング建玉がある場合、売りはまず決済
                if current_qty > 0:
                    close_qty = min(current_qty, remaining)
                    # ロングの実現損益 = (売値 - 建値) × 数量
                    realized = (price - current_avg) * close_qty
                    in_start = start_date is None or trade_date >= start_date
                    in_end = end_date is None or trade_date <= end_date
                    if in_start and in_end:
                        closed.append({"symbol": symbol, "realized_pl": realized})
                    current_qty -= close_qty
                    remaining -= close_qty
                # 余った数量はショートの新規建玉または増し玉
                if remaining > 0:
                    if current_qty < 0:
                        total_cost = current_avg * abs(current_qty) + price * remaining
                        current_qty -= remaining
                        current_avg = total_cost / abs(current_qty)
                    else:
                        current_qty = -remaining
                        current_avg = price

            # フラットになったら建値をリセット
            if current_qty == 0:
                current_avg = Decimal("0")
            position_qty[symbol] = current_qty
            position_avg[symbol] = current_avg

        return closed

    def compute_realized_for_today(self) -> Decimal:
        """本取引日の実現損益合計。

        Returns:
            ET 4:00 区切りの「今日」に発生したクローズの実現損益合計。
        """
        today = market_time.market_today()
        closed = self.collect_closed_trades(start_date=today, end_date=today)
        return sum((Decimal(str(t["realized_pl"])) for t in closed), Decimal("0"))
