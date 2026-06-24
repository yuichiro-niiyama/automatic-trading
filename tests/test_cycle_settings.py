"""cycle_settings のユニットテスト。"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.infrastructure.cache import SettingCache
from app.services.trading.cycle_settings import (
    BOT_SETTING_CACHE_KEY,
    STRATEGY_SET_BUNDLE_CACHE_KEY,
    get_bot_setting_snap,
    snapshot_bot_setting,
    snapshot_system_setting,
)


def test_snapshot_bot_setting_is_session_independent() -> None:
    """スナップショットは ORM から切り離しても属性参照できる。"""
    row = SimpleNamespace(
        enabled=True,
        emergency_stop_active=False,
        auto_close_before_end=True,
        auto_close_minutes=5,
        auto_start_enabled=True,
        auto_start_time="22:30",
        auto_end_time="06:00",
        entry_cooldown_after_stop_loss_min=45,
        long_enabled=True,
        short_enabled=True,
        base_capital=600,
        max_capital_per_symbol_pct=30,
        max_daily_loss=20,
        max_positions=2,
        take_profit_pct=1.5,
        stop_loss_pct=1.0,
        take_profit_pct_short=1.5,
        stop_loss_pct_short=1.0,
    )
    snap = snapshot_bot_setting(row)
    assert snap.enabled is True
    assert snap.base_capital == 600


def test_get_bot_setting_snap_uses_cache_without_db_query() -> None:
    """キャッシュヒット時はリポジトリを呼ばず put 済みスナップショットを返す。"""
    cache = SettingCache()
    preset = snapshot_bot_setting(SimpleNamespace(
        enabled=False,
        emergency_stop_active=False,
        auto_close_before_end=False,
        auto_close_minutes=5,
        auto_start_enabled=False,
        auto_start_time=None,
        auto_end_time=None,
        entry_cooldown_after_stop_loss_min=0,
        long_enabled=True,
        short_enabled=True,
        base_capital=0,
        max_capital_per_symbol_pct=0,
        max_daily_loss=0,
        max_positions=0,
        take_profit_pct=0,
        stop_loss_pct=0,
        take_profit_pct_short=0,
        stop_loss_pct_short=0,
    ))
    cache.put(BOT_SETTING_CACHE_KEY, preset)

    with patch("app.services.trading.cycle_settings.BotSettingRepository") as repo_cls:
        snap = get_bot_setting_snap(MagicMock(), cache=cache)
        repo_cls.assert_not_called()

    assert snap is preset


def test_strategy_bundle_cache_survives_across_logical_sessions() -> None:
    """戦略セット bundle は SimpleNamespace のみなのでセッション跨ぎでも安全。"""
    cache = SettingCache()
    bundle = (
        [SimpleNamespace(symbol="US.SOFI", name="SOFI", market="US", enabled=True)],
        [SimpleNamespace(
            name="s1",
            strategy_type="vwap_reversion",
            parameters={"order_notional_usd": 180},
            enabled=True,
        )],
    )
    cache.put(STRATEGY_SET_BUNDLE_CACHE_KEY, bundle)
    cached = cache.get(STRATEGY_SET_BUNDLE_CACHE_KEY)
    assert cached is not None
    assert cached[0][0].symbol == "US.SOFI"


def test_snapshot_system_setting() -> None:
    """SystemSetting スナップショットに Broker 解決用フィールドが含まれる。"""
    snap = snapshot_system_setting(SimpleNamespace(
        trading_mode="paper",
        security_firm="FUTUINC",
        market="US",
        currency="USD",
        allowed_order_types="MARKET,LIMIT",
    ))
    assert snap.trading_mode == "paper"
    assert snap.allowed_order_types == "MARKET,LIMIT"
