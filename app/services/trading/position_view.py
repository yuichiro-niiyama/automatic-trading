"""ブローカー建玉・口座残高の読み取りと PaperPosition 表示変換。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import TYPE_CHECKING, Optional

from app.schemas.position import PaperPositionResponse, PaperPositionSummaryResponse

if TYPE_CHECKING:
    from app.services.trading.service import TradingService


def safe_decimal(value: object) -> Optional[Decimal]:
    """数値を Decimal へ安全に変換する。

    Args:
        value: 変換対象（None・非数値・非有限値は None を返す）。

    Returns:
        有限な Decimal、変換不能時は None。
    """
    if value is None:
        return None
    try:
        d = Decimal(str(value))
        if not d.is_finite():
            return None
        return d
    except Exception:
        return None


class TradingPositionView:
    """BrokerGateway からポジション・資金情報を取得し API 用に整形する。"""

    def __init__(self, service: TradingService) -> None:
        """Args:
            service: 親 TradingService。
        """
        self._service = service

    def fetch_position_qty(self, symbol: str) -> float:
        """銘柄のブローカー建玉数量を返す。

        Args:
            symbol: 銘柄コード。

        Returns:
            建玉数量（正=ロング、負=ショート）。取得失敗・未保有時は 0.0。
        """
        resp = self._service.broker.get_positions()
        if resp.status != "ok":
            return 0.0
        # ブローカー応答から該当銘柄の建玉数量を検索
        for bp in resp.positions:
            if str(bp.get("code", "")) == symbol:
                return float(bp.get("qty", 0) or 0)
        return 0.0

    def fetch_prices(self, symbol: str) -> tuple[float, Optional[float], Optional[float]]:
        """銘柄の現在価格を返す（ランタイムスナップショット優先）。

        Args:
            symbol: 銘柄コード。

        Returns:
            (現在価格, bid, ask) のタプル。bid/ask は未使用のため常に None。
        """
        # ループ内でキャッシュした価格があればブローカー照会を省略
        snapshot = self._service.runtime_snapshot
        if snapshot and snapshot.price_by_symbol:
            snapshot_price = snapshot.price_by_symbol.get(symbol, 0.0)
            if snapshot_price > 0:
                return snapshot_price, None, None
        prices = self._service.broker.get_current_prices([symbol])
        return prices.get(symbol, 0.0), None, None

    def fetch_available_cash_usd(self) -> float:
        """米国株注文の資金チェック用。口座残高は USD 建てで取得する。

        Returns:
            利用可能現金（USD）。取得失敗時は 0.0。
        """
        snapshot = self._service.runtime_snapshot
        if snapshot and snapshot.available_cash is not None:
            return snapshot.available_cash
        account = self._service.broker.get_account_information(currency="USD")
        if account.status == "ok" and account.funds:
            funds = account.funds[0]
            raw = funds.get("available_cash") or funds.get("cash", 0) or 0
            try:
                return float(raw)
            except (ValueError, TypeError):
                return 0.0
        return 0.0

    def get_broker_positions(self) -> PaperPositionSummaryResponse:
        """ブローカー建玉を PaperPositionSummaryResponse 形式で返す。

        Returns:
            ポジション一覧・時価総額・口座サマリを含むレスポンス。
        """
        broker_resp = self._service.broker.get_positions()
        if broker_resp.status != "ok":
            return PaperPositionSummaryResponse(
                positions=[],
                total_market_value=Decimal("0"),
                available_cash=Decimal("0"),
                message=f"Broker position fetch failed: {broker_resp.message}",
            )

        auto_trade_disabled_symbols = self._service.position_repo.get_auto_trade_disabled_symbols()
        pos_responses: list[PaperPositionResponse] = []
        total_market_value = Decimal("0")

        # 各建玉行を API レスポンス形式に変換
        for bp in broker_resp.positions:
            symbol = str(bp.get("code", ""))
            qty = float(bp.get("qty", 0) or 0)
            if qty == 0 or not symbol:
                continue
            qty_dec = Decimal(str(qty))
            cost = Decimal(str(bp.get("cost_price", 0) or 0))
            nominal_price = safe_decimal(bp.get("nominal_price", 0) or 0)
            market_val_raw = safe_decimal(bp.get("market_val", 0) or 0)
            current_price = nominal_price
            market_value = market_val_raw

            if current_price is not None and current_price > 0:
                # 時価が未取得なら nominal_price × 数量で補完
                if market_value is None or market_value == 0:
                    market_value = current_price * abs(qty_dec)
                unrealized_pl = (current_price - cost) * qty_dec
                pl_ratio = unrealized_pl / (cost * abs(qty_dec)) if cost > 0 and qty != 0 else Decimal("0")
                total_market_value += market_value or Decimal("0")
            else:
                market_value = None
                unrealized_pl = None
                pl_ratio = None

            today_pl = safe_decimal(bp.get("today_pl_val", 0) or 0)
            pos_responses.append(PaperPositionResponse(
                id=uuid.uuid5(uuid.NAMESPACE_OID, symbol),
                symbol=symbol,
                qty=qty,
                avg_cost_price=cost,
                current_price=current_price,
                market_value=market_value,
                unrealized_pl=unrealized_pl if current_price else None,
                pl_ratio=pl_ratio if current_price else None,
                today_pl_val=today_pl if today_pl and today_pl != 0 else None,
                auto_trade_enabled=(symbol not in auto_trade_disabled_symbols),
                updated_at=datetime.now(timezone.utc),
            ))

        available_cash = Decimal("0")
        total_assets = None
        account_market_val = None
        account_unrealized_pl = None
        summary_message = "ok"
        # 口座サマリ（現金・総資産・含み損益）を別途取得
        account = self._service.broker.get_account_information()
        if account.status == "ok" and account.funds:
            funds = account.funds[0]
            available_cash = safe_decimal(funds.get("available_cash") or funds.get("cash", 0) or 0) or Decimal("0")
            total_assets = safe_decimal(funds.get("total_assets"))
            account_market_val = safe_decimal(funds.get("market_val"))
            account_unrealized_pl = safe_decimal(funds.get("unrealized_pl"))
        elif account.status != "ok":
            summary_message = account.message or "Broker account fetch failed."
        elif not account.funds:
            summary_message = "Broker account funds are empty."

        pos_responses.sort(key=lambda p: p.symbol)
        return PaperPositionSummaryResponse(
            positions=pos_responses,
            total_market_value=total_market_value,
            available_cash=available_cash,
            total_assets=total_assets,
            account_market_val=account_market_val,
            account_unrealized_pl=account_unrealized_pl,
            message=summary_message,
        )
