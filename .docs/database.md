# DB設計

## users

- id UUID PK
- name VARCHAR(100)
- created_at TIMESTAMP

## bot_settings

- id UUID PK
- mode VARCHAR(20)
- max_daily_loss NUMERIC
- max_trade_loss NUMERIC
- max_position_size NUMERIC
- max_daily_trades INT
- take_profit_pct NUMERIC
- stop_loss_pct NUMERIC
- trailing_stop_pct NUMERIC
- enabled BOOLEAN
- emergency_stopped BOOLEAN
- updated_at TIMESTAMP

## watchlist_symbols

- id UUID PK
- symbol VARCHAR(20)
- market VARCHAR(20)
- enabled BOOLEAN
- created_at TIMESTAMP

## market_quotes

- id UUID PK
- symbol VARCHAR(20)
- price NUMERIC
- bid NUMERIC
- ask NUMERIC
- volume BIGINT
- received_at TIMESTAMP

## candles

- id UUID PK
- symbol VARCHAR(20)
- timeframe VARCHAR(20)
- open NUMERIC
- high NUMERIC
- low NUMERIC
- close NUMERIC
- volume BIGINT
- started_at TIMESTAMP

## strategies

- id UUID PK
- name VARCHAR(100)
- enabled BOOLEAN
- parameters JSONB
- created_at TIMESTAMP
- updated_at TIMESTAMP

## trade_signals

- id UUID PK
- strategy_id UUID FK -> strategies.id
- symbol VARCHAR(20)
- side VARCHAR(10)
- strength NUMERIC
- reason TEXT
- generated_at TIMESTAMP

## positions

- id UUID PK
- broker_position_id VARCHAR(100)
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
- order_type VARCHAR(20)
- mode VARCHAR(20)
- strategy_id UUID FK -> strategies.id
- status VARCHAR(20)
- created_at TIMESTAMP
- updated_at TIMESTAMP

## executions

- id UUID PK
- order_id UUID FK -> orders.id
- broker_execution_id VARCHAR(100)
- filled_qty INT
- filled_price NUMERIC
- executed_at TIMESTAMP

## daily_pnl

- id UUID PK
- trade_date DATE
- realized NUMERIC
- unrealized NUMERIC
- fees NUMERIC
- total NUMERIC

## audit_logs

- id UUID PK
- actor VARCHAR(100)
- action VARCHAR(100)
- target_type VARCHAR(100)
- target_id VARCHAR(100)
- payload JSONB
- created_at TIMESTAMP

## notifications

- id UUID PK
- channel VARCHAR(50)
- level VARCHAR(20)
- title VARCHAR(200)
- body TEXT
- sent_at TIMESTAMP
- status VARCHAR(20)
