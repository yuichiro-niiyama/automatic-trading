"""口座の取引能力・注文種別・ETH 対応の照会。BrokerAccountQueries から切り出した。"""

from typing import TYPE_CHECKING, Any, Optional

from app.schemas.broker import (
    BrokerCapabilitiesResponse,
    BrokerCapabilityOrderType,
    BrokerOrderTypeCheck,
    BrokerOrderTypesResponse,
    BrokerTradingInfoResponse,
)
from app.services.broker.sdk_payload import build_sdk_error_message, dataframe_to_rows

if TYPE_CHECKING:
    from app.services.broker.account_queries import BrokerAccountQueries


class BrokerAccountCapabilityQueries:
    """get_capabilities / acctradinginfo 系の読み取り照会を担当する。"""

    def __init__(self, owner: "BrokerAccountQueries") -> None:
        """Args:
            owner: 口座照会ファサード（client / profile / バインド済みコールバックへのアクセス用）。

        Returns:
            None。
        """
        self._owner = owner

    def get_capabilities(self, symbol: str, price: float) -> BrokerCapabilitiesResponse:
        """取引権限・対象市場・注文種別の最終確認をまとめて取得する。

        Args:
            symbol: 確認対象銘柄（例: US.AAPL）。
            price: acctradinginfo_query に渡す想定価格。

        Returns:
            市場権限と注文種別ごとの可否を含む BrokerCapabilitiesResponse。
        """
        profile = self._owner.profile
        allowed_order_types = profile.allowed_order_types
        configured_market = profile.market_str.upper()

        if self._owner._build_trade_query_kwargs is None or self._owner._get_order_type is None:
            # BrokerService 初期化前の未バインド状態
            return BrokerCapabilitiesResponse(
                status="error",
                trading_env=profile.trading_mode,
                configured_market=configured_market,
                available_markets=[],
                market_supported=False,
                available_acc_types=[],
                allowed_order_types=allowed_order_types,
                order_type_checks=[],
                message="Trade query builder or order type resolver is not bound.",
            )

        try:
            client = self._owner.client
            sdk = client.sdk
            with client.trade_context(profile.market, profile.security_firm) as trade_ctx:
                ret, data = trade_ctx.get_acc_list()
                if ret != getattr(sdk, "RET_OK", 0):
                    # 口座一覧取得失敗
                    return BrokerCapabilitiesResponse(
                        status="error",
                        trading_env=profile.trading_mode,
                        configured_market=configured_market,
                        available_markets=[],
                        market_supported=False,
                        available_acc_types=[],
                        allowed_order_types=allowed_order_types,
                        order_type_checks=[],
                        message=str(data),
                    )

                accounts = dataframe_to_rows(data)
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
                query_kwargs = self._owner._build_trade_query_kwargs(sdk, trade_ctx)

                for order_type in allowed_order_types:
                    if not market_supported:
                        # 設定市場が口座権限に無い場合は全種別を unsupported とする
                        checks.append(
                            BrokerCapabilityOrderType(
                                order_type=order_type,
                                supported=False,
                                message=f"Configured market is not allowed by account permissions: {configured_market}",
                            )
                        )
                        continue

                    try:
                        order_type_enum = self._owner._get_order_type(sdk, order_type)
                    except ValueError as exc:
                        # SDK に存在しない注文種別文字列
                        checks.append(
                            BrokerCapabilityOrderType(
                                order_type=order_type,
                                supported=False,
                                message=str(exc),
                            )
                        )
                        continue

                    # 銘柄・価格・注文種別ごとに取引可能数量を照会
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
            # SDK 例外は error レスポンスへ集約
            return BrokerCapabilitiesResponse(
                status="error",
                trading_env=profile.trading_mode,
                configured_market=configured_market,
                available_markets=[],
                market_supported=False,
                available_acc_types=[],
                allowed_order_types=allowed_order_types,
                order_type_checks=[],
                message=build_sdk_error_message("get_capabilities", exc),
            )

        # 全注文種別の照会完了
        return BrokerCapabilitiesResponse(
            status="ok",
            trading_env=profile.trading_mode,
            configured_market=configured_market,
            available_markets=available_markets,
            market_supported=market_supported,
            available_acc_types=sorted(acc_type_set),
            allowed_order_types=allowed_order_types,
            order_type_checks=checks,
            message="Broker capabilities retrieved.",
        )

    def get_trading_info(self, symbol: str, order_type: str, price: float) -> BrokerTradingInfoResponse:
        """指定銘柄・注文種別の取引可能数量情報を取得する。

        Args:
            symbol: 銘柄コード（例: US.AAPL）。
            order_type: 注文種別（NORMAL / MARKET など）。
            price: 照会に使用する想定価格。

        Returns:
            取引可能数量情報を含む BrokerTradingInfoResponse。
        """
        profile = self._owner.profile
        normalized_order_type = order_type.upper()
        allowed_order_types = profile.allowed_order_types
        if normalized_order_type not in allowed_order_types:
            # プロファイルで許可されていない注文種別
            return BrokerTradingInfoResponse(
                status="error",
                trading_env=profile.trading_mode,
                market=profile.market_str,
                symbol=symbol,
                order_type=normalized_order_type,
                price=price,
                rows=[],
                message=f"Order type is not allowed by configuration: {normalized_order_type}",
            )

        if self._owner._build_trade_query_kwargs is None or self._owner._get_order_type is None:
            # 依存コールバック未登録
            return BrokerTradingInfoResponse(
                status="error",
                trading_env=profile.trading_mode,
                market=profile.market_str,
                symbol=symbol,
                order_type=normalized_order_type,
                price=price,
                rows=[],
                message="Trade query builder or order type resolver is not bound.",
            )

        try:
            client = self._owner.client
            sdk = client.sdk
            with client.trade_context(profile.market, profile.security_firm) as trade_ctx:
                query_kwargs = self._owner._build_trade_query_kwargs(sdk, trade_ctx)
                # acctradinginfo_query で最大取引可能数量を取得
                ret, data = trade_ctx.acctradinginfo_query(
                    order_type=self._owner._get_order_type(sdk, normalized_order_type),
                    code=symbol,
                    price=price,
                    **query_kwargs,
                )

        except Exception as exc:
            # SDK 接続・照会例外
            return BrokerTradingInfoResponse(
                status="error",
                trading_env=profile.trading_mode,
                market=profile.market_str,
                symbol=symbol,
                order_type=normalized_order_type,
                price=price,
                rows=[],
                message=build_sdk_error_message("acctradinginfo_query", exc),
            )

        if ret != getattr(sdk, "RET_OK", 0):
            # acctradinginfo_query が RET_OK 以外
            return BrokerTradingInfoResponse(
                status="error",
                trading_env=profile.trading_mode,
                market=profile.market_str,
                symbol=symbol,
                order_type=normalized_order_type,
                price=price,
                rows=[],
                message=str(data),
            )

        return BrokerTradingInfoResponse(
            status="ok",
            trading_env=profile.trading_mode,
            market=profile.market_str,
            symbol=symbol,
            order_type=normalized_order_type,
            price=price,
            rows=dataframe_to_rows(data),
            message="Broker trading info retrieved.",
        )

    def check_order_types(
        self,
        symbol: str,
        price: float,
        order_types: Optional[list[str]] = None,
    ) -> BrokerOrderTypesResponse:
        """注文種別の利用可否を確認する。

        Args:
            symbol: 確認対象銘柄（例: US.AAPL）。
            price: acctradinginfo 照会に使う価格。
            order_types: 確認する種別。None のときプロファイル許可種別すべて。

        Returns:
            種別ごとの可否を含む BrokerOrderTypesResponse。
        """
        profile = self._owner.profile
        allowed_order_types = profile.allowed_order_types
        target_order_types = [item.upper() for item in order_types] if order_types else allowed_order_types
        checks: list[BrokerOrderTypeCheck] = []

        if self._owner._build_trade_query_kwargs is None or self._owner._get_order_type is None:
            # 未バインド時はワイルドカード行でエラーを返す
            checks.append(
                BrokerOrderTypeCheck(
                    order_type="*",
                    supported=False,
                    message="Trade query builder or order type resolver is not bound.",
                )
            )
            return BrokerOrderTypesResponse(
                status="ok",
                trading_env=profile.trading_mode,
                market=profile.market_str,
                symbol=symbol,
                price=price,
                allowed_order_types=allowed_order_types,
                checks=checks,
                message="Order type checks completed.",
            )

        try:
            client = self._owner.client
            sdk = client.sdk
            with client.trade_context(profile.market, profile.security_firm) as trade_ctx:
                query_kwargs = self._owner._build_trade_query_kwargs(sdk, trade_ctx)
                for order_type in target_order_types:
                    if order_type not in allowed_order_types:
                        # 設定で許可されていない種別はスキップ照会
                        checks.append(
                            BrokerOrderTypeCheck(
                                order_type=order_type,
                                supported=False,
                                message=f"Order type is not allowed by configuration: {order_type}",
                            )
                        )
                        continue

                    try:
                        order_type_enum = self._owner._get_order_type(sdk, order_type)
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
            # 照会ループ全体の SDK 例外
            checks.append(
                BrokerOrderTypeCheck(
                    order_type="*",
                    supported=False,
                    message=build_sdk_error_message("check_order_types", exc),
                )
            )

        return BrokerOrderTypesResponse(
            status="ok",
            trading_env=profile.trading_mode,
            market=profile.market_str,
            symbol=symbol,
            price=price,
            allowed_order_types=allowed_order_types,
            checks=checks,
            message="Order type checks completed.",
        )

    def supports_us_margin_paper_eth(
        self,
        accounts: Optional[list[dict[str, Any]]] = None,
    ) -> bool:
        """US margin paper 口座で ETH（プレ/アフター）取引が可能かを返す。

        Args:
            accounts: 事前取得済み口座一覧。未指定時は get_account_information() で取得。

        Returns:
            SIMULATE かつ sim_acc_type=STOCK_AND_OPTION かつ US 権限ありなら True。
        """
        profile = self._owner.profile
        if profile.trading_mode != "paper":
            # live/real では ETH paper 判定の対象外
            return False

        account_rows = accounts
        if account_rows is None:
            # 口座一覧が未指定なら口座照会から取得
            account = self._owner.get_account_information()
            if account.status != "ok":
                return False
            account_rows = account.accounts

        for row in account_rows or []:
            # SIMULATE + STOCK_AND_OPTION + US 権限の口座を探す
            sim_acc_type = str(row.get("sim_acc_type", "")).upper()
            trd_env = str(row.get("trd_env", "")).upper()
            markets = row.get("trdmarket_auth", [])
            if not isinstance(markets, list):
                markets = [markets]
            market_set = {str(m).upper() for m in markets}

            if "SIMULATE" in trd_env and sim_acc_type == "STOCK_AND_OPTION" and "US" in market_set:
                return True
        return False
