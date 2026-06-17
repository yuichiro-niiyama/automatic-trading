from __future__ import annotations

"""moomoo/OpenD 連携サービス（BrokerGateway 実装）。"""

from datetime import date, datetime, timedelta, timezone
from typing import Optional, Any

from app.core.trading_constants import (
    BROKER_ACCOUNT_CACHE_TTL_SEC,
    BROKER_ACCOUNT_ID_CACHE_TTL_SEC,
    BROKER_ORDERS_HISTORY_CACHE_TTL_SEC,
    BROKER_ORDERS_TODAY_CACHE_TTL_SEC,
    BROKER_POSITIONS_CACHE_TTL_SEC,
    BROKER_POSITIONS_NON_EMPTY_FALLBACK_TTL_SEC,
)
from app.interfaces.broker_gateway import BrokerGateway
from app.schemas.broker import (
    BrokerAccountResponse,
    BrokerCapabilitiesResponse,
    BrokerConnectionResponse,
    BrokerExecutionsResponse,
    BrokerOrdersResponse,
    BrokerPermissionsResponse,
    BrokerPositionsResponse,
    BrokerStatusResponse,
    BrokerTradingInfoResponse,
    BrokerOrderTypesResponse,
)
from app.schemas.market import MarketCandlesResponse, MarketSnapshotResponse
from app.services.broker.account_queries import BrokerAccountQueries
from app.services.broker.account_resolver import BrokerAccountResolver, sort_accounts_by_priority
from app.services.broker.connection import BrokerConnectionCheck
from app.services.broker.market_data import BrokerMarketData
from app.services.broker.order_execution import BrokerOrderExecution, get_order_type
from app.services.broker.trade_queries import BrokerTradeQueries
from app.services.broker.sdk_payload import (
    build_sdk_error_message,
    dataframe_to_rows,
    normalize_payload,
)
from app.clients.moomoo_client import MoomooClient
from app.domain.trading_profile import TradingProfile


class BrokerService(BrokerGateway):
    """moomoo/OpenD 経由の口座・注文・マーケットデータ取得を担当する BrokerGateway 実装。"""

    def __init__(self, client: MoomooClient, profile: TradingProfile) -> None:
        """MoomooClient と TradingProfile を受け取ってサービスを初期化する。

        Args:
            client: moomoo SDK ラッパー。
            profile: 取引プロファイル（全モード依存設定を集約）。

        Returns:
            None。
        """

        self.client = client
        self.profile = profile
        self._account_id_cache_ttl_sec = BROKER_ACCOUNT_ID_CACHE_TTL_SEC
        self._account_resolver = BrokerAccountResolver(profile, self._account_id_cache_ttl_sec)
        # ポジション・注文・約定の読み取り照会
        self._trade_queries = BrokerTradeQueries(
            client,
            profile,
            positions_cache_ttl_sec=BROKER_POSITIONS_CACHE_TTL_SEC,
            positions_non_empty_fallback_ttl_sec=BROKER_POSITIONS_NON_EMPTY_FALLBACK_TTL_SEC,
            orders_today_cache_ttl_sec=BROKER_ORDERS_TODAY_CACHE_TTL_SEC,
            orders_history_cache_ttl_sec=BROKER_ORDERS_HISTORY_CACHE_TTL_SEC,
        )
        self._trade_queries.bind_trade_query_builder(self._build_trade_query_kwargs)
        # マーケットデータ（スナップショット・K 線・現在価格）
        self._market_data = BrokerMarketData(client, profile)
        self._market_data.bind_positions_fetcher(self.get_positions)
        # 注文発行・キャンセル・ステータス照会
        self._order_execution = BrokerOrderExecution(client, profile)
        self._order_execution.bind_trade_query_builder(self._build_trade_query_kwargs)
        # OpenD / SDK 接続確認
        self._connection = BrokerConnectionCheck(
            client, profile, normalize_payload=normalize_payload,
        )
        # 口座・権限・取引可能数量の読み取り照会
        self._account_queries = BrokerAccountQueries(
            client,
            profile,
            self._account_resolver,
            account_cache_ttl_sec=BROKER_ACCOUNT_CACHE_TTL_SEC,
        )
        self._account_queries.bind_trade_query_builder(self._build_trade_query_kwargs)
        self._account_queries.bind_order_type_resolver(self._get_order_type)

    @property
    def _positions_cache_ttl_sec(self) -> float:
        """ポジションキャッシュ TTL（テストが BrokerService 経由で上書きする）。"""
        return self._trade_queries._positions_cache_ttl_sec

    @_positions_cache_ttl_sec.setter
    def _positions_cache_ttl_sec(self, value: float) -> None:
        self._trade_queries._positions_cache_ttl_sec = value

    @property
    def _positions_non_empty_fallback_ttl_sec(self) -> float:
        """空ポジション時フォールバック TTL。"""
        return self._trade_queries._positions_non_empty_fallback_ttl_sec

    @_positions_non_empty_fallback_ttl_sec.setter
    def _positions_non_empty_fallback_ttl_sec(self, value: float) -> None:
        self._trade_queries._positions_non_empty_fallback_ttl_sec = value

    @property
    def _orders_today_cache_ttl_sec(self) -> float:
        """当日注文キャッシュ TTL。"""
        return self._trade_queries._orders_today_cache_ttl_sec

    @_orders_today_cache_ttl_sec.setter
    def _orders_today_cache_ttl_sec(self, value: float) -> None:
        self._trade_queries._orders_today_cache_ttl_sec = value

    @property
    def _orders_history_cache_ttl_sec(self) -> float:
        """履歴注文キャッシュ TTL。"""
        return self._trade_queries._orders_history_cache_ttl_sec

    @_orders_history_cache_ttl_sec.setter
    def _orders_history_cache_ttl_sec(self, value: float) -> None:
        self._trade_queries._orders_history_cache_ttl_sec = value

    @property
    def _account_cache_ttl_sec(self) -> float:
        """口座情報キャッシュ TTL（テストが BrokerService 経由で上書きする）。"""
        return self._account_queries._account_cache_ttl_sec

    @_account_cache_ttl_sec.setter
    def _account_cache_ttl_sec(self, value: float) -> None:
        self._account_queries._account_cache_ttl_sec = value

    def check_opend_status(self) -> BrokerStatusResponse:
        """OpenD の TCP ポートに接続できるかを確認する（BrokerConnectionCheck へ委譲）。"""
        # TCP 疎通のみを接続チェックモジュールへ委譲
        return self._connection.check_opend_status()

    def check_sdk_connection(self) -> BrokerConnectionResponse:
        """moomoo SDK 経由で OpenD のグローバル状態を確認する（BrokerConnectionCheck へ委譲）。"""
        # SDK ログイン状態を接続チェックモジュールへ委譲
        return self._connection.check_sdk_connection()

    def get_market_snapshot(self, symbols: list[str]) -> MarketSnapshotResponse:
        """指定銘柄のマーケットスナップショットを取得する（BrokerMarketData へ委譲）。

        Args:
            symbols: 銘柄コード一覧。

        Returns:
            MarketSnapshotResponse。
        """
        # スナップショット取得をマーケットデータモジュールへ委譲
        return self._market_data.get_market_snapshot(symbols)

    def get_current_prices(self, symbols: list[str]) -> dict[str, float]:
        """銘柄ごとの現在価格を返す（BrokerMarketData へ委譲）。

        Args:
            symbols: 銘柄コード一覧。

        Returns:
            銘柄コード → 価格の dict。
        """
        # 現在価格取得をマーケットデータモジュールへ委譲
        return self._market_data.get_current_prices(symbols)

    def get_account_information(self, *, currency: Optional[str] = None) -> BrokerAccountResponse:
        """口座一覧と資金情報を取得する（BrokerAccountQueries へ委譲）。

        Args:
            currency: 資金照会の通貨。未指定時はプロファイル既定。

        Returns:
            BrokerAccountResponse。
        """
        # 口座照会を口座クエリモジュールへ委譲
        return self._account_queries.get_account_information(currency=currency)

    def get_positions(self) -> BrokerPositionsResponse:
        """保有ポジション一覧を取得する（BrokerTradeQueries へ委譲）。

        Returns:
            BrokerPositionsResponse。
        """
        # ポジション一覧を取引クエリモジュールへ委譲
        return self._trade_queries.get_positions()

    def get_orders(
        self, history: bool = False, start_date: Optional[str] = None, end_date: Optional[str] = None
    ) -> BrokerOrdersResponse:
        """注文一覧を取得する（BrokerTradeQueries へ委譲）。

        Args:
            history: True で履歴注文。
            start_date: 履歴開始日（YYYY-MM-DD）。
            end_date: 履歴終了日（YYYY-MM-DD）。

        Returns:
            BrokerOrdersResponse。
        """
        # 注文一覧を取引クエリモジュールへ委譲
        return self._trade_queries.get_orders(history=history, start_date=start_date, end_date=end_date)

    def get_executions(
        self, history: bool = False, start_date: Optional[str] = None, end_date: Optional[str] = None
    ) -> BrokerExecutionsResponse:
        """約定一覧を取得する（BrokerTradeQueries へ委譲）。

        Args:
            history: True で履歴約定。
            start_date: 履歴開始日（YYYY-MM-DD）。
            end_date: 履歴終了日（YYYY-MM-DD）。

        Returns:
            BrokerExecutionsResponse。
        """
        # 約定一覧を取引クエリモジュールへ委譲
        return self._trade_queries.get_executions(history=history, start_date=start_date, end_date=end_date)

    def get_permissions(self) -> BrokerPermissionsResponse:
        """口座権限を要約して取得する（BrokerAccountQueries へ委譲）。

        Returns:
            BrokerPermissionsResponse。
        """
        # 権限照会を口座クエリモジュールへ委譲
        return self._account_queries.get_permissions()

    def get_capabilities(self, symbol: str, price: float) -> BrokerCapabilitiesResponse:
        """取引権限・対象市場・注文種別の最終確認をまとめて取得する（BrokerAccountQueries へ委譲）。

        Args:
            symbol: 確認対象銘柄（例: US.AAPL）。
            price: acctradinginfo 照会に使う価格。

        Returns:
            BrokerCapabilitiesResponse。
        """
        # 取引能力照会を口座クエリモジュールへ委譲
        return self._account_queries.get_capabilities(symbol, price)

    def get_market_candles(self, symbol: str, ktype: str, count: int) -> MarketCandlesResponse:
        """単一銘柄のローソク足を取得する（BrokerMarketData へ委譲）。

        Args:
            symbol: 銘柄コード（例: US.AAPL）。
            ktype: 足種別（K_1M 等）。
            count: 取得本数（1〜1000）。

        Returns:
            MarketCandlesResponse。
        """
        # ローソク足取得をマーケットデータモジュールへ委譲
        return self._market_data.get_market_candles(symbol, ktype, count)

    def get_market_candles_batch(
        self, requests: list[tuple[str, str, int]]
    ) -> list[MarketCandlesResponse]:
        """複数銘柄のローソク足を一括取得する（BrokerMarketData へ委譲）。

        Args:
            requests: (symbol, ktype, count) のリスト。

        Returns:
            入力順の MarketCandlesResponse リスト。
        """
        # ローソク足一括取得をマーケットデータモジュールへ委譲
        return self._market_data.get_market_candles_batch(requests)

    def get_trading_info(self, symbol: str, order_type: str, price: float) -> BrokerTradingInfoResponse:
        """指定銘柄・注文種別の取引可能数量情報を取得する（BrokerAccountQueries へ委譲）。

        Args:
            symbol: 銘柄コード（例: US.AAPL）。
            order_type: 注文種別（NORMAL / MARKET など）。
            price: 照会に使用する想定価格。

        Returns:
            BrokerTradingInfoResponse。
        """
        # 取引可能数量照会を口座クエリモジュールへ委譲
        return self._account_queries.get_trading_info(symbol, order_type, price)

    def check_order_types(
        self,
        symbol: str,
        price: float,
        order_types: Optional[list[str]] = None,
    ) -> BrokerOrderTypesResponse:
        """注文種別の利用可否を確認する（BrokerAccountQueries へ委譲）。

        Args:
            symbol: 確認対象銘柄（例: US.AAPL）。
            price: acctradinginfo 照会に使う価格。
            order_types: 確認する種別。None のときプロファイル許可種別すべて。

        Returns:
            BrokerOrderTypesResponse。
        """
        # 注文種別確認を口座クエリモジュールへ委譲
        return self._account_queries.check_order_types(symbol, price, order_types=order_types)

    def supports_us_margin_paper_eth(
        self, accounts: Optional[list[dict[str, Any]]] = None,
    ) -> bool:
        """US margin paper 口座で ETH 取引が可能か（BrokerAccountQueries へ委譲）。

        Args:
            accounts: 事前取得済み口座一覧。未指定時は口座照会から取得。

        Returns:
            SIMULATE + STOCK_AND_OPTION + US 権限ありなら True。
        """
        # ETH 対応判定を口座クエリモジュールへ委譲
        return self._account_queries.supports_us_margin_paper_eth(accounts=accounts)

    # ------------------------------------------------------------------
    # 注文発行
    # ------------------------------------------------------------------

    def place_order(
        self,
        symbol: str,
        side: str,
        order_type: str,
        qty: float,
        price: Optional[float] = None,
        session: Optional[str] = None,
    ) -> dict:
        """moomoo SDK 経由で注文を発行する（BrokerOrderExecution へ委譲）。

        Args:
            symbol: 銘柄コード（例: US.AAPL）。
            side: 売買方向（BUY / SELL）。
            order_type: 注文種別（MARKET / LIMIT / NORMAL）。
            qty: 注文数量。
            price: 指値価格（LIMIT 注文時に必須）。
            session: 注文セッション（RTH / ETH / ALL / NONE）。

        Returns:
            status / broker_order_id / message を含む dict。
        """
        # 注文発行を実行モジュールへ委譲
        return self._order_execution.place_order(
            symbol, side, order_type, qty, price=price, session=session,
        )

    def cancel_order(self, broker_order_id: str) -> dict:
        """moomoo SDK 経由で注文をキャンセルする（BrokerOrderExecution へ委譲）。

        Args:
            broker_order_id: moomoo 側の注文 ID。

        Returns:
            status / message を含む dict。
        """
        # 注文キャンセルを実行モジュールへ委譲
        return self._order_execution.cancel_order(broker_order_id)

    def sync_order_status(self, broker_order_id: Optional[str] = None) -> list[dict]:
        """moomoo から当日の注文ステータスを取得する（BrokerOrderExecution へ委譲）。

        Args:
            broker_order_id: 特定の注文 ID。None の場合は全件。

        Returns:
            注文情報のリスト。
        """
        # 注文ステータス照会を実行モジュールへ委譲
        return self._order_execution.sync_order_status(broker_order_id)

    def _build_trade_query_kwargs(self, sdk: Any, trade_ctx: Any) -> dict[str, Any]:
        """取引系 API で共通利用する照会引数を構築する。

        Args:
            sdk: moomoo SDK モジュール。
            trade_ctx: 取引コンテキスト。

        Returns:
            trd_env と解決済み acc_id を含む kwargs。
        """
        kwargs: dict[str, Any] = {"trd_env": self.profile.trade_env}
        acc_id = self._resolve_account_id(sdk, trade_ctx)
        if acc_id is not None:
            # 解決済み acc_id を照会引数へ付与
            kwargs["acc_id"] = acc_id
        return kwargs

    def _resolve_account_id(self, sdk: Any, trade_ctx: Any) -> Optional[int]:
        """実効取引環境に一致する口座 ID を返す。

        Args:
            sdk: moomoo SDK モジュール。
            trade_ctx: 取引コンテキスト。

        Returns:
            解決した acc_id。失敗時 None。
        """
        # 口座リゾルバへ acc_id 解決を委譲
        return self._account_resolver.resolve_account_id(sdk, trade_ctx, dataframe_to_rows)

    def _select_account_id_from_accounts(self, accounts: list[dict[str, Any]]) -> Optional[int]:
        """口座一覧から acc_id を選択する（テスト・後方互換の委譲）。

        Args:
            accounts: get_acc_list の行 dict リスト。

        Returns:
            選択した acc_id。
        """
        # 口座リゾルバへ口座選択を委譲（テスト互換）
        return self._account_resolver.select_account_id_from_accounts(accounts)

    def _sort_accounts_by_priority(
        self, accounts: list[dict[str, Any]], configured_market: str
    ) -> list[dict[str, Any]]:
        """口座リストを優先度順にソートする（テスト互換の委譲）。

        Args:
            accounts: 口座行のリスト。
            configured_market: 設定市場（例: US）。

        Returns:
            ソート済みの新規リスト。
        """
        # 口座優先度ソートをモジュール関数へ委譲（テスト互換）
        return sort_accounts_by_priority(accounts, configured_market)

    def _get_order_type(self, sdk: Any, order_type: str) -> Any:
        """文字列の注文種別を SDK 定数へ変換する（モジュール関数へ委譲）。

        Args:
            sdk: moomoo SDK モジュール。
            order_type: 注文種別文字列。

        Returns:
            SDK の OrderType 定数。

        Raises:
            ValueError: 未対応の注文種別。
        """
        # order_execution モジュールの変換関数へ委譲
        return get_order_type(sdk, order_type)

    def _build_sdk_error_message(self, action: str, exc: Exception) -> str:
        """SDK エラーメッセージ整形（テスト互換の委譲）。

        Args:
            action: 失敗した SDK アクション名。
            exc: 発生した例外。

        Returns:
            整形済みエラーメッセージ。
        """
        # sdk_payload モジュールへ委譲（テスト互換）
        return build_sdk_error_message(action, exc)

    def _dataframe_to_rows(self, data: Any) -> list[dict[str, Any]]:
        """SDK 戻り値を行 dict リストへ変換する（テスト互換の委譲）。

        Args:
            data: SDK が返した DataFrame / dict / list 等。

        Returns:
            行 dict のリスト。
        """
        # sdk_payload モジュールへ委譲（テスト互換）
        return dataframe_to_rows(data)

    def _normalize_payload(self, value: Any) -> Any:
        """SDK 戻り値を JSON 互換型へ正規化する（テスト互換の委譲）。

        Args:
            value: 任意の SDK 戻り値。

        Returns:
            正規化後の値。
        """
        # sdk_payload モジュールへ委譲（テスト互換）
        return normalize_payload(value)
