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
from app.domain.trading_profile import TradingProfile


class BrokerGateway(ABC):
    """moomoo/OpenD 経由の口座・注文・マーケットデータ取得の抽象インターフェース。"""

    profile: TradingProfile

    @abstractmethod
    def get_account_information(self, *, currency: Optional[str] = None) -> BrokerAccountResponse:
        """口座情報を取得する。

        Args:
            currency: 表示通貨。省略時はプロファイルの表示通貨。

        Returns:
            口座残高・購買力等を含む BrokerAccountResponse。
        """

    @abstractmethod
    def get_positions(self) -> BrokerPositionsResponse:
        """保有ポジション一覧を取得する。

        Returns:
            保有ポジション一覧の BrokerPositionsResponse。
        """

    @abstractmethod
    def get_orders(
        self,
        history: bool = False,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> BrokerOrdersResponse:
        """注文一覧を取得する。

        Args:
            history: True の場合は履歴注文を含める。
            start_date: 履歴取得の開始日。
            end_date: 履歴取得の終了日。

        Returns:
            注文一覧の BrokerOrdersResponse。
        """

    @abstractmethod
    def sync_order_status(self, broker_order_id: Optional[str] = None) -> list[dict[str, Any]]:
        """注文ステータスを moomoo から同期する。

        Args:
            broker_order_id: 特定注文 ID。省略時は未同期分を一括同期。

        Returns:
            同期結果の辞書リスト。
        """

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
        """注文を発行する。

        Args:
            symbol: 銘柄コード。
            side: 売買方向（BUY / SELL）。
            order_type: 注文種別（NORMAL / MARKET 等）。
            qty: 数量。
            price: 指値価格。MARKET 注文時は None。
            session: 取引セッション（ETH 等）。省略可。

        Returns:
            発注結果の辞書（broker_order_id 等を含む）。
        """

    @abstractmethod
    def cancel_order(self, broker_order_id: str) -> dict[str, Any]:
        """注文をキャンセルする。

        Args:
            broker_order_id: ブローカー側の注文 ID。

        Returns:
            キャンセル結果の辞書。
        """

    @abstractmethod
    def get_current_prices(self, symbols: list[str]) -> dict[str, float]:
        """銘柄ごとの現在価格を取得する。

        Args:
            symbols: 銘柄コードリスト。

        Returns:
            銘柄コードをキー、現在価格を値とする辞書。
        """

    @abstractmethod
    def get_executions(
        self,
        history: bool = False,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> BrokerExecutionsResponse:
        """約定履歴を取得する。

        Args:
            history: True の場合は履歴約定を含める。
            start_date: 履歴取得の開始日。
            end_date: 履歴取得の終了日。

        Returns:
            約定履歴の BrokerExecutionsResponse。
        """

    @abstractmethod
    def get_market_candles(
        self,
        symbol: str,
        ktype: str = "K_DAY",
        count: int = 100,
    ) -> MarketCandlesResponse:
        """ローソク足を取得する。

        Args:
            symbol: 銘柄コード。
            ktype: K 線種別（K_DAY 等）。
            count: 取得本数。

        Returns:
            ローソク足データの MarketCandlesResponse。
        """

    @abstractmethod
    def get_market_snapshot(self, symbols: list[str]) -> MarketSnapshotResponse:
        """マーケットスナップショットを取得する。

        Args:
            symbols: 銘柄コードリスト。

        Returns:
            スナップショットデータの MarketSnapshotResponse。
        """

    @abstractmethod
    def supports_us_margin_paper_eth(self) -> bool:
        """US margin paper 口座で ETH セッションが利用可能か。

        Returns:
            ETH セッション対応の場合 True。
        """
