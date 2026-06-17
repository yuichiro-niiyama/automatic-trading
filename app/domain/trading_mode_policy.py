"""paper/live モード別の注文・セッション方針。"""

from typing import Optional

from app.core.trading_constants import USMarketSession
from app.interfaces.broker_gateway import BrokerGateway


class TradingModePolicy:
    """取引モードに応じた注文パラメータを解決する。"""

    def __init__(self, trading_mode: str, broker: BrokerGateway) -> None:
        """取引モード方針を初期化する。

        Args:
            trading_mode: paper または live。
            broker: 接続先 BrokerGateway。
        """
        self.trading_mode = trading_mode
        self.broker = broker

    def resolve_close_order_params(
        self, current_price: float,
    ) -> tuple[str, Optional[float], Optional[str], bool]:
        """リスク決済注文の種別・指値・セッションを返す。

        Args:
            current_price: 現在価格（指値計算用）。

        Returns:
            (order_type, limit_price, session, unsupported_eth) の4要素タプル。
            unsupported_eth は paper ETH 非対応時に True。
        """
        if self.trading_mode == "paper" and USMarketSession.is_eth():
            # paper ETH: margin 対応口座なら指値 ETH、非対応なら MARKET + フラグ
            if self.broker.supports_us_margin_paper_eth():
                return "NORMAL", (current_price if current_price > 0 else None), "ETH", False
            return "MARKET", None, None, True
        # live または RTH 内 paper は MARKET 決済
        return "MARKET", None, None, False

    def should_skip_cycle_outside_rth(self) -> bool:
        """paper モードで RTH/ETH 外のサイクルをスキップするか。

        Returns:
            paper かつ RTH/ETH 外の場合 True。
        """
        if self.trading_mode != "paper":
            return False
        return not USMarketSession.is_rth() and not USMarketSession.is_eth()

    def allows_paper_eth_trading(self) -> bool:
        """paper ETH セッションで自動売買可能か。

        Returns:
            Broker が US margin paper ETH をサポートする場合 True。
        """
        return self.broker.supports_us_margin_paper_eth()
