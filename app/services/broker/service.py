from __future__ import annotations

"""moomoo/OpenD 連携サービス（BrokerGateway 実装）。"""

import socket
from datetime import date, datetime, timedelta, timezone
from typing import Optional, Any

from app.core.trading_constants import (
    BROKER_ACCOUNT_CACHE_TTL_SEC,
    BROKER_ACCOUNT_ID_CACHE_TTL_SEC,
    BROKER_OPEND_CONNECT_TIMEOUT_SEC,
    BROKER_ORDERS_HISTORY_CACHE_TTL_SEC,
    BROKER_ORDERS_TODAY_CACHE_TTL_SEC,
    BROKER_POSITIONS_CACHE_TTL_SEC,
    BROKER_POSITIONS_NON_EMPTY_FALLBACK_TTL_SEC,
)
from app.interfaces.broker_gateway import BrokerGateway
from app.schemas.broker import (
    BrokerAccountResponse,
    BrokerCapabilitiesResponse,
    BrokerCapabilityOrderType,
    BrokerConnectionResponse,
    BrokerExecutionsResponse,
    BrokerOrderTypeCheck,
    BrokerOrderTypesResponse,
    BrokerOrdersResponse,
    BrokerPermissionsResponse,
    BrokerPositionsResponse,
    BrokerStatusResponse,
    BrokerTradingInfoResponse,
)
from app.schemas.market import MarketCandlesResponse, MarketSnapshotResponse
from app.services.broker.account_resolver import (
    BrokerAccountResolver,
    is_matching_trade_env,
    sort_accounts_by_priority,
    to_positive_int,
)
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
        """

        self.client = client
        self.profile = profile
        self._account_cache_ttl_sec = BROKER_ACCOUNT_CACHE_TTL_SEC
        self._account_id_cache_ttl_sec = BROKER_ACCOUNT_ID_CACHE_TTL_SEC
        self._account_resolver = BrokerAccountResolver(profile, self._account_id_cache_ttl_sec)
        self._trade_queries = BrokerTradeQueries(
            client,
            profile,
            positions_cache_ttl_sec=BROKER_POSITIONS_CACHE_TTL_SEC,
            positions_non_empty_fallback_ttl_sec=BROKER_POSITIONS_NON_EMPTY_FALLBACK_TTL_SEC,
            orders_today_cache_ttl_sec=BROKER_ORDERS_TODAY_CACHE_TTL_SEC,
            orders_history_cache_ttl_sec=BROKER_ORDERS_HISTORY_CACHE_TTL_SEC,
        )
        self._trade_queries.bind_trade_query_builder(self._build_trade_query_kwargs)
        self._market_data = BrokerMarketData(client, profile)
        self._market_data.bind_positions_fetcher(self.get_positions)
        self._order_execution = BrokerOrderExecution(client, profile)
        self._order_execution.bind_trade_query_builder(self._build_trade_query_kwargs)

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

    def check_opend_status(self) -> BrokerStatusResponse:
        """OpenD の TCP ポートに接続できるかを確認する。

        SDK を使わないため軽量です。OpenD の起動確認や host/port 設定ミスの切り分けに使います。
        """

        host = self.client.host
        port = self.client.port

        try:
            # ここでは接続できるかだけを確認し、OpenD へコマンドは送らない。
            with socket.create_connection((host, port), timeout=BROKER_OPEND_CONNECT_TIMEOUT_SEC):
                return BrokerStatusResponse(
                    status="ok",
                    host=host,
                    port=port,
                    trading_env=self.profile.trading_mode,
                    market=self.profile.market_str,
                    message="OpenD is reachable.",
                )
        except OSError as exc:
            return BrokerStatusResponse(
                status="error",
                host=host,
                port=port,
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                message=f"OpenD is not reachable: {exc}",
            )

    def check_sdk_connection(self) -> BrokerConnectionResponse:
        """moomoo SDK 経由で OpenD のグローバル状態を確認する。

        `get_global_state()` は OpenD のプログラム状態やログイン状態を返すため、
        Phase2 の接続確認として最初に見るべき情報をまとめて取得できます。
        """

        host = self.client.host
        port = self.client.port

        try:
            sdk = self.client.sdk
            with self.client.quote_context() as quote_ctx:
                ret, data = quote_ctx.get_global_state()
            # quote_ctx auto-closed by MoomooClient context manager
        except Exception as exc:
            return BrokerConnectionResponse(
                status="error",
                host=host,
                port=port,
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                message=build_sdk_error_message("get_global_state", exc),
            )

        if ret != getattr(sdk, "RET_OK", 0):
            return BrokerConnectionResponse(
                status="error",
                host=host,
                port=port,
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                message=str(data),
            )

        # SDK の戻り値には pandas/numpy 型が混ざるため、API レスポンス前に JSON 化しやすい形へ整える。
        normalized = self._normalize_payload(data)
        return BrokerConnectionResponse(
            status="ok",
            host=host,
            port=port,
            trading_env=self.profile.trading_mode,
            market=self.profile.market_str,
            qot_logined=bool(normalized.get("qot_logined")) if isinstance(normalized, dict) else None,
            trd_logined=bool(normalized.get("trd_logined")) if isinstance(normalized, dict) else None,
            server_version=str(normalized.get("server_ver")) if isinstance(normalized, dict) else None,
            program_status=str(normalized.get("program_status_type")) if isinstance(normalized, dict) else None,
            message="moomoo SDK connection is ready.",
            raw=normalized if isinstance(normalized, dict) else {"data": normalized},
        )

    def get_market_snapshot(self, symbols: list[str]) -> MarketSnapshotResponse:
        """指定銘柄のマーケットスナップショットを取得する（BrokerMarketData へ委譲）。

        Args:
            symbols: 銘柄コード一覧。

        Returns:
            MarketSnapshotResponse。
        """
        return self._market_data.get_market_snapshot(symbols)

    def get_current_prices(self, symbols: list[str]) -> dict[str, float]:
        """銘柄ごとの現在価格を返す（BrokerMarketData へ委譲）。

        Args:
            symbols: 銘柄コード一覧。

        Returns:
            銘柄コード → 価格の dict。
        """
        return self._market_data.get_current_prices(symbols)

    def get_account_information(self, *, currency: Optional[str] = None) -> BrokerAccountResponse:
        """口座一覧と資金情報を取得する。

        `get_acc_list()` と `accinfo_query()` は読み取り系 API です。取引パスワードの unlock や
        注文送信は行わず、Phase2 では口座・権限・資金状態の確認だけに使います。

        複数の REAL 口座が存在する場合、資金残高（total_assets > 0）のある口座を優先します。
        """

        from app.infrastructure.cache import market_data_cache

        cache_key = f"broker:account:{self.profile.trading_mode}:{self.profile.market_str.upper()}"
        cached = market_data_cache.get(cache_key, ttl=self._account_cache_ttl_sec)
        if cached is not None:
            return cached

        try:
            sdk = self.client.sdk
            with self.client.trade_context(self.profile.market, self.profile.security_firm) as trade_ctx:
                ret_accounts, account_data = trade_ctx.get_acc_list()
                if ret_accounts != getattr(sdk, "RET_OK", 0):
                    return BrokerAccountResponse(
                        status="error",
                        trading_env=self.profile.trading_mode,
                        market=self.profile.market_str,
                        accounts=[],
                        funds=[],
                        message=str(account_data),
                    )

                account_rows = self._dataframe_to_rows(account_data)

                # 対象環境の口座を収集
                target_env = "REAL" if self.profile.trading_mode in {"real", "live"} else "SIMULATE"
                configured_market = self.profile.market_str.upper()
                matching_accounts: list[dict[str, Any]] = []
                for acc in account_rows:
                    if is_matching_trade_env(acc.get("trd_env"), target_env):
                        matching_accounts.append(acc)

                fund_rows: list[dict[str, Any]] = []
                last_error: Optional[str] = None

                # 資金のある口座を優先して探索
                for acc in sort_accounts_by_priority(matching_accounts, configured_market):
                    acc_id = to_positive_int(acc.get("acc_id"))
                    fund_kwargs: dict[str, Any] = {
                        "trd_env": self.profile.trade_env,
                        "refresh_cache": True,
                        "currency": currency or self.profile.currency,
                    }
                    if acc_id is not None:
                        fund_kwargs["acc_id"] = acc_id
                    ret_funds, fund_data = trade_ctx.accinfo_query(**fund_kwargs)
                    if ret_funds == getattr(sdk, "RET_OK", 0):
                        rows = self._dataframe_to_rows(fund_data)
                        if rows:
                            fund_rows = rows
                            total_assets = rows[0].get("total_assets", 0)
                            if isinstance(total_assets, (int, float)) and float(total_assets) > 0:
                                break  # 資金のある口座が見つかった
                    else:
                        last_error = str(fund_data)

                # 対象口座がなく、従来の fallback で試行
                if not matching_accounts:
                    acc_id = self._account_resolver.select_account_id_from_accounts(account_rows)
                    fund_kwargs_fb: dict[str, Any] = {
                        "trd_env": self.profile.trade_env,
                        "refresh_cache": True,
                        "currency": currency or self.profile.currency,
                    }
                    if acc_id is not None:
                        fund_kwargs_fb["acc_id"] = acc_id
                    ret_funds, fund_data = trade_ctx.accinfo_query(**fund_kwargs_fb)
                    if ret_funds != getattr(sdk, "RET_OK", 0):
                        return BrokerAccountResponse(
                            status="error",
                            trading_env=self.profile.trading_mode,
                            market=self.profile.market_str,
                            accounts=account_rows,
                            funds=[],
                            message=str(fund_data),
                        )
                    fund_rows = self._dataframe_to_rows(fund_data)

                if not fund_rows and last_error:
                    return BrokerAccountResponse(
                        status="error",
                        trading_env=self.profile.trading_mode,
                        market=self.profile.market_str,
                        accounts=account_rows,
                        funds=[],
                        message=last_error,
                    )

        except Exception as exc:
            return BrokerAccountResponse(
                status="error",
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                accounts=[],
                funds=[],
                message=build_sdk_error_message("get_account_information", exc),
            )

        resp = BrokerAccountResponse(
            status="ok",
            trading_env=self.profile.trading_mode,
            market=self.profile.market_str,
            accounts=account_rows,
            funds=fund_rows,
            message="Broker account information retrieved.",
        )
        market_data_cache.put(cache_key, resp)
        return resp

    def get_positions(self) -> BrokerPositionsResponse:
        """保有ポジション一覧を取得する（BrokerTradeQueries へ委譲）。

        Returns:
            BrokerPositionsResponse。
        """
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
        return self._trade_queries.get_executions(history=history, start_date=start_date, end_date=end_date)

    def get_permissions(self) -> BrokerPermissionsResponse:
        """口座権限を要約して取得する。

        `get_acc_list()` の結果から市場権限や口座種別を抽出し、運用前チェックに使える
        形で返します。注文送信などの副作用はありません。
        """

        try:
            sdk = self.client.sdk
            with self.client.trade_context(self.profile.market, self.profile.security_firm) as trade_ctx:
                ret, data = trade_ctx.get_acc_list()

        except Exception as exc:
            return BrokerPermissionsResponse(
                status="error",
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                available_markets=[],
                available_acc_types=[],
                account_count=0,
                accounts=[],
                message=build_sdk_error_message("get_permissions", exc),
            )

        if ret != getattr(sdk, "RET_OK", 0):
            return BrokerPermissionsResponse(
                status="error",
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                available_markets=[],
                available_acc_types=[],
                account_count=0,
                accounts=[],
                message=str(data),
            )

        accounts = self._dataframe_to_rows(data)
        market_set: set[str] = set()
        acc_type_set: set[str] = set()
        for account in accounts:
            for market in account.get("trdmarket_auth", []) or []:
                market_set.add(str(market))
            acc_type = account.get("acc_type")
            if acc_type:
                acc_type_set.add(str(acc_type))

        return BrokerPermissionsResponse(
            status="ok",
            trading_env=self.profile.trading_mode,
            market=self.profile.market_str,
            available_markets=sorted(market_set),
            available_acc_types=sorted(acc_type_set),
            account_count=len(accounts),
            accounts=accounts,
            message="Broker permissions retrieved.",
        )

    def get_capabilities(self, symbol: str, price: float) -> BrokerCapabilitiesResponse:
        """取引権限・対象市場・注文種別の最終確認をまとめて取得する。"""

        allowed_order_types = self.profile.allowed_order_types
        configured_market = self.profile.market_str.upper()

        try:
            sdk = self.client.sdk
            with self.client.trade_context(self.profile.market, self.profile.security_firm) as trade_ctx:
                ret, data = trade_ctx.get_acc_list()
                if ret != getattr(sdk, "RET_OK", 0):
                    return BrokerCapabilitiesResponse(
                        status="error",
                        trading_env=self.profile.trading_mode,
                        configured_market=configured_market,
                        available_markets=[],
                        market_supported=False,
                        available_acc_types=[],
                        allowed_order_types=allowed_order_types,
                        order_type_checks=[],
                        message=str(data),
                    )

                accounts = self._dataframe_to_rows(data)
                market_set: set[str] = set()
                acc_type_set: set[str] = set()
                for account in accounts:
                    for market in account.get("trdmarket_auth", []) or []:
                        market_set.add(str(market))
                    acc_type = account.get("acc_type")
                    if acc_type:
                        acc_type_set.add(str(acc_type))

                available_markets = sorted(market_set)
                market_supported = configured_market in market_set
                checks: list[BrokerCapabilityOrderType] = []

                for order_type in allowed_order_types:
                    if not market_supported:
                        checks.append(
                            BrokerCapabilityOrderType(
                                order_type=order_type,
                                supported=False,
                                message=f"Configured market is not allowed by account permissions: {configured_market}",
                            )
                        )
                        continue

                    try:
                        order_type_enum = self._get_order_type(sdk, order_type)
                    except ValueError as exc:
                        checks.append(
                            BrokerCapabilityOrderType(
                                order_type=order_type,
                                supported=False,
                                message=str(exc),
                            )
                        )
                        continue

                    query_kwargs = self._build_trade_query_kwargs(sdk, trade_ctx)
                    ret_info, data_info = trade_ctx.acctradinginfo_query(
                        order_type=order_type_enum,
                        code=symbol,
                        price=price,
                        **query_kwargs,
                    )
                    checks.append(
                        BrokerCapabilityOrderType(
                            order_type=order_type,
                            supported=ret_info == getattr(sdk, "RET_OK", 0),
                            message="ok" if ret_info == getattr(sdk, "RET_OK", 0) else str(data_info),
                        )
                    )

        except Exception as exc:
            return BrokerCapabilitiesResponse(
                status="error",
                trading_env=self.profile.trading_mode,
                configured_market=configured_market,
                available_markets=[],
                market_supported=False,
                available_acc_types=[],
                allowed_order_types=allowed_order_types,
                order_type_checks=[],
                message=build_sdk_error_message("get_capabilities", exc),
            )

        return BrokerCapabilitiesResponse(
            status="ok",
            trading_env=self.profile.trading_mode,
            configured_market=configured_market,
            available_markets=available_markets,
            market_supported=market_supported,
            available_acc_types=sorted(acc_type_set),
            allowed_order_types=allowed_order_types,
            order_type_checks=checks,
            message="Broker capabilities retrieved.",
        )

    def get_market_candles(self, symbol: str, ktype: str, count: int) -> MarketCandlesResponse:
        """単一銘柄のローソク足を取得する（BrokerMarketData へ委譲）。

        Args:
            symbol: 銘柄コード（例: US.AAPL）。
            ktype: 足種別（K_1M 等）。
            count: 取得本数（1〜1000）。

        Returns:
            MarketCandlesResponse。
        """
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
        return self._market_data.get_market_candles_batch(requests)

    def get_trading_info(self, symbol: str, order_type: str, price: float) -> BrokerTradingInfoResponse:
        """指定銘柄・注文種別の取引可能数量情報を取得する。

        moomoo SDK の `acctradinginfo_query()` を利用する。

        Args:
            symbol: 銘柄コード（例: US.AAPL）。
            order_type: 注文種別（NORMAL / MARKET など）。
            price: 照会に使用する想定価格。

        Returns:
            取引可能数量情報を含む BrokerTradingInfoResponse。
            取得失敗時または許可されていない注文種別の場合は status="error"。
        """

        normalized_order_type = order_type.upper()
        allowed_order_types = self.profile.allowed_order_types
        if normalized_order_type not in allowed_order_types:
            return BrokerTradingInfoResponse(
                status="error",
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                symbol=symbol,
                order_type=normalized_order_type,
                price=price,
                rows=[],
                message=f"Order type is not allowed by configuration: {normalized_order_type}",
            )

        try:
            sdk = self.client.sdk
            with self.client.trade_context(self.profile.market, self.profile.security_firm) as trade_ctx:
                query_kwargs = self._build_trade_query_kwargs(sdk, trade_ctx)
                ret, data = trade_ctx.acctradinginfo_query(
                    order_type=self._get_order_type(sdk, normalized_order_type),
                    code=symbol,
                    price=price,
                    **query_kwargs,
                )

        except Exception as exc:
            return BrokerTradingInfoResponse(
                status="error",
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                symbol=symbol,
                order_type=normalized_order_type,
                price=price,
                rows=[],
                message=build_sdk_error_message("acctradinginfo_query", exc),
            )

        if ret != getattr(sdk, "RET_OK", 0):
            return BrokerTradingInfoResponse(
                status="error",
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                symbol=symbol,
                order_type=normalized_order_type,
                price=price,
                rows=[],
                message=str(data),
            )

        return BrokerTradingInfoResponse(
            status="ok",
            trading_env=self.profile.trading_mode,
            market=self.profile.market_str,
            symbol=symbol,
            order_type=normalized_order_type,
            price=price,
            rows=self._dataframe_to_rows(data),
            message="Broker trading info retrieved.",
        )

    def check_order_types(
        self,
        symbol: str,
        price: float,
        order_types: Optional[list[str]] = None,
    ) -> BrokerOrderTypesResponse:
        """注文種別の利用可否を確認する。"""

        allowed_order_types = self.profile.allowed_order_types
        target_order_types = [item.upper() for item in order_types] if order_types else allowed_order_types
        checks: list[BrokerOrderTypeCheck] = []

        try:
            sdk = self.client.sdk
            with self.client.trade_context(self.profile.market, self.profile.security_firm) as trade_ctx:
                query_kwargs = self._build_trade_query_kwargs(sdk, trade_ctx)
                for order_type in target_order_types:
                    if order_type not in allowed_order_types:
                        checks.append(
                            BrokerOrderTypeCheck(
                                order_type=order_type,
                                supported=False,
                                message=f"Order type is not allowed by configuration: {order_type}",
                            )
                        )
                        continue

                    try:
                        order_type_enum = self._get_order_type(sdk, order_type)
                    except ValueError as exc:
                        checks.append(BrokerOrderTypeCheck(order_type=order_type, supported=False, message=str(exc)))
                        continue

                    ret, data = trade_ctx.acctradinginfo_query(
                        order_type=order_type_enum,
                        code=symbol,
                        price=price,
                        **query_kwargs,
                    )
                    checks.append(
                        BrokerOrderTypeCheck(
                            order_type=order_type,
                            supported=ret == getattr(sdk, "RET_OK", 0),
                            message="ok" if ret == getattr(sdk, "RET_OK", 0) else str(data),
                        )
                    )

        except Exception as exc:
            checks.append(
                BrokerOrderTypeCheck(
                    order_type="*",
                    supported=False,
                    message=build_sdk_error_message("check_order_types", exc),
                )
            )

        return BrokerOrderTypesResponse(
            status="ok",
            trading_env=self.profile.trading_mode,
            market=self.profile.market_str,
            symbol=symbol,
            price=price,
            allowed_order_types=allowed_order_types,
            checks=checks,
            message="Order type checks completed.",
        )

    def supports_us_margin_paper_eth(
        self, accounts: Optional[list[dict[str, Any]]] = None,
    ) -> bool:
        """US margin paper 口座で ETH（プレ/アフター）取引が可能かを返す。

        Args:
            accounts: 事前取得済み口座一覧。未指定時は get_account_information() で取得。

        Returns:
            SIMULATE かつ sim_acc_type=STOCK_AND_OPTION かつ US 権限ありなら True。
        """
        if self.profile.trading_mode != "paper":
            return False

        account_rows = accounts
        if account_rows is None:
            account = self.get_account_information()
            if account.status != "ok":
                return False
            account_rows = account.accounts

        for row in account_rows or []:
            sim_acc_type = str(row.get("sim_acc_type", "")).upper()
            trd_env = str(row.get("trd_env", "")).upper()
            markets = row.get("trdmarket_auth", [])
            if not isinstance(markets, list):
                markets = [markets]
            market_set = {str(m).upper() for m in markets}

            if "SIMULATE" in trd_env and sim_acc_type == "STOCK_AND_OPTION" and "US" in market_set:
                return True
        return False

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
        return self._order_execution.cancel_order(broker_order_id)

    def sync_order_status(self, broker_order_id: Optional[str] = None) -> list[dict]:
        """moomoo から当日の注文ステータスを取得する（BrokerOrderExecution へ委譲）。

        Args:
            broker_order_id: 特定の注文 ID。None の場合は全件。

        Returns:
            注文情報のリスト。
        """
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
        return self._account_resolver.resolve_account_id(sdk, trade_ctx, dataframe_to_rows)

    def _select_account_id_from_accounts(self, accounts: list[dict[str, Any]]) -> Optional[int]:
        """口座一覧から acc_id を選択する（テスト・後方互換の委譲）。

        Args:
            accounts: get_acc_list の行 dict リスト。

        Returns:
            選択した acc_id。
        """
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
        return get_order_type(sdk, order_type)

    def _build_sdk_error_message(self, action: str, exc: Exception) -> str:
        """SDK エラーメッセージ整形（テスト互換の委譲）。

        Args:
            action: 失敗した SDK アクション名。
            exc: 発生した例外。

        Returns:
            整形済みエラーメッセージ。
        """
        return build_sdk_error_message(action, exc)

    def _dataframe_to_rows(self, data: Any) -> list[dict[str, Any]]:
        """SDK 戻り値を行 dict リストへ変換する（テスト互換の委譲）。

        Args:
            data: SDK が返した DataFrame / dict / list 等。

        Returns:
            行 dict のリスト。
        """
        return dataframe_to_rows(data)

    def _normalize_payload(self, value: Any) -> Any:
        """SDK 戻り値を JSON 互換型へ正規化する（テスト互換の委譲）。

        Args:
            value: 任意の SDK 戻り値。

        Returns:
            正規化後の値。
        """
        return normalize_payload(value)
