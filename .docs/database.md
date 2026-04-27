# DB設計

## users

- id UUID PK
- name VARCHAR(100)
- created_at TIMESTAMP

## bot_settings

- id UUID PK
- max_daily_loss NUMERIC
- take_profit_pct NUMERIC
- stop_loss_pct NUMERIC
- enabled BOOLEAN
- updated_at TIMESTAMP

## positions

- id UUID PK
- symbol VARCHAR(20)
- qty INT
- avg_price NUMERIC
- side VARCHAR(10)
- opened_at TIMESTAMP
- status VARCHAR(20)

## orders

- id UUID PK
- broker_order_id VARCHAR(100)
- symbol VARCHAR(20)
- side VARCHAR(10)
- qty INT
- price NUMERIC
- status VARCHAR(20)
- created_at TIMESTAMP

## executions

- id UUID PK
- order_id UUID FK -> orders.id
- filled_qty INT
- filled_price NUMERIC
- executed_at TIMESTAMP

## daily_pnl

- id UUID PK
- trade_date DATE
- realized NUMERIC
- unrealized NUMERIC
- total NUMERIC
