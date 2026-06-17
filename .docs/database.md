# DB設計

## users

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| name | VARCHAR(100) | NOT NULL |
| created_at | TIMESTAMPTZ | NOT NULL |

## system_settings

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| trading_mode | VARCHAR(10) | NOT NULL, DEFAULT 'paper' |
| security_firm | VARCHAR(20) | NOT NULL, DEFAULT '' |
| market | VARCHAR(10) | NOT NULL, DEFAULT '' |
| currency | VARCHAR(10) | NOT NULL, DEFAULT '' |
| allowed_order_types | VARCHAR(50) | NOT NULL, DEFAULT '' |
| updated_at | TIMESTAMPTZ | NOT NULL |

証券会社接続、取引市場、通貨、許可注文種別、取引モードを管理する。
空文字の場合は `TradingProfile` がコード内デフォルト（`app/core/trading_constants.py`）で解決する。
`.env` には取引設定を置かない（OpenD 接続情報のみ）。

## bot_settings

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| max_daily_loss | NUMERIC(12,2) | NOT NULL, DEFAULT 0 |
| take_profit_pct | NUMERIC(5,2) | NOT NULL, DEFAULT 0 |
| stop_loss_pct | NUMERIC(5,2) | NOT NULL, DEFAULT 0 |
| take_profit_pct_short | NUMERIC(5,2) | NOT NULL, DEFAULT 0 |
| stop_loss_pct_short | NUMERIC(5,2) | NOT NULL, DEFAULT 0 |
| max_positions | INTEGER | NOT NULL, DEFAULT 0 (0=無制限) |
| max_capital_per_symbol_pct | NUMERIC(5,2) | NOT NULL, DEFAULT 0 (0=無制限) |
| enabled | BOOLEAN | NOT NULL, DEFAULT false |
| long_enabled | BOOLEAN | NOT NULL, DEFAULT true |
| short_enabled | BOOLEAN | NOT NULL, DEFAULT true |
| auto_start_enabled | BOOLEAN | NOT NULL, DEFAULT false |
| auto_start_time | VARCHAR(5) | NULLABLE |
| auto_end_time | VARCHAR(5) | NULLABLE |
| auto_close_before_end | BOOLEAN | NOT NULL, DEFAULT true |
| auto_close_minutes | INTEGER | NOT NULL, DEFAULT 5 |
| base_capital | NUMERIC(14,2) | NOT NULL, DEFAULT 100000 |
| emergency_stop_active | BOOLEAN | NOT NULL, DEFAULT false |
| emergency_stop_reason | VARCHAR(500) | NULLABLE |
| updated_at | TIMESTAMPTZ | NOT NULL |

Bot のリスク設定・自動運転設定・緊急停止状態を一元管理するシングルトンテーブル。
取引モード（paper/live）は `system_settings` に分離された。

## watchlist_items

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| symbol | VARCHAR(20) | NOT NULL, UNIQUE |
| name | VARCHAR(100) | NOT NULL |
| market | VARCHAR(10) | NOT NULL, DEFAULT 'US' |
| created_at | TIMESTAMPTZ | NOT NULL |

## strategy_configs

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| name | VARCHAR(100) | NOT NULL |
| strategy_type | VARCHAR(50) | NOT NULL |
| parameters | JSONB | NOT NULL, DEFAULT {} |
| created_at | TIMESTAMPTZ | NOT NULL |
| updated_at | TIMESTAMPTZ | NOT NULL |

## strategy_sets

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| name | VARCHAR(100) | NOT NULL |
| description | VARCHAR(500) | NULLABLE |
| enabled | BOOLEAN | NOT NULL, DEFAULT false, 部分UNIQUE(enabled=true) |
| created_at | TIMESTAMPTZ | NOT NULL |
| updated_at | TIMESTAMPTZ | NOT NULL |

## strategy_set_strategies

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| strategy_set_id | UUID | FK → strategy_sets.id CASCADE |
| strategy_config_id | UUID | FK → strategy_configs.id CASCADE |
| enabled | BOOLEAN | NOT NULL, DEFAULT true |
| created_at | TIMESTAMPTZ | NOT NULL |
| updated_at | TIMESTAMPTZ | NOT NULL |

## strategy_set_symbols

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| strategy_set_id | UUID | FK → strategy_sets.id CASCADE |
| watchlist_item_id | UUID | FK → watchlist_items.id CASCADE |
| enabled | BOOLEAN | NOT NULL, DEFAULT true |

## paper_positions

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| symbol | VARCHAR(20) | NOT NULL |
| trading_mode | VARCHAR(10) | NOT NULL, DEFAULT 'paper' |
| auto_trade_enabled | BOOLEAN | NOT NULL, DEFAULT true |
| updated_at | TIMESTAMPTZ | NOT NULL |

UNIQUE(symbol, trading_mode)。銘柄別の自動売買対象フラグのみ保持する。ポジション数量・原価は moomoo SDK を正とする。

## trade_analytics_events

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| event_type | VARCHAR(50) | NOT NULL, INDEXED |
| symbol | VARCHAR(20) | NULLABLE, INDEXED |
| strategy_name | VARCHAR(100) | NULLABLE, INDEXED |
| strategy_type | VARCHAR(50) | NULLABLE |
| signal | VARCHAR(10) | NULLABLE |
| side | VARCHAR(10) | NULLABLE |
| qty | NUMERIC(14,4) | NULLABLE |
| price | NUMERIC(14,4) | NULLABLE |
| change_pct | NUMERIC(8,2) | NULLABLE |
| score | NUMERIC(5,3) | NULLABLE |
| trading_mode | VARCHAR(10) | NULLABLE |
| broker_order_id | VARCHAR(50) | NULLABLE |
| idempotency_key | VARCHAR(200) | NULLABLE, UNIQUE（重複記録防止） |
| message | VARCHAR(500) | NULLABLE |
| details | JSONB | NULLABLE |
| created_at | TIMESTAMPTZ | NOT NULL, INDEXED |

戦略・銘柄チューニング用のイベントログ。取引ループ・注文・リスク管理から継続的に蓄積する。

`details` JSONB の主要キー（建玉・決済の正）:

| キー | 用途 |
|------|------|
| `position_intent` | `open_long` / `open_short` / `close_long` / `cover_short` |
| `position_lot_id` | 建玉ロット ID（= 建玉注文の `broker_order_id`） |
| `closed_lots` | 決済が閉じた建玉 `[{entry_broker_order_id, qty}]` |
| `close_reason` | 損切・利確・終場決済などの理由 |
| `is_entry` | エントリー約定かどうか |

## audit_logs

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| event_type | VARCHAR(50) | NOT NULL, INDEXED |
| entity_type | VARCHAR(50) | NULLABLE |
| entity_id | VARCHAR(100) | NULLABLE |
| details | JSON | NULLABLE |
| created_at | TIMESTAMPTZ | NOT NULL |

## ER概要

```
system_settings (1) --- 証券会社接続・取引モード
bot_settings (1) --- リスク設定・自動運転・緊急停止状態
watchlist_items ---< 監視銘柄マスタ（戦略セットから参照）
strategy_configs ---< 戦略マスタ（戦略セットから参照）
strategy_sets ---< strategy_set_strategies >--- strategy_configs
strategy_sets ---< strategy_set_symbols >--- watchlist_items
paper_positions --- auto_trade フラグ (symbol + trading_mode で一意)
trade_analytics_events ---< チューニング用イベントログ
audit_logs ---< 操作監査ログ
```

注文・ポジション数量は **moomoo SDK** からリアルタイム取得する（DB に `orders` テーブルは存在しない）。
