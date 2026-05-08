"""Replace strategy_configs with new intraday-focused strategy set

Revision ID: 20260510_11
Revises: 20260510_10
Create Date: 2026-05-09 00:00:00
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op


revision: str = "20260510_11"
down_revision: Union[str, None] = "20260510_10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# 新戦略（デイトレ向けに刷新）
NEW_STRATEGIES = [
    (
        "RSI逆張り (15分足)",
        "rsi",
        '{"qty": 10, "ktype": "K_15M", "window": 14, "oversold": 25, "overbought": 75}',
    ),
    (
        "MACDトレンド (15分足)",
        "macd",
        '{"qty": 10, "ktype": "K_15M", "fast": 12, "slow": 26, "signal_period": 9}',
    ),
    (
        "スクイーズブレイク (15分足)",
        "squeeze_breakout",
        '{"qty": 10, "ktype": "K_15M", "window": 20, "num_std": 2.0, "squeeze_lookback": 20}',
    ),
    (
        "EMAプルバック (15分足)",
        "ema_pullback",
        '{"qty": 10, "ktype": "K_15M", "fast_ema": 20, "slow_ema": 50, "pullback_pct": 0.4}',
    ),
    (
        "VWAPリバージョン (5分足)",
        "vwap_reversion",
        '{"qty": 10, "ktype": "K_5M", "deviation_sigma": 1.5}',
    ),
    (
        "ORBブレイクアウト (5分足)",
        "orb_breakout",
        '{"qty": 10, "ktype": "K_5M", "opening_minutes": 30, "candle_minutes": 5}',
    ),
]


# 旧戦略（downgrade 用に保存）
OLD_STRATEGIES = [
    (
        "MACDトレンド (15分足)",
        "macd",
        '{"qty": 10, "ktype": "K_15M", "fast": 12, "slow": 26, "signal_period": 9}',
    ),
    (
        "RSI逆張り (15分足)",
        "rsi",
        '{"qty": 10, "ktype": "K_15M", "window": 14, "oversold": 30, "overbought": 70}',
    ),
    (
        "RSI逆張り (5分足)",
        "rsi",
        '{"qty": 10, "ktype": "K_5M", "window": 14, "oversold": 35, "overbought": 65}',
    ),
    (
        "SMAクロスオーバー (1時間足)",
        "sma_crossover",
        '{"qty": 10, "ktype": "K_60M", "long_window": 20, "short_window": 5}',
    ),
    (
        "ボリンジャーバウンス (15分足)",
        "bollinger",
        '{"qty": 10, "ktype": "K_15M", "window": 20, "num_std": 2.0}',
    ),
    (
        "ボリンジャーバウンス (5分足)",
        "bollinger",
        '{"qty": 10, "ktype": "K_5M", "window": 20, "num_std": 2.0}',
    ),
]


def _replace_strategies(rows: list[tuple[str, str, str]]) -> None:
    """既存の strategy_configs を全削除し、与えられたシードを投入する。"""
    op.execute("DELETE FROM strategy_configs")
    for name, strategy_type, params_json in rows:
        # パラメータ JSON 内のシングルクォート対策（現状は含まれない想定）。
        safe_name = name.replace("'", "''")
        op.execute(
            "INSERT INTO strategy_configs "
            "(id, name, strategy_type, parameters, enabled, created_at, updated_at) "
            "VALUES "
            f"(gen_random_uuid(), '{safe_name}', '{strategy_type}', "
            f"'{params_json}'::jsonb, true, NOW(), NOW())"
        )


def upgrade() -> None:
    _replace_strategies(NEW_STRATEGIES)


def downgrade() -> None:
    _replace_strategies(OLD_STRATEGIES)
