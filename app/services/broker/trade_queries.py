"""moomoo ポジション・注文・約定の読み取り照会。BrokerService から切り出した。"""

from typing import Any, Callable, Optional

from app.schemas.broker import BrokerExecutionsResponse, BrokerOrdersResponse, BrokerPositionsResponse
from app.services.broker.sdk_call_timeout import run_with_opend_timeout
from app.services.broker.sdk_payload import build_sdk_error_message, dataframe_to_rows, ensure_time_format
from app.infrastructure.cache import market_data_cache
from app.clients.moomoo_client import MoomooClient
from app.domain.trading_profile import TradingProfile


class BrokerTradeQueries:
    """position_list_query / order_list_query / deal_list_query の読み取りを担当する。"""

    def __init__(
        self,
        client: MoomooClient,
        profile: TradingProfile,
        *,
        positions_cache_ttl_sec: float,
        positions_non_empty_fallback_ttl_sec: float,
        orders_today_cache_ttl_sec: float,
        orders_history_cache_ttl_sec: float,
    ) -> None:
        """Args:
            client: moomoo SDK ラッパー。
            profile: 取引プロファイル。
            positions_cache_ttl_sec: ポジション一覧キャッシュ TTL。
            positions_non_empty_fallback_ttl_sec: 空レスポンス時の非空フォールバック TTL。
            orders_today_cache_ttl_sec: 当日注文キャッシュ TTL。
            orders_history_cache_ttl_sec: 履歴注文キャッシュ TTL。

        Returns:
            None。
        """
        self.client = client
        self.profile = profile
        self._positions_cache_ttl_sec = positions_cache_ttl_sec
        self._positions_non_empty_fallback_ttl_sec = positions_non_empty_fallback_ttl_sec
        self._orders_today_cache_ttl_sec = orders_today_cache_ttl_sec
        self._orders_history_cache_ttl_sec = orders_history_cache_ttl_sec
        self._build_trade_query_kwargs: Optional[Callable[[Any, Any], dict[str, Any]]] = None

    def bind_trade_query_builder(
        self, build_trade_query_kwargs: Callable[[Any, Any], dict[str, Any]]
    ) -> None:
        """acc_id 付き照会 kwargs を組み立てる関数を登録する。

        Args:
            build_trade_query_kwargs: (sdk, trade_ctx) → kwargs。

        Returns:
            None。
        """
        self._build_trade_query_kwargs = build_trade_query_kwargs

    def get_positions(self) -> BrokerPositionsResponse:
        """保有ポジション一覧を取得する（キャッシュ・空フォールバック付き）。

        Returns:
            BrokerPositionsResponse。SDK 失敗時は status=error。
        """
        if self._build_trade_query_kwargs is None:
            # 依存コールバック未登録
            return BrokerPositionsResponse(
                status="error",
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                positions=[],
                message="Trade query builder is not bound.",
            )

        base_key = f"{self.profile.trading_mode}:{self.profile.market_str.upper()}"
        cache_key = f"broker:positions:{base_key}"
        non_empty_cache_key = f"broker:positions_non_empty:{base_key}"

        cached = market_data_cache.get(cache_key, ttl=self._positions_cache_ttl_sec)
        if cached is not None:
            # TTL 内のキャッシュヒット
            return cached

        def fetch() -> BrokerPositionsResponse:
            try:
                sdk = self.client.sdk
                with self.client.trade_context(self.profile.market, self.profile.security_firm) as trade_ctx:
                    query_kwargs = self._build_trade_query_kwargs(sdk, trade_ctx)
                    ret, data = trade_ctx.position_list_query(
                        position_market=self.profile.market,
                        refresh_cache=True,
                        **query_kwargs,
                    )
            except Exception as exc:
                return BrokerPositionsResponse(
                    status="error",
                    trading_env=self.profile.trading_mode,
                    market=self.profile.market_str,
                    positions=[],
                    message=build_sdk_error_message("get_positions", exc),
                )

            if ret != getattr(sdk, "RET_OK", 0):
                return BrokerPositionsResponse(
                    status="error",
                    trading_env=self.profile.trading_mode,
                    market=self.profile.market_str,
                    positions=[],
                    message=str(data),
                )

            resp = BrokerPositionsResponse(
                status="ok",
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                positions=dataframe_to_rows(data),
                message="Broker positions retrieved.",
            )
            market_data_cache.put(cache_key, resp)

            if resp.positions:
                market_data_cache.put(non_empty_cache_key, resp)
                return resp

            fallback = market_data_cache.get(
                non_empty_cache_key, ttl=self._positions_non_empty_fallback_ttl_sec,
            )
            if fallback is not None:
                return fallback.model_copy(
                    update={"message": "Broker positions retrieved (fallback to recent non-empty snapshot)."},
                )
            return resp

        try:
            return run_with_opend_timeout(fetch, action="get_positions")
        except TimeoutError as exc:
            return BrokerPositionsResponse(
                status="error",
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                positions=[],
                message=build_sdk_error_message("get_positions", exc),
            )

    def get_orders(
        self,
        history: bool = False,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> BrokerOrdersResponse:
        """注文一覧を取得する（当日または履歴）。

        Args:
            history: True で履歴注文。
            start_date: 履歴開始日（YYYY-MM-DD）。
            end_date: 履歴終了日（YYYY-MM-DD）。

        Returns:
            BrokerOrdersResponse。SDK 失敗時は status=error。
        """
        if self._build_trade_query_kwargs is None:
            # 依存コールバック未登録
            return BrokerOrdersResponse(
                status="error",
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                history=history,
                orders=[],
                message="Trade query builder is not bound.",
            )

        date_suffix = f":{start_date or 'default'}:{end_date or 'default'}" if history else ""
        cache_key = (
            f"broker:orders:{self.profile.trading_mode}:{self.profile.market_str.upper()}:"
            f"{'history' if history else 'today'}{date_suffix}"
        )
        ttl = self._orders_history_cache_ttl_sec if history else self._orders_today_cache_ttl_sec
        cached = market_data_cache.get(cache_key, ttl=ttl)
        if cached is not None:
            # TTL 内のキャッシュヒット
            return cached

        def fetch() -> BrokerOrdersResponse:
            try:
                sdk = self.client.sdk
                with self.client.trade_context(self.profile.market, self.profile.security_firm) as trade_ctx:
                    query_kwargs = self._build_trade_query_kwargs(sdk, trade_ctx)
                    if history:
                        kwargs: dict[str, Any] = {
                            "order_market": self.profile.market,
                            **query_kwargs,
                        }
                        if start_date:
                            kwargs["start"] = ensure_time_format(start_date, is_end=False)
                        if end_date:
                            kwargs["end"] = ensure_time_format(end_date, is_end=True)
                        ret, data = trade_ctx.history_order_list_query(**kwargs)
                    else:
                        ret, data = trade_ctx.order_list_query(
                            order_market=self.profile.market,
                            refresh_cache=True,
                            **query_kwargs,
                        )
            except Exception as exc:
                return BrokerOrdersResponse(
                    status="error",
                    trading_env=self.profile.trading_mode,
                    market=self.profile.market_str,
                    history=history,
                    orders=[],
                    message=build_sdk_error_message("get_orders", exc),
                )

            if ret != getattr(sdk, "RET_OK", 0):
                return BrokerOrdersResponse(
                    status="error",
                    trading_env=self.profile.trading_mode,
                    market=self.profile.market_str,
                    history=history,
                    orders=[],
                    message=str(data),
                )

            resp = BrokerOrdersResponse(
                status="ok",
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                history=history,
                orders=dataframe_to_rows(data),
                message="Broker orders retrieved.",
            )
            market_data_cache.put(cache_key, resp)
            return resp

        try:
            return run_with_opend_timeout(fetch, action="get_orders")
        except TimeoutError as exc:
            return BrokerOrdersResponse(
                status="error",
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                history=history,
                orders=[],
                message=build_sdk_error_message("get_orders", exc),
            )

    def get_executions(
        self,
        history: bool = False,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> BrokerExecutionsResponse:
        """約定一覧を取得する（当日または履歴）。

        Args:
            history: True で履歴約定。
            start_date: 履歴開始日（YYYY-MM-DD）。
            end_date: 履歴終了日（YYYY-MM-DD）。

        Returns:
            BrokerExecutionsResponse。paper 未対応時は空成功で返す場合あり。
        """
        if self._build_trade_query_kwargs is None:
            # 依存コールバック未登録
            return BrokerExecutionsResponse(
                status="error",
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                history=history,
                executions=[],
                message="Trade query builder is not bound.",
            )

        try:
            sdk = self.client.sdk
            with self.client.trade_context(self.profile.market, self.profile.security_firm) as trade_ctx:
                query_kwargs = self._build_trade_query_kwargs(sdk, trade_ctx)
                if history:
                    # 履歴約定は日付範囲付き history_deal_list_query
                    kwargs: dict[str, Any] = {
                        "deal_market": self.profile.market,
                        **query_kwargs,
                    }
                    if start_date:
                        kwargs["start"] = ensure_time_format(start_date, is_end=False)
                    if end_date:
                        kwargs["end"] = ensure_time_format(end_date, is_end=True)
                    ret, data = trade_ctx.history_deal_list_query(**kwargs)
                else:
                    # 当日約定は deal_list_query（refresh_cache=True）
                    ret, data = trade_ctx.deal_list_query(
                        deal_market=self.profile.market,
                        refresh_cache=True,
                        **query_kwargs,
                    )
        except Exception as exc:
            # SDK 接続・照会例外
            return BrokerExecutionsResponse(
                status="error",
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                history=history,
                executions=[],
                message=build_sdk_error_message("get_executions", exc),
            )

        if ret != getattr(sdk, "RET_OK", 0):
            # paper では約定 API 未対応のことがある → 空成功で返す（接続エラーと区別）
            if "Paper trading does not support deal data." in str(data):
                return BrokerExecutionsResponse(
                    status="ok",
                    trading_env=self.profile.trading_mode,
                    market=self.profile.market_str,
                    history=history,
                    executions=[],
                    message=str(data),
                )
            # その他の SDK エラー
            return BrokerExecutionsResponse(
                status="error",
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                history=history,
                executions=[],
                message=str(data),
            )

        return BrokerExecutionsResponse(
            status="ok",
            trading_env=self.profile.trading_mode,
            market=self.profile.market_str,
            history=history,
            executions=dataframe_to_rows(data),
            message="Broker executions retrieved.",
        )
