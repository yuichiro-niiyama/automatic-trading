"""取引ループ用の設定読み込みとキャッシュ。

パフォーマンス:
  サイクル間隔は 10 秒。設定テーブルは行数が少なくクエリは軽いが、
  毎サイクル 5 本前後の SELECT を避けるため TTL 10 秒のインメモリキャッシュを使う。
  → 実効では約 10 秒に 1 回の DB 読み込み（キャッシュミス時のみ）。

安全性（必須ルール）:
  **SQLAlchemy ORM オブジェクトはキャッシュしない。**
  セッションをまたぐと DetachedInstanceError や expire による属性再読込失敗が起きる。
  必ず SimpleNamespace / dict / list へスナップショット化してから put する。
  設定変更 API は ``invalidate_cycle_settings()`` を呼ぶこと。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from sqlalchemy.orm import Session

from app.infrastructure.cache import SettingCache, setting_cache
from app.repositories.bot_setting_repository import BotSettingRepository
from app.repositories.strategy_config_repository import StrategyConfigRepository
from app.repositories.strategy_set_repository import StrategySetRepository
from app.repositories.system_setting_repository import SystemSettingRepository
from app.repositories.watchlist_repository import WatchlistRepository
from app.services.trading.loop_helpers import materialize_strategy_set_bundle

# キャッシュキー（設定更新 API の invalidate と一致させる）
BOT_SETTING_CACHE_KEY = "bot_setting"
SYSTEM_SETTING_CACHE_KEY = "system_setting"
STRATEGY_SET_BUNDLE_CACHE_KEY = "strategy_set_bundle"
WATCHLIST_ALL_CACHE_KEY = "watchlist_all"
STRATEGIES_ALL_CACHE_KEY = "strategies_all"

CYCLE_SETTING_CACHE_KEYS = (
    BOT_SETTING_CACHE_KEY,
    SYSTEM_SETTING_CACHE_KEY,
    STRATEGY_SET_BUNDLE_CACHE_KEY,
    WATCHLIST_ALL_CACHE_KEY,
    STRATEGIES_ALL_CACHE_KEY,
)


def snapshot_bot_setting(row: Any) -> SimpleNamespace:
    """BotSetting ORM をセッション非依存のスナップショットへ変換する。

    Args:
        row: BotSetting ORM または同等属性を持つオブジェクト。

    Returns:
        取引ループ・スケジューラーが参照する Bot 設定スナップショット。
    """
    return SimpleNamespace(
        enabled=bool(row.enabled),
        emergency_stop_active=bool(row.emergency_stop_active),
        auto_close_before_end=bool(row.auto_close_before_end),
        auto_close_minutes=int(row.auto_close_minutes or 0),
        auto_start_enabled=bool(row.auto_start_enabled),
        auto_start_time=row.auto_start_time,
        auto_end_time=row.auto_end_time,
        entry_cooldown_after_stop_loss_min=int(row.entry_cooldown_after_stop_loss_min or 0),
        long_enabled=bool(row.long_enabled),
        short_enabled=bool(row.short_enabled),
        base_capital=row.base_capital,
        max_capital_per_symbol_pct=row.max_capital_per_symbol_pct,
        max_daily_loss=row.max_daily_loss,
        max_positions=int(row.max_positions or 0),
        take_profit_pct=row.take_profit_pct,
        stop_loss_pct=row.stop_loss_pct,
        take_profit_pct_short=row.take_profit_pct_short,
        stop_loss_pct_short=row.stop_loss_pct_short,
    )


def snapshot_system_setting(row: Any) -> SimpleNamespace:
    """SystemSetting ORM をセッション非依存のスナップショットへ変換する。

    Args:
        row: SystemSetting ORM または同等属性を持つオブジェクト。

    Returns:
        Broker プロファイル解決に必要なシステム設定スナップショット。
    """
    return SimpleNamespace(
        trading_mode=str(row.trading_mode or ""),
        security_firm=str(row.security_firm or ""),
        market=str(row.market or ""),
        currency=str(row.currency or ""),
        allowed_order_types=str(row.allowed_order_types or ""),
    )


def snapshot_watchlist_items(rows: list[Any]) -> list[SimpleNamespace]:
    """WatchlistItem ORM リストをループ互換スナップショットへ変換する。

    Args:
        rows: WatchlistItem ORM のリスト。

    Returns:
        SimpleNamespace(symbol, name, market, enabled) のリスト。
    """
    return [
        SimpleNamespace(
            symbol=w.symbol,
            name=w.name,
            market=w.market,
            enabled=True,
        )
        for w in rows
    ]


def snapshot_strategy_configs(rows: list[Any]) -> list[SimpleNamespace]:
    """StrategyConfig ORM リストをループ互換スナップショットへ変換する。

    Args:
        rows: StrategyConfig ORM のリスト。

    Returns:
        SimpleNamespace(name, strategy_type, parameters, enabled) のリスト。
    """
    return [
        SimpleNamespace(
            name=cfg.name,
            strategy_type=cfg.strategy_type,
            parameters=dict(cfg.parameters or {}),
            enabled=True,
        )
        for cfg in rows
    ]


def get_bot_setting_snap(
    db: Session,
    cache: SettingCache = setting_cache,
) -> SimpleNamespace:
    """キャッシュまたは DB から Bot 設定スナップショットを取得する。

    Args:
        db: このサイクル用の SQLAlchemy セッション。
        cache: 設定キャッシュ。テスト時に差し替え可能。

    Returns:
        Bot 設定スナップショット（ORM ではない）。
    """
    snap = cache.get(BOT_SETTING_CACHE_KEY)
    if snap is not None:
        return snap
    row = BotSettingRepository(db).get_latest()
    snap = snapshot_bot_setting(row)
    cache.put(BOT_SETTING_CACHE_KEY, snap)
    return snap


def get_system_setting_snap(
    db: Session,
    cache: SettingCache = setting_cache,
) -> SimpleNamespace:
    """キャッシュまたは DB からシステム設定スナップショットを取得する。

    Args:
        db: このサイクル用の SQLAlchemy セッション。
        cache: 設定キャッシュ。テスト時に差し替え可能。

    Returns:
        システム設定スナップショット（ORM ではない）。
    """
    snap = cache.get(SYSTEM_SETTING_CACHE_KEY)
    if snap is not None:
        return snap
    row = SystemSettingRepository(db).get_latest()
    snap = snapshot_system_setting(row)
    cache.put(SYSTEM_SETTING_CACHE_KEY, snap)
    return snap


def get_watchlist_and_strategies_snaps(
    db: Session,
    cache: SettingCache = setting_cache,
) -> tuple[list[SimpleNamespace], list[SimpleNamespace]]:
    """キャッシュまたは DB から銘柄・戦略スナップショットを取得する。

    戦略セットが有効ならセット由来、なければグローバル watchlist/strategies。
    いずれも ORM ではなく SimpleNamespace リストのみをキャッシュする。

    Args:
        db: このサイクル用の SQLAlchemy セッション。
        cache: 設定キャッシュ。テスト時に差し替え可能。

    Returns:
        (watchlist, strategies) のタプル。いずれも SimpleNamespace のリスト。
    """
    bundle = cache.get(STRATEGY_SET_BUNDLE_CACHE_KEY)
    if bundle is not None:
        return bundle

    active_set = StrategySetRepository(db).get_active()
    if active_set is not None:
        watchlist, strategies = materialize_strategy_set_bundle(active_set)
        cache.put(STRATEGY_SET_BUNDLE_CACHE_KEY, (watchlist, strategies))
        return watchlist, strategies

    watchlist = cache.get(WATCHLIST_ALL_CACHE_KEY)
    if watchlist is None:
        watchlist = snapshot_watchlist_items(WatchlistRepository(db).get_all())
        cache.put(WATCHLIST_ALL_CACHE_KEY, watchlist)

    strategies = cache.get(STRATEGIES_ALL_CACHE_KEY)
    if strategies is None:
        strategies = snapshot_strategy_configs(StrategyConfigRepository(db).get_all())
        cache.put(STRATEGIES_ALL_CACHE_KEY, strategies)

    return watchlist, strategies


def invalidate_cycle_settings(cache: SettingCache = setting_cache) -> None:
    """取引ループ用設定キャッシュをすべて破棄する。

    設定変更 API（Bot / 戦略 / 銘柄 / 戦略セット）から呼び出す。

    Args:
        cache: 無効化対象の設定キャッシュ。
    """
    cache.invalidate(*CYCLE_SETTING_CACHE_KEYS)
