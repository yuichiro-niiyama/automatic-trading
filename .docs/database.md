# DB設計

## users

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| name | VARCHAR(100) | NOT NULL |
| created_at | TIMESTAMPTZ | NOT NULL |

## bot_settings

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| max_daily_loss | NUMERIC(12,2) | NOT NULL, DEFAULT 0 |
| take_profit_pct | NUMERIC(5,2) | NOT NULL, DEFAULT 0 |
| stop_loss_pct | NUMERIC(5,2) | NOT NULL, DEFAULT 0 |
| max_positions | INTEGER | NOT NULL, DEFAULT 0 (0=無制限) |
| max_capital_per_symbol_pct | NUMERIC(5,2) | NOT NULL, DEFAULT 0 (0=無制限) |
| trading_mode | VARCHAR(10) | NOT NULL, DEFAULT 'paper' |
| enabled | BOOLEAN | NOT NULL, DEFAULT false |
| updated_at | TIMESTAMPTZ | NOT NULL |

## risk_states

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| emergency_stop_active | BOOLEAN | NOT NULL, DEFAULT false |
| emergency_stop_reason | VARCHAR(500) | NULLABLE |
| updated_at | TIMESTAMPTZ | NOT NULL |

## watchlist_items

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| symbol | VARCHAR(20) | NOT NULL, UNIQUE |
| name | VARCHAR(100) | NOT NULL |
| market | VARCHAR(10) | NOT NULL, DEFAULT 'US' |
| enabled | BOOLEAN | NOT NULL, DEFAULT true |
| created_at | TIMESTAMPTZ | NOT NULL |

## strategy_configs

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| name | VARCHAR(100) | NOT NULL |
| strategy_type | VARCHAR(50) | NOT NULL |
| parameters | JSONB | NOT NULL, DEFAULT {} |
| enabled | BOOLEAN | NOT NULL, DEFAULT false |
| created_at | TIMESTAMPTZ | NOT NULL |
| updated_at | TIMESTAMPTZ | NOT NULL |

## orders

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| broker_order_id | VARCHAR(100) | NULLABLE |
| idempotency_key | VARCHAR(100) | NULLABLE, UNIQUE |
| strategy_name | VARCHAR(100) | NULLABLE |
| symbol | VARCHAR(20) | NOT NULL |
| side | VARCHAR(10) | NOT NULL |
| order_type | VARCHAR(20) | NOT NULL, DEFAULT 'MARKET' |
| qty | INTEGER | NOT NULL |
| price | NUMERIC(12,4) | NULLABLE |
| limit_price | NUMERIC(12,4) | NULLABLE |
| filled_qty | INTEGER | NOT NULL, DEFAULT 0 |
| filled_price | NUMERIC(12,4) | NULLABLE |
| status | VARCHAR(20) | NOT NULL, DEFAULT 'PENDING' |
| created_at | TIMESTAMPTZ | NOT NULL |
| updated_at | TIMESTAMPTZ | NOT NULL |

## paper_positions

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| symbol | VARCHAR(20) | NOT NULL, UNIQUE |
| qty | INTEGER | NOT NULL, DEFAULT 0 |
| avg_cost_price | NUMERIC(12,4) | NOT NULL, DEFAULT 0 |
| updated_at | TIMESTAMPTZ | NOT NULL |

## daily_pnls

| Column | Type | Constraint |
|---|---|---|
| id | UUID | PK |
| date | DATE | NOT NULL, UNIQUE |
| realized_pl | NUMERIC(12,2) | NOT NULL, DEFAULT 0 |
| unrealized_pl | NUMERIC(12,2) | NOT NULL, DEFAULT 0 |
| total_pl | NUMERIC(12,2) | NOT NULL, DEFAULT 0 |
| created_at | TIMESTAMPTZ | NOT NULL |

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
bot_settings (1) ---< リスク評価
risk_states  (1) --- 緊急停止状態
watchlist_items ---< 監視対象
strategy_configs ---< 戦略パラメータ
orders ---< 注文ライフサイクル (PENDING→FILLED/CANCELED/REJECTED)
paper_positions ---< 模擬ポジション (1 symbol = 1 row)
daily_pnls ---< 日次損益サマリ
audit_logs ---< 操作監査ログ
```
