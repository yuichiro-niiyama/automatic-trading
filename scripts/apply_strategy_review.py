"""戦略レビュー結果を DB に反映する。

原則:
- 既存 strategy_configs は更新しない（trade_analytics_events の strategy_name と整合）
- 新バージョンの StrategyConfig + StrategySet を作成、または v2 セットを拡張
- 戦略セットには複数戦略を登録可（銘柄 × 各戦略でシグナル評価）
- 注文サイズは order_notional_usd または use_symbol_budget（株数は自動計算）

使い方:
  task strategy:apply-review
  docker compose exec api python scripts/apply_strategy_review.py --dry-run
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from typing import Optional, Any

sys.path.insert(0, os.getcwd())

from app.core.database import SessionLocal, ensure_session_factory
from app.models import (  # noqa: F401
    audit_log,
    bot_setting,
    paper_position,
    strategy_config,
    strategy_set,
    system_setting,
    trade_analytics_event,
    user,
    watchlist_item,
)
from app.models.strategy_config import StrategyConfig
from app.models.strategy_set import StrategySet, StrategySetStrategy, StrategySetSymbol
from app.repositories.bot_setting_repository import BotSettingRepository
from app.repositories.strategy_set_repository import (
    StrategySetRepository,
    StrategySetSymbolRepository,
)
from app.repositories.watchlist_repository import WatchlistRepository
from app.infrastructure.cache import setting_cache
from app.services.trading.cycle_settings import invalidate_cycle_settings

LEGACY_SET_NAME = "5万円デイトレ"
LEGACY_VWAP_CONFIG_ID = "01d69af0-2b42-437c-9f57-ef144769c6c1"
LEGACY_VWAP_PARAMS = {
    "qty": 5,
    "ktype": "K_5M",
    "max_atr_pct": 4.0,
    "trend_window": 0,
    "deviation_sigma": 1.3,
    "volume_multiplier": 0.0,
}
LEGACY_SYMBOLS = ("US.SOFI", "US.NIO", "US.RIOT", "US.LCID")

V2_SET_NAME = "5万円デイトレ v2"
V2_SET_DESCRIPTION = (
    "2026-06 レビュー。VWAP+ORB。大型株（PLTR/AMD/AAPL/NVDA）。"
    "order_notional_usd=50（本番 live では小数株可。ペーパーは整数株不可のため非推奨）。"
)
# 1回 $50/銘柄（株価から株数を自動計算）
V2_ORDER_NOTIONAL_USD = 50.0
V2_ORDER_SIZING = {
    "order_notional_usd": V2_ORDER_NOTIONAL_USD,
}

V2_STRATEGIES: list[dict[str, Any]] = [
    {
        "name": "VWAPリバージョン (5分足) - 5万円 v2",
        "strategy_type": "vwap_reversion",
        "parameters": {
            **V2_ORDER_SIZING,
            "ktype": "K_5M",
            "deviation_sigma": 1.8,
            "trend_window": 0,
            "volume_multiplier": 0.0,
            "max_atr_pct": 2.5,
        },
    },
    {
        "name": "ORBブレイクアウト (5分足) - 5万円 v2",
        "strategy_type": "orb_breakout",
        "parameters": {
            **V2_ORDER_SIZING,
            "ktype": "K_5M",
            "opening_minutes": 30,
            "trend_window": 50,
            "volume_multiplier": 0.0,
            "max_atr_pct": 2.5,
            "candle_minutes": 5,
        },
    },
]

# 高流動大型株（live 向け・ペーパーでは小数株が拒否される）
V2_SYMBOLS = ("US.PLTR", "US.AMD", "US.AAPL", "US.NVDA")

SMALL_CAP_SET_NAME = "5万円デイトレ v2 小型株"
# base_capital $600 × max_capital_per_symbol_pct 30% = $180（1銘柄あたり上限ギリギリ）
SMALL_CAP_ORDER_NOTIONAL_USD = 180.0
SMALL_CAP_SET_DESCRIPTION = (
    "2026-06 小型株向け。SOFI/NIO/RIOT/LCID（株価$5〜$20帯）。"
    f"order_notional_usd={int(SMALL_CAP_ORDER_NOTIONAL_USD)} + whole_shares_only=true。"
    "基準元本 $600・1銘柄上限30%に合わせた最大注文額。"
)
SMALL_CAP_ORDER_SIZING = {
    "order_notional_usd": SMALL_CAP_ORDER_NOTIONAL_USD,
    "whole_shares_only": True,
}
SMALL_CAP_STRATEGIES: list[dict[str, Any]] = [
    {
        "name": "VWAPリバージョン (5分足) - 5万円 v2 小型株",
        "strategy_type": "vwap_reversion",
        "parameters": {
            **SMALL_CAP_ORDER_SIZING,
            "ktype": "K_5M",
            "deviation_sigma": 1.8,
            "trend_window": 0,
            "volume_multiplier": 0.0,
            "max_atr_pct": 2.5,
        },
    },
    {
        "name": "ORBブレイクアウト (5分足) - 5万円 v2 小型株",
        "strategy_type": "orb_breakout",
        "parameters": {
            **SMALL_CAP_ORDER_SIZING,
            "ktype": "K_5M",
            "opening_minutes": 30,
            "trend_window": 50,
            "volume_multiplier": 0.0,
            "max_atr_pct": 2.5,
            "candle_minutes": 5,
        },
    },
]
# 5万円デイトレ向け・$50で1株以上になりやすい銘柄
SMALL_CAP_SYMBOLS = ("US.SOFI", "US.NIO", "US.RIOT", "US.LCID")

# --- v3（2026-07 レビュー: 銘柄分散・資本衝突解消）---
V3_SET_NAME = "5万円デイトレ v3 小型株"
V3_ORDER_NOTIONAL_USD = 150.0
V3_SET_DESCRIPTION = (
    "2026-07 レビュー。SOFI/NIO 除外、8〜9銘柄に分散。"
    "暗号は RIOT のみ。order_notional_usd=150（base $600×30% 衝突回避）+ whole_shares_only。"
    "volume_multiplier=1.0 でシグナル過多を抑制。"
)
V3_ORDER_SIZING = {
    "order_notional_usd": V3_ORDER_NOTIONAL_USD,
    "whole_shares_only": True,
}
V3_STRATEGIES: list[dict[str, Any]] = [
    {
        "name": "VWAPリバージョン (5分足) - 5万円 v3 小型株",
        "strategy_type": "vwap_reversion",
        "parameters": {
            **V3_ORDER_SIZING,
            "ktype": "K_5M",
            "deviation_sigma": 1.8,
            "trend_window": 0,
            "volume_multiplier": 1.0,
            "max_atr_pct": 2.5,
        },
    },
    {
        "name": "ORBブレイクアウト (5分足) - 5万円 v3 小型株",
        "strategy_type": "orb_breakout",
        "parameters": {
            **V3_ORDER_SIZING,
            "ktype": "K_5M",
            "opening_minutes": 30,
            "trend_window": 50,
            "volume_multiplier": 1.0,
            "max_atr_pct": 2.5,
            "candle_minutes": 5,
        },
    },
]
# LCID/RIOT 維持。SOFI/NIO 除外。分散追加（暗号は RIOT のみ）
V3_SYMBOLS = (
    "US.LCID",
    "US.RIOT",
    "US.F",
    "US.SNAP",
    "US.PLTR",
    "US.HOOD",
    "US.RIVN",
    "US.INTC",
    "US.UPST",
)

MAX_POSITIONS = 2


def _restore_legacy_set(db, *, dry_run: bool) -> None:
    import uuid

    repo = StrategySetRepository(db)
    legacy = next((s for s in repo.get_all() if s.name == LEGACY_SET_NAME), None)
    if legacy is None:
        print(f"  旧セット '{LEGACY_SET_NAME}' なし（スキップ）")
        return

    vwap = db.get(StrategyConfig, uuid.UUID(LEGACY_VWAP_CONFIG_ID))
    if vwap:
        print(f"  旧VWAP復元: {vwap.name} → {LEGACY_VWAP_PARAMS}")
        if not dry_run:
            vwap.parameters = dict(LEGACY_VWAP_PARAMS)

    for link in legacy.strategies or []:
        cfg = link.strategy_config
        if cfg and cfg.strategy_type == "orb_breakout":
            print(f"  旧ORB有効化: {cfg.name}")
            if not dry_run:
                link.enabled = True

    symbol_repo = StrategySetSymbolRepository(db)
    watch_repo = WatchlistRepository(db)
    current = {lnk.watchlist_item.symbol for lnk in (legacy.symbols or []) if lnk.watchlist_item}

    for lnk in list(legacy.symbols or []):
        sym = lnk.watchlist_item.symbol if lnk.watchlist_item else ""
        if sym not in LEGACY_SYMBOLS:
            print(f"  旧セットから削除: {sym}")
            if not dry_run:
                symbol_repo.delete(lnk)

    for sym in LEGACY_SYMBOLS:
        if sym in current:
            continue
        item = watch_repo.get_by_symbol(sym)
        if item is None:
            print(f"  警告: watchlist に無い {sym}")
            continue
        print(f"  旧セットに銘柄復元: {sym}")
        if not dry_run:
            symbol_repo.create(
                StrategySetSymbol(
                    strategy_set_id=legacy.id,
                    watchlist_item_id=item.id,
                    enabled=True,
                )
            )

    print(f"  旧セット無効化: {LEGACY_SET_NAME}")
    if not dry_run:
        legacy.enabled = False
        repo.update(legacy)


def _get_or_create_config(db, spec: dict[str, Any], *, dry_run: bool) -> Optional[StrategyConfig]:
    existing = (
        db.query(StrategyConfig)
        .filter(StrategyConfig.name == spec["name"])
        .first()
    )
    if existing:
        p = spec["parameters"]
        sizing = p.get("order_notional_usd") or (
            "use_symbol_budget" if p.get("use_symbol_budget") else p.get("qty")
        )
        print(f"  戦略更新: {spec['name']} sizing={sizing}")
        if not dry_run:
            existing.parameters = dict(spec["parameters"])
        return existing

    sizing = spec["parameters"].get("order_notional_usd") or (
        "use_symbol_budget" if spec["parameters"].get("use_symbol_budget") else spec["parameters"].get("qty")
    )
    print(f"  戦略新規: {spec['name']} sizing={sizing}")
    if dry_run:
        return None
    cfg = StrategyConfig(
        name=spec["name"],
        strategy_type=spec["strategy_type"],
        parameters=dict(spec["parameters"]),
    )
    db.add(cfg)
    db.flush()
    return cfg


def _sync_set_strategies(
    db,
    strategy_set: StrategySet,
    strategy_specs: list[dict[str, Any]],
    *,
    dry_run: bool,
) -> None:
    linked_types = {
        link.strategy_config.strategy_type: link
        for link in (strategy_set.strategies or [])
        if link.strategy_config
    }

    for spec in strategy_specs:
        cfg = _get_or_create_config(db, spec, dry_run=dry_run)
        if cfg is None:
            continue
        link = linked_types.get(spec["strategy_type"])
        if link:
            if link.strategy_config_id != cfg.id and not dry_run:
                link.strategy_config_id = cfg.id
            if not link.enabled and not dry_run:
                link.enabled = True
            print(f"  セット紐付け維持: {spec['name']}")
        elif not dry_run:
            db.add(
                StrategySetStrategy(
                    strategy_set_id=strategy_set.id,
                    strategy_config_id=cfg.id,
                    enabled=True,
                )
            )
            print(f"  セットに戦略追加: {spec['name']}")


def _sync_set_symbols(
    db,
    strategy_set: StrategySet,
    symbols: tuple[str, ...],
    *,
    dry_run: bool,
) -> None:
    symbol_repo = StrategySetSymbolRepository(db)
    watch_repo = WatchlistRepository(db)
    current = {
        lnk.watchlist_item.symbol: lnk
        for lnk in (strategy_set.symbols or [])
        if lnk.watchlist_item
    }

    for sym, lnk in list(current.items()):
        if sym not in symbols:
            print(f"  銘柄削除: {sym}")
            if not dry_run:
                symbol_repo.delete(lnk)

    for sym in symbols:
        if sym in current:
            print(f"  銘柄維持: {sym}")
            continue
        item = watch_repo.get_by_symbol(sym)
        if item is None:
            raise RuntimeError(f"watchlist に未登録: {sym}")
        print(f"  銘柄追加: {sym}")
        if not dry_run:
            symbol_repo.create(
                StrategySetSymbol(
                    strategy_set_id=strategy_set.id,
                    watchlist_item_id=item.id,
                    enabled=True,
                )
            )


def _ensure_strategy_set(
    db,
    *,
    name: str,
    description: str,
    strategy_specs: list[dict[str, Any]],
    symbols: tuple[str, ...],
    activate: bool,
    dry_run: bool,
) -> None:
    repo = StrategySetRepository(db)
    strategy_set = next((s for s in repo.get_all() if s.name == name), None)

    if strategy_set is None:
        print(f"  新規セット作成: {name}")
        if dry_run:
            for spec in strategy_specs:
                _get_or_create_config(db, spec, dry_run=True)
            for sym in symbols:
                print(f"  銘柄追加: {sym}")
            if activate:
                print(f"  セット有効化: {name}")
            return
        strategy_set = StrategySet(
            name=name,
            description=description,
            enabled=False,
        )
        db.add(strategy_set)
        db.flush()
    else:
        print(f"  既存セット更新: {name}")
        if not dry_run:
            strategy_set.description = description

    detail = repo.get_detail(strategy_set.id) if not dry_run else strategy_set
    if detail is not None:
        _sync_set_strategies(db, detail, strategy_specs, dry_run=dry_run)
        _sync_set_symbols(db, detail, symbols, dry_run=dry_run)

    if activate:
        print(f"  セット有効化: {name}")
        if not dry_run:
            repo.activate(strategy_set.id)
    else:
        print(f"  セット無効のまま: {name}")
        if not dry_run and strategy_set.enabled:
            strategy_set.enabled = False
            repo.update(strategy_set)


def apply(*, dry_run: bool = False) -> None:
    ensure_session_factory()
    db = SessionLocal()
    try:
        print("=== Step 1: 旧セット復元・無効化 ===")
        _restore_legacy_set(db, dry_run=dry_run)

        print("\n=== Step 2: v2 大型株セット（live・小数株向け）===")
        _ensure_strategy_set(
            db,
            name=V2_SET_NAME,
            description=V2_SET_DESCRIPTION,
            strategy_specs=V2_STRATEGIES,
            symbols=V2_SYMBOLS,
            activate=False,
            dry_run=dry_run,
        )

        print("\n=== Step 3: v2 小型株セット（履歴・無効化）===")
        _ensure_strategy_set(
            db,
            name=SMALL_CAP_SET_NAME,
            description=SMALL_CAP_SET_DESCRIPTION,
            strategy_specs=SMALL_CAP_STRATEGIES,
            symbols=SMALL_CAP_SYMBOLS,
            activate=False,
            dry_run=dry_run,
        )

        print("\n=== Step 4: v3 小型株セット（有効化）===")
        _ensure_strategy_set(
            db,
            name=V3_SET_NAME,
            description=V3_SET_DESCRIPTION,
            strategy_specs=V3_STRATEGIES,
            symbols=V3_SYMBOLS,
            activate=True,
            dry_run=dry_run,
        )

        bot = BotSettingRepository(db).get_latest()
        print(f"\n  max_positions: {bot.max_positions} → {MAX_POSITIONS}")
        if not dry_run:
            bot.max_positions = MAX_POSITIONS

        if dry_run:
            print("\n[dry-run] 変更はコミットしていません")
            db.rollback()
            return

        db.commit()
        invalidate_cycle_settings()
        setting_cache.invalidate("strategies_enabled")
        v3_names = ", ".join(s["name"] for s in V3_STRATEGIES)
        print(f"\n適用完了（{datetime.now(timezone.utc).date()}）。")
        print(f"有効セット: {V3_SET_NAME}")
        print(f"有効戦略: {v3_names}")
        print(
            f"注文サイズ: order_notional_usd={V3_ORDER_NOTIONAL_USD}、whole_shares_only=true。"
            f"銘柄×戦略={len(V3_SYMBOLS)}×{len(V3_STRATEGIES)}"
        )
        print(f"v2 小型株・大型株セットは無効のまま。")
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="戦略レビュー結果を DB に反映")
    parser.add_argument("--dry-run", action="store_true", help="変更を表示のみ")
    args = parser.parse_args()
    apply(dry_run=args.dry_run)


if __name__ == "__main__":
    main()
