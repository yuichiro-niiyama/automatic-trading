"""口座・権限・取引可能数量の読み取り照会。BrokerService から切り出した。"""

from typing import Any, Callable, Optional

from app.schemas.broker import (
    BrokerAccountResponse,
    BrokerCapabilitiesResponse,
    BrokerOrderTypesResponse,
    BrokerPermissionsResponse,
    BrokerTradingInfoResponse,
)
from app.services.broker.account_capability_queries import BrokerAccountCapabilityQueries
from app.services.broker.account_resolver import (
    BrokerAccountResolver,
    is_matching_trade_env,
    sort_accounts_by_priority,
    to_positive_int,
)
from app.services.broker.sdk_call_timeout import run_with_opend_timeout
from app.services.broker.sdk_payload import build_sdk_error_message, dataframe_to_rows
from app.infrastructure.cache import market_data_cache
from app.clients.moomoo_client import MoomooClient
from app.domain.trading_profile import TradingProfile


class BrokerAccountQueries:
    """get_acc_list / accinfo_query / acctradinginfo_query の読み取りを担当する。"""

    def __init__(
        self,
        client: MoomooClient,
        profile: TradingProfile,
        account_resolver: BrokerAccountResolver,
        *,
        account_cache_ttl_sec: float,
    ) -> None:
        """Args:
            client: moomoo SDK ラッパー。
            profile: 取引プロファイル。
            account_resolver: 口座 ID 解決。
            account_cache_ttl_sec: 口座情報キャッシュ TTL。

        Returns:
            None。
        """
        self.client = client
        self.profile = profile
        self._account_resolver = account_resolver
        self._account_cache_ttl_sec = account_cache_ttl_sec
        self._build_trade_query_kwargs: Optional[Callable[[Any, Any], dict[str, Any]]] = None
        self._get_order_type: Optional[Callable[[Any, str], Any]] = None
        self._capabilities = BrokerAccountCapabilityQueries(self)

    def bind_trade_query_builder(
        self, build_trade_query_kwargs: Callable[[Any, Any], dict[str, Any]]
    ) -> None:
        """acc_id 付き照会 kwargs を組み立てる関数を登録する。

        Args:
            build_trade_query_kwargs: (sdk, trade_ctx) → kwargs の関数。

        Returns:
            None。
        """
        self._build_trade_query_kwargs = build_trade_query_kwargs

    def bind_order_type_resolver(self, get_order_type: Callable[[Any, str], Any]) -> None:
        """注文種別文字列を SDK 定数へ変換する関数を登録する。

        Args:
            get_order_type: (sdk, order_type) → SDK OrderType 定数の関数。

        Returns:
            None。
        """
        self._get_order_type = get_order_type

    def get_account_information(self, *, currency: Optional[str] = None) -> BrokerAccountResponse:
        """口座一覧と資金情報を取得する。

        `get_acc_list()` と `accinfo_query()` は読み取り系 API です。取引パスワードの unlock や
        注文送信は行わず、Phase2 では口座・権限・資金状態の確認だけに使います。

        複数の REAL 口座が存在する場合、資金残高（total_assets > 0）のある口座を優先します。

        Args:
            currency: 資金照会の通貨。未指定時はプロファイル既定。

        Returns:
            口座行・資金行を含む BrokerAccountResponse。SDK 失敗時は status=error。
        """
        cache_key = f"broker:account:{self.profile.trading_mode}:{self.profile.market_str.upper()}"
        cached = market_data_cache.get(cache_key, ttl=self._account_cache_ttl_sec)
        if cached is not None:
            # TTL 内のキャッシュヒット
            return cached

        def fetch() -> BrokerAccountResponse:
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

                    account_rows = dataframe_to_rows(account_data)

                    target_env = "REAL" if self.profile.trading_mode in {"real", "live"} else "SIMULATE"
                    configured_market = self.profile.market_str.upper()
                    matching_accounts: list[dict[str, Any]] = []
                    for acc in account_rows:
                        if is_matching_trade_env(acc.get("trd_env"), target_env):
                            matching_accounts.append(acc)

                    fund_rows: list[dict[str, Any]] = []
                    last_error: Optional[str] = None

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
                            rows = dataframe_to_rows(fund_data)
                            if rows:
                                fund_rows = rows
                                total_assets = rows[0].get("total_assets", 0)
                                if isinstance(total_assets, (int, float)) and float(total_assets) > 0:
                                    break
                        else:
                            last_error = str(fund_data)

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
                        fund_rows = dataframe_to_rows(fund_data)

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

        try:
            return run_with_opend_timeout(fetch, action="get_account_information")
        except TimeoutError as exc:
            return BrokerAccountResponse(
                status="error",
                trading_env=self.profile.trading_mode,
                market=self.profile.market_str,
                accounts=[],
                funds=[],
                message=build_sdk_error_message("get_account_information", exc),
            )

    def get_permissions(self) -> BrokerPermissionsResponse:
        """口座権限を要約して取得する。

        `get_acc_list()` の結果から市場権限や口座種別を抽出し、運用前チェックに使える
        形で返します。注文送信などの副作用はありません。

        Returns:
            利用可能市場・口座種別を含む BrokerPermissionsResponse。
        """
        try:
            sdk = self.client.sdk
            with self.client.trade_context(self.profile.market, self.profile.security_firm) as trade_ctx:
                ret, data = trade_ctx.get_acc_list()

        except Exception as exc:
            # SDK 接続・コンテキスト生成失敗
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
            # get_acc_list 戻り値が RET_OK 以外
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

        accounts = dataframe_to_rows(data)
        market_set: set[str] = set()
        acc_type_set: set[str] = set()
        for account in accounts:
            # 各口座の市場権限・口座種別を集合へ集約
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
        """取引権限・対象市場・注文種別の最終確認（BrokerAccountCapabilityQueries へ委譲）。

        Args:
            symbol: 確認対象銘柄（例: US.AAPL）。
            price: acctradinginfo_query に渡す想定価格。

        Returns:
            市場権限と注文種別ごとの可否を含む BrokerCapabilitiesResponse。
        """
        return self._capabilities.get_capabilities(symbol, price)

    def get_trading_info(self, symbol: str, order_type: str, price: float) -> BrokerTradingInfoResponse:
        """指定銘柄・注文種別の取引可能数量情報（BrokerAccountCapabilityQueries へ委譲）。

        Args:
            symbol: 銘柄コード（例: US.AAPL）。
            order_type: 注文種別（NORMAL / MARKET など）。
            price: 照会に使用する想定価格。

        Returns:
            取引可能数量情報を含む BrokerTradingInfoResponse。
        """
        return self._capabilities.get_trading_info(symbol, order_type, price)

    def check_order_types(
        self,
        symbol: str,
        price: float,
        order_types: Optional[list[str]] = None,
    ) -> BrokerOrderTypesResponse:
        """注文種別の利用可否確認（BrokerAccountCapabilityQueries へ委譲）。

        Args:
            symbol: 確認対象銘柄（例: US.AAPL）。
            price: acctradinginfo 照会に使う価格。
            order_types: 確認する種別。None のときプロファイル許可種別すべて。

        Returns:
            種別ごとの可否を含む BrokerOrderTypesResponse。
        """
        return self._capabilities.check_order_types(symbol, price, order_types=order_types)

    def supports_us_margin_paper_eth(
        self,
        accounts: Optional[list[dict[str, Any]]] = None,
    ) -> bool:
        """US margin paper 口座の ETH 対応判定（BrokerAccountCapabilityQueries へ委譲）。

        Args:
            accounts: 事前取得済み口座一覧。未指定時は get_account_information() で取得。

        Returns:
            SIMULATE かつ sim_acc_type=STOCK_AND_OPTION かつ US 権限ありなら True。
        """
        return self._capabilities.supports_us_margin_paper_eth(accounts=accounts)
