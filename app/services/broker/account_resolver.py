"""moomoo 口座一覧から実効 acc_id を選択するロジック。BrokerService から切り出した。"""

from typing import Any, Callable, Optional

from app.domain.trading_profile import TradingProfile


def to_positive_int(value: Any) -> Optional[int]:
    """正の整数へ変換可能なら返す。

    Args:
        value: SDK 口座行の acc_id 等。

    Returns:
        1 以上の int。変換不能または 0 以下は None。
    """
    try:
        converted = int(value)
        return converted if converted > 0 else None
    except (TypeError, ValueError):
        return None


def is_matching_trade_env(raw_env: Any, target_env: str) -> bool:
    """口座行の trd_env が target_env（REAL / SIMULATE）と一致するか判定する。

    Args:
        raw_env: SDK の trd_env 値（文字列・数値混在）。
        target_env: ``REAL`` または ``SIMULATE``。

    Returns:
        一致すれば True。
    """
    if raw_env is None:
        return False
    text = str(raw_env).upper()
    if target_env in text:
        return True
    # 数値エイリアス（paper=1, live=0 等）
    if target_env == "SIMULATE" and text in {"1", "PAPER"}:
        return True
    if target_env == "REAL" and text in {"0", "LIVE"}:
        return True
    return False


def has_market_permission(raw_markets: Any, configured_market: str) -> bool:
    """口座が設定市場の取引権限を持つか判定する。

    Args:
        raw_markets: trdmarket_auth（単一値またはリスト）。
        configured_market: 設定市場（例: US）。

    Returns:
        権限があれば True。
    """
    if raw_markets is None:
        return False
    if not isinstance(raw_markets, list):
        raw_markets = [raw_markets]
    market_set = {str(item).upper() for item in raw_markets}
    return configured_market in market_set


def sort_accounts_by_priority(
    accounts: list[dict[str, Any]], configured_market: str
) -> list[dict[str, Any]]:
    """口座リストを優先度順にソートして返す。

    Args:
        accounts: 口座行のリスト。
        configured_market: 設定市場（例: US）。

    Returns:
        ソート済みの新規リスト。
    """

    def _sort_key(acc: dict[str, Any]) -> tuple[int, int]:
        has_market = 1 if has_market_permission(acc.get("trdmarket_auth"), configured_market) else 0
        acc_type = str(acc.get("acc_type", "")).upper()
        type_rank = 0 if acc_type == "CASH" else 1
        return (-has_market, type_rank)

    return sorted(accounts, key=_sort_key)


class BrokerAccountResolver:
    """TradingProfile に基づき moomoo 口座 ID（acc_id）を解決する。"""

    def __init__(self, profile: TradingProfile, account_id_cache_ttl_sec: int) -> None:
        """Args:
            profile: 取引モード・市場などの解決済みプロファイル。
            account_id_cache_ttl_sec: acc_id キャッシュの TTL（秒）。
        """
        self.profile = profile
        self._account_id_cache_ttl_sec = account_id_cache_ttl_sec

    def resolve_account_id(
        self,
        sdk: Any,
        trade_ctx: Any,
        to_rows: Callable[[Any], list[dict[str, Any]]],
    ) -> Optional[int]:
        """実効取引環境に一致する口座 ID を返す。

        acc_index は口座追加/削除で変わるため acc_id を明示指定する。
        結果はモード×市場単位で短期キャッシュする。

        Args:
            sdk: moomoo SDK モジュール。
            trade_ctx: 取引コンテキスト。
            to_rows: SDK DataFrame を行 dict に変換する関数。

        Returns:
            解決した acc_id。取得失敗時 None。
        """
        from app.infrastructure.cache import market_data_cache

        cache_key = f"broker:account_id:{self.profile.trading_mode}:{self.profile.market_str.upper()}"
        cached = market_data_cache.get(cache_key, ttl=self._account_id_cache_ttl_sec)
        if isinstance(cached, int) and cached > 0:
            return cached

        try:
            ret, account_data = trade_ctx.get_acc_list()
            if ret != getattr(sdk, "RET_OK", 0):
                return None
            accounts = to_rows(account_data)
            acc_id = self.select_account_id_from_accounts(accounts)
            if acc_id is not None:
                market_data_cache.put(cache_key, acc_id)
            return acc_id
        except Exception:
            return None

    def select_account_id_from_accounts(self, accounts: list[dict[str, Any]]) -> Optional[int]:
        """口座一覧から実効取引環境に最適な acc_id を選択する。

        優先順: (1) 環境+市場一致 (2) 環境のみ一致。各段階で CASH 口座を優先。

        Args:
            accounts: get_acc_list の行 dict リスト。

        Returns:
            選択した acc_id。該当なしは None。
        """
        if not accounts:
            return None

        target_env = "REAL" if self.profile.trading_mode in {"real", "live"} else "SIMULATE"
        configured_market = self.profile.market_str.upper()
        sorted_accounts = sort_accounts_by_priority(accounts, configured_market)

        # 1) 取引環境と市場権限の両方が一致する口座
        for account in sorted_accounts:
            acc_id = to_positive_int(account.get("acc_id"))
            if acc_id is None:
                continue
            if is_matching_trade_env(account.get("trd_env"), target_env) and has_market_permission(
                account.get("trdmarket_auth"), configured_market
            ):
                return acc_id

        # 2) 取引環境のみ一致（市場権限は緩和）
        for account in sorted_accounts:
            acc_id = to_positive_int(account.get("acc_id"))
            if acc_id is None:
                continue
            if is_matching_trade_env(account.get("trd_env"), target_env):
                return acc_id

        return None
