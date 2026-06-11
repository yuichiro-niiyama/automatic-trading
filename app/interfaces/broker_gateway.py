"""Broker 抽象インターフェース。"""

from abc import ABC, abstractmethod
from datetime import date
from typing import Optional, Any

from app.schemas.broker import (
    BrokerAccountResponse,
    BrokerExecutionsResponse,
    BrokerOrdersResponse,
    BrokerPositionsResponse,
)
from app.schemas.market import MarketCandlesResponse, MarketSnapshotResponse
from app.services.trading_profile import TradingProfile


class BrokerGateway(ABC):
    """moomoo/OpenD 経由の口座・注文・マーケットデータ取得の抽象インターフェース。"""

    profile: TradingProfile

    @abstractmethod
    def get_account_information(self, *, currency: Optional[str] = None) -> BrokerAccountResponse:
        """口座情報を取得する。currency 省略時はプロファイルの表示通貨。"""

    @abstractmethod
    def get_positions(self) -> BrokerPositionsResponse:
        """保有ポジション一覧を取得する。"""

    @abstractmethod
    def get_orders(
        self,
        history: bool = False,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> BrokerOrdersResponse:
        """注文一覧を取得する。"""

    @abstractmethod
    def sync_order_status(self, broker_order_id: Optional[str] = None) -> list[dict[str, Any]]:
        """注文ステータスを moomoo から同期する。"""

    @abstractmethod
    def place_order(
        self,
        symbol: str,
        side: str,
        order_type: str,
        qty: float,
        price: Optional[float] = None,
        session: Optional[str] = None,
    ) -> dict[str, Any]:
        """注文を発行する。"""

    @abstractmethod
    def cancel_order(self, broker_order_id: str) -> dict[str, Any]:
        """注文をキャンセルする。"""

    @abstractmethod
    def get_current_prices(self, symbols: list[str]) -> dict[str, float]:
        """銘柄ごとの現在価格を取得する。"""

    @abstractmethod
    def get_executions(
        self,
        history: bool = False,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> BrokerExecutionsResponse:
        """約定履歴を取得する。"""

    @abstractmethod
    def get_market_candles(
        self,
        symbol: str,
        ktype: str = "K_DAY",
        count: int = 100,
    ) -> MarketCandlesResponse:
        """ローソク足を取得する。"""

    @abstractmethod
    def get_market_snapshot(self, symbols: list[str]) -> MarketSnapshotResponse:
        """マーケットスナップショットを取得する。"""

    @abstractmethod
    def supports_us_margin_paper_eth(self) -> bool:
        """US margin paper 口座で ETH セッションが利用可能か。"""
