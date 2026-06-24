"""loop_helpers のユニットテスト。"""

from types import SimpleNamespace

from app.infrastructure.cache import setting_cache
from app.services.trading.cycle_settings import STRATEGY_SET_BUNDLE_CACHE_KEY
from app.services.trading.loop_helpers import (
    build_strategies_from_set,
    build_watchlist_from_set,
)


def _fake_active_set() -> SimpleNamespace:
    wl = SimpleNamespace(symbol="US.SOFI", name="SOFI", market="US")
    sym_link = SimpleNamespace(enabled=True, watchlist_item=wl)
    cfg = SimpleNamespace(
        name="test-strategy",
        strategy_type="vwap_reversion",
        parameters={"order_notional_usd": 180, "whole_shares_only": True},
    )
    strat_link = SimpleNamespace(enabled=True, strategy_config=cfg)
    return SimpleNamespace(
        symbols=[sym_link],
        strategies=[strat_link],
    )


def test_build_watchlist_and_strategies_from_set() -> None:
    """StrategySet 互換オブジェクトから銘柄・戦略リストを構築できる。"""
    active_set = _fake_active_set()
    watchlist = build_watchlist_from_set(active_set)
    strategies = build_strategies_from_set(active_set)

    assert len(watchlist) == 1
    assert watchlist[0].symbol == "US.SOFI"
    assert len(strategies) == 1
    assert strategies[0].parameters["order_notional_usd"] == 180


def test_strategy_set_bundle_cache_is_plain_data() -> None:
    """キャッシュは ORM ではなく SimpleNamespace リストとして保持できる。"""
    setting_cache.invalidate()
    active_set = _fake_active_set()
    bundle = (
        build_watchlist_from_set(active_set),
        build_strategies_from_set(active_set),
    )
    setting_cache.put(STRATEGY_SET_BUNDLE_CACHE_KEY, bundle)

    cached = setting_cache.get(STRATEGY_SET_BUNDLE_CACHE_KEY)
    assert cached is not None
    watchlist, strategies = cached
    assert watchlist[0].symbol == "US.SOFI"
    assert strategies[0].name == "test-strategy"
    setting_cache.invalidate()
