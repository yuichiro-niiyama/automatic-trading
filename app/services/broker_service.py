from __future__ import annotations

"""moomoo/OpenD 連携サービス（BrokerGateway 実装）。"""

import math
import socket
from datetime import date, datetime, timedelta, timezone
from typing import Optional, Any

from app.core.trading_constants import (
    BROKER_ACCOUNT_CACHE_TTL_SEC,
    BROKER_ACCOUNT_ID_CACHE_TTL_SEC,
    BROKER_CURRENT_PRICE_CACHE_TTL_SEC,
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
from app.services.moomoo_client import MoomooClient
from app.services.trading_profile import TradingProfile

_INTRADAY_KLINE_TYPES = frozenset({"K_1M", "K_3M", "K_5M", "K_15M", "K_30M", "K_60M"})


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
        self._positions_cache_ttl_sec = BROKER_POSITIONS_CACHE_TTL_SEC
        self._account_cache_ttl_sec = BROKER_ACCOUNT_CACHE_TTL_SEC
        self._positions_non_empty_fallback_ttl_sec = BROKER_POSITIONS_NON_EMPTY_FALLBACK_TTL_SEC
        self._account_id_cache_ttl_sec = BROKER_ACCOUNT_ID_CACHE_TTL_SEC
        self._orders_today_cache_ttl_sec = BROKER_ORDERS_TODAY_CACHE_TTL_SEC
        self._orders_history_cache_ttl_sec = BROKER_ORDERS_HISTORY_CACHE_TTL_SEC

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
                message=self._build_sdk_error_message("get_global_state", exc),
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
        """指定された銘柄コードのマーケットスナップショットを取得する。

        Args:
            symbols: 取得対象の銘柄コード一覧（例: ["US.AAPL", "US.MSFT"]）。

        Returns:
            現在値・気配値・出来高などを含む MarketSnapshotResponse。
            取得失敗時は status="error"。
        """

        host = self.client.host
        port = self.client.port

        try:
            sdk = self.client.sdk
            with self.client.quote_context() as quote_ctx:
                # 時間外取引のデータも取得できるよう extended_time=True で購読を要求
                try:
                    quote_ctx.subscribe(symbols, [sdk.SubType.QUOTE], extended_time=True)
                except Exception:
                    pass
                ret, data = quote_ctx.get_market_snapshot(symbols)
            # quote_ctx auto-closed by MoomooClient context manager
        except Exception as exc:
            return MarketSnapshotResponse(
                status="error",
                symbols=symbols,
                rows=[],
                message=self._build_sdk_error_message("get_market_snapshot", exc),
            )

        if ret != getattr(sdk, "RET_OK", 0):
            return MarketSnapshotResponse(status="error", symbols=symbols, rows=[], message=str(data))

        rows = self._dataframe_to_rows(data)
        return MarketSnapshotResponse(status="ok", symbols=symbols, rows=rows, message="Market snapshot retrieved.")

    def get_current_prices(self, symbols: list[str]) -> dict[str, float]:
        """position_list_query の nominal_price を現在価格として返す。

        moomoo の position_list_query が返す nominal_price は、
        moomoo アプリで表示されるポジション評価用の現在価格と同一である。
        市場セッション（プレマーケット・通常取引・アフターマーケット・時間外）に
        応じて moomoo サーバー側で適切な価格が設定されるため、
        セッションを問わず moomoo アプリと完全一致する。

        Args:
            symbols: 取得対象の銘柄コード一覧。

        Returns:
            銘柄コードをキーとする現在価格の辞書。取得失敗時は空辞書。
        結果は3秒間キャッシュされ、同一サイクル内の重複リクエストを防止する。
        """
        from app.services.cache_service import market_data_cache

        if not symbols:
            return {}

        cache_key = f"prices:{','.join(sorted(symbols))}"
        cached = market_data_cache.get(cache_key, ttl=3.0)
        if cached is not None:
            return cached

        result: dict[str, float] = {}
        target_symbols = set(symbols)

        # ポジション保有銘柄は nominal_price（moomooアプリ表示価格）を優先使用する。
        try:
            pos_resp = self.get_positions()
            if pos_resp.status == "ok":
                for bp in pos_resp.positions:
                    sym = str(bp.get("code", ""))
                    if sym and sym in target_symbols:
                        price = float(bp.get("nominal_price", 0) or 0)
                        if price > 0:
                            result[sym] = price
        except Exception:
            pass

        # ポジションのない銘柄は market_snapshot でフォールバック取得する。
        missing = [s for s in target_symbols if s not in result]
        if missing:
            try:
                snap = self.get_market_snapshot(missing)
                if snap.status == "ok":
                    for row in snap.rows:
                        sym = str(row.get("code", ""))
                        # last_price → cur_price → nominal_price の順で取得する。
                        price = float(
                            row.get("last_price") or row.get("cur_price") or row.get("nominal_price") or 0
                        )
                        if sym and price > 0:
                            result[sym] = price
            except Exception:
                pass

        if not result:
            return {}

        market_data_cache.put(cache_key, result)
        return result

    def get_account_information(self, *, currency: Optional[str] = None) -> BrokerAccountResponse:
        """口座一覧と資金情報を取得する。

        `get_acc_list()` と `accinfo_query()` は読み取り系 API です。取引パスワードの unlock や
        注文送信は行わず、Phase2 では口座・権限・資金状態の確認だけに使います。

        複数の REAL 口座が存在する場合、資金残高（total_assets > 0）のある口座を優先します。
        """

        from app.services.cache_service import market_data_cache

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
                    if self._is_matching_trade_env(acc.get("trd_env"), target_env):
                        matching_accounts.append(acc)

                fund_rows: list[dict[str, Any]] = []
                last_error: Optional[str] = None

                # 資金のある口座を優先して探索
                for acc in self._sort_accounts_by_priority(matching_accounts, configured_market):
                    acc_id = self._to_positive_int(acc.get("acc_id"))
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
                    acc_id = self._select_account_id_from_accounts(account_rows)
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
                message=self._build_sdk_error_message("get_account_information", exc),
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
        """保有ポジション一覧を取得する。

        実売買・ペーパートレードのどちらでも、現在の保有状況を確認するための読み取り API です。
        """

        from app.services.cache_service import market_data_cache

        base_key = f"{self.profile.trading_mode}:{self.profile.market_str.upper()}"
        cache_key = f"broker:positions:{base_key}"
        non_empty_cache_key = f"broker:positions_non_empty:{base_key}"

        cached = market_data_cache.get(cache_key, ttl=self._positions_cache_ttl_sec)
        if cached is not None:
            return cached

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
                message=self._build_sdk_error_message("get_positions", exc),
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
            positions=self._dataframe_to_rows(data),
            message="Broker positions retrieved.",
        )
        market_data_cache.put(cache_key, resp)

        if resp.positions:
            market_data_cache.put(non_empty_cache_key, resp)
            return resp

        # OpenD/回線の瞬断時に empty が返るケースがあるため、短時間だけ直近の非空結果へフォールバックする。
        fallback = market_data_cache.get(non_empty_cache_key, ttl=self._positions_non_empty_fallback_ttl_sec)
        if fallback is not None:
            return fallback.model_copy(
                update={"message": "Broker positions retrieved (fallback to recent non-empty snapshot)."}
            )

        return resp

    def get_orders(self, history: bool = False, start_date: Optional[str] = None, end_date: Optional[str] = None) -> BrokerOrdersResponse:
        """注文一覧を取得する。

        `history=False` は当日注文、`history=True` は履歴注文を取得します。どちらも読み取り専用で、
        注文の作成・変更・キャンセルは行いません。

        Args:
            history: True で履歴注文を取得。
            start_date: 履歴取得の開始日（YYYY-MM-DD形式）。未指定時は30日前。
            end_date: 履歴取得の終了日（YYYY-MM-DD形式）。未指定時は本日。
        """

        from app.services.cache_service import market_data_cache

        date_suffix = f":{start_date or 'default'}:{end_date or 'default'}" if history else ""
        cache_key = f"broker:orders:{self.profile.trading_mode}:{self.profile.market_str.upper()}:{'history' if history else 'today'}{date_suffix}"
        ttl = self._orders_history_cache_ttl_sec if history else self._orders_today_cache_ttl_sec
        cached = market_data_cache.get(cache_key, ttl=ttl)
        if cached is not None:
            return cached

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
                        kwargs["start"] = self._ensure_time_format(start_date, is_end=False)
                    if end_date:
                        kwargs["end"] = self._ensure_time_format(end_date, is_end=True)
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
                message=self._build_sdk_error_message("get_orders", exc),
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
            orders=self._dataframe_to_rows(data),
            message="Broker orders retrieved.",
        )
        market_data_cache.put(cache_key, resp)
        return resp

    def get_executions(self, history: bool = False, start_date: Optional[str] = None, end_date: Optional[str] = None) -> BrokerExecutionsResponse:
        """約定一覧を取得する。

        `history=False` は当日約定、`history=True` は履歴約定を取得します。約定確認は
        自動売買のログ整合性に関わるため、Phase2 の読み取り確認として先に実装します。

        Args:
            history: True で履歴約定を取得。
            start_date: 履歴取得の開始日（YYYY-MM-DD形式）。未指定時は30日前。
            end_date: 履歴取得の終了日（YYYY-MM-DD形式）。未指定時は本日。
        """

        try:
            sdk = self.client.sdk
            with self.client.trade_context(self.profile.market, self.profile.security_firm) as trade_ctx:
                query_kwargs = self._build_trade_query_kwargs(sdk, trade_ctx)
                if history:
                    kwargs: dict[str, Any] = {
                        "deal_market": self.profile.market,
                        **query_kwargs,
                    }
                    if start_date:
                        kwargs["start"] = self._ensure_time_format(start_date, is_end=False)
                    if end_date:
                        kwargs["end"] = self._ensure_time_format(end_date, is_end=True)
                    ret, data = trade_ctx.history_deal_list_query(**kwargs)
                else:
                    ret, data = trade_ctx.deal_list_query(
                        deal_market=self.profile.market,
                        refresh_cache=True,
                        **query_kwargs,
                    )

        except Exception as exc:
            return BrokerExecutionsResponse(
                status="error",
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                history=history,
                executions=[],
                message=self._build_sdk_error_message("get_executions", exc),
            )

        if ret != getattr(sdk, "RET_OK", 0):
            # moomoo のペーパートレードでは約定データ API が未対応の場合がある。
            # 接続失敗ではないため、Swagger で確認しやすいよう空配列の成功レスポンスに寄せる。
            if "Paper trading does not support deal data." in str(data):
                return BrokerExecutionsResponse(
                    status="ok",
                    trading_env=self.profile.trading_mode,
                    market=self.profile.market_str,
                    history=history,
                    executions=[],
                    message=str(data),
                )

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
            executions=self._dataframe_to_rows(data),
            message="Broker executions retrieved.",
        )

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
                message=self._build_sdk_error_message("get_permissions", exc),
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
                message=self._build_sdk_error_message("get_capabilities", exc),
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

    def _is_intraday_ktype(self, ktype: str) -> bool:
        """分足など当日イントラデイ向けの足種別か。"""
        return ktype.upper() in _INTRADAY_KLINE_TYPES

    def _get_sub_type(self, sdk: Any, ktype: str) -> Any:
        """足種別に対応する SubType 定数を返す。"""
        normalized = ktype.upper()
        return getattr(sdk.SubType, normalized, sdk.SubType.K_1M)

    def _get_autype(self, sdk: Any) -> Any:
        """ローソク足の復権種別。未対応 SDK では NONE にフォールバック。"""
        return getattr(sdk.AuType, "QFQ", getattr(sdk.AuType, "NONE", None))

    def _subscribe_kline(self, quote_ctx: Any, sdk: Any, symbols: list[str], ktype: str) -> None:
        """get_cur_kline 取得前に銘柄を購読する。失敗しても例外は握りつぶす。"""
        if not symbols:
            return
        try:
            quote_ctx.subscribe(symbols, [self._get_sub_type(sdk, ktype)], subscribe_push=False)
        except Exception:
            pass

    def _fetch_kline_rows(
        self,
        quote_ctx: Any,
        sdk: Any,
        symbol: str,
        ktype: str,
        count: int,
    ) -> tuple[int, list[dict], str]:
        """OpenD からローソク足 rows を取得する。

        分足は subscribe + get_cur_kline（最新足）を使う。
        request_history_kline だけだと paper 環境で古い履歴が返ることがある。
        """
        if self._is_intraday_ktype(ktype):
            self._subscribe_kline(quote_ctx, sdk, [symbol], ktype)
            kl = self._get_kline_type(sdk, ktype)
            ret, data = quote_ctx.get_cur_kline(
                code=symbol,
                num=count,
                ktype=kl,
                autype=self._get_autype(sdk),
            )
            if ret != getattr(sdk, "RET_OK", 0):
                return ret, [], str(data)
            return ret, self._dataframe_to_rows(data), "get_cur_kline"

        ret_payload = quote_ctx.request_history_kline(
            code=symbol,
            ktype=self._get_kline_type(sdk, ktype),
            max_count=count,
            extended_time=True,
        )
        if isinstance(ret_payload, tuple) and len(ret_payload) >= 2:
            ret = ret_payload[0]
            data = ret_payload[1]
        else:
            return -1, [], f"Unexpected response: {ret_payload}"
        if ret != getattr(sdk, "RET_OK", 0):
            return ret, [], str(data)
        return ret, self._dataframe_to_rows(data), "request_history_kline"

    def _candles_cache_key(self, symbol: str, ktype: str, count: int) -> tuple[str, float]:
        """ローソク足キャッシュキーと TTL を返す。"""
        from datetime import date

        source = "cur" if self._is_intraday_ktype(ktype) else "hist"
        day_suffix = f":{date.today().isoformat()}" if ktype == "K_DAY" else ""
        cache_key = f"candles:{source}:{symbol}:{ktype}:{count}{day_suffix}"
        ttl = 3600.0 if ktype == "K_DAY" else 60.0
        return cache_key, ttl

    def get_market_candles(self, symbol: str, ktype: str, count: int) -> MarketCandlesResponse:
        """指定銘柄の履歴ローソク足を取得する。

        OpenD の `request_history_kline()` を利用し、最新側から `count` 件を返す。
        K_DAY は日中不変のため長時間キャッシュする。

        Args:
            symbol: 銘柄コード（例: US.AAPL）。
            ktype: 足種別（K_1M, K_5M, K_15M, K_60M, K_DAY など）。
            count: 取得件数（1-1000）。

        Returns:
            ローソク足データを含む MarketCandlesResponse。
            取得失敗時は status="error"。
        """
        from app.services.cache_service import market_data_cache

        cache_key, ttl = self._candles_cache_key(symbol, ktype, count)
        cached = market_data_cache.get(cache_key, ttl=ttl)
        if cached is not None:
            return cached

        try:
            sdk = self.client.sdk
            with self.client.quote_context() as quote_ctx:
                ret, rows, source = self._fetch_kline_rows(quote_ctx, sdk, symbol, ktype, count)
        except Exception as exc:
            return MarketCandlesResponse(
                status="error",
                symbol=symbol,
                ktype=ktype,
                count=count,
                rows=[],
                message=self._build_sdk_error_message("get_market_candles", exc),
            )

        if ret != getattr(sdk, "RET_OK", 0):
            return MarketCandlesResponse(
                status="error", symbol=symbol, ktype=ktype, count=count, rows=[], message=source,
            )

        resp = MarketCandlesResponse(
            status="ok",
            symbol=symbol,
            ktype=ktype,
            count=count,
            rows=rows,
            message=f"Market candles retrieved via {source}.",
        )
        market_data_cache.put(cache_key, resp)
        return resp

    def get_market_candles_batch(
        self, requests: list[tuple[str, str, int]]
    ) -> list[MarketCandlesResponse]:
        """複数銘柄のローソク足を単一の OpenQuoteContext で一括取得する。

        キャッシュ済みのデータは OpenD に問い合わせず再利用する。

        Args:
            requests: (symbol, ktype, count) のリスト。

        Returns:
            各リクエストに対応する MarketCandlesResponse のリスト（順序保持）。
        """
        from app.services.cache_service import market_data_cache

        if not requests:
            return []

        results: list[Optional[MarketCandlesResponse]] = [None] * len(requests)
        uncached: list[tuple[int, str, str, int, str, float]] = []
        for i, (symbol, ktype, count) in enumerate(requests):
            cache_key, ttl = self._candles_cache_key(symbol, ktype, count)
            cached = market_data_cache.get(cache_key, ttl=ttl)
            if cached is not None:
                results[i] = cached
            else:
                uncached.append((i, symbol, ktype, count, cache_key, ttl))

        if not uncached:
            return [r for r in results if r is not None]  # type: ignore[return-value]

        try:
            sdk = self.client.sdk
            with self.client.quote_context() as quote_ctx:
                # 分足は ktype ごとにまとめて subscribe してから get_cur_kline する。
                intraday_by_ktype: dict[str, list[str]] = {}
                for _idx, symbol, ktype, _count, _cache_key, _ttl in uncached:
                    if self._is_intraday_ktype(ktype):
                        intraday_by_ktype.setdefault(ktype, [])
                        if symbol not in intraday_by_ktype[ktype]:
                            intraday_by_ktype[ktype].append(symbol)
                for ktype, symbols in intraday_by_ktype.items():
                    self._subscribe_kline(quote_ctx, sdk, symbols, ktype)

                for idx, symbol, ktype, count, cache_key, ttl in uncached:
                    try:
                        ret, rows, detail = self._fetch_kline_rows(
                            quote_ctx, sdk, symbol, ktype, count,
                        )
                        if ret != getattr(sdk, "RET_OK", 0):
                            results[idx] = MarketCandlesResponse(
                                status="error", symbol=symbol, ktype=ktype,
                                count=count, rows=[], message=detail,
                            )
                            continue

                        resp = MarketCandlesResponse(
                            status="ok", symbol=symbol, ktype=ktype,
                            count=count, rows=rows,
                            message=f"Market candles retrieved via {detail}.",
                        )
                        market_data_cache.put(cache_key, resp)
                        results[idx] = resp
                    except Exception as exc:
                        results[idx] = MarketCandlesResponse(
                            status="error", symbol=symbol, ktype=ktype,
                            count=count, rows=[],
                            message=self._build_sdk_error_message("get_market_candles_batch", exc),
                        )
        except Exception as exc:
            for idx, symbol, ktype, count, _cache_key, _ttl in uncached:
                if results[idx] is None:
                    results[idx] = MarketCandlesResponse(
                        status="error", symbol=symbol, ktype=ktype,
                        count=count, rows=[],
                        message=self._build_sdk_error_message("get_market_candles_batch", exc),
                    )

        return results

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
                message=self._build_sdk_error_message("acctradinginfo_query", exc),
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
                    message=self._build_sdk_error_message("check_order_types", exc),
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
        """moomoo SDK 経由で注文を発行する。

        Args:
            symbol: 銘柄コード（例: US.AAPL）。
            side: 売買方向（BUY / SELL）。
            order_type: 注文種別（MARKET / LIMIT / NORMAL）。
            qty: 注文数量。
            price: 指値価格（LIMIT 注文時に必須）。
            session: 注文セッション（RTH / ETH / ALL / NONE）。

        Returns:
            status: ok / error
            broker_order_id: moomoo 側の注文 ID
            message: 補足メッセージ
        """
        try:
            sdk = self.client.sdk
            with self.client.trade_context(self.profile.market, self.profile.security_firm) as trade_ctx:
                trd_side = sdk.TrdSide.BUY if side.upper() == "BUY" else sdk.TrdSide.SELL
                otype = self._get_order_type(sdk, order_type)
                query_kwargs = self._build_trade_query_kwargs(sdk, trade_ctx)

                # live モードは全セッション許可。paper モードでは overnight 制限を
                # 回避するためデフォルトセッション（N/A）を使用する。
                # Paper取引は session=ALL 非対応（\"Paper trading does not support the overnight session yet\"）。
                place_kwargs: dict = {
                    "code": symbol,
                    "price": price or 0.0,
                    "qty": qty,
                    "trd_side": trd_side,
                    "order_type": otype,
                }
                place_kwargs.update(query_kwargs)
                session_name = (session or "").upper()
                if session_name and hasattr(sdk, "Session") and hasattr(sdk.Session, session_name):
                    place_kwargs["session"] = getattr(sdk.Session, session_name)
                elif self.profile.trading_mode == "live":
                    place_kwargs["session"] = sdk.Session.ALL

                # US株のETH/ALLでは時間外約定を許可する。
                if session_name in {"ETH", "ALL"}:
                    place_kwargs["fill_outside_rth"] = True
                ret, data = trade_ctx.place_order(**place_kwargs)

        except Exception as exc:
            return {"status": "error", "broker_order_id": None, "message": self._build_sdk_error_message("place_order", exc)}

        if ret != getattr(sdk, "RET_OK", 0):
            return {"status": "error", "broker_order_id": None, "message": str(data)}

        rows = self._dataframe_to_rows(data)
        if not rows:
            return {"status": "error", "broker_order_id": None, "message": "No order data returned."}
        order_id = str(rows[0].get("order_id", ""))
        return {"status": "ok", "broker_order_id": order_id, "message": "Order placed."}

    def cancel_order(self, broker_order_id: str) -> dict:
        """moomoo SDK 経由で注文をキャンセルする。

        Args:
            broker_order_id: moomoo 側の注文 ID。

        Returns:
            status: ok / error
            message: 補足メッセージ
        """
        try:
            sdk = self.client.sdk
            with self.client.trade_context(self.profile.market, self.profile.security_firm) as trade_ctx:
                query_kwargs = self._build_trade_query_kwargs(sdk, trade_ctx)
                ret, data = trade_ctx.modify_order(
                    modify_order_op=sdk.ModifyOrderOp.CANCEL,
                    order_id=broker_order_id,
                    qty=0,
                    price=0.0,
                    **query_kwargs,
                )

        except Exception as exc:
            return {"status": "error", "message": self._build_sdk_error_message("cancel_order", exc)}

        if ret != getattr(sdk, "RET_OK", 0):
            return {"status": "error", "message": str(data)}
        return {"status": "ok", "message": "Order canceled."}

    def sync_order_status(self, broker_order_id: Optional[str] = None) -> list[dict]:
        """moomoo から当日の注文ステータスを取得する。

        Args:
            broker_order_id: 特定の注文 ID（None の場合は全件）。

        Returns:
            注文情報のリスト。
        """
        try:
            sdk = self.client.sdk
            with self.client.trade_context(self.profile.market, self.profile.security_firm) as trade_ctx:
                query_kwargs = self._build_trade_query_kwargs(sdk, trade_ctx)
                ret, data = trade_ctx.order_list_query(
                    order_market=self.profile.market,
                    **query_kwargs,
                )

        except Exception as exc:
            return [{"status": "error", "message": self._build_sdk_error_message("order_list_query", exc)}]

        if ret != getattr(sdk, "RET_OK", 0):
            return [{"status": "error", "message": str(data)}]

        rows = self._dataframe_to_rows(data)
        if broker_order_id:
            rows = [r for r in rows if str(r.get("order_id", "")) == broker_order_id]
        return rows

    @staticmethod
    def _ensure_time_format(date_str: str, is_end: bool = False) -> str:
        """日付文字列に時刻部分がなければ補完する。

        moomoo SDK の check_date_str_format は時刻部分必須のため、
        "YYYY-MM-DD" → "YYYY-MM-DD 00:00:00" または "YYYY-MM-DD 23:59:59" に変換する。
        """
        if ":" in date_str:
            return date_str
        time_suffix = "23:59:59" if is_end else "00:00:00"
        return f"{date_str.strip()} {time_suffix}"

    def _build_trade_query_kwargs(self, sdk: Any, trade_ctx: Any) -> dict[str, Any]:
        """取引系 API で共通利用する照会引数を構築する。"""

        kwargs: dict[str, Any] = {"trd_env": self.profile.trade_env}
        acc_id = self._resolve_account_id(sdk, trade_ctx)
        if acc_id is not None:
            kwargs["acc_id"] = acc_id
        return kwargs

    def _resolve_account_id(self, sdk: Any, trade_ctx: Any) -> Optional[int]:
        """実効取引環境に一致する口座 ID を返す。

        acc_index は口座追加/削除で変動しうるため、可能な限り acc_id を明示指定する。
        """
        from app.services.cache_service import market_data_cache

        cache_key = f"broker:account_id:{self.profile.trading_mode}:{self.profile.market_str.upper()}"
        cached = market_data_cache.get(cache_key, ttl=self._account_id_cache_ttl_sec)
        if isinstance(cached, int) and cached > 0:
            return cached

        try:
            ret, account_data = trade_ctx.get_acc_list()
            if ret != getattr(sdk, "RET_OK", 0):
                return None
            accounts = self._dataframe_to_rows(account_data)
            acc_id = self._select_account_id_from_accounts(accounts)
            if acc_id is not None:
                market_data_cache.put(cache_key, acc_id)
            return acc_id
        except Exception:
            return None

    def _select_account_id_from_accounts(self, accounts: list[dict[str, Any]]) -> Optional[int]:
        """口座一覧から実効取引環境に最適な acc_id を選択する。"""
        if not accounts:
            return None

        target_env = "REAL" if self.profile.trading_mode in {"real", "live"} else "SIMULATE"
        configured_market = self.profile.market_str.upper()

        # 口座を優先度順にソート（CASH 優先）
        sorted_accounts = self._sort_accounts_by_priority(accounts, configured_market)

        # 1) 環境一致 + 市場一致
        for account in sorted_accounts:
            acc_id = self._to_positive_int(account.get("acc_id"))
            if acc_id is None:
                continue
            if self._is_matching_trade_env(account.get("trd_env"), target_env) and self._has_market_permission(
                account.get("trdmarket_auth"), configured_market
            ):
                return acc_id

        # 2) 環境一致のみ
        for account in sorted_accounts:
            acc_id = self._to_positive_int(account.get("acc_id"))
            if acc_id is None:
                continue
            if self._is_matching_trade_env(account.get("trd_env"), target_env):
                return acc_id

        return None

    def _sort_accounts_by_priority(
        self, accounts: list[dict[str, Any]], configured_market: str
    ) -> list[dict[str, Any]]:
        """口座リストを優先度順にソートして返す。

        1. 市場権限あり（CASH → MARGIN の順）
        2. 市場権限なし（CASH → MARGIN の順）

        Returns:
            ソート済みの口座リスト（新規リスト）。
        """

        def _sort_key(acc: dict[str, Any]) -> tuple[int, int]:
            has_market = 1 if self._has_market_permission(acc.get("trdmarket_auth"), configured_market) else 0
            acc_type = str(acc.get("acc_type", "")).upper()
            # CASH を MARGIN より優先（現物取引を優先）
            type_rank = 0 if acc_type == "CASH" else 1
            return (-has_market, type_rank)

        return sorted(accounts, key=_sort_key)

    @staticmethod
    def _to_positive_int(value: Any) -> Optional[int]:
        """正の整数へ変換可能なら返す。"""
        try:
            converted = int(value)
            return converted if converted > 0 else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _is_matching_trade_env(raw_env: Any, target_env: str) -> bool:
        """口座行の trd_env が target_env と一致するかを判定する。"""
        if raw_env is None:
            return False
        text = str(raw_env).upper()
        if target_env in text:
            return True
        if target_env == "SIMULATE" and text in {"1", "PAPER"}:
            return True
        if target_env == "REAL" and text in {"0", "LIVE"}:
            return True
        return False

    @staticmethod
    def _has_market_permission(raw_markets: Any, configured_market: str) -> bool:
        """口座が設定市場の取引権限を持つかを判定する。"""
        if raw_markets is None:
            return False
        if not isinstance(raw_markets, list):
            raw_markets = [raw_markets]
        market_set = {str(item).upper() for item in raw_markets}
        return configured_market in market_set

    def _get_kline_type(self, sdk: Any, ktype: str) -> Any:
        """文字列で受けた足種別を SDK の `KLType` 定数へ変換する。"""

        normalized = ktype.upper()
        return getattr(sdk.KLType, normalized, sdk.KLType.K_1M)

    def _get_order_type(self, sdk: Any, order_type: str) -> Any:
        """文字列で受けた注文種別を SDK の `OrderType` 定数へ変換する。"""

        normalized = order_type.upper()
        if not hasattr(sdk.OrderType, normalized):
            raise ValueError(f"Unsupported order type: {order_type}")
        return getattr(sdk.OrderType, normalized)

    def _build_sdk_error_message(self, action: str, exc: Exception) -> str:
        """SDK 呼び出し失敗時のメッセージを原因種別ごとに整形する。

        タイムアウト・接続拒否・切断を判別し、運用時の切り分けを容易にする。

        Args:
            action: 失敗した SDK アクション名（例: get_market_snapshot）。
            exc: 発生した例外。

        Returns:
            原因分類（タイムアウト/接続拒否/DNS 解決失敗など）を含むエラーメッセージ文字列。
        """

        detail = str(exc) or exc.__class__.__name__

        if isinstance(exc, (TimeoutError, socket.timeout)):
            return f"{action} failed: timeout while waiting for OpenD response. detail={detail}"

        if isinstance(exc, OSError):
            if getattr(exc, "errno", None) in {54, 61, 104, 111}:
                return f"{action} failed: OpenD connection was closed or refused. detail={detail}"
            return f"{action} failed: OpenD network error. detail={detail}"

        if isinstance(exc, ConnectionError):
            return f"{action} failed: OpenD connection error. detail={detail}"

        return f"{action} failed: {detail}"

    def _dataframe_to_rows(self, data: Any) -> list[dict[str, Any]]:
        """SDK の DataFrame 風データを API レスポンス用の行リストへ変換する。"""

        if hasattr(data, "to_dict"):
            return [self._normalize_payload(row) for row in data.to_dict(orient="records")]

        normalized = self._normalize_payload(data)
        if isinstance(normalized, list):
            return [row if isinstance(row, dict) else {"value": row} for row in normalized]
        if isinstance(normalized, dict):
            return [normalized]
        return [{"value": normalized}]

    def _normalize_payload(self, value: Any) -> Any:
        """SDK の戻り値を JSON で扱いやすい Python 標準型へ正規化する。

        moomoo SDK は pandas / numpy の型や NaN を返すことがあるため、
        Swagger やフロントで扱いやすいように再帰的に変換します。
        """

        if isinstance(value, dict):
            return {str(key): self._normalize_payload(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._normalize_payload(item) for item in value]
        # JSON には NaN がないため、欠損値は None として返す。
        if isinstance(value, float) and math.isnan(value):
            return None
        if hasattr(value, "item"):
            return self._normalize_payload(value.item())
        return value
